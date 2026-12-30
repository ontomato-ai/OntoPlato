/**
 * The reader's own short-lived governance session, exchanged from a platform-signed assertion.
 *
 * Platform auth has already decided who the reader is and which domain they act in. This module only proves that
 * subject to the governance backend, which resolves the domain's governance project and enforces project visibility.
 * No service account or browser token is reused for data access.
 */
import { createHmac } from "node:crypto";
import { z } from "zod";
import { HttpError } from "../../utils/errors";
import type { ProductOwner } from "../product-governance/service-authentication";
import { getDataEnginePool } from "../../infrastructure/data-engine-postgres";

export interface GovernanceSession {
  accessToken: string;
  /** Internal DataGov routing scope; never a user-facing or Agent-provided project identity. */
  projectId: number;
  /** Seconds since the epoch; the platform assertion lifetime bounds this cache entry. */
  expiresAt: number;
}

const sessionResponseSchema = z.object({
  access_token: z.string().min(1),
  project_id: z.number().int().positive().nullable().optional(),
});

const TTL_SECONDS = 300;
const sessions = new Map<string, GovernanceSession>();

export function governanceApiBase(): string {
  const configured = (process.env.DATAGOV_API_URL || "").trim();
  if (!configured) {
    throw new HttpError(
      503,
      "Data governance is not enabled for this deployment; enable deploy/docker-compose.datagov.yml and run deploy/prepare-env.py",
      "DATA_SYNC_SESSION_UNCONFIGURED",
    );
  }
  return configured.replace(/\/$/, "");
}

function assertionSecret(): string {
  const secret = (process.env.DATAGOV_ASSERTION_SECRET || "").trim();
  if (!secret) {
    throw new HttpError(
      503,
      "Data governance is not configured for this deployment; enable deploy/docker-compose.datagov.yml and run deploy/prepare-env.py",
      "DATA_SYNC_SESSION_UNCONFIGURED",
    );
  }
  return secret;
}

/**
 * Whether the reader currently administers this platform domain.
 *
 * The platform membership table is authoritative. A failed lookup never grants
 * the claim, so an unavailable data-engine database can only downgrade to the
 * ordinary domain-member path.
 */
export async function platformDomainAdmin(owner: ProductOwner): Promise<boolean> {
  if (!owner.domainId || !owner.userId) return false;
  try {
    const result = await getDataEnginePool().query<{ admin: number }>(
      `SELECT 1 AS admin
         FROM sys_domain_membership m
         JOIN sys_user u ON u.id = m.user_id
        WHERE m.domain_id::text = $1
          AND m.user_id::text = $2
          AND m.is_admin = 1
          AND u.active = 1
          AND u.enable = 1
        LIMIT 1`,
      [owner.domainId, owner.userId],
    );
    return result.rows.length > 0;
  } catch {
    return false;
  }
}

/** The same subject the platform session bridge signs: domain plus reader, never a display name. */
export function platformAssertion(owner: ProductOwner, domainAdmin = false): string {
  const claims = {
    sub: `${owner.domainId}:${owner.userId}`,
    login: "",
    name: "",
    // A data-sync session carries no platform-wide admin claim. Domain admin is
    // a separate, signed fact that governance may map to a project-scoped role.
    platformAdmin: false,
    domainAdmin: domainAdmin === true,
    domainId: owner.domainId,
  };
  const payload = Buffer.from(JSON.stringify(claims), "utf8").toString("base64url");
  const expiresAt = Math.floor(Date.now() / 1000) + TTL_SECONDS;
  const signature = createHmac("sha256", assertionSecret()).update(`${payload}.${expiresAt}`).digest("hex");
  return `${payload}.${expiresAt}.${signature}`;
}

async function postPlatformSession(assertion: string, domainId: string, projectId: number | null):
  Promise<{ accessToken: string; projectId: number | null }> {
  const base = governanceApiBase();
  let response: Response;
  try {
    response = await fetch(`${base}/api/v1/platform/session`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ assertion, project_id: projectId, domain_id: domainId }),
    });
  } catch {
    throw new HttpError(502, "Governance session bridge is unreachable", "DATA_SYNC_SESSION_UNREACHABLE");
  }
  if (!response.ok) {
    throw new HttpError(
      response.status === 401 || response.status === 403 ? response.status : 502,
      "Governance session bridge refused the reader's session",
      "DATA_SYNC_SESSION_REFUSED",
    );
  }
  const parsed = sessionResponseSchema.safeParse(await response.json().catch(() => null));
  if (!parsed.success) throw new HttpError(502, "Governance session bridge returned an unexpected session", "DATA_SYNC_SESSION_INVALID");
  return { accessToken: parsed.data.access_token, projectId: parsed.data.project_id ?? null };
}

/**
 * Resolve the internal DataGov routing scope for the reader's OntoPlato
 * domain and obtain a token for that canonical subject. The routing scope is
 * server-derived and is never supplied by the Agent or browser.
 */
export async function governanceSession(owner: ProductOwner): Promise<GovernanceSession> {
  if (!owner.domainId || !owner.userId) throw new HttpError(401, "Sign in again to read data synchronization", "DATA_SYNC_SESSION_UNAVAILABLE");
  const key = `${owner.domainId}:${owner.userId}`;
  const cached = sessions.get(key);
  if (cached && cached.expiresAt * 1000 - 5000 > Date.now()) return cached;
  const assertion = platformAssertion(owner, await platformDomainAdmin(owner));
  const resolved = await postPlatformSession(assertion, owner.domainId, null);
  if (!resolved.projectId) throw new HttpError(409, "The reader's domain has no governance project", "DATA_SYNC_PROJECT_UNRESOLVED");
  const active = await postPlatformSession(assertion, owner.domainId, resolved.projectId);
  const session: GovernanceSession = {
    accessToken: active.accessToken,
    projectId: resolved.projectId,
    expiresAt: Math.floor(Date.now() / 1000) + TTL_SECONDS,
  };
  sessions.set(key, session);
  if (sessions.size > 500) {
    for (const [candidate, value] of sessions) if (value.expiresAt * 1000 <= Date.now()) sessions.delete(candidate);
  }
  return session;
}

export function clearGovernanceSessionCache(): void {
  sessions.clear();
}

export function governanceErrorMessage(body: unknown): string | undefined {
  if (body && typeof body === "object") {
    const payload = body as { message?: unknown; msg?: unknown; detail?: unknown; error?: unknown };
    for (const candidate of [payload.message, payload.msg, typeof payload.detail === "string" ? payload.detail : undefined,
      (payload.detail as { message?: unknown } | undefined)?.message, (payload.error as { message?: unknown } | undefined)?.message]) {
      if (typeof candidate === "string" && candidate.trim()) return candidate.trim();
    }
  }
  return undefined;
}

/** Unwrap the governance backend's `{code, success, data}` envelope without touching an unwrapped payload. */
export function unwrapGovernanceEnvelope(body: unknown): unknown {
  if (body && typeof body === "object" && "data" in body) return (body as { data?: unknown }).data ?? null;
  return body;
}

/** Call the governance backend for the reader's own domain project. `data` envelopes are unwrapped. */
export async function governanceApi(owner: ProductOwner, method: "GET" | "POST" | "PATCH" | "DELETE", path: string,
  options: { query?: Record<string, string | undefined>; body?: unknown } = {}): Promise<unknown> {
  const session = await governanceSession(owner);
  const url = new URL(`${governanceApiBase()}/api/v1${path}`);
  url.searchParams.set("project_id", String(session.projectId));
  for (const [name, value] of Object.entries(options.query ?? {})) {
    if (name !== "project_id" && name !== "projectId" && value !== undefined) url.searchParams.set(name, value);
  }
  let response: Response;
  try {
    response = await fetch(url, {
      method,
      headers: {
        Authorization: `Bearer ${session.accessToken}`,
        Accept: "application/json",
        ...(options.body !== undefined && { "Content-Type": "application/json" }),
      },
      ...(options.body !== undefined && { body: JSON.stringify(options.body) }),
    });
  } catch {
    throw new HttpError(502, "Governance backend is unreachable", "DATA_SYNC_BACKEND_UNREACHABLE");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok || body?.success === false) {
    const code = response.status === 403 || response.status === 404 || response.status === 401
      ? `DATA_SYNC_${response.status === 403 ? "FORBIDDEN" : response.status === 404 ? "NOT_FOUND" : "UNAUTHENTICATED"}`
      : "DATA_SYNC_REQUEST_FAILED";
    throw new HttpError(response.status >= 400 && response.status < 600 ? response.status : 502,
      governanceErrorMessage(body) ?? "Data synchronization request failed", code);
  }
  return unwrapGovernanceEnvelope(body);
}

/**
 * Read-only bridge from platform projection reads to the governance backend that owns synchronization data.
 *
 * The platform signs a short-lived assertion about the reader and exchanges it for the reader's own governance
 * session, exactly like the platform session bridge does for the browser. The governance backend still decides which
 * projects the reader may see, and resolves the governance project bound to the reader's domain. These reads never
 * write and never reuse a service account.
 */
import { createHmac } from "node:crypto";
import { z } from "zod";
import { HttpError } from "../../utils/errors";
import type { RegisteredDataReadContext, RegisteredDataReadRegistration } from "../product-panels/registered-data-read";
import { SYNC_BATCH, SYNC_TARGET } from "@ontomato/contracts/platform-object-types";

interface GovernanceSession {
  accessToken: string;
  projectId: number;
  /** Seconds since the epoch, as returned by the platform session route. */
  expiresAt: number;
}

const sessionResponseSchema = z.object({
  access_token: z.string().min(1),
  project_id: z.number().int().positive().nullable().optional(),
});

const TTL_SECONDS = 300;
const sessions = new Map<string, GovernanceSession>();

function governanceApiBase(): string {
  return (process.env.DATAGOV_API_URL || "http://127.0.0.1:18080").replace(/\/$/, "");
}

function assertionSecret(): string {
  const secret = (process.env.DATAGOV_ASSERTION_SECRET || "").trim();
  if (!secret) throw new HttpError(503, "Governance session bridge is not configured", "DATA_SYNC_SESSION_UNCONFIGURED");
  return secret;
}

/** The same subject the platform session bridge signs: domain plus reader, never a display name. */
function platformAssertion(context: RegisteredDataReadContext): string {
  const { domainId, userId } = context.owner;
  const claims = {
    sub: `${domainId}:${userId}`,
    login: "",
    name: "",
    // A read session carries no administrative claim; project visibility still comes from the governance backend.
    platformAdmin: false,
    domainId,
  };
  const payload = Buffer.from(JSON.stringify(claims), "utf8").toString("base64url");
  const expiresAt = Math.floor(Date.now() / 1000) + TTL_SECONDS;
  const signature = createHmac("sha256", assertionSecret()).update(`${payload}.${expiresAt}`).digest("hex");
  return `${payload}.${expiresAt}.${signature}`;
}

async function postPlatformSession(assertion: string, domainId: string, projectId: number | null):
  Promise<{ accessToken: string; projectId: number | null }> {
  let response: Response;
  try {
    response = await fetch(`${governanceApiBase()}/api/v1/platform/session`, {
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
 * The governance access token lasts far longer than the platform assertion that minted it, so a short cache avoids
 * exchanging a new session for every read. Only the reader's own credential can key an entry.
 */
async function governanceSession(context: RegisteredDataReadContext): Promise<GovernanceSession> {
  const { domainId, userId } = context.owner;
  if (!domainId || !userId) throw new HttpError(401, "Sign in again to read data synchronization", "DATA_SYNC_SESSION_UNAVAILABLE");
  const key = `${domainId}:${userId}`;
  const cached = sessions.get(key);
  if (cached && cached.expiresAt * 1000 - 5000 > Date.now()) return cached;
  const assertion = platformAssertion(context);
  // Resolving without a project binds the reader's domain to its governance project; the second exchange with that
  // project records the reader's membership there, which is what the sync API checks on every read.
  const resolved = await postPlatformSession(assertion, domainId, null);
  if (!resolved.projectId) throw new HttpError(409, "The reader's domain has no governance project", "DATA_SYNC_PROJECT_UNRESOLVED");
  const active = await postPlatformSession(assertion, domainId, resolved.projectId);
  const session: GovernanceSession = {
    accessToken: active.accessToken,
    projectId: resolved.projectId,
    expiresAt: Math.floor(Date.now() / 1000) + TTL_SECONDS,
  };
  sessions.set(key, session);
  if (sessions.size > 500) {
    for (const [candidate, value] of sessions) {
      if (value.expiresAt * 1000 <= Date.now()) sessions.delete(candidate);
    }
  }
  return session;
}

function errorMessage(body: unknown): string | undefined {
  if (body && typeof body === "object") {
    const message = (body as { message?: unknown }).message;
    if (typeof message === "string" && message) return message;
  }
  return undefined;
}

/** Unwrap the governance backend's `{code, success, data}` envelope without touching an unwrapped payload. */
function unwrapEnvelope(body: unknown): unknown {
  if (body && typeof body === "object" && "data" in body) return (body as { data?: unknown }).data ?? null;
  return body;
}

async function syncApiGet(context: RegisteredDataReadContext, path: string, query: Record<string, string | undefined> = {}) {
  const session = await governanceSession(context);
  const url = new URL(`${governanceApiBase()}/api/v1${path}`);
  url.searchParams.set("project_id", String(session.projectId));
  for (const [name, value] of Object.entries(query)) if (value !== undefined) url.searchParams.set(name, value);
  let response: Response;
  try {
    response = await fetch(url, {
      method: "GET",
      headers: { Authorization: `Bearer ${session.accessToken}`, Accept: "application/json" },
    });
  } catch {
    throw new HttpError(502, "Governance backend is unreachable", "DATA_SYNC_BACKEND_UNREACHABLE");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const code = response.status === 403 || response.status === 404 || response.status === 401
      ? `DATA_SYNC_${response.status === 403 ? "FORBIDDEN" : response.status === 404 ? "NOT_FOUND" : "UNAUTHENTICATED"}`
      : "DATA_SYNC_READ_FAILED";
    throw new HttpError(response.status >= 400 && response.status < 600 ? response.status : 502,
      errorMessage(body) ?? "Data synchronization read failed", code);
  }
  return unwrapEnvelope(body);
}

function batchId(context: RegisteredDataReadContext): string {
  const primaryKey = context.selection.primaryKey;
  if (!primaryKey || !/^[1-9]\d*$/.test(primaryKey)) {
    throw new HttpError(400, "Select a synchronization batch before reading its data", "SYNC_BATCH_REQUIRED");
  }
  return primaryKey;
}

function queryText(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
}

function queryLimit(value: unknown): string {
  if (typeof value !== "number" || !Number.isInteger(value) || value < 1 || value > 100) return "20";
  return String(value);
}

export const dataSyncDataReadRegistrations: readonly RegisteredDataReadRegistration[] = [
  {
    typeId: SYNC_BATCH,
    method: "list",
    plan: context => ({
      reads: [],
      present: async () => syncApiGet(context, "/data-sync/runs", {
        limit: queryLimit(context.params.limit),
        include_source_tables: "false",
        ...(queryText(context.params.status) ? { status: queryText(context.params.status) } : {}),
      }),
    }),
  },
  {
    typeId: SYNC_BATCH,
    method: "record",
    plan: context => ({
      reads: [],
      present: async () => syncApiGet(context, `/application/releases/${batchId(context)}`),
    }),
  },
  {
    typeId: SYNC_BATCH,
    method: "progress",
    plan: context => ({
      reads: [],
      present: async () => syncApiGet(context, `/application/releases/${batchId(context)}/progress`),
    }),
  },
  {
    typeId: SYNC_TARGET,
    method: "list",
    plan: context => ({
      reads: [],
      present: async () => syncApiGet(context, "/application/targets"),
    }),
  },
];

/** Clear the in-process governance session cache. Tests and shutdown use it; production entries expire on their own. */
export function clearGovernanceSessionCache(): void {
  sessions.clear();
}

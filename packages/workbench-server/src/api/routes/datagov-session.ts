import { createHmac } from "node:crypto";
import { Router } from "express";
import { z } from "zod";
import { wrap } from "../utils/agent-host";
import { type AuthenticatedRequest, refuseAgentExecution, requireDomainId } from "../../utils/request-identity";
import { HttpError } from "../../utils/errors";

/**
 * Hand the governance backend a short-lived assertion about the reader.
 *
 * The platform is the identity source: this endpoint turns the authenticated
 * platform reader into a signed claim the backend can verify, and the token it
 * returns is issued by that backend for that reader. No shared service account
 * is involved and the browser never sees the signing secret.
 */
const TTL_SECONDS = 300;
const ADMIN_ROLES = new Set(["admin", "domain_admin", "domain-admin"]);

const sessionResponse = z.object({
  access_token: z.string().min(1),
  role_code: z.string().min(1),
  username: z.string().min(1),
  project_id: z.number().int().positive().nullable().optional(),
});

function assertionSecret(): string {
  const secret = (process.env.DATAGOV_ASSERTION_SECRET || "").trim();
  if (!secret) throw new HttpError(503, "Governance session bridge is not configured", "DATAGOV_BRIDGE_UNCONFIGURED");
  return secret;
}

/** Deterministic platform subject: domain plus reader, never a display name. */
export function platformSubject(domainId: string, userId: string): string {
  return `${domainId}:${userId}`;
}

export function signAssertion(secret: string, claims: Record<string, unknown>, ttl = TTL_SECONDS) {
  const payload = Buffer.from(JSON.stringify(claims), "utf8").toString("base64url");
  const expiresAt = Math.floor(Date.now() / 1000) + ttl;
  const signature = createHmac("sha256", secret).update(`${payload}.${expiresAt}`).digest("hex");
  return { assertion: `${payload}.${expiresAt}.${signature}`, expiresAt };
}

export function createDatagovSessionRouter(exchange: typeof fetch = fetch) {
  const router = Router();
  router.post("/", wrap(async (req, res) => {
    const request = req as AuthenticatedRequest;
    refuseAgentExecution(request);
    const domainId = requireDomainId(request);
    const roles = Array.isArray((request as unknown as { roles?: string[] }).roles)
      ? (request as unknown as { roles: string[] }).roles
      : [];
    const claims = {
      sub: platformSubject(domainId, String(request.userId || request.userName || "")),
      login: request.userName || "",
      name: request.userName || "",
      platformAdmin: roles.some(role => ADMIN_ROLES.has(String(role).toLowerCase())),
      domainId,
    };
    const { assertion, expiresAt } = signAssertion(assertionSecret(), claims);
    const projectId = Number((req.query.projectId as string | undefined) || 0) || null;
    const target = `${process.env.DATAGOV_API_URL || "http://127.0.0.1:18080"}/api/v1/platform/session`;
    let response: Response;
    try {
      response = await exchange(target, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ assertion, project_id: projectId, domain_id: domainId }),
      });
    } catch {
      throw new HttpError(502, "Governance backend is unreachable", "DATAGOV_BACKEND_UNREACHABLE");
    }
    if (!response.ok) throw new HttpError(502, "Governance backend refused the session", "DATAGOV_SESSION_REFUSED");
    const parsed = sessionResponse.safeParse(await response.json().catch(() => null));
    if (!parsed.success) throw new HttpError(502, "Governance backend returned an unexpected session", "DATAGOV_SESSION_INVALID");
    res.set("Cache-Control", "no-store").json({
      accessToken: parsed.data.access_token,
      roleCode: parsed.data.role_code,
      username: parsed.data.username,
      projectId: parsed.data.project_id ?? null,
      expiresAt,
    });
  }));
  return router;
}

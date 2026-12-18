import { createHmac } from "node:crypto";
import { Router } from "express";
import { z } from "zod";
import { config } from "../../config/application";
import { assertManagement } from "../../identity/management";
import { backendGet, buildBackendHeaders } from "../../utils/backend-client";
import { wrap } from "../utils/agent-host";
import { type AuthenticatedRequest, credentialsFromRequest, refuseAgentExecution, requireDomainId } from "../../utils/request-identity";
import { HttpError } from "../../utils/errors";
import type { AssistantCredentials } from "../../utils/assistant-credentials";

/**
 * Hand the governance backend a short-lived assertion about the reader.
 *
 * The platform is the identity source: this endpoint turns the authenticated
 * platform reader into a signed claim the backend can verify, and the token it
 * returns is issued by that backend for that reader. No shared service account
 * is involved and the browser never sees the signing secret.
 */
const TTL_SECONDS = 300;
const DOMAIN_ADMIN_OPERATION = { id: "roles.save" } as const;
const MODEL_CONFIG_OPERATION = { id: "settings.models.change" } as const;
const MODEL_CONFIG_ENTRY_PATHS = new Set([
  "/settings/model-config/usage",
  "/settings/model-config/providers",
]);

const sessionResponse = z.object({
  access_token: z.string().min(1),
  role_code: z.string().min(1),
  username: z.string().min(1),
  project_id: z.number().int().positive().nullable().optional(),
});

const navigationSummarySchema = z.array(z.object({
  id: z.string(),
  entryPaths: z.array(z.string()).optional(),
}).passthrough());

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

async function defaultHasManagement(
  operation: { id: string },
  actor: { domainId?: string | null },
  credentials: AssistantCredentials,
): Promise<boolean> {
  try {
    await assertManagement(operation, actor, credentials);
    return true;
  } catch (error) {
    if (error instanceof HttpError && error.status === 403 && error.code === "PERMISSION_DENIED") {
      return false;
    }
    throw error;
  }
}

async function defaultCanOpenModelConfig(credentials: AssistantCredentials): Promise<boolean> {
  const response = await backendGet(
    "datagov-model-config-entry-check",
    `${config.dataQuery.baseUrl}/platform/applications?purpose=navigation`,
    {
      headers: buildBackendHeaders(credentials.token, undefined, credentials.locale, credentials.apiKey),
      retries: 1,
    },
  );
  let parsed: { data?: unknown };
  try {
    parsed = JSON.parse(response.text) as { data?: unknown };
  } catch {
    return false;
  }
  const apps = navigationSummarySchema.safeParse(parsed?.data ?? parsed);
  if (!apps.success) return false;
  const settings = apps.data.find(app => app.id === "settings");
  return Boolean(settings?.entryPaths?.some(entryPath => MODEL_CONFIG_ENTRY_PATHS.has(entryPath)));
}

export interface DatagovSessionRouterDeps {
  exchange?: typeof fetch;
  hasManagement?: typeof defaultHasManagement;
  canOpenModelConfig?: typeof defaultCanOpenModelConfig;
}

export function createDatagovSessionRouter(depsOrExchange: typeof fetch | DatagovSessionRouterDeps = fetch) {
  const deps: DatagovSessionRouterDeps = typeof depsOrExchange === "function"
    ? { exchange: depsOrExchange }
    : depsOrExchange;
  const exchange = deps.exchange ?? fetch;
  const hasManagement = deps.hasManagement ?? defaultHasManagement;
  const canOpenModelConfig = deps.canOpenModelConfig ?? defaultCanOpenModelConfig;
  const router = Router();
  router.post("/", wrap(async (req, res) => {
    const request = req as AuthenticatedRequest;
    refuseAgentExecution(request);
    const domainId = requireDomainId(request);
    const credentials = credentialsFromRequest(request);
    const [platformAdmin, canChangeModels] = await Promise.all([
      hasManagement(DOMAIN_ADMIN_OPERATION, request, credentials),
      hasManagement(MODEL_CONFIG_OPERATION, request, credentials),
    ]);
    const canManageModels = canChangeModels && await canOpenModelConfig(credentials);
    const claims = {
      sub: platformSubject(domainId, String(request.userId || request.userName || "")),
      login: request.userName || "",
      name: request.userName || "",
      platformAdmin,
      canManageModels,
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

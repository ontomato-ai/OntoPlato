import type { Request } from "express";
import { tForLocale } from "../i18n/index";
import { HttpError } from "../utils/errors";
import { getApiKeyFromRequest, getTokenFromRequest } from "../utils/request";
import { requireDomainId } from "../utils/request-identity";
import { resolveLocaleFromRequest, verifyRequestIdentity } from "./authenticate";
import { verifyCredentialIdentity } from "./credential-identity";

export {
  authenticate,
  resolveLocaleFromRequest,
  verifyRequestIdentity,
  type AuthenticationFailure,
  type AuthenticationResult,
} from "./authenticate";
export { verifyCredentialIdentity } from "./credential-identity";

export interface SkillResourceDomainResult {
  ok: true;
  domainId: string;
  token?: string;
  apiKey?: string;
}

export interface SkillResourceDomainFailure {
  ok: false;
  status: 401 | 403 | 502;
  code: string;
  error: string;
}

/** Verify the current credential and ensure that its domain is the run's persisted domain. */
export async function resolveAutotestActor(input: {
  token?: string;
  apiKey?: string;
  domainId?: string | null;
}): Promise<{ userId: string; domainId: string }> {
  const credential = input.apiKey || input.token;
  if (!credential) throw new HttpError(401, "A test credential is required", "UNAUTHENTICATED");
  const identity = await verifyCredentialIdentity(credential, input.apiKey ? "apiKey" : "token");
  const domainId = requireDomainId(identity);
  if (domainId !== input.domainId) {
    throw new Error("Test credential domain does not match the run");
  }
  return { userId: identity.id, domainId };
}

/** Tool-parameter API key wins, then request API key, then login token. */
export async function resolveMcpCaller(
  req: Request,
  toolApiKey?: string
): Promise<{ userId: string; domainId: string; token?: string; apiKey?: string }> {
  const apiKey = toolApiKey?.trim() || getApiKeyFromRequest(req);
  if (apiKey) {
    const user = await verifyCredentialIdentity(apiKey, "apiKey").catch(() => null);
    if (!user?.domainId) throw new Error("API key authentication failed");
    return { userId: user.id, domainId: user.domainId, apiKey };
  }
  const token = getTokenFromRequest(req);
  if (!token) throw new Error("apiKey or tk is required");
  const user = await verifyCredentialIdentity(token, "token").catch(() => null);
  if (!user?.domainId) throw new Error("Token authentication failed");
  return { userId: user.id, domainId: user.domainId, token };
}

/** Verify credentials and require a business domain for `/api/skills/resources` (mounted before general `/api` auth). */
export async function resolveSkillResourceDomain(
  req: Request
): Promise<SkillResourceDomainResult | SkillResourceDomainFailure> {
  const verification = await verifyRequestIdentity(req);
  if (!verification.ok) {
    return {
      ok: false,
      status: verification.status,
      code: verification.code,
      error: verification.error,
    };
  }
  if (!verification.identity.domainId) {
    return {
      ok: false,
      status: 403,
      code: "DOMAIN_REQUIRED",
      error: tForLocale(resolveLocaleFromRequest(req), "foundation.domain.required"),
    };
  }
  return {
    ok: true,
    domainId: verification.identity.domainId,
    token: verification.token,
    apiKey: verification.apiKey,
  };
}

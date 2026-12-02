import type { WorkbenchIdentity } from "@ontomato/workbench-server/identity/types";
import { tForLocale } from "@ontomato/workbench-server/i18n/index";
import { HttpError } from "@ontomato/workbench-server/utils/errors";
import { getApiKeyFromRequest, getTokenFromRequest } from "@ontomato/workbench-server/api/utils/request";
import type { AuthenticatedRequest } from "@ontomato/workbench-server/utils/request-identity";
import { authenticate, resolveLocaleFromRequest, verifyRequestIdentity } from "./authenticate";
import { verifyCredentialIdentity } from "./credential-identity";

export const enterpriseIdentity: WorkbenchIdentity = {
  authenticate,



  async resolveAutotestActor(input) {
    const credential = input.apiKey || input.token;
    if (!credential) throw new HttpError(401, "A test credential is required", "UNAUTHENTICATED");
    const identity = await verifyCredentialIdentity(credential, input.apiKey ? "apiKey" : "token");
    const domainId = enterpriseIdentity.requireDomainId(identity);
    if (domainId !== input.domainId) {
      throw new Error("Test credential domain does not match the run");
    }
    return { userId: identity.id, domainId };
  },

  async resolveMcpCaller(req, toolApiKey) {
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
  },

  async resolveSkillResourceDomain(req) {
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
  },

  requireDeploymentMaintenance(req, _res, next) {
    const { userId, domainId } = req as AuthenticatedRequest;
    if (userId !== "superAdmin" || domainId) {
      next(new HttpError(403, "Deployment maintenance required", "FORBIDDEN"));
      return;
    }
    next();
  },

  requireDomainId(identity) {
    if (!identity.domainId) throw new HttpError(403, "A business domain is required");
    return identity.domainId;
  },
};

import type { RequestIdentity } from "@ontomato/contracts/identity";
import { Request, Response, NextFunction } from "express";
import { resolveLocale } from "@ontomato/workbench-server/i18n/index";
import { runWithLogContext } from "@ontomato/workbench-server/logging/log-context";
import { createLogger } from "@ontomato/workbench-server/logging/logger";
import { getApiKeyFromRequest, getTokenFromRequest } from "@ontomato/workbench-server/api/utils/request";
import type { AuthenticatedRequest } from "@ontomato/workbench-server/utils/request-identity";
import { AuthFailedError } from "@ontomato/workbench-server/utils/backend-client";
import { verifyCredentialIdentity } from "./credential-identity";

const logger = createLogger("auth");

export type AuthenticationFailure = {
  ok: false;
  status: 401 | 502;
  code: "AUTH_REQUIRED" | "AUTH_INVALID" | "AUTH_UPSTREAM_UNAVAILABLE";
  error: string;
};

export type AuthenticationResult =
  | { ok: true; identity: RequestIdentity; token: string; apiKey: string }
  | AuthenticationFailure;

function resolveLocaleFromRequest(req: Request): string {
  const acceptLang = String(req.header("accept-language") || "");
  const primary = acceptLang.split(",")[0]?.split(";")[0]?.trim();
  return resolveLocale(primary || String(req.query.locale || "").trim());
}

export async function verifyRequestIdentity(req: Request): Promise<AuthenticationResult> {
  const token = getTokenFromRequest(req);
  const apiKey = getApiKeyFromRequest(req);
  if (!token && !apiKey) {
    return {
      ok: false,
      status: 401,
      code: "AUTH_REQUIRED",
      error: "未授权访问，缺少有效令牌",
    };
  }

  let user: Awaited<ReturnType<typeof verifyCredentialIdentity>>;
  try {
    user = await verifyCredentialIdentity(token || apiKey, token ? "token" : "apiKey");
  } catch (error) {
    if (error instanceof AuthFailedError) {
      return { ok: false, status: 401, code: "AUTH_INVALID", error: "登录凭据无效或已过期" };
    }
    logger.error("DataRAG 身份验证不可达", {
      path: req.path,
      cause: error instanceof Error ? error.message : String(error),
    });
    return {
      ok: false,
      status: 502,
      code: "AUTH_UPSTREAM_UNAVAILABLE",
      error: "身份验证服务暂不可用",
    };
  }

  return {
    ok: true,
    identity: {
      userId: user.id,
      loginCode: user.loginCode?.trim() || undefined,
      userName: user.userName?.trim() || user.loginCode?.trim() || user.id,
      roles: user.roles || [],
      domainId: user.domainId || undefined,
      domainName: user.domainName ?? undefined,
    },
    token,
    apiKey,
  };
}

export async function authenticate(req: Request, res: Response, next: NextFunction): Promise<void> {
  const result = await verifyRequestIdentity(req);
  if (!result.ok) {
    res.status(result.status).json({ success: false, code: result.code, error: result.error });
    return;
  }

  const authReq = req as AuthenticatedRequest;
  authReq.userId = result.identity.userId;
  authReq.loginCode = result.identity.loginCode;
  authReq.userName = result.identity.userName;
  authReq.roles = result.identity.roles;
  authReq.domainId = result.identity.domainId;
  authReq.domainName = result.identity.domainName;
  authReq.token = result.token;
  authReq.apiKey = result.apiKey;
  authReq.locale = resolveLocaleFromRequest(req);
  runWithLogContext(
    {
      domainId: authReq.domainId,
      token: authReq.token || undefined,
      apiKey: authReq.apiKey || undefined,
    },
    () => next()
  );
}


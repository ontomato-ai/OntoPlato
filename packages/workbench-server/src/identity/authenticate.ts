import type { RequestIdentity } from "@ontomato/contracts/identity";
import { Request, Response, NextFunction } from "express";
import { resolveLocale, tForLocale } from "../i18n/index";
import { runWithLogContext } from "../logging/log-context";
import { createLogger } from "../logging/logger";
import { AuthFailedError } from "../utils/backend-client";
import { getRequestId } from "../logging/log-context";
import { sendProblem } from "../utils/http-error-response";
import { getApiKeyFromRequest, getTokenFromRequest } from "../utils/request";
import type { AuthenticatedRequest } from "../utils/request-identity";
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

export function resolveLocaleFromRequest(req: Request): string {
  const acceptLang = String(req.header("accept-language") || "");
  const primary = acceptLang.split(",")[0]?.split(";")[0]?.trim();
  return resolveLocale(primary || String(req.query.locale || "").trim());
}

export async function verifyRequestIdentity(req: Request): Promise<AuthenticationResult> {
  return verifyPresentedCredential(req);
}

async function verifyPresentedCredential(req: Request, entryCredential = ""): Promise<AuthenticationResult> {
  const locale = resolveLocaleFromRequest(req);
  let token = getTokenFromRequest(req);
  let apiKey = getApiKeyFromRequest(req);
  if (!token && !apiKey && !entryCredential) {
    return {
      ok: false,
      status: 401,
      code: "AUTH_REQUIRED",
      error: tForLocale(locale, "auth.error.required"),
    };
  }

  let user: Awaited<ReturnType<typeof verifyCredentialIdentity>>;
  try {
    if (token || apiKey) {
      user = await verifyCredentialIdentity(token || apiKey, token ? "token" : "apiKey");
    } else {
      // The existing application entry cookie carries either kind of credential.
      try {
        user = await verifyCredentialIdentity(entryCredential, "token");
        token = entryCredential;
      } catch (error) {
        if (!(error instanceof AuthFailedError)) throw error;
        user = await verifyCredentialIdentity(entryCredential, "apiKey");
        apiKey = entryCredential;
      }
    }
  } catch (error) {
    if (error instanceof AuthFailedError) {
      return { ok: false, status: 401, code: "AUTH_INVALID", error: tForLocale(locale, "auth.error.invalid") };
    }
    logger.error(
      `DataRAG identity verification unreachable path=${req.path}`,
      error instanceof Error ? error : new Error(String(error)),
    );
    return {
      ok: false,
      status: 502,
      code: "AUTH_UPSTREAM_UNAVAILABLE",
      error: tForLocale(locale, "auth.error.upstreamUnavailable"),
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
      membershipId: user.membershipId,
      membershipSeq: user.membershipSeq,
      interactiveLogin: token ? user.interactiveLogin === true : false,
    },
    token,
    apiKey,
  };
}

export async function authenticate(req: Request, res: Response, next: NextFunction): Promise<void> {
  applyAuthentication(req, res, next, await verifyRequestIdentity(req));
}

/** Native media elements cannot attach the platform's authentication headers. */
export async function authenticateMediaPlayback(req: Request, res: Response, next: NextFunction): Promise<void> {
  const site = req.header("sec-fetch-site");
  if (site && site !== "same-origin" && site !== "none") {
    sendProblem(res, 403, { code: "FORBIDDEN", message: "Media playback requires a same-origin request" });
    return;
  }
  const raw = req.header("cookie")?.match(/(?:^|;\s*)ontomato_app_entry=([^;]+)/)?.[1] ?? "";
  let credential = "";
  try { credential = decodeURIComponent(raw); } catch { /* A malformed cookie is not a credential. */ }
  applyAuthentication(req, res, next, await verifyPresentedCredential(req, credential));
}

function applyAuthentication(req: Request, res: Response, next: NextFunction, result: AuthenticationResult): void {
  if (!result.ok) {
    const correlationId = getRequestId()?.trim() || undefined;
    sendProblem(res, result.status, {
      code: result.code,
      message: result.error,
      ...(correlationId ? { correlationId } : {}),
    });
    return;
  }

  const authReq = req as AuthenticatedRequest;
  authReq.userId = result.identity.userId;
  authReq.loginCode = result.identity.loginCode;
  authReq.userName = result.identity.userName;
  authReq.roles = result.identity.roles;
  authReq.domainId = result.identity.domainId;
  authReq.domainName = result.identity.domainName;
  authReq.membershipId = result.identity.membershipId;
  authReq.membershipSeq = result.identity.membershipSeq;
  authReq.interactiveLogin = result.identity.interactiveLogin;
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

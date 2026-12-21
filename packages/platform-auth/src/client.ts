import { platformRoutes as routes } from "@ontomato/contracts/platform-routes";
import {
  clearAuth,
  currentCredential,
  getApiKey,
  getToken,
  getUserInfo,
  hasApiKey,
  isSuperAdmin,
  setUserInfo,
  storeLoginResult,
  type UserInfo,
} from "./storage";
import {
  currentPath,
  loginLocation,
  standalonePage,
  platformPages,
  replaceDocument,
  safeRedirect,
  type PlatformPages,
} from "./paths";

import { AUTH_KEY_EXPIRED, challengeLoginBody, extractLoginChallenge, extractLoginPublicKey, passwordLoginBody } from "./password-login.mjs";

export interface LoginDomain {
  id: string;
  name: string;
}

/** Public icon metadata of a redirect provider. The page itself decides which shapes are safe to render. */
export interface PublicPluginIcon {
  type: string;
  name?: string | null;
  dataUrl?: string | null;
}

export interface PublicRedirectProvider {
  id: string;
  displayName: Record<string, string>;
  buttonLabel: Record<string, string>;
  icon: PublicPluginIcon | null;
  entryUrl: string;
  supportsRedirectParam: boolean;
}

export interface PublicAuthProviders {
  hasPasswordPlugin: boolean;
  redirectProviders: PublicRedirectProvider[];
}

/** 登录失败的原因；界面按自己的词条显示，rejected/unknown 另带服务端或异常给出的原文。 */
export type LoginFailure =
  | "encryptFailed"
  | "serverUnavailable"
  | "serverError"
  | "requestFailed"
  | "noResponse"
  | "badResponse"
  | "rejected"
  | "unknown";

export type LoginOutcome =
  | { status: "signedIn" }
  | { status: "passwordChangeRequired"; message?: string }
  | { status: "captchaRequired"; id: string; image: string; message?: string }
  /** 密码或外部票据已验证但需在凭据签发边界选域；此时不保存任何登录态。 */
  | { status: "chooseDomain"; domains: LoginDomain[]; selectionTicket?: string }
  | { status: "failed"; reason: LoginFailure; message?: string }
  /** 调用方已中止（离开页面）：不写凭据、不提示。 */
  | { status: "cancelled" };

export type SessionVerdict = "valid" | "invalid" | "unreachable";

/** 登录页查询参数：值为 unconfirmed 表示刚才的登出只在本机生效，服务端未确认。 */
export const LOGOUT_NOTICE = "logout";

export interface LogoutResult {
  /** 服务端是否确认注销了该 token；断网或服务端失败时为 false，本地登录态仍已清除。 */
  serverConfirmed: boolean;
}

export function isLoginDomains(value: unknown): value is LoginDomain[] {
  return (
    Array.isArray(value) &&
    value.every(
      (domain) => domain && typeof domain.id === "string" && typeof domain.name === "string"
    )
  );
}

function isLoginUser(value: unknown): value is UserInfo {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  // 必要身份只认后端真实 UserDetail 的 id 与 loginCode（非空字符串）；展示与授权字段保持可选。
  const record = value as Record<string, unknown>;
  return (
    typeof record.id === "string" &&
    !!record.id &&
    typeof record.loginCode === "string" &&
    !!record.loginCode
  );
}

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isLocalizedText(value: unknown): value is Record<string, string> {
  return isObjectRecord(value) && Object.values(value).every((text) => typeof text === "string");
}

function isPublicPluginIcon(value: unknown): value is PublicPluginIcon {
  if (!isObjectRecord(value) || typeof value.type !== "string") return false;
  return (
    (value.name === undefined || value.name === null || typeof value.name === "string") &&
    (value.dataUrl === undefined || value.dataUrl === null || typeof value.dataUrl === "string")
  );
}

function parsePublicAuthProviders(value: unknown): PublicAuthProviders | null {
  if (!isObjectRecord(value) || typeof value.hasPasswordPlugin !== "boolean" || !Array.isArray(value.redirectProviders)) {
    return null;
  }
  const redirectProviders: PublicRedirectProvider[] = [];
  for (const item of value.redirectProviders) {
    if (
      !isObjectRecord(item) ||
      typeof item.id !== "string" ||
      !item.id ||
      !isLocalizedText(item.displayName) ||
      !isLocalizedText(item.buttonLabel) ||
      typeof item.entryUrl !== "string" ||
      !item.entryUrl ||
      typeof item.supportsRedirectParam !== "boolean" ||
      (item.icon !== undefined && item.icon !== null && !isPublicPluginIcon(item.icon))
    ) {
      return null;
    }
    redirectProviders.push({
      id: item.id,
      displayName: item.displayName,
      buttonLabel: item.buttonLabel,
      icon: isPublicPluginIcon(item.icon) ? item.icon : null,
      entryUrl: item.entryUrl,
      supportsRedirectParam: item.supportsRedirectParam,
    });
  }
  return { hasPasswordPlugin: value.hasPasswordPlugin, redirectProviders };
}

function emptyAuthProviders(): PublicAuthProviders {
  return { hasPasswordPlugin: false, redirectProviders: [] };
}

function statusFailure(status: number): LoginOutcome {
  const reason: LoginFailure =
    status === 502 || status === 504
      ? "serverUnavailable"
      : status >= 500
        ? "serverError"
        : "requestFailed";
  return { status: "failed", reason };
}

function errorMessage(error: unknown): string | undefined {
  return error instanceof Error ? error.message : undefined;
}

export interface PlatformAuthOptions {
  /** Active UI locale sent as Accept-Language so identity refusals match the current interface language. */
  locale?: () => string | undefined;
}

const JSON_HEADERS = {
  "Content-Type": "application/json",
  "X-Requested-With": "XMLHttpRequest",
};

/**
 * 平台浏览器认证：每个页面按自己的 API 根创建一个实例。新请求直达 Java 的
 * `P/api/data-query/sso/*`；不依赖任何页面的 i18n、路由或布局。
 */
export function createPlatformAuth(apiBase: string, options?: PlatformAuthOptions) {
  const pages: PlatformPages = platformPages(apiBase);
  const dataQuery = `${new URL(apiBase, window.location.href).href.replace(/\/+$/, "")}/data-query`;
  const sso = `${dataQuery}/sso`;

  const landings = {
    // 平台根：落点由平台统一决定（部署的初始路由，缺省为个人工作台）。
    platform: `${pages.root}#${routes.layout.path}`,
    superAdmin: `${pages.root}#${routes.superAdmin.path}`,
  };

  function requestHeaders(extra: Record<string, string>): Record<string, string> {
    const locale = options?.locale?.()?.trim();
    return locale ? { ...extra, "Accept-Language": locale } : extra;
  }

  function postJson(path: string, body: unknown, signal?: AbortSignal, activity = false) {
    return fetch(`${sso}/${path}`, {
      method: "POST",
      headers: requestHeaders(activity ? { ...JSON_HEADERS, "X-Ontomato-Session-Activity": "1" } : JSON_HEADERS),
      body: JSON.stringify(body),
      signal,
    });
  }

  /** Extracts an owner-localized error message from non-2xx JSON responses before falling back to status codes. */
  async function failedResponseOutcome(response: Response, signal: AbortSignal | undefined): Promise<LoginOutcome> {
    let text: string;
    try {
      text = await response.text();
    } catch {
      return statusFailure(response.status);
    }
    if (signal?.aborted) return { status: "cancelled" };
    if (text) {
      try {
        const data = JSON.parse(text) as { message?: unknown } | null;
        const message = typeof data?.message === "string" && data.message.trim() ? data.message.trim() : undefined;
        if (message) {
          const reason: LoginFailure = response.status >= 500
            ? (statusFailure(response.status) as Extract<LoginOutcome, { status: "failed" }>).reason
            : "rejected";
          return { status: "failed", reason, message };
        }
      } catch {
        // Non-JSON error body: fall back to status classification.
      }
    }
    return statusFailure(response.status);
  }

  /** Public sign-in providers. Any failure degrades to the original password-only page. */
  async function getAuthProviders(signal?: AbortSignal): Promise<PublicAuthProviders> {
    try {
      const response = await fetch(`${sso}/providers`, {
        method: "GET",
        headers: requestHeaders({ "X-Requested-With": "XMLHttpRequest" }),
        signal,
      });
      if (!response.ok) return emptyAuthProviders();
      const data = await response.json();
      if (signal?.aborted) return emptyAuthProviders();
      if (data?.success !== true) return emptyAuthProviders();
      return parsePublicAuthProviders(data.data) ?? emptyAuthProviders();
    } catch {
      return emptyAuthProviders();
    }
  }

  /** 解析签发响应：只有 requiresDomainSelection === false 且带 tk 才发布新身份。 */
  async function readIssued(
    response: Response,
    signal: AbortSignal | undefined,
    accept: (data: any) => { tk: string; user: UserInfo | null } | null,
    domainChoice: boolean
  ): Promise<LoginOutcome> {
    if (!response.ok) return failedResponseOutcome(response, signal);
    const text = await response.text();
    if (signal?.aborted) return { status: "cancelled" };
    if (!text) return { status: "failed", reason: "noResponse" };
    let data: any;
    try {
      data = JSON.parse(text);
    } catch {
      return { status: "failed", reason: "badResponse" };
    }
    if (domainChoice && data?.success === true && data.data?.requiresDomainSelection === true) {
      const selectionTicket = data.data.selectionTicket;
      if (!isLoginDomains(data.data.domains) || typeof selectionTicket !== "string" || !selectionTicket) {
        return { status: "failed", reason: "badResponse" };
      }
      return { status: "chooseDomain", domains: data.data.domains, selectionTicket };
    }
    const issued = accept(data);
    if (!issued) {
      const message = typeof data?.message === "string" && data.message ? data.message : undefined;
      return { status: "failed", reason: "rejected", message };
    }
    if (signal?.aborted) return { status: "cancelled" };
    storeLoginResult(issued.tk, issued.user);
    return { status: "signedIn" };
  }

  async function fetchPublicKey(signal?: AbortSignal, login = false): Promise<{ ok: true; publicKey: string; challenge: string | null } | { ok: false; outcome: LoginOutcome }> {
    const response = await fetch(`${sso}/publicKey${login ? "?purpose=login" : ""}`, {
      method: "GET",
      headers: requestHeaders({ "X-Requested-With": "XMLHttpRequest" }),
      signal,
    });
    if (!response.ok) return { ok: false, outcome: statusFailure(response.status) };
    const text = await response.text();
    if (signal?.aborted) return { ok: false, outcome: { status: "cancelled" } };
    if (!text) return { ok: false, outcome: { status: "failed", reason: "noResponse" } };
    let data: unknown;
    try {
      data = JSON.parse(text);
    } catch {
      return { ok: false, outcome: { status: "failed", reason: "badResponse" } };
    }
    const publicKey = extractLoginPublicKey(data);
    if (!publicKey) return { ok: false, outcome: { status: "failed", reason: "badResponse" } };
    return { ok: true, publicKey, challenge: extractLoginChallenge(data) };
  }

  /** 向当前部署实例动态获取登录/改密传输 RSA 公钥（SPKI Base64）。 */
  async function getPublicKey(signal?: AbortSignal): Promise<string> {
    const result = await fetchPublicKey(signal);
    if (!result.ok) {
      throw new Error(
        result.outcome.status === "failed" && result.outcome.message
          ? result.outcome.message
          : "Failed to fetch login public key"
      );
    }
    return result.publicKey;
  }

  /** 密码登录：向实例动态获取 RSA 公钥加密 loginCode、password，可选 domainId；遇重启换钥自动刷新重试一次。 */
  async function login(
    loginCode: string,
    password: string,
    domainId?: string,
    signal?: AbortSignal,
    newPassword?: string,
    captcha?: { captchaId: string; captcha: string },
  ): Promise<LoginOutcome> {
    try {
      const JSEncrypt = (await import("jsencrypt")).default;
      for (let attempt = 0; attempt < 2; attempt += 1) {
        const keyResult = await fetchPublicKey(signal, true);
        if (!keyResult.ok) return keyResult.outcome;
        const encrypt = new JSEncrypt();
        encrypt.setPublicKey(keyResult.publicKey);
        const body = keyResult.challenge
          ? await challengeLoginBody(keyResult.publicKey, keyResult.challenge, loginCode, password, domainId, newPassword)
          : passwordLoginBody(loginCode, password, domainId, (value) => encrypt.encrypt(value));
        if (!body) return { status: "failed", reason: "encryptFailed" };
        const encryptedNewPassword = !keyResult.challenge && newPassword ? encrypt.encrypt(newPassword) : undefined;
        if (encryptedNewPassword === false) return { status: "failed", reason: "encryptFailed" };
        const extensions = encryptedNewPassword ? { newPassword: encryptedNewPassword, ...captcha } : captcha;
        const response = await postJson("doLogin", extensions ? { ...body, ...extensions } : body, signal);
        if (!response.ok) return failedResponseOutcome(response, signal);
        const text = await response.text();
        if (signal?.aborted) return { status: "cancelled" };
        if (!text) return { status: "failed", reason: "noResponse" };
        let data: any;
        try {
          data = JSON.parse(text);
        } catch {
          return { status: "failed", reason: "badResponse" };
        }
        if (data?.success === false && data?.data === AUTH_KEY_EXPIRED && attempt === 0) {
          continue;
        }
        if (data?.code === "AUTH_PASSWORD_CHANGE_REQUIRED") {
          return { status: "passwordChangeRequired", message: data.message };
        }
        const verification = data?.code === 428 ? data.data?.captcha : null;
        if (verification && typeof verification.id === "string" && typeof verification.image === "string"
            && verification.image.length <= 80_000 && /^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(verification.image)) {
          return { status: "captchaRequired", id: verification.id, image: verification.image, message: data.message };
        }
        if (data?.success === true && data.data?.requiresDomainSelection === true) {
          if (!isLoginDomains(data.data.domains)) return { status: "failed", reason: "badResponse" };
          return { status: "chooseDomain", domains: data.data.domains };
        }
        const issued =
          data?.success && data.data?.requiresDomainSelection === false && typeof data.data.tk === "string"
            ? { tk: data.data.tk, user: data.data.user || null }
            : null;
        if (!issued) {
          const message = typeof data?.message === "string" && data.message ? data.message : undefined;
          return { status: "failed", reason: "rejected", message };
        }
        if (signal?.aborted) return { status: "cancelled" };
        storeLoginResult(issued.tk, issued.user);
        return { status: "signedIn" };
      }
      return { status: "failed", reason: "encryptFailed" };
    } catch (error) {
      if (signal?.aborted) return { status: "cancelled" };
      return { status: "failed", reason: "unknown", message: errorMessage(error) };
    }
  }

  /**
   * Redeem the browser handoff cookie, or send the in-memory domain selection ticket.
   * 成功形状与密码登录相同且 user 必须带 id/loginCode。应用之间不产生新票据。
   */
  async function loginWithTicket(
    ticket: string | null,
    domainIdOrSignal?: string | AbortSignal,
    maybeSignal?: AbortSignal
  ): Promise<LoginOutcome> {
    if (ticket === "") return { status: "failed", reason: "rejected" };
    const domainId = typeof domainIdOrSignal === "string" && domainIdOrSignal ? domainIdOrSignal : undefined;
    const signal = typeof domainIdOrSignal === "string" ? maybeSignal : domainIdOrSignal;
    try {
      const body = domainId ? { ticket, domainId } : ticket === null ? {} : { ticket };
      const response = await postJson("verifyTicket", body, signal);
      return await readIssued(response, signal, (data) => {
        const result = data?.data;
        return data?.success === true &&
          result &&
          typeof result === "object" &&
          result.requiresDomainSelection === false &&
          typeof result.tk === "string" &&
          result.tk &&
          isLoginUser(result.user)
          ? { tk: result.tk, user: result.user }
          : null;
      }, true);
    } catch (error) {
      if (signal?.aborted) return { status: "cancelled" };
      return { status: "failed", reason: "unknown", message: errorMessage(error) };
    }
  }

  async function entryCookie(method: "PUT" | "DELETE") {
    const token = getToken();
    const response = await fetch(`${dataQuery}/platform/applications/entry-cookie`, {
      method, headers: { "X-Requested-With": "XMLHttpRequest", ...(token ? { tk: token } : { "x-api-key": getApiKey() ?? "" }) },
    });
    if (!response.ok) throw new Error(`Application entry cookie failed (HTTP ${response.status})`);
  }

  let activityListenerInstalled = false;
  let activitySession: { token: string; interval: number; last: number } | null = null;

  function enableForegroundActivity(token: string, timeout: unknown) {
    if (typeof timeout !== "number" || timeout <= 0 || typeof document === "undefined") {
      activitySession = null;
      return;
    }
    if (activitySession?.token !== token) {
      activitySession = { token, interval: Math.max(1, Math.min(60, Math.floor(timeout / 3))) * 1000, last: 0 };
    }
    if (activityListenerInstalled) return;
    activityListenerInstalled = true;
    const record = (event: Event) => {
      const session = activitySession;
      if (!event.isTrusted || document.visibilityState !== "visible" || !session || session.token !== getToken()) return;
      const now = Date.now();
      if (now - session.last < session.interval) return;
      session.last = now;
      void postJson("verify", { tk: session.token }, undefined, true).then(response => {
        if (response.status === 401) expire(session.token);
      }).catch(() => {});
    };
    document.addEventListener("pointerdown", record, { passive: true });
    document.addEventListener("keydown", record, { passive: true });
  }

  /**
   * 询问当前 token 是否仍有效：明确拒绝为 invalid，网络或 5xx 等无法下结论为 unreachable（不当作登出）。
   * 仅 API Key 时恒为 valid，不发请求。校验期间 token 被替换则返回 unreachable，旧结果不写新身份。
   */
  async function verifySession(token?: string): Promise<SessionVerdict> {
    const tk = token || getToken();
    if (!tk) return hasApiKey() ? "valid" : "invalid";
    try {
      const response = await postJson("verify", { tk });
      if (tk !== getToken()) return "unreachable";
      // 过期 token 得到 401 与空正文，状态码本身就是结论。
      if (response.status === 401 || response.status === 403) return "invalid";
      if (!response.ok) return "unreachable";
      let data: any = null;
      try {
        data = await response.json();
      } catch {
        return "unreachable";
      }
      if (tk !== getToken()) return "unreachable";
      if (data?.success) {
        if (data.data && typeof data.data === "object" && !Array.isArray(data.data)) {
          enableForegroundActivity(tk, data.data.idleTimeoutSeconds);
          setUserInfo(data.data as UserInfo);
        }
        await entryCookie("PUT");
        return "valid";
      }
      return "invalid";
    } catch {
      return "unreachable";
    }
  }

  let inFlightVerify: { token: string | null; promise: Promise<SessionVerdict> } | null = null;

  /** 并发调用共用一次进行中的校验；不缓存结果，结束后下一次调用重新校验。 */
  function verifySessionOnce(): Promise<SessionVerdict> {
    const token = getToken();
    if (!inFlightVerify || inFlightVerify.token !== token) {
      const promise = verifySession().finally(() => {
        if (inFlightVerify?.promise === promise) inFlightVerify = null;
      });
      inFlightVerify = { token, promise };
    }
    return inFlightVerify.promise;
  }

  /** 仅 API Key 时取回其用户资料；期间换成 token 或别的 Key 则不写。 */
  async function fetchUserByApiKey(): Promise<boolean> {
    const apiKey = getApiKey();
    if (!apiKey) return false;
    try {
      const response = await postJson("verifyByApiKey", { tk: apiKey });
      if (!response.ok) return false;
      const data = await response.json();
      if (getToken() || apiKey !== getApiKey()) return false;
      if (data.success && data.data) {
        setUserInfo(data.data.user || data.data);
        await entryCookie("PUT");
        return true;
      }
      return false;
    } catch {
      return false;
    }
  }

  /**
   * 两页共用的登出：先记下当前凭据，向 Java 注销该 token（只用 tk 请求头），再清本地三项身份。
   * 期间若已换成新凭据，旧登出不清新身份。仅 API Key 时只清本地使用态，不吊销服务 Key。
   */
  async function logout(): Promise<LogoutResult> {
    const token = getToken();
    const apiKey = getApiKey();
    let serverConfirmed = true;
    try {
      await entryCookie("DELETE");
      if (token) {
        const response = await fetch(`${sso}/logout`, {
          method: "GET",
          headers: requestHeaders({ "X-Requested-With": "XMLHttpRequest", tk: token }),
        });
        serverConfirmed = response.ok;
      }
    } catch {
      serverConfirmed = false;
    }
    if (token ? token === getToken() : apiKey === getApiKey()) clearAuth();
    return { serverConfirmed };
  }

  /**
   * 页面上的“退出登录”：登出后整页进入统一登录页，当前页面的请求与订阅随之终止。
   * 服务端未确认注销时，登录页提示本机已退出但服务端注销未确认。
   */
  async function signOut(): Promise<void> {
    const { serverConfirmed } = await logout();
    const query = serverConfirmed ? "" : `?${new URLSearchParams({ [LOGOUT_NOTICE]: "unconfirmed" })}`;
    replaceDocument(`${pages.root}#/login${query}`);
  }

  /** 登录页地址；redirect 经校验后才带上。 */
  function loginUrl(redirect?: unknown): string {
    return loginLocation(pages, safeRedirect(redirect, pages));
  }

  let exitingPath: string | null = null;

  function redirectToLogin(): boolean {
    if (window.location.pathname === pages.root && standalonePage(window.location.hash) === "login") {
      exitingPath = null;
      return true;
    }
    const path = currentPath();
    if (exitingPath === path) return false;
    exitingPath = path;
    replaceDocument(loginUrl(path));
    return true;
  }

  /**
   * 认证失效的唯一出口：credentialUsed 给出时，只有它仍是当前凭据才生效（旧请求迟到的 401 不清新登录态）；
   * 空串按无凭据处理以覆盖 401 AUTH_REQUIRED。清除本地身份，带当前页面为回跳整页进入登录页；
   * 已在登录页或同一页面已发起跳转时不再重复跳转。返回是否生效。
   */
  function expire(credentialUsed?: string | null): boolean {
    const current = currentCredential();
    if (current) exitingPath = null;
    const used = credentialUsed === undefined ? undefined : credentialUsed || null;
    if (used !== undefined && used !== current) return false;
    clearAuth();
    return redirectToLogin();
  }

  /** 未登录时整页去登录页，回跳当前页面。 */
  function requireLogin(): void {
    if (currentCredential()) exitingPath = null;
    redirectToLogin();
  }

  /**
   * 登录或恢复身份后的落点：superAdmin 一律去管理器超管页（覆盖业务回跳）；
   * 其余取通过校验的回跳，缺省为平台根。
   */
  function landing(redirect: unknown): string {
    if (isSuperAdmin(getUserInfo())) return landings.superAdmin;
    return safeRedirect(redirect, pages) ?? landings.platform;
  }

  /** 签发成功后：写入入口 Cookie、定落点并整页进入；等待期间凭据被替换或调用方中止则放弃。 */
  async function completeSignIn(redirect: unknown, signal?: AbortSignal): Promise<void> {
    const issuedToken = getToken();
    await entryCookie("PUT");
    if (signal?.aborted || issuedToken !== getToken()) return;
    replaceDocument(landing(redirect));
  }

  return {
    pages,
    landings,
    getAuthProviders,
    getPublicKey,
    login,
    loginWithTicket,
    verifySession,
    verifySessionOnce,
    fetchUserByApiKey,
    logout,
    signOut,
    loginUrl,
    expire,
    requireLogin,
    landing,
    completeSignIn,
  };
}

export type PlatformAuth = ReturnType<typeof createPlatformAuth>;

import { createPlatformErrorBody, parsePlatformErrorBody, platformErrorBodyFromPayload, platformErrorBodyFromText, type PlatformErrorBody } from "@ontomato/contracts/error-body";
import type { HttpErrorResponse } from "@ontomato/contracts/http";
import { workbenchI18n } from "../i18n";
import { workbenchAuth } from "./auth";
import { workbenchErrorPunctuation } from "./error-punctuation";
import { syncServerNowFromResponse } from "./server-time";
import { API_BASE } from "./api-base";
import { fetchWorkbench } from "./browser-events";

const t = (key: string) => workbenchI18n().global.t(key);

function normalizePath(path: string): string {
  if (!path) return "";
  const p = String(path);
  return p.startsWith("/") ? p : `/${p}`;
}

/** Current credential (token first): captured when the request is sent and compared again after the response and its JSON arrive. */
function currentCredential(): string | null {
  const host = workbenchAuth;
  return host.getToken() || host.getApiKey();
}

function visitHeaders(headers: HeadersInit, visit: (name: string, value: string) => void): void {
  if (headers instanceof Headers) {
    headers.forEach((value, name) => visit(name, value));
  } else if (Array.isArray(headers)) {
    for (const [name, value] of headers) visit(name, value);
  } else {
    for (const [name, value] of Object.entries(headers)) visit(name, value);
  }
}

function mergeHeaders(...sets: HeadersInit[]): Record<string, string> {
  const merged = new Map<string, { name: string; value: string }>();
  for (const headers of sets) {
    visitHeaders(headers, (name, value) => {
      merged.set(name.toLowerCase(), { name, value });
    });
  }
  return Object.fromEntries([...merged.values()].map(({ name, value }) => [name, value]));
}

function buildBaseHeaders(extraHeaders: HeadersInit = {}, defaults: HeadersInit = {}): Record<string, string> {
  const headers: Record<string, string> = {
    "X-Requested-With": "XMLHttpRequest",
    "Accept-Language": workbenchI18n().global.locale.value,
  };

  const host = workbenchAuth;
  const token = host.getToken();
  const apiKey = host.getApiKey();
  if (token) {
    headers.tk = token;
  } else if (apiKey) {
    headers["x-api-key"] = apiKey;
  }

  return mergeHeaders(headers, defaults, extraHeaders);
}

interface ApiErrorPayload extends Partial<Omit<HttpErrorResponse, "error">> {
  error?: unknown;
  code?: string;
  message?: string;
  msg?: string;
  [key: string]: unknown;
}

export class ApiRequestError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly payload: ApiErrorPayload = {},
    private readonly normalizedProblem?: PlatformErrorBody
  ) {
    super(message);
    this.name = "ApiRequestError";
  }

  get code(): string | undefined {
    const body = this.problem;
    if (body) return body.code;
    const nested = this.payload.error;
    return this.payload.code ?? (nested && typeof nested === "object" && "code" in nested && typeof nested.code === "string" ? nested.code : undefined);
  }

  /** Unified error body normalized at the Workbench HTTP boundary; `payload` remains the response as received. */
  get problem(): PlatformErrorBody | undefined {
    return this.normalizedProblem ?? parsePlatformErrorBody(this.payload.error) ?? undefined;
  }
}

/** Only human-readable strings reach UI errors; structured envelopes are never coerced to text. */
function errorMessage(payload: ApiErrorPayload, fallback: string): string {
  const problem = parsePlatformErrorBody(payload.error);
  if (problem) return problem.message ?? fallback;
  const nested = payload.error;
  const nestedMessage = nested && typeof nested === "object" && "message" in nested ? nested.message : undefined;
  return [nestedMessage, nested, payload.message, payload.msg].find(
    (value): value is string => typeof value === "string" && Boolean(value.trim()) && !value.includes("[object Object]"),
  ) ?? fallback;
}

function formatFieldErrors(fieldErrors: PlatformErrorBody["fieldErrors"]): string {
  if (!fieldErrors?.length) return "";
  return fieldErrors
    .map((item) => [item.field, item.message ?? item.code].filter(Boolean).join(": "))
    .filter(Boolean)
    .join(workbenchErrorPunctuation.listSeparator);
}

async function createApiRequestError(res: Response, _path: string): Promise<ApiRequestError> {
  const fallback = t("admin.requestFailed") + `: HTTP ${res.status}`;
  try {
    const contentType = (res.headers.get("content-type") || "").toLowerCase();
    const text = (await res.text()).trim();
    const correlationId = res.headers.get("x-correlation-id") ?? res.headers.get("x-request-id") ?? undefined;
    const jsonExpected = contentType.includes("json") || text.startsWith("{");
    let unusableJson = false;
    if (jsonExpected) {
      let parsedBody: unknown;
      try {
        parsedBody = JSON.parse(text);
      } catch {
        parsedBody = undefined;
        unusableJson = true;
      }
      if (parsedBody && typeof parsedBody === "object" && !Array.isArray(parsedBody)) {
        const parsedProblem = platformErrorBodyFromPayload(parsedBody, {
          status: res.status,
          correlationId,
        });
        // A gateway timeout never proves a write did not arrive behind the proxy: always classify it as
        // GATEWAY_TIMEOUT and move any body message into collapsed detail so callers never advise safe resend.
        const problem = res.status === 504 && parsedProblem.code !== "ACTION_OUTCOME_UNKNOWN"
          ? createPlatformErrorBody({
              ...parsedProblem,
              code: "GATEWAY_TIMEOUT",
              message: undefined,
              detail: parsedProblem.detail ?? parsedProblem.message,
            })
          : parsedProblem;
        const payload = parsedBody as ApiErrorPayload;
        const message = problem.message ?? t("platform.errorGenericFallback");
        const fieldSummary = formatFieldErrors(problem.fieldErrors);
        return new ApiRequestError(
          fieldSummary ? `${message}${workbenchErrorPunctuation.detailSeparator}${fieldSummary}` : message,
          res.status,
          payload,
          problem,
        );
      }
      unusableJson = true;
    }
    const problem = platformErrorBodyFromText(text || `HTTP ${res.status}`, {
      status: res.status,
      correlationId,
      treatAsTechnical: !text || text.startsWith("<") || unusableJson,
    });
    const payload: ApiErrorPayload = { success: false };
    return new ApiRequestError(problem.message ?? t("platform.errorGenericFallback"), res.status, payload, problem);
  } catch {
    return new ApiRequestError(fallback, res.status);
  }
}

/** A response the backend answered with `success: false`; `body` is that response, for callers that read its `data`. */
export class ApiBusinessError extends Error {
  constructor(
    message: string,
    readonly body: unknown
  ) {
    super(message);
    this.name = "ApiBusinessError";
  }
}

function assertBusinessSuccess(json: any, _path: string) {
  if (json && json.success === false) {
    const msg = errorMessage(json, t("admin.requestFailed"));
    throw new ApiBusinessError(msg, json);
  }
  return json;
}

export function createEventSource(url: string): EventSource {
  return new EventSource(url);
}

async function readJsonResponse(res: Response, credential: string | null): Promise<any> {
  const json = await res.json();
  if (credential !== currentCredential()) {
    throw new DOMException(t("user.sessionExpired"), "AbortError");
  }
  return json;
}

export async function apiGet(path: string, opts?: any): Promise<any> {
  const credential = currentCredential();
  const extraHeaders = (opts && opts.headers) || {};
  const res = await fetch(`${API_BASE}/data-query${normalizePath(path)}`, {
    method: "GET",
    ...opts,
    headers: buildBaseHeaders(extraHeaders),
  });
  syncServerNowFromResponse(res);

  if (!res.ok) {
    throw workbenchAuth.responseStatusError(res.status, credential) ?? (await createApiRequestError(res, path));
  }

  const json = await readJsonResponse(res, credential);
  return assertBusinessSuccess(json, path);
}

export async function apiPost(path: string, body?: any, opts?: any): Promise<any> {
  return sendJson("POST", path, body, opts);
}

export async function apiPut(path: string, body?: any, opts?: any): Promise<any> {
  return sendJson("PUT", path, body, opts);
}

/** A data engine request with a JSON body, answered in the data engine's envelope. */
async function sendJson(method: "POST" | "PUT", path: string, body?: any, opts?: any): Promise<any> {
  const credential = currentCredential();
  const extraHeaders = (opts && opts.headers) || {};
  const res = await fetch(`${API_BASE}/data-query${normalizePath(path)}`, {
    method,
    ...opts,
    headers: buildBaseHeaders(extraHeaders, { "Content-Type": "application/json" }),
    body: JSON.stringify(body ?? {}),
  });
  syncServerNowFromResponse(res);

  if (!res.ok) {
    throw workbenchAuth.responseStatusError(res.status, credential) ?? (await createApiRequestError(res, path));
  }

  const json = await readJsonResponse(res, credential);
  return assertBusinessSuccess(json, path);
}

export async function nodeApiGet(path: string, opts?: any): Promise<any> {
  const credential = currentCredential();
  const extraHeaders = (opts && opts.headers) || {};
  const res = await fetch(`${API_BASE}${normalizePath(path)}`, {
    method: "GET",
    ...opts,
    headers: buildBaseHeaders(extraHeaders),
  });
  syncServerNowFromResponse(res);

  if (!res.ok) {
    throw workbenchAuth.responseStatusError(res.status, credential) ?? (await createApiRequestError(res, path));
  }

  return readJsonResponse(res, credential);
}

export async function nodeApiPost(path: string, body?: any, opts?: any): Promise<any> {
  const credential = currentCredential();
  const extraHeaders = (opts && opts.headers) || {};
  const res = await fetch(`${API_BASE}${normalizePath(path)}`, {
    method: "POST",
    ...opts,
    headers: buildBaseHeaders(extraHeaders, { "Content-Type": "application/json" }),
    body: JSON.stringify(body ?? {}),
  });
  syncServerNowFromResponse(res);

  if (!res.ok) {
    throw workbenchAuth.responseStatusError(res.status, credential) ?? (await createApiRequestError(res, path));
  }

  return readJsonResponse(res, credential);
}

export async function nodeApiPut(path: string, body?: any, opts?: any): Promise<any> {
  const credential = currentCredential();
  const extraHeaders = (opts && opts.headers) || {};
  const res = await fetch(`${API_BASE}${normalizePath(path)}`, {
    method: "PUT",
    ...opts,
    headers: buildBaseHeaders(extraHeaders, { "Content-Type": "application/json" }),
    body: JSON.stringify(body ?? {}),
  });
  syncServerNowFromResponse(res);

  if (!res.ok) {
    throw workbenchAuth.responseStatusError(res.status, credential) ?? (await createApiRequestError(res, path));
  }

  return readJsonResponse(res, credential);
}

export async function nodeApiDelete(path: string, opts?: any): Promise<any> {
  const credential = currentCredential();
  const extraHeaders = (opts && opts.headers) || {};
  const res = await fetch(`${API_BASE}${normalizePath(path)}`, {
    method: "DELETE",
    ...opts,
    headers: buildBaseHeaders(extraHeaders),
  });
  syncServerNowFromResponse(res);

  if (!res.ok) {
    throw workbenchAuth.responseStatusError(res.status, credential) ?? (await createApiRequestError(res, path));
  }

  return readJsonResponse(res, credential);
}

export async function nodeApiPatch(path: string, body?: any, opts?: any): Promise<any> {
  const credential = currentCredential();
  const extraHeaders = (opts && opts.headers) || {};
  const res = await fetch(`${API_BASE}${normalizePath(path)}`, {
    method: "PATCH",
    ...opts,
    headers: buildBaseHeaders(extraHeaders, { "Content-Type": "application/json" }),
    body: JSON.stringify(body ?? {}),
  });
  syncServerNowFromResponse(res);

  if (!res.ok) {
    throw workbenchAuth.responseStatusError(res.status, credential) ?? (await createApiRequestError(res, path));
  }

  return readJsonResponse(res, credential);
}

export async function nodeApiPostFormData(
  path: string,
  formData: FormData,
  opts?: any
): Promise<any> {
  const credential = currentCredential();
  const extraHeaders = (opts && opts.headers) || {};
  const res = await fetch(`${API_BASE}${normalizePath(path)}`, {
    method: "POST",
    ...opts,
    headers: buildBaseHeaders(extraHeaders),
    body: formData,
  });
  syncServerNowFromResponse(res);

  if (!res.ok) {
    throw workbenchAuth.responseStatusError(res.status, credential) ?? (await createApiRequestError(res, path));
  }

  return readJsonResponse(res, credential);
}

export async function nodeApiBlobPost(path: string, body?: any, opts?: any): Promise<Blob> {
  const credential = currentCredential();
  const extraHeaders = (opts && opts.headers) || {};
  const res = await fetch(`${API_BASE}${normalizePath(path)}`, {
    method: "POST",
    ...opts,
    headers: buildBaseHeaders(extraHeaders, { "Content-Type": "application/json" }),
    body: JSON.stringify(body ?? {}),
  });
  syncServerNowFromResponse(res);

  if (!res.ok) {
    throw workbenchAuth.responseStatusError(res.status, credential) ?? (await createApiRequestError(res, path));
  }

  return res.blob();
}

/**
 * A request to a path the API root already prefixes: the platforms outside this app (the schedules page) are given paths
 * that begin with the gateway's `/api`, which `nodeApiFetch` would add a second time. This strips that one segment and
 * otherwise sends exactly what `nodeApiFetch` sends — the same credential, the same host error handling.
 */
export async function nodeApiRequest(path: string, init: any = {}): Promise<Response> {
  const relative = path.replace(/^\/api(?=\/)/, "");
  const body = init.body instanceof FormData || init.body instanceof Blob ? init.body : init.body ? JSON.parse(String(init.body)) : undefined;
  return nodeApiFetch(relative, init.method ?? "GET", body, {
    headers: init.headers,
    signal: init.signal,
    ...(init.keepalive ? { keepalive: true } : {}),
  });
}

export async function nodeApiFetch(
  path: string,
  method: string,
  body?: any,
  opts?: any
): Promise<Response> {
  const credential = currentCredential();
  const extraHeaders = (opts && opts.headers) || {};
  const sends = method !== "GET" && method !== "DELETE";
  // A multipart or binary body goes as it is: a multipart Content-Type carries the boundary only the browser writing it
  // knows, and a binary body's type is the caller's.
  const raw = body instanceof FormData || body instanceof Blob;
  const res = await fetchWorkbench(API_BASE, normalizePath(path), {
    method,
    ...opts,
    headers: buildBaseHeaders(extraHeaders, sends && !raw ? { "Content-Type": "application/json" } : {}),
    body: sends ? (raw ? body : JSON.stringify(body ?? {})) : undefined,
  });
  syncServerNowFromResponse(res);

  if (!res.ok) {
    throw workbenchAuth.responseStatusError(res.status, credential) ?? (await createApiRequestError(res, path));
  }

  return res;
}

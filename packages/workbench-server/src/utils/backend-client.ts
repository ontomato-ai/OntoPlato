import { Agent } from "undici";
import type { PlatformErrorBody } from "@ontomato/contracts/error-body";
import { logHeaders } from "@ontomato/service-logging";
import { createLogger } from "../logging/logger";
import { getLocale, tApp } from "../i18n";
import { normalizeErrorBody } from "./error-normalizer";
import { HttpError } from "./errors";

const logger = createLogger("backend-client");
// Disables the underlying headers/body timeouts; ordinary requests and SSE are each controlled by their own AbortSignal.
export const backendDispatcher = new Agent({ headersTimeout: 0, bodyTimeout: 0 });

function normalizeBackendDetail(status: number, detail: string, headers?: Headers) {
  const trimmed = detail.trim();
  if (!trimmed.startsWith("{")) return undefined;
  let parsed: { code?: unknown; error?: { code?: unknown } };
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return undefined;
  }
  const correlationId = headers?.get("x-correlation-id") ?? headers?.get("x-request-id") ?? undefined;
  const problem = normalizeErrorBody(parsed, { status, source: "java", correlationId });
  const explicitCode = [parsed.code, parsed.error?.code].find(code => typeof code === "string" && code.trim() !== "");
  return { problem, explicitCode: typeof explicitCode === "string" ? explicitCode.trim() : undefined };
}

function backendErrorMessage(problem: PlatformErrorBody | undefined, fallback: string): string {
  if (problem?.message) return problem.message;
  if (problem?.detail && !problem.detail.startsWith("{")) return problem.detail;
  return fallback;
}

export class AuthFailedError extends HttpError {
  readonly detail: string;
  readonly problem?: PlatformErrorBody;
  constructor(
    message: string,
    status = 401,
    detail = "",
    readonly headers?: Headers,
    detailLimit = detail.length,
  ) {
    const problem = normalizeBackendDetail(status, detail, headers)?.problem;
    super(status, backendErrorMessage(problem, message), problem?.code ?? "UNAUTHORIZED");
    this.detail = detail.slice(0, detailLimit);
    this.problem = problem;
    this.name = "AuthFailedError";
  }
}

export class BackendResponseError extends HttpError {
  readonly explicitCode?: string;
  readonly detail: string;
  readonly problem?: PlatformErrorBody;
  constructor(
    status: number,
    detail: string,
    readonly headers?: Headers,
    detailLimit = detail.length,
  ) {
    const normalized = normalizeBackendDetail(status, detail, headers);
    const problem = normalized?.problem;
    super(
      status,
      backendErrorMessage(problem, tApp("foundation.backend.httpError", { status, detail: "" })),
      problem?.code ?? (status === 403 ? "FORBIDDEN" : undefined),
      undefined,
      { source: "java", problem, params: problem?.params },
    );
    this.detail = detail.slice(0, detailLimit);
    this.problem = problem;
    this.explicitCode = normalized?.explicitCode;
    this.name = "BackendResponseError";
  }
}

interface CircuitState {
  consecutiveFailures: number;
  lastFailureTime: number;
  isOpen: boolean;
}

const circuits = new Map<string, CircuitState>();

const CIRCUIT_THRESHOLD = 5;
const CIRCUIT_RESET_MS = 30_000;
const MAX_RETRIES = 3;
const RETRY_BASE_DELAY_MS = 500;

function getCircuit(endpoint: string): CircuitState {
  let c = circuits.get(endpoint);
  if (!c) {
    c = { consecutiveFailures: 0, lastFailureTime: 0, isOpen: false };
    circuits.set(endpoint, c);
  }
  return c;
}

function checkAndResetCircuit(endpoint: string): boolean {
  const circuit = getCircuit(endpoint);
  if (!circuit.isOpen) return true;

  if (Date.now() - circuit.lastFailureTime > CIRCUIT_RESET_MS) {
    circuit.isOpen = false;
    circuit.consecutiveFailures = 0;
    logger.info(tApp("foundation.circuit.reset", { endpoint }));
    return true;
  }

  return false;
}

function recordFailure(endpoint: string): void {
  const circuit = getCircuit(endpoint);
  circuit.consecutiveFailures++;
  circuit.lastFailureTime = Date.now();
  logger.warn(
    tApp("foundation.circuit.recorded", {
      endpoint,
      n: circuit.consecutiveFailures,
      threshold: CIRCUIT_THRESHOLD,
    })
  );
  if (circuit.consecutiveFailures >= CIRCUIT_THRESHOLD) {
    circuit.isOpen = true;
    logger.error(tApp("foundation.circuit.opened", { endpoint }));
  }
}

function resetCircuit(endpoint: string): void {
  const circuit = getCircuit(endpoint);
  circuit.consecutiveFailures = 0;
  if (circuit.isOpen) {
    circuit.isOpen = false;
    logger.info(tApp("foundation.circuit.closed", { endpoint }));
  }
}

function createAbortBridge(signal: AbortSignal | undefined, timeoutMs: number) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const onAbort = () => controller.abort();

  if (signal) {
    signal.addEventListener("abort", onAbort, { once: true });
  }

  return {
    signal: controller.signal,
    cleanup: () => {
      clearTimeout(timer);
      if (signal) {
        signal.removeEventListener("abort", onAbort);
      }
    },
  };
}

export function buildBackendHeaders(
  token?: string,
  userId?: string,
  locale?: string,
  apiKey?: string,
  scopeHeaders: Record<string, string> = {}
): Record<string, string> {
  const headers: Record<string, string> = {
    ...scopeHeaders,
    "Content-Type": "application/json",
    ...(token ? { tk: token } : {}),
  };
  if (userId) {
    headers["uid"] = userId;
    headers["x-client-id"] = userId;
  }
  if (locale) {
    headers["Accept-Language"] = locale;
  } else {
    headers["Accept-Language"] = getLocale();
  }
  if (apiKey) {
    headers["X-API-Key"] = apiKey;
  }
  return headers;
}

export interface BackendCallOptions {
  headers?: Record<string, string>;
  errorDetailLimit?: number;
  token?: string;
  apiKey?: string;
  userId?: string;
  locale?: string;
  timeoutMs?: number;
  /** Total attempts, not extra retries: 1 sends the request once; 0 sends nothing. */
  retries?: number;
  signal?: AbortSignal;
  /** Decide after a buffered success whether its routine completion log carries no operational information. */
  omitSuccessfulCompletionLog?: (response: BufferedBackendResponse) => boolean;
}

type BufferedBackendResponse = Pick<Response, "headers" | "status" | "statusText"> & {
  text: string;
};

/**
 * A refusal's body is kept whole by default, so a caller can read the fields an owner names in it; the cap only guards
 * against an unexpected page-sized body. A caller that wants less passes `errorDetailLimit`.
 */
const ERROR_DETAIL_LIMIT = 64 * 1024;

export async function checkBackendResponse(response: Response, detailLimit = ERROR_DETAIL_LIMIT): Promise<void> {
  if (response.ok) return;
  // The received HTTP status decides the classification; a body read failure only affects the error detail.
  const detail = String(await response.text().catch(() => ""));
  if (response.status === 401) {
    throw new AuthFailedError(
      tApp("foundation.backend.tokenExpired", { status: response.status }),
      response.status,
      detail,
      response.headers,
      detailLimit,
    );
  }
  throw new BackendResponseError(response.status, detail, response.headers, detailLimit);
}

export function backendGet(
  endpoint: string,
  url: string,
  options: BackendCallOptions & { stream: true }
): Promise<Response>;
// eslint-disable-next-line no-redeclare -- TypeScript overload; one runtime implementation.
export function backendGet(
  endpoint: string,
  url: string,
  options?: BackendCallOptions
): Promise<BufferedBackendResponse>;
// eslint-disable-next-line no-redeclare -- TypeScript overload; one runtime implementation.
export async function backendGet(
  endpoint: string,
  url: string,
  options: BackendCallOptions & { stream?: boolean } = {}
): Promise<BufferedBackendResponse | Response> {
  return backendRequest(endpoint, url, "GET", options);
}

export function backendPost(
  endpoint: string,
  url: string,
  body: unknown,
  options: BackendCallOptions = {}
): Promise<BufferedBackendResponse> {
  return backendRequest(endpoint, url, "POST", options, body) as Promise<BufferedBackendResponse>;
}

/** Authenticated POST reads that return file bytes use the same transport and error handling as JSON. */
export function backendPostStream(
  endpoint: string,
  url: string,
  body: unknown,
  options: BackendCallOptions = {},
): Promise<Response> {
  return backendRequest(endpoint, url, "POST", { ...options, stream: true }, body) as Promise<Response>;
}

export function backendDelete(endpoint: string, url: string, options: BackendCallOptions = {}): Promise<BufferedBackendResponse> {
  return backendRequest(endpoint, url, "DELETE", options) as Promise<BufferedBackendResponse>;
}

export function backendPut(endpoint: string, url: string, body: unknown, options: BackendCallOptions = {}): Promise<BufferedBackendResponse> {
  return backendRequest(endpoint, url, "PUT", options, body) as Promise<BufferedBackendResponse>;
}

async function backendRequest(
  endpoint: string,
  url: string,
  method: "GET" | "POST" | "PUT" | "DELETE",
  options: BackendCallOptions & { stream?: boolean },
  body?: unknown
): Promise<BufferedBackendResponse | Response> {
  const {
    token,
    userId,
    locale,
    timeoutMs = 600_000,
    retries = MAX_RETRIES,
    signal,
    apiKey,
  } = options;

  if (!checkAndResetCircuit(endpoint)) {
    throw new BackendUnavailableError(endpoint);
  }

  let lastError: Error | null = null;

  for (let attempt = 0; attempt < retries; attempt++) {
    if (signal?.aborted) {
      throw new Error(tApp("foundation.backend.cancelled"));
    }

    const abortBridge = createAbortBridge(signal, timeoutMs);
    const started = performance.now();
    let outcome: "success" | "failure" | "cancelled" = "success";
    let completed: BufferedBackendResponse | Response | undefined;
    try {
      const headers = new Headers(logHeaders());
      for (const [name, value] of Object.entries(options.headers ?? buildBackendHeaders(token, userId, locale, apiKey)))
        headers.set(name, value);
      if (body instanceof FormData) headers.delete("Content-Type");
      const response = await fetch(url, {
        method,
        headers,
        ...(["POST", "PUT"].includes(method) ? { body: body instanceof FormData ? body : JSON.stringify(body) } : {}),
        signal: abortBridge.signal,
        dispatcher: backendDispatcher,
      } as NonNullable<Parameters<typeof fetch>[1]> & { dispatcher: Agent });

      await checkBackendResponse(response, options.errorDetailLimit);
      const result =
        options.stream
          ? response
          : {
              text: await response.text(),
              headers: response.headers,
              status: response.status,
              statusText: response.statusText,
            };
      completed = result;
      resetCircuit(endpoint);
      return result;
    } catch (error) {
      outcome = signal?.aborted ? "cancelled" : "failure";
      lastError = error instanceof Error ? error : new Error(String(error));
    } finally {
      abortBridge.cleanup();
      let omitSuccess = false;
      if (outcome === "success" && completed && typeof (completed as BufferedBackendResponse).text === "string") {
        try {
          omitSuccess = options.omitSuccessfulCompletionLog?.(completed as BufferedBackendResponse) === true;
        } catch {
          omitSuccess = false;
        }
      }
      if (!omitSuccess)
        logger.downstream({ message: "ontology call completed", target: "ontology", durationMs: Math.floor(performance.now() - started), outcome });
    }

    if (
      lastError instanceof AuthFailedError ||
      (lastError instanceof BackendResponseError &&
        (lastError.status < 500 || lastError.status >= 600))
    ) {
      throw lastError;
    }

    if (signal?.aborted) {
      throw lastError;
    }

    if (attempt < retries - 1) {
      const delay = RETRY_BASE_DELAY_MS * Math.pow(2, attempt);
      logger.warn(
        tApp("foundation.backend.retry", { attempt: attempt + 1, delay, endpoint }),
        lastError,
      );
      await new Promise((resolve) => setTimeout(resolve, delay));
    }
  }

  recordFailure(endpoint);

  if (lastError instanceof BackendResponseError) throw lastError;
  throw new BackendUnavailableError(endpoint, { cause: lastError });
}

export class BackendUnavailableError extends Error {
  constructor(endpoint: string, options?: ErrorOptions) {
    super(tApp("foundation.backend.unavailable", { endpoint }), options);
    this.name = "BackendUnavailableError";
  }
}

export function getCircuitStatus(endpoint: string): {
  consecutiveFailures: number;
  isOpen: boolean;
} {
  const c = getCircuit(endpoint);
  return { consecutiveFailures: c.consecutiveFailures, isOpen: c.isOpen };
}

export function allCircuitStatus(): Record<
  string,
  { consecutiveFailures: number; isOpen: boolean }
> {
  const result: Record<string, { consecutiveFailures: number; isOpen: boolean }> = {};
  for (const [key, val] of circuits.entries()) {
    result[key] = { consecutiveFailures: val.consecutiveFailures, isOpen: val.isOpen };
  }
  return result;
}

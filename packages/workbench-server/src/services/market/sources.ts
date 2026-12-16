import { readFileSync } from "node:fs";
import type { MarketSourceReasonCode } from "@ontomato/contracts/market";
import { ZodError } from "zod";
import { HttpError } from "../../utils/errors";
import {
  MARKET_PACKAGE_BYTE_LIMIT, MarketPackageError, parseMarketIndex, verifyMarketArtifact,
  type MarketIndex, type MarketIndexVersion, type MarketPackage, type MarketSource,
} from "./manifest";
import { marketText } from "./text";

export const DEFAULT_PUBLIC_INDEX_URL = "https://raw.githubusercontent.com/ontomato-ai/ontoplato-plugins/market-index/index.json";
export const DEFAULT_PUBLIC_ARTIFACT_BASE_URL = "https://github.com/ontomato-ai/ontoplato-plugins/releases/download/";

const INDEX_BYTE_LIMIT = 16 * 1024 * 1024;
const DEFAULT_INDEX_TIMEOUT_MS = 15_000;
const DEFAULT_ARTIFACT_TIMEOUT_MS = 60_000;
const MAX_REDIRECTS = 5;
const REDIRECT_STATUSES = new Set([301, 302, 303, 307, 308]);

export interface MarketSourceFetchDeps {
  env?: NodeJS.ProcessEnv;
  fetch?: typeof globalThis.fetch;
  indexTimeoutMs?: number;
  artifactTimeoutMs?: number;
}

type ResolvedSourceConfig =
  | { configured: false }
  | { configured: true; valid: false; reasonCode: "invalid_config" }
  | {
    configured: true;
    valid: true;
    source: MarketSource;
    indexUrl: URL;
    artifactBaseUrl: URL;
    token?: string;
    tokenOrigin?: string;
  };

export type MarketIndexFetchResult =
  | { ok: true; source: MarketSource; status: "available" | "empty"; index: MarketIndex }
  | { ok: false; source: MarketSource; configured: false }
  | { ok: false; source: MarketSource; configured: true; status: "unavailable"; reasonCode: MarketSourceReasonCode; reason: string };

function parseHttpUrl(value: string): URL | null {
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? url : null;
  } catch {
    return null;
  }
}

function normalizeBaseUrl(url: URL): URL {
  const normalized = new URL(url.toString());
  if (!normalized.pathname.endsWith("/")) normalized.pathname += "/";
  return normalized;
}

export function marketSourcesAvailability(env: NodeJS.ProcessEnv = process.env): {
  publicConfigured: boolean;
  privateConfigured: boolean;
} {
  const publicIndex = env.ONTOPLATO_MARKET_PUBLIC_INDEX_URL === undefined
    ? DEFAULT_PUBLIC_INDEX_URL : env.ONTOPLATO_MARKET_PUBLIC_INDEX_URL.trim();
  const publicArtifact = env.ONTOPLATO_MARKET_PUBLIC_ARTIFACT_BASE_URL === undefined
    ? DEFAULT_PUBLIC_ARTIFACT_BASE_URL : env.ONTOPLATO_MARKET_PUBLIC_ARTIFACT_BASE_URL.trim();
  const privateIndex = env.ONTOPLATO_MARKET_PRIVATE_INDEX_URL?.trim() ?? "";
  const privateArtifact = env.ONTOPLATO_MARKET_PRIVATE_ARTIFACT_BASE_URL?.trim() ?? "";
  const privateTokenFile = env.ONTOPLATO_MARKET_PRIVATE_TOKEN_FILE?.trim() ?? "";
  return {
    publicConfigured: Boolean(publicIndex || publicArtifact),
    privateConfigured: Boolean(privateIndex || privateArtifact || privateTokenFile),
  };
}

function readSourceConfig(source: MarketSource, env: NodeJS.ProcessEnv = process.env): ResolvedSourceConfig {
  if (source === "public") {
    const rawIndex = env.ONTOPLATO_MARKET_PUBLIC_INDEX_URL === undefined
      ? DEFAULT_PUBLIC_INDEX_URL : env.ONTOPLATO_MARKET_PUBLIC_INDEX_URL.trim();
    const rawArtifact = env.ONTOPLATO_MARKET_PUBLIC_ARTIFACT_BASE_URL === undefined
      ? DEFAULT_PUBLIC_ARTIFACT_BASE_URL : env.ONTOPLATO_MARKET_PUBLIC_ARTIFACT_BASE_URL.trim();
    if (!rawIndex && !rawArtifact) return { configured: false };
    const indexUrl = parseHttpUrl(rawIndex);
    const artifactUrl = parseHttpUrl(rawArtifact);
    if (!indexUrl || !artifactUrl) return { configured: true, valid: false, reasonCode: "invalid_config" };
    return { configured: true, valid: true, source, indexUrl, artifactBaseUrl: normalizeBaseUrl(artifactUrl) };
  }

  const rawIndex = env.ONTOPLATO_MARKET_PRIVATE_INDEX_URL?.trim() ?? "";
  const rawArtifact = env.ONTOPLATO_MARKET_PRIVATE_ARTIFACT_BASE_URL?.trim() ?? "";
  const tokenFile = env.ONTOPLATO_MARKET_PRIVATE_TOKEN_FILE?.trim() ?? "";
  if (!rawIndex && !rawArtifact && !tokenFile) return { configured: false };
  const indexUrl = parseHttpUrl(rawIndex);
  const artifactUrl = parseHttpUrl(rawArtifact);
  if (!indexUrl || !artifactUrl || !tokenFile || indexUrl.origin !== artifactUrl.origin) {
    return { configured: true, valid: false, reasonCode: "invalid_config" };
  }
  let token: string;
  try {
    token = readFileSync(tokenFile, "utf8").trim();
  } catch {
    return { configured: true, valid: false, reasonCode: "invalid_config" };
  }
  if (!token) return { configured: true, valid: false, reasonCode: "invalid_config" };
  const artifactBaseUrl = normalizeBaseUrl(artifactUrl);
  return { configured: true, valid: true, source, indexUrl, artifactBaseUrl, token, tokenOrigin: artifactBaseUrl.origin };
}

function sourceReasonText(locale: string | undefined, reasonCode: MarketSourceReasonCode, status?: number): string {
  switch (reasonCode) {
    case "timeout": return marketText(locale, "sourceReasonTimeout");
    case "auth_rejected": return marketText(locale, "sourceReasonAuthRejected");
    case "invalid_format": return marketText(locale, "sourceReasonInvalidFormat");
    case "invalid_config": return marketText(locale, "sourceReasonInvalidConfig");
    case "http_error": return marketText(locale, "sourceReasonHttpError", { status: String(status ?? 0) });
    case "network_error": return marketText(locale, "sourceReasonNetworkError");
  }
}

function isTimeoutError(error: unknown): boolean {
  return error instanceof Error && (error.name === "TimeoutError" || error.name === "AbortError");
}

/** Follow redirects manually so private DEPLOY-TOKEN headers are never forwarded across origins. */
async function fetchWithIsolatedCredentials(
  url: URL,
  accept: string,
  timeoutMs: number,
  fetchImpl: typeof globalThis.fetch,
  credentials?: { token: string; origin: string },
): Promise<Response> {
  const signal = AbortSignal.timeout(timeoutMs);
  let current = url;
  for (let hop = 0; hop <= MAX_REDIRECTS; hop += 1) {
    const headers: Record<string, string> = { Accept: accept };
    if (credentials && current.origin === credentials.origin) {
      headers["DEPLOY-TOKEN"] = credentials.token;
    }
    const response = await fetchImpl(current.toString(), { method: "GET", headers, redirect: "manual", signal });
    if (!REDIRECT_STATUSES.has(response.status)) return response;
    const location = response.headers.get("location");
    if (!location) return response;
    await response.body?.cancel();
    if (hop === MAX_REDIRECTS) throw new Error("Too many redirects");
    const next = parseHttpUrl(new URL(location, current).toString());
    if (!next) throw new Error("Unsupported redirect target");
    current = next;
  }
  throw new Error("Too many redirects");
}

async function readBoundedBody(response: Response, maxBytes: number, tooLargeMessage: string): Promise<Buffer> {
  const contentLength = response.headers.get("content-length");
  if (contentLength) {
    const declared = Number(contentLength);
    if (Number.isFinite(declared) && declared > maxBytes) {
      await response.body?.cancel();
      throw new HttpError(413, tooLargeMessage, "MARKET_BUNDLE_TOO_LARGE", { maxBytes });
    }
  }
  if (!response.body) return Buffer.alloc(0);
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > maxBytes) {
      await reader.cancel();
      throw new HttpError(413, tooLargeMessage, "MARKET_BUNDLE_TOO_LARGE", { maxBytes });
    }
    chunks.push(value);
  }
  return Buffer.concat(chunks, total);
}

export async function fetchMarketIndex(
  source: MarketSource,
  locale?: string,
  deps: MarketSourceFetchDeps = {},
): Promise<MarketIndexFetchResult> {
  const config = readSourceConfig(source, deps.env);
  if (!config.configured) return { ok: false, source, configured: false };
  if (!config.valid) {
    return {
      ok: false, source, configured: true, status: "unavailable",
      reasonCode: config.reasonCode, reason: sourceReasonText(locale, config.reasonCode),
    };
  }
  const fetchImpl = deps.fetch ?? globalThis.fetch;
  const credentials = config.token && config.tokenOrigin ? { token: config.token, origin: config.tokenOrigin } : undefined;
  let response: Response;
  try {
    response = await fetchWithIsolatedCredentials(
      config.indexUrl, "application/json", deps.indexTimeoutMs ?? DEFAULT_INDEX_TIMEOUT_MS, fetchImpl, credentials,
    );
  } catch (error) {
    const reasonCode: MarketSourceReasonCode = isTimeoutError(error) ? "timeout" : "network_error";
    return {
      ok: false, source, configured: true, status: "unavailable",
      reasonCode, reason: sourceReasonText(locale, reasonCode),
    };
  }
  if (response.status === 401 || response.status === 403) {
    await response.body?.cancel();
    return {
      ok: false, source, configured: true, status: "unavailable",
      reasonCode: "auth_rejected", reason: sourceReasonText(locale, "auth_rejected"),
    };
  }
  if (!response.ok) {
    await response.body?.cancel();
    return {
      ok: false, source, configured: true, status: "unavailable",
      reasonCode: "http_error", reason: sourceReasonText(locale, "http_error", response.status),
    };
  }
  let rawBytes: Buffer;
  try {
    rawBytes = await readBoundedBody(response, INDEX_BYTE_LIMIT, sourceReasonText(locale, "invalid_format"));
  } catch (error) {
    const reasonCode: MarketSourceReasonCode = error instanceof HttpError ? "invalid_format"
      : isTimeoutError(error) ? "timeout" : "network_error";
    return {
      ok: false, source, configured: true, status: "unavailable",
      reasonCode, reason: sourceReasonText(locale, reasonCode),
    };
  }
  try {
    const json = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(rawBytes));
    const index = parseMarketIndex(json, source);
    return { ok: true, source, status: index.entries.length ? "available" : "empty", index };
  } catch (error) {
    if (error instanceof SyntaxError || error instanceof TypeError || error instanceof ZodError || error instanceof MarketPackageError) {
      return {
        ok: false, source, configured: true, status: "unavailable",
        reasonCode: "invalid_format", reason: sourceReasonText(locale, "invalid_format"),
      };
    }
    throw error;
  }
}

export async function fetchMarketArtifact(
  source: MarketSource,
  id: string,
  release: MarketIndexVersion,
  options: { locale?: string; maxBytes?: number; deps?: MarketSourceFetchDeps } = {},
): Promise<{ package: MarketPackage; bytes: Buffer }> {
  const { locale, maxBytes = MARKET_PACKAGE_BYTE_LIMIT, deps = {} } = options;
  const config = readSourceConfig(source, deps.env);
  if (!config.configured || !config.valid) {
    throw new HttpError(502, sourceReasonText(locale, "invalid_config"), "MARKET_SOURCE_UNAVAILABLE");
  }
  const artifactUrl = new URL(release.artifact.path, config.artifactBaseUrl);
  if (artifactUrl.origin !== config.artifactBaseUrl.origin || !artifactUrl.pathname.startsWith(config.artifactBaseUrl.pathname)) {
    throw new HttpError(502, sourceReasonText(locale, "invalid_format"), "MARKET_SOURCE_UNAVAILABLE");
  }
  const fetchImpl = deps.fetch ?? globalThis.fetch;
  const credentials = config.token && config.tokenOrigin ? { token: config.token, origin: config.tokenOrigin } : undefined;
  let response: Response;
  try {
    response = await fetchWithIsolatedCredentials(
      artifactUrl, "application/zip, application/octet-stream", deps.artifactTimeoutMs ?? DEFAULT_ARTIFACT_TIMEOUT_MS, fetchImpl, credentials,
    );
  } catch (error) {
    const reasonCode: MarketSourceReasonCode = isTimeoutError(error) ? "timeout" : "network_error";
    throw new HttpError(502, sourceReasonText(locale, reasonCode), "MARKET_SOURCE_UNAVAILABLE");
  }
  if (response.status === 401 || response.status === 403) {
    await response.body?.cancel();
    throw new HttpError(502, sourceReasonText(locale, "auth_rejected"), "MARKET_SOURCE_UNAVAILABLE");
  }
  if (!response.ok) {
    await response.body?.cancel();
    throw new HttpError(502, sourceReasonText(locale, "http_error", response.status), "MARKET_SOURCE_UNAVAILABLE");
  }
  let bytes: Buffer;
  try {
    bytes = await readBoundedBody(response, maxBytes, marketText(locale, "bundleTooLarge", {
      limitMiB: String(Math.round(MARKET_PACKAGE_BYTE_LIMIT / (1024 * 1024))),
    }));
  } catch (error) {
    if (error instanceof HttpError) throw error;
    const reasonCode: MarketSourceReasonCode = isTimeoutError(error) ? "timeout" : "network_error";
    throw new HttpError(502, sourceReasonText(locale, reasonCode), "MARKET_SOURCE_UNAVAILABLE");
  }
  try {
    return { package: verifyMarketArtifact(bytes, source, id, release), bytes };
  } catch (error) {
    if (error instanceof MarketPackageError) {
      throw new HttpError(502, marketText(locale, "artifactVerificationFailed", { id, version: release.version }), "MARKET_ARTIFACT_INVALID");
    }
    throw error;
  }
}

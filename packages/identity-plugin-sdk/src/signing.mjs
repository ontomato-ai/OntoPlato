import { createHash, createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { PluginContractError } from "./contract.mjs";

export const CONTRACT_VERSION = "v1";
export const HEADER_CONTRACT_VERSION = "x-ontomato-contract-version";
export const HEADER_PLUGIN_ID = "x-ontomato-plugin-id";
export const HEADER_TIMESTAMP = "x-ontomato-timestamp";
export const HEADER_NONCE = "x-ontomato-nonce";
export const HEADER_SIGNATURE = "x-ontomato-signature";

export const SIGNATURE_PREFIX = "v1=";
export const MAX_CLOCK_SKEW_SECONDS = 300;
export const MIN_SECRET_BYTES = 32;
export const EMPTY_BODY_SHA256 =
  "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";

export function sha256Hex(rawBody) {
  if (!rawBody || rawBody.length === 0) {
    return EMPTY_BODY_SHA256;
  }
  const buf = Buffer.isBuffer(rawBody) ? rawBody : Buffer.from(rawBody, "utf8");
  return createHash("sha256").update(buf).digest("hex");
}

export function canonicalString(method, pathAndQuery, pluginId, timestamp, nonce, rawBody) {
  return [
    String(method || "GET").toUpperCase(),
    pathAndQuery,
    pluginId,
    String(timestamp),
    nonce,
    sha256Hex(rawBody),
  ].join("\n");
}

export function computeSignature(sharedSecret, canonical) {
  const hex = createHmac("sha256", Buffer.from(sharedSecret, "utf8"))
    .update(canonical, "utf8")
    .digest("hex");
  return SIGNATURE_PREFIX + hex;
}

export function signHeaders({
  pluginId,
  sharedSecret,
  method,
  pathAndQuery,
  rawBody = Buffer.alloc(0),
  nowEpochSeconds = Math.floor(Date.now() / 1000),
  nonce = randomBytes(16).toString("hex"),
}) {
  const timestamp = String(nowEpochSeconds);
  const canonical = canonicalString(method, pathAndQuery, pluginId, timestamp, nonce, rawBody);
  const signature = computeSignature(sharedSecret, canonical);
  return {
    "X-Ontomato-Contract-Version": CONTRACT_VERSION,
    "X-Ontomato-Plugin-Id": pluginId,
    "X-Ontomato-Timestamp": timestamp,
    "X-Ontomato-Nonce": nonce,
    "X-Ontomato-Signature": signature,
  };
}

export function createSignatureVerifier({
  pluginId,
  sharedSecret,
  nowMs = () => Date.now(),
  maxSkewSeconds = MAX_CLOCK_SKEW_SECONDS,
}) {
  if (!sharedSecret || Buffer.byteLength(sharedSecret, "utf8") < MIN_SECRET_BYTES) {
    throw new Error(`sharedSecret for plugin [${pluginId}] must be at least ${MIN_SECRET_BYTES} bytes`);
  }
  const seenNonces = new Map();
  let lastPruneMs = 0;

  function prune(currentMs) {
    if (currentMs - lastPruneMs < 30_000 && seenNonces.size < 2048) {
      return;
    }
    lastPruneMs = currentMs;
    const cutoff = currentMs - maxSkewSeconds * 1000;
    for (const [key, recordedMs] of seenNonces.entries()) {
      if (recordedMs < cutoff) {
        seenNonces.delete(key);
      }
    }
  }

  return function verifyIncoming(req, rawBody) {
    const version = readHeader(req.headers, HEADER_CONTRACT_VERSION);
    if (version !== CONTRACT_VERSION) {
      throw new PluginContractError(401, "AUTH_SIGNATURE_INVALID", "Unsupported or missing contract version header");
    }
    const headerPluginId = readHeader(req.headers, HEADER_PLUGIN_ID);
    if (headerPluginId !== pluginId) {
      throw new PluginContractError(401, "AUTH_SIGNATURE_INVALID", "Plugin ID header mismatch");
    }
    const timestampStr = readHeader(req.headers, HEADER_TIMESTAMP);
    if (!timestampStr || !/^\d+$/.test(timestampStr)) {
      throw new PluginContractError(401, "AUTH_TIMESTAMP_SKEW", "Missing or invalid timestamp header");
    }
    const tsSeconds = Number(timestampStr);
    const currentMs = nowMs();
    const nowSeconds = Math.floor(currentMs / 1000);
    if (!Number.isSafeInteger(tsSeconds) || Math.abs(nowSeconds - tsSeconds) > maxSkewSeconds) {
      throw new PluginContractError(401, "AUTH_TIMESTAMP_SKEW", "Request timestamp outside allowed 300s skew window");
    }
    const nonce = readHeader(req.headers, HEADER_NONCE);
    if (!nonce || nonce.length < 8 || nonce.length > 128) {
      throw new PluginContractError(401, "AUTH_SIGNATURE_INVALID", "Missing or invalid nonce header");
    }
    const providedSig = readHeader(req.headers, HEADER_SIGNATURE);
    if (!providedSig || !providedSig.startsWith(SIGNATURE_PREFIX)) {
      throw new PluginContractError(401, "AUTH_SIGNATURE_INVALID", "Missing or malformed signature header");
    }

    const pathAndQuery = req.url || "/";
    const canonical = canonicalString(req.method || "GET", pathAndQuery, pluginId, timestampStr, nonce, rawBody);
    const expectedSig = computeSignature(sharedSecret, canonical);
    const providedBuf = Buffer.from(providedSig, "utf8");
    const expectedBuf = Buffer.from(expectedSig, "utf8");
    if (providedBuf.length !== expectedBuf.length || !timingSafeEqual(providedBuf, expectedBuf)) {
      throw new PluginContractError(401, "AUTH_SIGNATURE_INVALID", "Signature verification failed");
    }

    prune(currentMs);
    const existingMs = seenNonces.get(nonce);
    if (existingMs !== undefined && currentMs - existingMs <= maxSkewSeconds * 1000) {
      throw new PluginContractError(401, "AUTH_NONCE_REPLAYED", "Nonce has already been used within skew window");
    }
    seenNonces.set(nonce, currentMs);
  };
}

function readHeader(headers, lowerName) {
  if (!headers) return "";
  const val = headers[lowerName];
  if (Array.isArray(val)) return String(val[0] || "").trim();
  return val == null ? "" : String(val).trim();
}

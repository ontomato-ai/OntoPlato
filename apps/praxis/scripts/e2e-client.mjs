// E2E helper: logs into the OntoPlato stack via /api/auth/doLogin as a test client
// (Praxis itself never stores user passwords or calls /api/auth/doLogin) and exposes a POST helper.
import crypto from "node:crypto";
import { existsSync, readFileSync } from "node:fs";

function toPublicKeyPem(key) {
  const trimmed = String(key || "").trim();
  return trimmed.includes("BEGIN PUBLIC KEY")
    ? trimmed
    : `-----BEGIN PUBLIC KEY-----\n${trimmed}\n-----END PUBLIC KEY-----`;
}

const envFile = [new URL("../.env", import.meta.url), new URL("../../../packages/praxis/.env", import.meta.url)]
  .find((path) => existsSync(path));
if (!envFile) throw new Error("No local Praxis .env found for the E2E client");
const env = Object.fromEntries(
  readFileSync(envFile, "utf8")
    .split("\n")
    .filter((line) => line && !line.startsWith("#") && line.includes("="))
    .map((line) => {
      const at = line.indexOf("=");
      return [line.slice(0, at).trim(), line.slice(at + 1).trim()];
    }),
);

export const BASE = env.ONTOMATO_BASE_URL ?? "http://127.0.0.1:8080";
export const DOMAIN = String(env.ONTOMATO_DOMAIN_ID ?? "");
const credentials = JSON.parse(process.env.E2E_PRINCIPAL_CREDENTIALS ?? "{}");

const tokens = new Map();

async function fetchPublicKey() {
  const response = await fetch(`${BASE}/api/auth/publicKey`);
  const body = await response.json();
  const key = typeof body?.data?.publicKey === "string" ? body.data.publicKey.trim() : "";
  if (!response.ok || body?.success !== true || !key) {
    throw new Error(`public key fetch failed (${response.status}): ${body?.message ?? ""}`);
  }
  return toPublicKeyPem(key);
}

function encrypt(plain, keyPem) {
  return crypto
    .publicEncrypt(
      { key: keyPem, padding: crypto.constants.RSA_PKCS1_PADDING },
      Buffer.from(plain, "utf8"),
    )
    .toString("base64");
}

export async function login(principal) {
  if (tokens.has(principal)) return tokens.get(principal);
  const own = credentials[principal];
  const loginCode = own?.loginCode ?? principal;
  const password = own?.password;
  if (!password) throw new Error(`no credential for ${principal}`);
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const publicKeyPem = await fetchPublicKey();
    const response = await fetch(`${BASE}/api/auth/doLogin`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        loginCode: encrypt(loginCode, publicKeyPem),
        password: encrypt(password, publicKeyPem),
        domainId: DOMAIN,
      }),
    });
    const body = await response.json();
    if (body.success === false && body.data === "AUTH_KEY_EXPIRED" && attempt === 0) continue;
    if (body.success !== true || !body.data?.tk) {
      throw new Error(`login failed for ${principal}: ${response.status} ${body.message ?? ""}`);
    }
    tokens.set(principal, body.data.tk);
    return body.data.tk;
  }
  throw new Error(`login failed for ${principal} after refreshing public key`);
}

/** POST to the platform's data-query API as one principal. */
export async function api(path, body = {}, principal = "test") {
  const token = await login(principal);
  const response = await fetch(`${BASE}/api/data-query${path}`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      tk: token,
      "Accept-Language": process.env.ONTOMATO_LANGUAGE ?? "zh-CN",
    },
    body: JSON.stringify(body ?? {}),
  });
  const text = await response.text();
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new Error(`${path} -> ${response.status}: ${text.slice(0, 200)}`);
  }
  if (parsed.success === false) throw new Error(`${path}: ${parsed.message}`);
  return parsed.data;
}

export function knownPrincipals() {
  return Object.keys(credentials);
}

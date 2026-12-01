#!/usr/bin/env node
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const DIR = path.dirname(fileURLToPath(import.meta.url));

function die(message) {
  console.error(message);
  process.exit(1);
}

function loadConfig() {
  const text = fs.readFileSync(path.join(DIR, "application.yml"), "utf8");
  const cfg = {};
  for (const line of text.split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const colon = trimmed.indexOf(":");
    if (colon < 0) die(`application.yml line is not key: value: ${trimmed}`);
    cfg[trimmed.slice(0, colon).trim()] = trimmed.slice(colon + 1).trim();
  }
  if (process.env.ONTOMATO_URL) cfg.envUrl = process.env.ONTOMATO_URL;
  return cfg;
}

function toPublicKeyPem(key) {
  const trimmed = String(key || "").trim();
  return trimmed.includes("BEGIN PUBLIC KEY")
    ? trimmed
    : `-----BEGIN PUBLIC KEY-----\n${trimmed}\n-----END PUBLIC KEY-----`;
}

// Hutool RSA and JSEncrypt use PKCS#1 v1.5; Node's default is OAEP.
function encrypt(plain, publicKeyPem) {
  return crypto
    .publicEncrypt(
      { key: publicKeyPem, padding: crypto.constants.RSA_PKCS1_PADDING },
      Buffer.from(plain, "utf8"),
    )
    .toString("base64");
}

async function request(cfg, method, backendPath, tk, body, headers) {
  const h = { ...headers };
  if (tk) h.tk = tk;
  let payload;
  if (body !== undefined) {
    h["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  return fetch(`${(cfg.ontologyUrl||`${cfg.envUrl}/api/data-query`).replace(/\/$/,"")}${backendPath}`, {
    method,
    headers: h,
    body: payload,
  });
}

async function fetchPublicKey(cfg) {
  const res = await request(cfg, "GET", "/sso/publicKey", null, undefined, {});
  const text = await res.text();
  if (!res.ok) die(`${res.status}\n${text}`);
  const json = JSON.parse(text);
  const key = json?.data?.publicKey;
  if (json.success === false || !key) die(json.message || "Failed to fetch login public key");
  return toPublicKeyPem(key);
}

async function login(cfg) {
  if (!cfg.user) return null;
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const publicKeyPem = await fetchPublicKey(cfg);
    const body = {
      loginCode: encrypt(cfg.user, publicKeyPem),
      password: encrypt(cfg.password, publicKeyPem),
    };
    if (cfg.domainId) body.domainId = cfg.domainId;
    const res = await request(cfg, "POST", "/sso/doLogin", null, body, {});
    const text = await res.text();
    if (!res.ok) die(`${res.status}\n${text}`);
    const json = JSON.parse(text);
    if (json.success === false && json.data === "AUTH_KEY_EXPIRED" && attempt === 0) continue;
    if (json.success === false) die(json.message);
    const data = json.data;
    if (data.requiresDomainSelection) {
      console.log("login returned no token; set domainId in application.yml");
      for (const domain of data.domains) console.log(`${domain.id}\t${domain.name}`);
      process.exit(1);
    }
    if (data.tk) return data.tk;
    die("login returned no token");
  }
  die("login failed after refreshing public key");
}

async function main(){const cfg=loadConfig();console.log(await login(cfg)??"Login skipped: no user configured");}
main().catch(error=>{console.error(error.message);process.exitCode=1;});

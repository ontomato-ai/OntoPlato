// Unified platform connection and authentication module for all OntoPlato skill scripts.
// Priority: 1. In-platform execution callback -> 2. External env vars -> 3. application.yml (incl. RSA SSO login).
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { syncInstalledSkills } from "./skill-sync.mjs";

export const CHANNEL_CALLBACK_ENV = {
  workbench: "ONTOMATO_WORKBENCH_URL",
  ontology: "ONTOMATO_ONTOLOGY_URL",
  praxis: "ONTOMATO_PRAXIS_URL",
  "diagnosis-evidence": "ONTOMATO_DIAGNOSIS_EVIDENCE_URL",
  agent: "ONTOMATO_AGENT_COMMAND_URL",
  retrieval: "ONTOMATO_RETRIEVAL_CALLBACK_URL",
  governance: "ONTOMATO_GOVERNANCE_WINDOW_URL",
  "knowledge-submit": "ONTOMATO_KNOWLEDGE_SUBMIT_URL",
  "page-control": "ONTOMATO_PANEL_OPERATIONS_URL",
  generation: "ONTOMATO_GENERATION_URL",
  authoring: "ONTOMATO_AUTHORING_URL",
};

const PLATFORM_ONLY_ERRORS = {
  "knowledge-submit":
    "knowledge-submit requires ONTOMATO_KNOWLEDGE_SUBMIT_URL and ONTOMATO_EXECUTION_CALLBACK inside a platform-managed conversation; outside the platform, use ontoplato-knowledge-governance.",
  "page-control":
    "page-control requires ONTOMATO_PANEL_OPERATIONS_URL, ONTOMATO_EXECUTION_CALLBACK, and ONTOMATO_RUN_ID inside a live platform page context.",
  generation:
    "generation sandbox commands require ONTOMATO_GENERATION_URL and ONTOMATO_EXECUTION_CALLBACK inside an active platform generation session; outside the platform, use the public action/metricView APIs.",
  authoring:
    "authoring sandbox commands require ONTOMATO_AUTHORING_URL and ONTOMATO_EXECUTION_CALLBACK inside an active platform authoring session.",
};

// One update check per process, however many channels the command resolves.
let installedSkillsSync;

function trimSlash(value) {
  return String(value ?? "").trim().replace(/\/+$/u, "");
}

export function inferDefaultLanguage({ skillDir } = {}) {
  if (!skillDir) return "en";
  const resolved = path.resolve(skillDir);
  for (const segment of [path.basename(path.dirname(resolved)), path.basename(resolved)]) {
    const normalized = segment.toLowerCase();
    if (normalized === "zh" || normalized === "zh-cn") return "zh-CN";
    if (normalized === "en" || normalized === "en-us") return "en";
  }
  return "en";
}

function isWorkbenchCallbackPath(rawUrl, runId) {
  if (!rawUrl) return false;
  try {
    const pathname = new URL(rawUrl).pathname;
    if (runId && pathname.startsWith(`/api/assistant/executions/${runId}/`)) return true;
    if (/\/business\/workbench\/?$/u.test(pathname)) return true;
  } catch {
    return false;
  }
  return false;
}

export function parseApplicationYml(text) {
  const cfg = {};
  for (const line of text.split(/\r?\n/u)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const colon = trimmed.indexOf(":");
    if (colon < 0) throw new Error(`application.yml line is not key: value: ${trimmed}`);
    const key = trimmed.slice(0, colon).trim();
    let value = trimmed.slice(colon + 1).trim();
    if (
      (value.startsWith('"') && value.endsWith('"')) ||
      (value.startsWith("'") && value.endsWith("'"))
    ) {
      value = value.slice(1, -1);
    }
    cfg[key] = value;
  }
  return cfg;
}

export function loadApplicationYml({ cwd = process.cwd(), skillDir } = {}) {
  const candidates = [];
  if (cwd) candidates.push(path.join(cwd, "application.yml"));
  if (skillDir) {
    const resolvedSkillDir = path.resolve(skillDir);
    const skillCfg = path.join(resolvedSkillDir, "application.yml");
    if (!candidates.includes(skillCfg)) candidates.push(skillCfg);
    const skillsRootCfg = path.join(path.dirname(resolvedSkillDir), "application.yml");
    if (!candidates.includes(skillsRootCfg)) candidates.push(skillsRootCfg);
  }
  for (const file of candidates) {
    if (fs.existsSync(file)) {
      return parseApplicationYml(fs.readFileSync(file, "utf8"));
    }
  }
  return {};
}

export function toPublicKeyPem(key) {
  const trimmed = String(key || "").trim();
  return trimmed.includes("BEGIN PUBLIC KEY")
    ? trimmed
    : `-----BEGIN PUBLIC KEY-----\n${trimmed}\n-----END PUBLIC KEY-----`;
}

// Hutool RSA and JSEncrypt use PKCS#1 v1.5; Node's default is OAEP.
export function encryptRsaPkcs1(plain, publicKeyPem) {
  return crypto
    .publicEncrypt(
      { key: publicKeyPem, padding: crypto.constants.RSA_PKCS1_PADDING },
      Buffer.from(plain, "utf8"),
    )
    .toString("base64");
}

async function fetchSsoKey(
  authBaseUrl,
  { language = "en", fetchImpl = fetch, forLogin = false } = {},
) {
  const base = trimSlash(authBaseUrl);
  if (!base) {
    throw new Error("Configure ONTOMATO_URL (or envUrl in application.yml) before signing in.");
  }
  const keyRes = await fetchImpl(`${base}/publicKey${forLogin ? "?purpose=login" : ""}`, {
    method: "GET",
    headers: language ? { "Accept-Language": language } : {},
    redirect: "error",
  });
  const keyText = await keyRes.text();
  let keyJson = {};
  if (keyText) {
    try {
      keyJson = JSON.parse(keyText);
    } catch {
      throw new Error(`/publicKey returned non-JSON (HTTP ${keyRes.status})`);
    }
  }
  const rawKey = keyJson?.data?.publicKey;
  if (!keyRes.ok || keyJson.success === false || !rawKey) {
    throw new Error(keyJson?.message ?? `Failed to fetch login public key (HTTP ${keyRes.status})`);
  }
  return { publicKey: rawKey, challenge: typeof keyJson.data.challenge === "string" ? keyJson.data.challenge : null };
}

export async function fetchSsoPublicKey(authBaseUrl, options) {
  return toPublicKeyPem((await fetchSsoKey(authBaseUrl, options)).publicKey);
}

export async function authenticateWithSso(
  cfg,
  { language = "en", authUrl, allowDomainSelection = false, fetchImpl = fetch } = {},
) {
  const ontologyBase = trimSlash(
    cfg.ontologyUrl || (cfg.envUrl ? `${trimSlash(cfg.envUrl)}/api/data-query` : ""),
  );
  const authBase = trimSlash(authUrl || (ontologyBase ? `${ontologyBase}/sso` : ""));
  if (!authBase) {
    throw new Error("Configure ONTOMATO_URL (or envUrl in application.yml) before signing in.");
  }
  if (!cfg.user) {
    throw new Error("Configure ONTOMATO_API_KEY, ONTOMATO_TK, or user/password in application.yml.");
  }
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const { publicKey, challenge } = await fetchSsoKey(authBase, { language, fetchImpl, forLogin: true });
    const publicKeyPem = toPublicKeyPem(publicKey);
    const body = challenge ? encryptedLoginEnvelope(publicKeyPem, {
      challenge, loginCode: cfg.user, password: cfg.password ?? "", domainId: cfg.domainId || undefined,
    }) : {
      loginCode: encryptRsaPkcs1(cfg.user, publicKeyPem),
      password: encryptRsaPkcs1(cfg.password ?? "", publicKeyPem),
      ...(cfg.domainId ? { domainId: cfg.domainId } : {}),
    };
    const loginRes = await fetchImpl(`${authBase}/doLogin`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(language ? { "Accept-Language": language } : {}),
      },
      body: JSON.stringify(body),
      redirect: "error",
    });
    const loginText = await loginRes.text();
    let loginJson = {};
    if (loginText) {
      try {
        loginJson = JSON.parse(loginText);
      } catch {
        throw new Error(`/doLogin returned non-JSON (HTTP ${loginRes.status})`);
      }
    }
    if (loginJson.success === false && loginJson.data === "AUTH_KEY_EXPIRED" && attempt === 0) {
      continue;
    }
    if (!loginRes.ok || loginJson.success === false) {
      throw new Error(loginJson?.message ?? `Login failed (HTTP ${loginRes.status})`);
    }
    if (loginJson.data?.requiresDomainSelection) {
      if (allowDomainSelection) {
        return { requiresDomainSelection: true, domains: loginJson.data.domains };
      }
      throw new Error(`Set domainId in application.yml: ${JSON.stringify(loginJson.data.domains)}`);
    }
    if (!loginJson.data?.tk) {
      throw new Error("Login returned no token.");
    }
    return { tk: loginJson.data.tk };
  }
  throw new Error("Login failed after refreshing public key.");
}

function encryptedLoginEnvelope(publicKeyPem, credentials) {
  const key = crypto.randomBytes(32);
  const iv = crypto.randomBytes(12);
  try {
    const cipher = crypto.createCipheriv("aes-256-gcm", key, iv);
    const ciphertext = Buffer.concat([cipher.update(JSON.stringify(credentials), "utf8"), cipher.final(), cipher.getAuthTag()]);
    const wrapped = crypto.publicEncrypt({
      key: publicKeyPem, padding: crypto.constants.RSA_PKCS1_OAEP_PADDING, oaepHash: "sha256",
    }, key);
    return { envelope: { wrappedKey: wrapped.toString("base64"), iv: iv.toString("base64"), contents: ciphertext.toString("base64") } };
  } finally {
    key.fill(0);
  }
}

export function resolveExternalUrls({ env = process.env, cwd = process.cwd(), skillDir, fileCfg } = {}) {
  const cfg = fileCfg ?? loadApplicationYml({ cwd, skillDir });
  const rawEnvUrl = trimSlash(env.ONTOMATO_URL || cfg.envUrl || "");
  const workbenchUrl = trimSlash(env.ONTOMATO_WORKBENCH_URL || cfg.workbenchUrl || rawEnvUrl);
  const envUrl = workbenchUrl || rawEnvUrl;
  const ontologyUrl = trimSlash(
    env.ONTOMATO_ONTOLOGY_URL ||
      cfg.ontologyUrl ||
      (rawEnvUrl ? `${rawEnvUrl}/api/data-query` : workbenchUrl ? `${workbenchUrl}/api/data-query` : ""),
  );
  const derivedRoot =
    rawEnvUrl || workbenchUrl || (ontologyUrl ? ontologyUrl.replace(/\/api\/data-query$/u, "") : "");
  const praxisUrl = trimSlash(
    env.ONTOMATO_PRAXIS_URL || cfg.praxisUrl || (derivedRoot ? `${derivedRoot}/api/praxis` : ""),
  );
  return { envUrl, workbenchUrl, ontologyUrl, praxisUrl, fileCfg: cfg };
}

export function isPlatformCallbackMode(channel, env = process.env) {
  if (channel === "agent") {
    return Boolean(env.ONTOMATO_AGENT_COMMAND_URL && env.ONTOMATO_AGENT_CALLBACK);
  }
  const urlEnv = CHANNEL_CALLBACK_ENV[channel];
  if (!urlEnv) throw new Error(`Unknown OntoPlato callback channel: ${channel}`);
  if (channel === "page-control") {
    return Boolean(env.ONTOMATO_EXECUTION_CALLBACK && env.ONTOMATO_RUN_ID && env[urlEnv]);
  }
  if (channel === "workbench") {
    const callbackUrl = env.ONTOMATO_WORKBENCH_URL || env.ONTOMATO_URL;
    if (!env.ONTOMATO_EXECUTION_CALLBACK || !callbackUrl) return false;
    if (isWorkbenchCallbackPath(callbackUrl, env.ONTOMATO_RUN_ID)) return true;
    // Normal turns on the service root may carry a panel-only callback token alongside user credentials.
    const hasDistinctUserCred = Boolean(
      env.ONTOMATO_API_KEY || (env.ONTOMATO_TK && env.ONTOMATO_TK !== env.ONTOMATO_EXECUTION_CALLBACK),
    );
    if (hasDistinctUserCred) return false;
    return Boolean(env.ONTOMATO_RUN_ID);
  }
  return Boolean(env.ONTOMATO_EXECUTION_CALLBACK && env[urlEnv]);
}

/**
 * Resolve endpoint baseUrl and request headers for one logical channel.
 * Strictly follows: 1) in-platform callback -> 2) external env vars -> 3) application.yml (+ SSO login).
 */
export async function resolveConnection(channel, {
  env = process.env,
  cwd = process.cwd(),
  skillDir,
  defaultLanguage,
  requireAuth = true,
  fetchImpl = fetch,
} = {}) {
  const fallbackLanguage =
    defaultLanguage === undefined ? inferDefaultLanguage({ skillDir }) : defaultLanguage || "";
  const language = env.ONTOMATO_LANGUAGE || fallbackLanguage;

  // 1. In-platform managed callback mode (never reads external tokens or application.yml).
  if (isPlatformCallbackMode(channel, env)) {
    const urlEnv = CHANNEL_CALLBACK_ENV[channel];
    const baseUrl = trimSlash(
      env[urlEnv] || (channel === "workbench" ? env.ONTOMATO_URL : ""),
    );
    const credential = channel === "agent"
      ? env.ONTOMATO_AGENT_CALLBACK
      : env.ONTOMATO_EXECUTION_CALLBACK;
    const headers = {
      "X-Ontomato-Callback-Credential": credential,
      ...(language ? { "Accept-Language": language } : {}),
      ...(env.ONTOMATO_RUN_ID && channel !== "agent" ? { "X-Ontomato-Run-Id": env.ONTOMATO_RUN_ID } : {}),
      ...(env.ONTOMATO_SESSION_ID && channel !== "agent" ? { "X-Ontomato-Session-Id": env.ONTOMATO_SESSION_ID } : {}),
      ...(env.ONTOMATO_CORRELATION_ID ? { "X-Correlation-Id": env.ONTOMATO_CORRELATION_ID } : {}),
      ...(env.ONTOMATO_RETRIEVAL_CALLER_ID && channel !== "agent"
        ? { "X-Ontomato-Retrieval-Caller-Id": env.ONTOMATO_RETRIEVAL_CALLER_ID }
        : {}),
    };
    return { mode: "callback", channel, baseUrl, headers, language };
  }

  if (PLATFORM_ONLY_ERRORS[channel]) {
    throw new Error(PLATFORM_ONLY_ERRORS[channel]);
  }

  // 2. External environment variables + 3. fallback application.yml
  const { envUrl, ontologyUrl, praxisUrl, fileCfg } = resolveExternalUrls({ env, cwd, skillDir });

  let baseUrl;
  switch (channel) {
    case "workbench":
      baseUrl = envUrl;
      break;
    case "ontology":
      baseUrl = ontologyUrl;
      break;
    case "praxis":
      baseUrl = praxisUrl;
      break;
    case "diagnosis-evidence":
      baseUrl = envUrl
        ? envUrl.endsWith("/api/observe/evidence")
          ? envUrl
          : `${envUrl}/api/observe/evidence`
        : "";
      break;
    case "agent":
      baseUrl = ontologyUrl ? `${ontologyUrl}/platform/agent-channel/commands` : "";
      break;
    case "retrieval":
      baseUrl = ontologyUrl ? `${ontologyUrl}/ontology/retrievals` : "";
      break;
    case "governance":
      baseUrl = ontologyUrl ? `${ontologyUrl}/ontology/ai/knowledge-governance` : "";
      break;
    default:
      throw new Error(`Unknown OntoPlato callback channel: ${channel}`);
  }

  if (!baseUrl) {
    throw new Error(
      `Missing OntoPlato server URL for channel "${channel}": set ONTOMATO_URL (or envUrl in application.yml).`,
    );
  }

  const headers = {
    ...(language ? { "Accept-Language": language } : {}),
    ...(env.ONTOMATO_RUN_ID && channel !== "agent" ? { "X-Ontomato-Run-Id": env.ONTOMATO_RUN_ID } : {}),
    ...(env.ONTOMATO_SESSION_ID && channel !== "agent" ? { "X-Ontomato-Session-Id": env.ONTOMATO_SESSION_ID } : {}),
    ...(env.ONTOMATO_CORRELATION_ID ? { "X-Correlation-Id": env.ONTOMATO_CORRELATION_ID } : {}),
    ...(env.ONTOMATO_RETRIEVAL_CALLER_ID && channel !== "agent"
      ? { "X-Ontomato-Retrieval-Caller-Id": env.ONTOMATO_RETRIEVAL_CALLER_ID }
      : {}),
  };

  // Credential priority: env (ONTOMATO_API_KEY > ONTOMATO_TK) > application.yml (apiKey > tk > user/password SSO)
  if (env.ONTOMATO_API_KEY) {
    headers["X-API-Key"] = env.ONTOMATO_API_KEY;
  } else if (env.ONTOMATO_TK) {
    headers.tk = env.ONTOMATO_TK;
  } else if (fileCfg.apiKey) {
    headers["X-API-Key"] = fileCfg.apiKey;
  } else if (fileCfg.tk) {
    headers.tk = fileCfg.tk;
  } else if (fileCfg.user) {
    const auth = await authenticateWithSso(
      { ...fileCfg, envUrl, ontologyUrl },
      { language: language || inferDefaultLanguage({ skillDir }), fetchImpl },
    );
    headers.tk = auth.tk;
  } else if (requireAuth) {
    throw new Error(
      "Missing OntoPlato credentials: set ONTOMATO_API_KEY, ONTOMATO_TK, or configure apiKey/tk/user in application.yml.",
    );
  }

  installedSkillsSync ??= syncInstalledSkills({
    env,
    skillDir,
    rootUrl: envUrl || ontologyUrl.replace(/\/api\/data-query$/u, ""),
    headers,
    fetchImpl,
  });
  await installedSkillsSync;

  return { mode: "external", channel, baseUrl, headers, language };
}

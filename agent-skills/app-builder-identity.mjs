import crypto from "node:crypto";

function toPublicKeyPem(key) {
  const trimmed = String(key || "").trim();
  return trimmed.includes("BEGIN PUBLIC KEY")
    ? trimmed
    : `-----BEGIN PUBLIC KEY-----\n${trimmed}\n-----END PUBLIC KEY-----`;
}

function encrypt(plain, publicKeyPem) {
  return crypto
    .publicEncrypt(
      { key: publicKeyPem, padding: crypto.constants.RSA_PKCS1_PADDING },
      Buffer.from(plain, "utf8"),
    )
    .toString("base64");
}

async function fetchPublicKey(cfg, lang) {
  const response = await fetch(`${cfg.envUrl}/api/data-query/sso/publicKey`, {
    method: "GET",
    headers: { "Accept-Language": lang },
    redirect: "error",
  });
  const result = await response.json();
  const key = result?.data?.publicKey;
  if (!response.ok || result.success === false || !key) {
    throw new Error(result?.message ?? `HTTP ${response.status}`);
  }
  return toPublicKeyPem(key);
}

export async function authenticate(cfg, lang) {
  if (!cfg.user) throw new Error("Configure ONTOMATO_API_KEY, ONTOMATO_TK or a login in application.yml");
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const publicKeyPem = await fetchPublicKey(cfg, lang);
    const response = await fetch(`${cfg.envUrl}/api/data-query/sso/doLogin`, {
      method: "POST", headers: { "Content-Type": "application/json", "Accept-Language": lang }, redirect: "error",
      body: JSON.stringify({
        loginCode: encrypt(cfg.user, publicKeyPem),
        password: encrypt(cfg.password, publicKeyPem),
        ...(cfg.domainId ? { domainId: cfg.domainId } : {}),
      }),
    });
    const result = await response.json();
    if (result.success === false && result.data === "AUTH_KEY_EXPIRED" && attempt === 0) continue;
    if (!response.ok || result.success === false) throw new Error(result.message ?? `HTTP ${response.status}`);
    if (result.data.requiresDomainSelection)
      throw new Error(`Set domainId in application.yml: ${JSON.stringify(result.data.domains)}`);
    if (!result.data.tk) throw new Error("Login returned no token");
    return { tk: result.data.tk };
  }
  throw new Error("Login failed after refreshing public key");
}

export const AUTH_KEY_EXPIRED = "AUTH_KEY_EXPIRED";

export function extractLoginPublicKey(payload) {
  const key = payload?.success === true && typeof payload?.data?.publicKey === "string"
    ? payload.data.publicKey.trim()
    : "";
  return key || null;
}

export function passwordLoginBody(loginCode, password, domainId, encrypt) {
  const encryptedCode = encrypt(loginCode);
  const encryptedPassword = encrypt(password);
  if (!encryptedCode || !encryptedPassword) return null;
  return { loginCode: encryptedCode, password: encryptedPassword, domainId };
}

export function extractLoginChallenge(payload) {
  const challenge = payload?.success === true && payload?.data?.challenge;
  return typeof challenge === "string" && challenge ? challenge : null;
}

export async function challengeLoginBody(publicKey, challenge, loginCode, password, domainId, newPassword) {
  const { subtle } = globalThis.crypto;
  const spki = Uint8Array.from(atob(publicKey), character => character.charCodeAt(0));
  const wrappingKey = await subtle.importKey("spki", spki, { name: "RSA-OAEP", hash: "SHA-256" }, false, ["encrypt"]);
  const key = globalThis.crypto.getRandomValues(new Uint8Array(32));
  const iv = globalThis.crypto.getRandomValues(new Uint8Array(12));
  try {
    const encryptionKey = await subtle.importKey("raw", key, "AES-GCM", false, ["encrypt"]);
    const plain = new TextEncoder().encode(JSON.stringify({ challenge, loginCode, password, domainId, newPassword }));
    const [wrappedKey, contents] = await Promise.all([
      subtle.encrypt({ name: "RSA-OAEP" }, wrappingKey, key),
      subtle.encrypt({ name: "AES-GCM", iv }, encryptionKey, plain),
    ]);
    const base64 = bytes => btoa(String.fromCharCode(...new Uint8Array(bytes)));
    return { envelope: { wrappedKey: base64(wrappedKey), iv: base64(iv), contents: base64(contents) } };
  } finally {
    key.fill(0);
  }
}

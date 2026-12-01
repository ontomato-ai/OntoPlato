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

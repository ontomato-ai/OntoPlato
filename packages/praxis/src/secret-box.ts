import crypto from "node:crypto";

const VERSION = "v1";

function keyFor(secret: string): Buffer {
  if (secret.length < 16) throw new Error("ONTOPRAXIS_SECRET_KEY must be at least 16 characters");
  return crypto.createHash("sha256").update(secret, "utf8").digest();
}

export function sealJson(value: unknown, secret: string): string {
  const iv = crypto.randomBytes(12);
  const cipher = crypto.createCipheriv("aes-256-gcm", keyFor(secret), iv);
  const encrypted = Buffer.concat([
    cipher.update(JSON.stringify(value), "utf8"),
    cipher.final(),
  ]);
  return [
    VERSION,
    iv.toString("base64url"),
    cipher.getAuthTag().toString("base64url"),
    encrypted.toString("base64url"),
  ].join(".");
}

export function openJson<T>(sealed: string, secret: string): T {
  const [version, iv, tag, encrypted] = sealed.split(".");
  if (version !== VERSION || !iv || !tag || !encrypted) {
    throw new Error("Unsupported Praxis domain secret format");
  }
  const decipher = crypto.createDecipheriv(
    "aes-256-gcm",
    keyFor(secret),
    Buffer.from(iv, "base64url"),
  );
  decipher.setAuthTag(Buffer.from(tag, "base64url"));
  const plain = Buffer.concat([
    decipher.update(Buffer.from(encrypted, "base64url")),
    decipher.final(),
  ]).toString("utf8");
  return JSON.parse(plain) as T;
}

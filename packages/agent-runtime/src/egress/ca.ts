import {
  createHash,
  generateKeyPairSync,
  randomBytes,
  sign,
  type KeyObject,
} from "node:crypto";
import { chmod, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import tls from "node:tls";
import { parseIpLiteral } from "@ontomato/contracts/sandbox-egress";

function encodeLength(length: number): Buffer {
  if (length < 0x80) return Buffer.from([length]);
  const bytes: number[] = [];
  let value = length;
  while (value > 0) {
    bytes.unshift(value & 0xff);
    value >>= 8;
  }
  return Buffer.from([0x80 | bytes.length, ...bytes]);
}

function derTag(tag: number, content: Buffer): Buffer {
  return Buffer.concat([Buffer.from([tag]), encodeLength(content.length), content]);
}

const derSequence = (items: Buffer[]) => derTag(0x30, Buffer.concat(items));
const derSet = (items: Buffer[]) => derTag(0x31, Buffer.concat(items));
const derOctetString = (bytes: Buffer) => derTag(0x04, bytes);
const derBitString = (bytes: Buffer, unusedBits = 0) =>
  derTag(0x03, Buffer.concat([Buffer.from([unusedBits]), bytes]));
const derUtf8String = (text: string) => derTag(0x0c, Buffer.from(text, "utf8"));
const derBoolean = (value: boolean) => derTag(0x01, Buffer.from([value ? 0xff : 0x00]));
const derExplicit = (tagNumber: number, content: Buffer) => derTag(0xa0 | tagNumber, content);

function derInteger(bytes: Buffer): Buffer {
  let start = 0;
  while (start < bytes.length - 1 && bytes[start] === 0 && (bytes[start + 1]! & 0x80) === 0) {
    start++;
  }
  const sliced = bytes.subarray(start);
  const padded = (sliced[0]! & 0x80) !== 0 ? Buffer.concat([Buffer.from([0x00]), sliced]) : sliced;
  return derTag(0x02, padded);
}

function derSmallInt(value: number): Buffer {
  const bytes: number[] = [];
  let remaining = value;
  do {
    bytes.unshift(remaining & 0xff);
    remaining >>= 8;
  } while (remaining > 0);
  return derInteger(Buffer.from(bytes));
}

function derOid(oid: string): Buffer {
  const parts = oid.split(".").map(Number);
  const bytes: number[] = [parts[0]! * 40 + parts[1]!];
  for (let i = 2; i < parts.length; i++) {
    let value = parts[i]!;
    const encoded: number[] = [value & 0x7f];
    value >>= 7;
    while (value > 0) {
      encoded.unshift((value & 0x7f) | 0x80);
      value >>= 7;
    }
    bytes.push(...encoded);
  }
  return derTag(0x06, Buffer.from(bytes));
}

function derUtcTime(date: Date): Buffer {
  const pad = (n: number) => String(n).padStart(2, "0");
  const yy = String(date.getUTCFullYear()).slice(-2);
  const formatted =
    yy +
    pad(date.getUTCMonth() + 1) +
    pad(date.getUTCDate()) +
    pad(date.getUTCHours()) +
    pad(date.getUTCMinutes()) +
    pad(date.getUTCSeconds()) +
    "Z";
  return derTag(0x17, Buffer.from(formatted, "ascii"));
}

function derName(entries: ReadonlyArray<readonly [string, string]>): Buffer {
  return derSequence(
    entries.map(([oid, value]) => derSet([derSequence([derOid(oid), derUtf8String(value)])])),
  );
}

function derExtension(oid: string, critical: boolean, value: Buffer): Buffer {
  const fields: Buffer[] = [derOid(oid)];
  if (critical) fields.push(derBoolean(true));
  fields.push(derOctetString(value));
  return derSequence(fields);
}

function derToPem(der: Buffer, label: string): string {
  const b64 = der.toString("base64");
  const lines = b64.match(/.{1,64}/g) ?? [];
  return `-----BEGIN ${label}-----\n${lines.join("\n")}\n-----END ${label}-----\n`;
}

// ECDSA with SHA-256 (1.2.840.10045.4.3.2)
const ECDSA_SHA256_ALG = derSequence([derOid("1.2.840.10045.4.3.2")]);
const OID_CN = "2.5.4.3";
const OID_O = "2.5.4.10";
const OID_BASIC_CONSTRAINTS = "2.5.29.19";
const OID_KEY_USAGE = "2.5.29.15";
const OID_EXT_KEY_USAGE = "2.5.29.37";
const OID_SAN = "2.5.29.17";
const OID_SKI = "2.5.29.14";
const OID_AKI = "2.5.29.35";
const OID_SERVER_AUTH = "1.3.6.1.5.5.7.3.1";

function subjectKeyIdentifier(spkiDer: Buffer): Buffer {
  return createHash("sha1").update(spkiDer).digest();
}

function signCertificate(tbs: Buffer, issuerKey: KeyObject): string {
  const signature = sign("sha256", tbs, issuerKey);
  const certDer = derSequence([tbs, ECDSA_SHA256_ALG, derBitString(signature)]);
  return derToPem(certDer, "CERTIFICATE");
}

function randomSerial(): Buffer {
  const bytes = randomBytes(16);
  bytes[0] = bytes[0]! & 0x7f;
  if (bytes[0] === 0) bytes[0] = 1;
  return bytes;
}

export interface LeafCredentials {
  key: string;
  cert: string;
  expiresAt: number;
}

const LEAF_TTL_MS = 24 * 60 * 60 * 1000;
const LEAF_REFRESH_MARGIN_MS = 60 * 60 * 1000;
const MAX_CACHED_LEAVES = 512;

/**
 * Process-ephemeral local CA for sandbox HTTPS TLS termination.
 * The CA private key stays strictly in supervisor memory and never enters any sandbox or disk.
 */
export class EgressCertificateAuthority {
  readonly caCertPem: string;
  private readonly caKey: KeyObject;
  private readonly caSubject: Buffer;
  private readonly caSki: Buffer;
  private readonly leafKey: KeyObject;
  private readonly leafKeyPem: string;
  private readonly leafSpki: Buffer;
  private readonly cache = new Map<string, LeafCredentials>();

  constructor() {
    const caPair = generateKeyPairSync("ec", { namedCurve: "P-256" });
    this.caKey = caPair.privateKey;
    const caSpki = caPair.publicKey.export({ type: "spki", format: "der" });
    this.caSki = subjectKeyIdentifier(caSpki);
    this.caSubject = derName([
      [OID_O, "OntoPlato Sandbox Egress"],
      [OID_CN, "OntoPlato Sandbox Egress CA"],
    ]);

    const now = Date.now();
    const notBefore = new Date(now - 5 * 60 * 1000);
    const notAfter = new Date(now + 365 * 24 * 60 * 60 * 1000);

    // keyCertSign (bit 5) + cRLSign (bit 6) => 0b00000110 = 0x06, unusedBits = 1
    const caKeyUsage = derBitString(Buffer.from([0x06]), 1);
    const caExtensions = derExplicit(
      3,
      derSequence([
        derExtension(OID_BASIC_CONSTRAINTS, true, derSequence([derBoolean(true), derSmallInt(0)])),
        derExtension(OID_KEY_USAGE, true, caKeyUsage),
        derExtension(OID_SKI, false, derOctetString(this.caSki)),
      ]),
    );
    const caTbs = derSequence([
      derExplicit(0, derSmallInt(2)), // v3
      derInteger(randomSerial()),
      ECDSA_SHA256_ALG,
      this.caSubject,
      derSequence([derUtcTime(notBefore), derUtcTime(notAfter)]),
      this.caSubject,
      caSpki,
      caExtensions,
    ]);
    this.caCertPem = signCertificate(caTbs, this.caKey);

    const leafPair = generateKeyPairSync("ec", { namedCurve: "P-256" });
    this.leafKey = leafPair.privateKey;
    this.leafKeyPem = leafPair.privateKey.export({ type: "pkcs8", format: "pem" }).toString();
    this.leafSpki = leafPair.publicKey.export({ type: "spki", format: "der" });
  }

  /**
   * Write combined system + deployment enterprise trust + ephemeral egress CA bundle
   * for read-only mounting into sandboxes.
   */
  async writeCaBundle(destinationPath: string, extraCaPaths?: readonly string[]): Promise<string> {
    const resolvedDest = path.resolve(destinationPath);
    const candidatePaths = extraCaPaths ?? [
      process.env.SSL_CERT_FILE,
      process.env.NODE_EXTRA_CA_CERTS,
      process.env.REQUESTS_CA_BUNDLE,
      process.env.CURL_CA_BUNDLE,
      "/etc/ssl/certs/ca-certificates.crt",
    ].filter((value): value is string => Boolean(value && value.trim()));

    const seenCerts = new Set<string>();
    const certs: string[] = [];
    const addPemBlocks = (raw: string) => {
      const matches = raw.match(/-----BEGIN CERTIFICATE-----[\s\S]*?-----END CERTIFICATE-----/g);
      if (!matches) return;
      for (const block of matches) {
        const normalized = block.trim();
        if (!seenCerts.has(normalized)) {
          seenCerts.add(normalized);
          certs.push(normalized);
        }
      }
    };

    for (const root of tls.rootCertificates) {
      addPemBlocks(root);
    }
    const seenPaths = new Set<string>();
    for (const candidate of candidatePaths) {
      const resolved = path.resolve(candidate.trim());
      if (resolved === resolvedDest || seenPaths.has(resolved)) continue;
      seenPaths.add(resolved);
      try {
        const content = await readFile(resolved, "utf8");
        addPemBlocks(content);
      } catch {
        // Optional host/system CA path not present in this environment.
      }
    }
    addPemBlocks(this.caCertPem);

    const bundle = certs.join("\n") + "\n";
    await writeFile(destinationPath, bundle, { mode: 0o644 });
    await chmod(destinationPath, 0o644);
    return destinationPath;
  }

  leafCredentials(host: string): LeafCredentials {
    const normalized = host.trim().toLowerCase();
    const now = Date.now();
    const cached = this.cache.get(normalized);
    if (cached && cached.expiresAt - now > LEAF_REFRESH_MARGIN_MS) {
      return cached;
    }

    const notBefore = new Date(now - 5 * 60 * 1000);
    const expiresAt = now + LEAF_TTL_MS;
    const notAfter = new Date(expiresAt);

    // digitalSignature (bit 0) => 0x80, unusedBits = 7
    const leafKeyUsage = derBitString(Buffer.from([0x80]), 7);
    const parsedIp = parseIpLiteral(normalized);
    let sanEntry: Buffer;
    if (parsedIp?.family === 4) {
      sanEntry = derTag(0x87, Buffer.from(parsedIp.octets));
    } else if (parsedIp?.family === 6) {
      const ipBytes = Buffer.alloc(16);
      for (let i = 0; i < 8; i++) {
        ipBytes.writeUInt16BE(parsedIp.groups[i]!, i * 2);
      }
      sanEntry = derTag(0x87, ipBytes);
    } else {
      sanEntry = derTag(0x82, Buffer.from(normalized, "ascii"));
    }
    const san = derSequence([sanEntry]);
    const eku = derSequence([derOid(OID_SERVER_AUTH)]);
    const aki = derSequence([derTag(0x80, this.caSki)]);
    const extensions = derExplicit(
      3,
      derSequence([
        derExtension(OID_BASIC_CONSTRAINTS, true, derSequence([])),
        derExtension(OID_KEY_USAGE, true, leafKeyUsage),
        derExtension(OID_EXT_KEY_USAGE, false, eku),
        derExtension(OID_SAN, false, san),
        derExtension(OID_AKI, false, aki),
      ]),
    );
    const subject = derName([[OID_CN, normalized.slice(0, 64)]]);
    const tbs = derSequence([
      derExplicit(0, derSmallInt(2)),
      derInteger(randomSerial()),
      ECDSA_SHA256_ALG,
      this.caSubject,
      derSequence([derUtcTime(notBefore), derUtcTime(notAfter)]),
      subject,
      this.leafSpki,
      extensions,
    ]);
    const cert = signCertificate(tbs, this.caKey) + this.caCertPem;
    const entry: LeafCredentials = { key: this.leafKeyPem, cert, expiresAt };
    if (this.cache.size >= MAX_CACHED_LEAVES) {
      const oldest = this.cache.keys().next().value;
      if (oldest !== undefined) this.cache.delete(oldest);
    }
    this.cache.set(normalized, entry);
    return entry;
  }
}

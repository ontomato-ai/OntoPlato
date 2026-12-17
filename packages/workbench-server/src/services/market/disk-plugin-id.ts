import { createHash } from "node:crypto";

const NAMESPACE = "ontoplato-market-disk-plugin-v1";

/**
 * Derives a deterministic RFC-4122 UUIDv5 from a disk-backed plugin's `(kind, pluginId)`.
 * Keeps disk plugins addressable with a stable `z.string().uuid()` instance ID across inventory,
 * upgrade preflight, and uninstall flows without mirroring rows in `market_installation`.
 */
export function diskPluginInstanceId(kind: string, pluginId: string): string {
  const digest = createHash("sha256").update(`${NAMESPACE}\0${kind}\0${pluginId}`, "utf8").digest();
  const bytes = Uint8Array.from(digest.subarray(0, 16));
  bytes[6] = (bytes[6]! & 0x0f) | 0x50;
  bytes[8] = (bytes[8]! & 0x3f) | 0x80;
  const hex = Buffer.from(bytes).toString("hex");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20, 32)}`;
}

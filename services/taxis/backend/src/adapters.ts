import { createCipheriv, createDecipheriv, hkdfSync, randomBytes, randomUUID } from "node:crypto";
import type pg from "pg";
import { z } from "zod";
import { requireThat, Refusal } from "./contracts.js";
import { channelProfile, praxisProfile } from "./platform.js";
import { hermesProfile } from "./hermes.js";

const key = z.string().trim().min(1).max(128);
const secret = z.string().trim().min(1).max(8192);
const healthPath = z
  .string()
  .regex(/^\/[a-zA-Z0-9/_-]+$/)
  .optional();
const gateway = z.object({
  url: z.string().url(),
  token: z.string().min(1),
  protocol: z.literal("gateway").optional(),
  healthPath,
});
const configured = z.record(z.union([hermesProfile, channelProfile, praxisProfile, gateway]));
export type Profile = z.infer<typeof configured>[string];
export type Profiles = {
  configured: z.infer<typeof configured>;
  platformUrl: string;
  platformDomain?: string;
  vault?: AdapterVault;
};
export const nativeAdapters = [
  { adapter: "builtin:ontoplato", protocol: "ontoplato", builtin: true },
  { adapter: "builtin:praxis", protocol: "praxis", builtin: true },
] as const;
export const nativeProtocol = (adapter: string) =>
  nativeAdapters.find((a) => a.adapter === adapter)?.protocol;

export function parseProfiles(
  settings: string,
  site?: { domain: string; bridgeKey: string; platformDomain?: string; platformUrl?: string },
): Profiles {
  const items = configured.parse(JSON.parse(settings || "{}"));
  return {
    configured: items,
    platformUrl: z
      .string()
      .url()
      .parse(site?.platformUrl || "http://gateway"),
    platformDomain: site?.platformDomain,
    vault: site ? new AdapterVault(site.domain, site.bridgeKey) : undefined,
  };
}

// Each encrypted credential belongs to a specific domain and immutable destination.
class AdapterVault {
  private readonly key: Buffer;
  constructor(domain: string, bridgeKey: string) {
    requireThat(bridgeKey.length >= 32, "INVALID_BRIDGE_CONFIG", 500);
    this.key = Buffer.from(hkdfSync("sha256", bridgeKey, domain, "taxis-adapter-v1", 32));
  }
  seal(value: string, binding: string[]) {
    const iv = randomBytes(12);
    const cipher = createCipheriv("aes-256-gcm", this.key, iv);
    cipher.setAAD(Buffer.from(JSON.stringify(binding)));
    return Buffer.concat([iv, cipher.update(value, "utf8"), cipher.final(), cipher.getAuthTag()]).toString(
      "base64",
    );
  }
  open(value: string, binding: string[]) {
    try {
      const bytes = Buffer.from(value, "base64");
      const decipher = createDecipheriv("aes-256-gcm", this.key, bytes.subarray(0, 12));
      decipher.setAAD(Buffer.from(JSON.stringify(binding)));
      decipher.setAuthTag(bytes.subarray(-16));
      return Buffer.concat([decipher.update(bytes.subarray(12, -16)), decipher.final()]).toString("utf8");
    } catch {
      throw new Refusal("ADAPTER_CREDENTIAL_UNAVAILABLE", 409);
    }
  }
}
export function vault(list: Profiles) {
  requireThat(list.vault, "ADAPTER_STORAGE_UNAVAILABLE", 503);
  return list.vault;
}

const endpoint = z
  .string()
  .trim()
  .url()
  .max(2048)
  .refine((value) => {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password && !url.search && !url.hash;
  });
export const createAdapter = z
  .object({
    op: z.literal("createAdapter"),
    protocol: z.enum(["hermes", "gateway"]),
    label: key,
    url: endpoint,
    token: secret,
    healthPath,
  })
  .strict();
export const updateAdapter = z
  .object({
    op: z.literal("updateAdapter"),
    adapter: key,
    label: key,
    enabled: z.boolean(),
    revision: z.number().int().positive(),
    token: secret.optional(),
  })
  .strict();
type AdapterCommand = z.infer<typeof createAdapter> | z.infer<typeof updateAdapter>;
type StoredAdapter = {
  adapter: string;
  protocol: "hermes" | "gateway";
  label: string;
  url: string;
  sealed_key: string;
  health_path: string | null;
  revision: number;
  enabled: boolean;
};
type Query = Pick<pg.PoolClient, "query">;

function binding(row: Pick<StoredAdapter, "adapter" | "protocol" | "url">) {
  return [row.adapter, row.protocol, row.url];
}
export async function adapterList(db: Query, list: Profiles) {
  const rows = await db.query<StoredAdapter>(
    "SELECT adapter,protocol,label,url,health_path,revision,enabled FROM execution_adapter ORDER BY lower(label),adapter",
  );
  const external = Object.entries(list.configured).flatMap(([adapter, profile]) => {
    if (profile.protocol === "ontoplato" || profile.protocol === "praxis") return [];
    return [
      { adapter, protocol: profile.protocol ?? "gateway", label: adapter, managed: false, enabled: true },
    ];
  });
  return [
    ...nativeAdapters,
    ...external,
    ...rows.rows.map(({ adapter, protocol, label, url, health_path, revision, enabled }) => ({
      adapter,
      protocol,
      label,
      url,
      healthPath: health_path,
      revision,
      enabled,
      managed: true,
    })),
  ];
}
export async function saveAdapter(db: Query, list: Profiles, actor: string, input: AdapterCommand) {
  if (input.op === "createAdapter") {
    requireThat(input.protocol === "gateway" || !input.healthPath, "INVALID_PAYLOAD", 422);
    const adapter = "external:" + randomUUID();
    const sealed = vault(list).seal(input.token, binding({ ...input, adapter }));
    await db.query(
      `INSERT INTO execution_adapter(adapter,protocol,label,url,health_path,sealed_key,enabled,updated_by)
      VALUES($1,$2,$3,$4,$5,$6,true,$7)`,
      [adapter, input.protocol, input.label, input.url, input.healthPath, sealed, actor],
    );
    return { adapter, revision: 1 };
  }
  const row = (
    await db.query<StoredAdapter>("SELECT adapter,protocol,url FROM execution_adapter WHERE adapter=$1", [
      input.adapter,
    ])
  ).rows[0];
  requireThat(row, "ADAPTER_IMMUTABLE", 422);
  const sealed = input.token ? vault(list).seal(input.token, binding(row)) : null;
  const saved = await db.query(
    `UPDATE execution_adapter SET label=$2,enabled=$3,revision=revision+1,
    sealed_key=coalesce($4,sealed_key),updated_by=$5,updated_at=now()
    WHERE adapter=$1 AND revision=$6`,
    [row.adapter, input.label, input.enabled, sealed, actor, input.revision],
  );
  requireThat(saved.rowCount, "STALE_ADAPTER");
  return { adapter: row.adapter, revision: input.revision + 1 };
}

export async function externalProfile(
  db: Query,
  list: Profiles,
  adapter: string,
  cancelling = false,
): Promise<Profile> {
  if (Object.hasOwn(list.configured, adapter)) return list.configured[adapter]!;
  const row = (
    await db.query<StoredAdapter>("SELECT * FROM execution_adapter WHERE adapter=$1 FOR SHARE", [adapter])
  ).rows[0];
  requireThat(row && (row.enabled || cancelling), "ADAPTER_UNAVAILABLE", 422);
  const token = vault(list).open(row.sealed_key, binding(row));
  if (row.protocol === "hermes") return { protocol: "hermes", url: row.url, token, agents: {} };
  return { protocol: "gateway", url: row.url, token, healthPath: row.health_path ?? undefined };
}

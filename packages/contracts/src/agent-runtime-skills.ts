import { z } from "zod";
import {
  runtimeKeySchema,
  runtimeRelativePathSchema,
} from "./agent-runtime-values";

export const runtimeSkillNamespaceSchema = z.discriminatedUnion("kind", [
  z
    .object({ kind: z.literal("provider"), provider: runtimeKeySchema })
    .strict(),
  z.object({ kind: z.literal("domain"), domainId: runtimeKeySchema }).strict(),
]);
export const runtimeSkillRefSchema = z
  .object({
    namespace: runtimeSkillNamespaceSchema,
    name: z
      .string()
      .min(1)
      .max(64)
      .regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/),
  })
  .strict();
/** A skill selected on an agent. `preload` is use-specific: it is never part of the package identity. */
export const runtimeSkillSelectionSchema = runtimeSkillRefSchema
  .extend({
    preload: z.boolean().optional(),
  })
  .strict();
/** Package identity is the same at management and runtime publication boundaries. */
export const standardSkillFrontmatterSchema = z.object({
  name: runtimeSkillRefSchema.shape.name,
  description: z.string().min(1).max(1024).refine((value) => !!value.trim()),
  license: z.string().optional(),
  compatibility: z.string().optional(),
  metadata: z.record(z.string()).optional(),
  "allowed-tools": z.string().optional(),
}).strict();
export type StandardSkillFrontmatter = z.infer<typeof standardSkillFrontmatterSchema>;

export function runtimeSkillKey(skill: RuntimeSkillRef): string {
  return JSON.stringify([skill.namespace.kind,
    skill.namespace.kind === "provider" ? skill.namespace.provider : skill.namespace.domainId,
    skill.name]);
}

/** The package identity of a use-specific selection. */
export function runtimeSkillRefFromSelection(selection: RuntimeSkillSelection): RuntimeSkillRef {
  const { preload: _preload, ...ref } = selection;
  return ref;
}

/** Platform-owned built-in skills share one provider namespace across Workbench and Ontology hosts. */
export const PLATFORM_SKILL_PROVIDER = "platform" as const;

export function platformSkillRef(name: string): RuntimeSkillRef {
  return {
    namespace: { kind: "provider", provider: PLATFORM_SKILL_PROVIDER },
    name,
  };
}

/** Optional runtime callback channels a skill package may declare in its `ontoplato.json`. */
export const ONTOPLATO_SKILL_CALLBACKS = [
  "retrieval",
  /** The retriever's own retrieval session, which only the ontology service's retriever runs provide. */
  "retrieval-session",
  "knowledge-submit",
  "governance",
  "page-control",
  "diagnosis-evidence",
] as const;

export const ontoplatoSkillCallbackSchema = z.enum(ONTOPLATO_SKILL_CALLBACKS);
export const ontoplatoSkillSelectionScopeSchema = z.enum(["all", "system-only"]);

export const SKILL_SUPPORTED_LOCALES = ["en", "zh-CN", "zh-TW", "ja", "de", "fr", "it", "ar"] as const;
export type SkillSupportedLocale = (typeof SKILL_SUPPORTED_LOCALES)[number];

function localizedSkillTextSchema(maxLength: number) {
  const entry = z.string().trim().min(1).max(maxLength);
  return z
    .object({
      en: entry.optional(),
      "zh-CN": entry.optional(),
      "zh-TW": entry.optional(),
      ja: entry.optional(),
      de: entry.optional(),
      fr: entry.optional(),
      it: entry.optional(),
      ar: entry.optional(),
    })
    .strict()
    .refine((value) => Object.values(value).some((item) => typeof item === "string" && item.length > 0), {
      message: "At least one locale entry is required",
    });
}

/** A composer shortcut declared by a skill package in its `ontoplato.json`. */
export const ontoplatoSkillShortcutSchema = z
  .object({
    id: z
      .string()
      .min(1)
      .max(64)
      .regex(/^[a-z0-9]+(?:-[a-z0-9]+)*$/),
    label: localizedSkillTextSchema(80),
    prompt: localizedSkillTextSchema(2000),
  })
  .strict();

export const ontoplatoSkillConfigSchema = z
  .object({
    callbacks: z.array(ontoplatoSkillCallbackSchema).default([]),
    selectionScope: ontoplatoSkillSelectionScopeSchema.default("all"),
    shortcuts: z.array(ontoplatoSkillShortcutSchema).max(20).default([]),
  })
  .strict()
  .superRefine(({ shortcuts }, ctx) => {
    const seen = new Set<string>();
    for (const shortcut of shortcuts) {
      if (seen.has(shortcut.id)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          message: `Duplicate shortcut id: ${shortcut.id}`,
        });
      }
      seen.add(shortcut.id);
    }
  });

export type OntoplatoSkillCallback = z.infer<typeof ontoplatoSkillCallbackSchema>;
export type OntoplatoSkillSelectionScope = z.infer<typeof ontoplatoSkillSelectionScopeSchema>;
export type OntoplatoSkillShortcut = z.infer<typeof ontoplatoSkillShortcutSchema>;
export type OntoplatoSkillConfig = z.infer<typeof ontoplatoSkillConfigSchema>;
export const runtimeSkillVersionSchema = z
  .object({
    skill: runtimeSkillRefSchema,
    digest: z.string().regex(/^[a-f0-9]{64}$/),
    preload: z.boolean().optional(),
  })
  .strict();
export const runtimeRegisteredSkillSchema = runtimeSkillVersionSchema.extend({
  description: z.string().min(1).max(1024),
});
/** Maximum total decoded raw byte size for a skill package (20 MiB). */
export const SKILL_PACKAGE_MAX_BYTES = 20 * 1024 * 1024;

const BASE64_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
const BASE64_LOOKUP = (() => {
  const table = new Int8Array(128).fill(-1);
  for (let index = 0; index < BASE64_ALPHABET.length; index += 1) {
    table[BASE64_ALPHABET.charCodeAt(index)] = index;
  }
  return table;
})();

/**
 * Validate canonical standard Base64 (RFC 4648: no whitespace, length divisible by 4, exact padding,
 * zeroed trailing bits) and return the exact decoded raw byte length, or `null` if invalid.
 */
export function skillFileBase64ByteLength(encoded: string): number | null {
  const length = encoded.length;
  if (length === 0) return 0;
  if ((length & 3) !== 0) return null;
  let pad = 0;
  if (encoded.charCodeAt(length - 1) === 61) {
    pad = encoded.charCodeAt(length - 2) === 61 ? 2 : 1;
  }
  const dataEnd = length - pad;
  for (let index = 0; index < dataEnd; index += 1) {
    const code = encoded.charCodeAt(index);
    if (code >= 128 || BASE64_LOOKUP[code]! < 0) return null;
  }
  if (pad === 2) {
    const lastValue = BASE64_LOOKUP[encoded.charCodeAt(length - 3)]!;
    if ((lastValue & 0x0f) !== 0) return null;
  } else if (pad === 1) {
    const lastValue = BASE64_LOOKUP[encoded.charCodeAt(length - 2)]!;
    if ((lastValue & 0x03) !== 0) return null;
  }
  return (length >> 2) * 3 - pad;
}

/** Encode raw bytes as canonical standard Base64 without line breaks. */
export function encodeSkillFileBytes(bytes: Uint8Array): string {
  if (bytes.byteLength === 0) return "";
  if (typeof Buffer !== "undefined") {
    return Buffer.from(bytes.buffer, bytes.byteOffset, bytes.byteLength).toString("base64");
  }
  const chunks: string[] = [];
  const full = bytes.byteLength - (bytes.byteLength % 3);
  for (let index = 0; index < full; index += 3) {
    const n = (bytes[index]! << 16) | (bytes[index + 1]! << 8) | bytes[index + 2]!;
    chunks.push(
      BASE64_ALPHABET[(n >> 18) & 63]!,
      BASE64_ALPHABET[(n >> 12) & 63]!,
      BASE64_ALPHABET[(n >> 6) & 63]!,
      BASE64_ALPHABET[n & 63]!,
    );
  }
  const rem = bytes.byteLength - full;
  if (rem === 1) {
    const n = bytes[full]!;
    chunks.push(BASE64_ALPHABET[n >> 2]!, BASE64_ALPHABET[(n & 3) << 4]!, "==");
  } else if (rem === 2) {
    const n = (bytes[full]! << 8) | bytes[full + 1]!;
    chunks.push(
      BASE64_ALPHABET[n >> 10]!,
      BASE64_ALPHABET[(n >> 4) & 63]!,
      BASE64_ALPHABET[(n & 15) << 2]!,
      "=",
    );
  }
  return chunks.join("");
}

/** Encode UTF-8 text as canonical standard Base64. */
export function encodeSkillFileUtf8(text: string): string {
  return encodeSkillFileBytes(new TextEncoder().encode(text));
}

/** Decode canonical standard Base64 into exact raw bytes, throwing if not canonical Base64. */
export function decodeSkillFileBytes(encoded: string): Uint8Array {
  const byteLength = skillFileBase64ByteLength(encoded);
  if (byteLength === null) {
    throw new Error("Skill file content must be canonical base64");
  }
  if (byteLength === 0) return new Uint8Array(0);
  if (typeof Buffer !== "undefined") {
    const buf = Buffer.from(encoded, "base64");
    return new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength);
  }
  const out = new Uint8Array(byteLength);
  let outIndex = 0;
  for (let index = 0; index < encoded.length; index += 4) {
    const a = BASE64_LOOKUP[encoded.charCodeAt(index)]!;
    const b = BASE64_LOOKUP[encoded.charCodeAt(index + 1)]!;
    const cCode = encoded.charCodeAt(index + 2);
    const dCode = encoded.charCodeAt(index + 3);
    const c = cCode === 61 ? 0 : BASE64_LOOKUP[cCode]!;
    const d = dCode === 61 ? 0 : BASE64_LOOKUP[dCode]!;
    const n = (a << 18) | (b << 12) | (c << 6) | d;
    out[outIndex++] = (n >> 16) & 0xff;
    if (outIndex < byteLength) out[outIndex++] = (n >> 8) & 0xff;
    if (outIndex < byteLength) out[outIndex++] = n & 0xff;
  }
  return out;
}

/** Decode canonical Base64 bytes as strict UTF-8 text; returns `null` when the bytes are not valid UTF-8. */
export function decodeSkillFileUtf8(encoded: string): string | null {
  const bytes = decodeSkillFileBytes(encoded);
  try {
    return new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
  } catch {
    return null;
  }
}

export const skillFileContentSchema = z.string().refine(
  (value) => skillFileBase64ByteLength(value) !== null,
  { message: "Skill file content must be canonical base64" },
);

export const runtimeSkillFileSchema = z
  .object({ path: runtimeRelativePathSchema, content: skillFileContentSchema })
  .strict();

export const runtimeRegisterSkillRequestSchema = z
  .object({
    skill: runtimeSkillRefSchema,
    files: z.array(runtimeSkillFileSchema).min(1),
  })
  .strict()
  .superRefine(({ files }, ctx) => {
    const paths = new Set<string>();
    let totalBytes = 0;
    for (const file of files) {
      if (paths.has(file.path)) {
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          message: `Duplicate skill file path: ${file.path}`,
        });
        return;
      }
      paths.add(file.path);
      const byteLength = skillFileBase64ByteLength(file.content);
      if (byteLength === null) return;
      totalBytes += byteLength;
    }
    if (!paths.has("SKILL.md")) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: "Unique files including SKILL.md are required",
      });
    }
    if (totalBytes > SKILL_PACKAGE_MAX_BYTES) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `Skill package exceeds maximum size of ${SKILL_PACKAGE_MAX_BYTES} bytes`,
      });
    }
  });
export const runtimeIdentityEnvironment = [
  "ONTOMATO_SKILL_SCENARIO",
  "ONTOMATO_SESSION_ID",
  "ONTOMATO_RUN_ID",
  "ONTOMATO_CORRELATION_ID",
  "ONTOMATO_LANGUAGE",
  "ONTOMATO_WORKSPACE",
  "ONTOMATO_SOURCE_DIR",
  "ONTOMATO_OUTPUT_DIR",
  "ONTOMATO_AGENT_COMMAND_URL",
  "ONTOMATO_AGENT_CALLBACK",
] as const;
const variable = z.string().regex(/^[A-Za-z_][A-Za-z0-9_]*$/);
export const runtimeEnvironmentSchema = z
  .object({
    values: z.record(
      variable,
      z.string().refine((v) => !v.includes("\0")),
    ),
    secrets: z.record(
      variable,
      z.string().refine((v) => !v.includes("\0")),
    ),
  })
  .strict()
  .superRefine(({ values, secrets }, ctx) => {
    for (const name of [...Object.keys(values), ...Object.keys(secrets)])
      if (
        runtimeIdentityEnvironment.includes(
          name as (typeof runtimeIdentityEnvironment)[number],
        ) ||
        (name in values && name in secrets) ||
        [
          "PATH",
          "HOME",
          "TMPDIR",
          "NODE_OPTIONS",
          "NODE_PATH",
          "LD_PRELOAD",
          "LD_LIBRARY_PATH",
          "PYTHONHOME",
          "PYTHONPATH",
        ].includes(name) ||
        name.startsWith("RUNTIME_")
      )
        ctx.addIssue({
          code: z.ZodIssueCode.custom,
          message: `Reserved or repeated environment variable: ${name}`,
        });
  });
export type RuntimeSkillRef = z.infer<typeof runtimeSkillRefSchema>;
export type RuntimeSkillSelection = z.infer<typeof runtimeSkillSelectionSchema>;
export type RuntimeSkillVersion = z.infer<typeof runtimeSkillVersionSchema>;
export type RuntimeEnvironment = z.infer<typeof runtimeEnvironmentSchema>;

export type RuntimeRegisteredSkill = z.infer<typeof runtimeRegisteredSkillSchema>;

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
    promptWithLatestReport: localizedSkillTextSchema(2000).optional(),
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
export const runtimeRegisterSkillRequestSchema = z
  .object({
    skill: runtimeSkillRefSchema,
    files: z
      .array(
        z
          .object({ path: runtimeRelativePathSchema, content: z.string() })
          .strict(),
      )
      .min(1),
  })
  .strict()
  .superRefine(({ files }, ctx) => {
    const paths = new Set(files.map((f) => f.path));
    if (paths.size !== files.length || !paths.has("SKILL.md"))
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: "Unique files including SKILL.md are required",
      });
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

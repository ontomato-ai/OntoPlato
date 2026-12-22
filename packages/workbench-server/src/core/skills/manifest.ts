import fs from "node:fs";
import path from "node:path";
import { parse as parseYaml } from "yaml";
import type { ZodError } from "zod";
import {
  ontoplatoSkillConfigSchema,
  runtimeSkillRefSchema,
  standardSkillFrontmatterSchema,
  type OntoplatoSkillConfig,
  type StandardSkillFrontmatter,
} from "@ontomato/contracts/agent-runtime-skills";
import { runtimeRelativePathSchema } from "@ontomato/contracts/agent-runtime-values";

export const SkillIdSchema = runtimeSkillRefSchema.shape.name;
export const ONTOPLATO_SKILL_CONFIG_FILE = "ontoplato.json";

export const DEFAULT_ONTOPLATO_SKILL_CONFIG: OntoplatoSkillConfig = {
  callbacks: [],
  selectionScope: "all",
};

export type SkillPackageInvalidReasonKey =
  | "panels.skill.invalidReason.unreadableZip"
  | "panels.skill.invalidReason.invalidPath"
  | "panels.skill.invalidReason.symlinkNotAllowed"
  | "panels.skill.invalidReason.missingSkillMd"
  | "panels.skill.invalidReason.multipleSkillPackages"
  | "panels.skill.invalidReason.fileOutsideSkillDir"
  | "panels.skill.invalidReason.duplicateFile"
  | "panels.skill.invalidReason.packageTooLarge"
  | "panels.skill.invalidReason.invalidUtf8"
  | "panels.skill.invalidReason.missingFrontmatter"
  | "panels.skill.invalidReason.invalidFrontmatterFormat"
  | "panels.skill.invalidReason.invalidFrontmatterYaml"
  | "panels.skill.invalidReason.invalidSkillName"
  | "panels.skill.invalidReason.invalidSkillDescription"
  | "panels.skill.invalidReason.unknownFrontmatterFields"
  | "panels.skill.invalidReason.invalidFrontmatterFields"
  | "panels.skill.invalidReason.invalidConfigJson"
  | "panels.skill.invalidReason.invalidConfigFields"
  | "panels.skill.invalidReason.systemOnlyNotAllowed";

export interface InvalidSkillPackageReason {
  readonly key: SkillPackageInvalidReasonKey;
  readonly params?: Readonly<Record<string, string | number>>;
  readonly detail?: string;
}

export class InvalidSkillPackageError extends Error {
  readonly code = "INVALID_SKILL_PACKAGE";
  readonly status = 400;
  readonly reason?: InvalidSkillPackageReason;
  constructor(message: string, reason?: InvalidSkillPackageReason) {
    super(message);
    this.name = "InvalidSkillPackageError";
    this.reason = reason;
  }
}

function invalidFrontmatterSchemaError(error: ZodError): InvalidSkillPackageError {
  const issue = error.issues[0];
  if (issue?.code === "unrecognized_keys") {
    const fields = issue.keys.join(", ");
    return new InvalidSkillPackageError(
      `SKILL.md frontmatter contains unsupported field(s): ${fields}`,
      {
        key: "panels.skill.invalidReason.unknownFrontmatterFields",
        params: { fields },
        detail: error.message,
      },
    );
  }
  if (issue?.path[0] === "name") {
    return new InvalidSkillPackageError(
      'SKILL.md frontmatter "name" must use lowercase letters, digits, and single hyphens (1-64 characters)',
      {
        key: "panels.skill.invalidReason.invalidSkillName",
        detail: error.message,
      },
    );
  }
  if (issue?.path[0] === "description") {
    return new InvalidSkillPackageError(
      'SKILL.md frontmatter "description" must be a non-empty string up to 1024 characters',
      {
        key: "panels.skill.invalidReason.invalidSkillDescription",
        detail: error.message,
      },
    );
  }
  const field = issue && issue.path.length > 0 ? issue.path.join(".") : "frontmatter";
  return new InvalidSkillPackageError(
    `SKILL.md frontmatter field "${field}" is invalid`,
    {
      key: "panels.skill.invalidReason.invalidFrontmatterFields",
      params: { field },
      detail: error.message,
    },
  );
}

export function normalizeSkillPackagePath(value: string): string | null {
  const result = runtimeRelativePathSchema.safeParse(value);
  return result.success ? result.data : null;
}

export function parseSkillMarkdownFrontmatter(markdown: string) {
  const sections = markdown.match(/^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)([\s\S]*)$/);
  if (!sections) {
    if (markdown.startsWith("---")) {
      throw new InvalidSkillPackageError("Invalid SKILL.md frontmatter", {
        key: "panels.skill.invalidReason.invalidFrontmatterFormat",
      });
    }
    return null;
  }
  try {
    return { frontmatter: parseYaml(sections[1]!) as unknown, content: sections[2]! };
  } catch (error) {
    throw new InvalidSkillPackageError(`Invalid SKILL.md YAML: ${String(error)}`, {
      key: "panels.skill.invalidReason.invalidFrontmatterYaml",
      detail: String(error),
    });
  }
}

/** A package is its standard frontmatter; anything else in `metadata` is the package's own and the platform reads none of it. */
export type SkillManifest = StandardSkillFrontmatter;
export interface ParsedSkillMarkdown {
  manifest: SkillManifest;
  content: string;
}

export function parseSkillMarkdown(markdown: string): ParsedSkillMarkdown | null {
  const parsed = parseSkillMarkdownFrontmatter(markdown);
  if (!parsed) return null;
  const checked = standardSkillFrontmatterSchema.safeParse(parsed.frontmatter);
  if (!checked.success) {
    throw invalidFrontmatterSchemaError(checked.error);
  }
  return { manifest: checked.data, content: parsed.content };
}

const strictUtf8Decoder = new TextDecoder("utf-8", { fatal: true });

function readStrictUtf8File(filePath: string, label: string): string {
  try {
    return strictUtf8Decoder.decode(fs.readFileSync(filePath));
  } catch {
    throw new InvalidSkillPackageError(`Skill package file ${label} must be valid UTF-8`, {
      key: "panels.skill.invalidReason.invalidUtf8",
      params: { path: label },
    });
  }
}

export function readSkillMarkdown(skillMdPath: string): ParsedSkillMarkdown | null {
  return parseSkillMarkdown(readStrictUtf8File(skillMdPath, "SKILL.md"));
}

/** Extract the first top-level `# Heading` from a SKILL.md body as the display title. */
export function extractSkillHeading(markdownBody: string): string | undefined {
  let inFence = false;
  for (const rawLine of markdownBody.split(/\r?\n/)) {
    const trimmed = rawLine.trim();
    if (trimmed.startsWith("```") || trimmed.startsWith("~~~")) {
      inFence = !inFence;
      continue;
    }
    if (inFence) continue;
    const match = rawLine.match(/^#\s+(.+?)\s*#*\s*$/);
    if (match) {
      const title = match[1]!.trim();
      if (title) return title;
    }
  }
  return undefined;
}

/** Parse and strictly validate an optional `ontoplato.json` skill declaration. */
export function parseOntoplatoConfig(jsonText: string): OntoplatoSkillConfig {
  let raw: unknown;
  try {
    raw = JSON.parse(jsonText);
  } catch (error) {
    throw new InvalidSkillPackageError(`Invalid ${ONTOPLATO_SKILL_CONFIG_FILE} JSON: ${String(error)}`, {
      key: "panels.skill.invalidReason.invalidConfigJson",
      detail: String(error),
    });
  }
  const checked = ontoplatoSkillConfigSchema.safeParse(raw);
  if (!checked.success) {
    const issue = checked.error.issues[0];
    const field =
      issue?.code === "unrecognized_keys"
        ? issue.keys.join(", ")
        : issue && issue.path.length > 0
          ? issue.path.join(".")
          : ONTOPLATO_SKILL_CONFIG_FILE;
    throw new InvalidSkillPackageError(`Invalid ${ONTOPLATO_SKILL_CONFIG_FILE}: ${checked.error.message}`, {
      key: "panels.skill.invalidReason.invalidConfigFields",
      params: { field },
      detail: checked.error.message,
    });
  }
  return checked.data;
}

/** Read optional `ontoplato.json` from a skill directory, returning defaults when absent. */
export function readOntoplatoConfig(skillDir: string): OntoplatoSkillConfig {
  const filePath = path.join(skillDir, ONTOPLATO_SKILL_CONFIG_FILE);
  if (!fs.statSync(filePath, { throwIfNoEntry: false })) {
    return { callbacks: [], selectionScope: "all" };
  }
  return parseOntoplatoConfig(readStrictUtf8File(filePath, ONTOPLATO_SKILL_CONFIG_FILE));
}

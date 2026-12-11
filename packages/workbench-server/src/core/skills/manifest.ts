import fs from "node:fs";
import path from "node:path";
import { parse as parseYaml } from "yaml";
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
  shortcuts: [],
};

export class InvalidSkillPackageError extends Error {
  readonly code = "INVALID_SKILL_PACKAGE";
  readonly status = 400;
  constructor(message: string) {
    super(message);
    this.name = "InvalidSkillPackageError";
  }
}

export function normalizeSkillPackagePath(value: string): string | null {
  const result = runtimeRelativePathSchema.safeParse(value);
  return result.success ? result.data : null;
}

export function parseSkillMarkdownFrontmatter(markdown: string) {
  const sections = markdown.match(/^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)([\s\S]*)$/);
  if (!sections) {
    if (markdown.startsWith("---")) throw new InvalidSkillPackageError("Invalid SKILL.md frontmatter");
    return null;
  }
  try {
    return { frontmatter: parseYaml(sections[1]!) as unknown, content: sections[2]! };
  } catch (error) {
    throw new InvalidSkillPackageError(`Invalid SKILL.md YAML: ${String(error)}`);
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
  try {
    return { manifest: standardSkillFrontmatterSchema.parse(parsed.frontmatter), content: parsed.content };
  } catch (error) {
    throw new InvalidSkillPackageError(`Invalid standard skill package: ${String(error)}`);
  }
}

const strictUtf8Decoder = new TextDecoder("utf-8", { fatal: true });

function readStrictUtf8File(filePath: string, label: string): string {
  try {
    return strictUtf8Decoder.decode(fs.readFileSync(filePath));
  } catch {
    throw new InvalidSkillPackageError(`Skill package file ${label} must be valid UTF-8`);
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
    throw new InvalidSkillPackageError(`Invalid ${ONTOPLATO_SKILL_CONFIG_FILE} JSON: ${String(error)}`);
  }
  try {
    return ontoplatoSkillConfigSchema.parse(raw);
  } catch (error) {
    throw new InvalidSkillPackageError(`Invalid ${ONTOPLATO_SKILL_CONFIG_FILE}: ${String(error)}`);
  }
}

/** Read optional `ontoplato.json` from a skill directory, returning defaults when absent. */
export function readOntoplatoConfig(skillDir: string): OntoplatoSkillConfig {
  const filePath = path.join(skillDir, ONTOPLATO_SKILL_CONFIG_FILE);
  if (!fs.statSync(filePath, { throwIfNoEntry: false })) {
    return { callbacks: [], selectionScope: "all", shortcuts: [] };
  }
  return parseOntoplatoConfig(readStrictUtf8File(filePath, ONTOPLATO_SKILL_CONFIG_FILE));
}

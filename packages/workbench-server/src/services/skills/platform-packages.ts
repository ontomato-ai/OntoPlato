import { createHash } from "node:crypto";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { readSkillPackage } from "../../core/skills/package";
import { HttpError } from "../../utils/errors";
import { skillRegistryManager } from "./registry-manager";

/**
 * Built-in skills as external Agents install them: one language tree of `skills/{zh,en}`.
 * Installed copies compare each skill's digest with this instance and fetch the package when it differs.
 */
export const PLATFORM_SKILL_LANGUAGES = ["zh", "en"] as const;
export type PlatformSkillLanguage = (typeof PLATFORM_SKILL_LANGUAGES)[number];

export function platformSkillLanguage(value: unknown): PlatformSkillLanguage {
  if (PLATFORM_SKILL_LANGUAGES.includes(value as PlatformSkillLanguage)) return value as PlatformSkillLanguage;
  throw new HttpError(400, `language must be one of: ${PLATFORM_SKILL_LANGUAGES.join(", ")}`, "INVALID_SKILL_LANGUAGE");
}

type PlatformSkillFiles = Awaited<ReturnType<typeof readSkillPackage>>["files"];

function packageDigest(files: PlatformSkillFiles): string {
  const entries = [...files].sort((a, b) => (a.path < b.path ? -1 : 1)).map((file) => [file.path, file.content]);
  return createHash("sha256").update(JSON.stringify(entries)).digest("hex");
}

// Platform packages are fixed for the life of the process, while every external script run asks for the digests.
const digests = new Map<string, Promise<string>>();

function digestOf(directory: string, id: string): Promise<string> {
  let digest = digests.get(directory);
  if (!digest) {
    digest = readSkillPackage(directory, platformSkillRef(id)).then((pkg) => packageDigest(pkg.files));
    digests.set(directory, digest);
  }
  return digest;
}

export async function platformSkillVersions(language: PlatformSkillLanguage) {
  const skills = await skillRegistryManager.publicSkills(language);
  return Promise.all(skills.map(async (skill) => ({ id: skill.id, digest: await digestOf(skill.path, skill.id) })));
}

export async function platformSkillPackage(language: PlatformSkillLanguage, id: string) {
  const skill = (await skillRegistryManager.publicSkills(language)).find((meta) => meta.id === id);
  if (!skill) throw new HttpError(404, `Platform skill not found: ${id}`, "SKILL_NOT_FOUND");
  const { files } = await readSkillPackage(skill.path, platformSkillRef(id));
  return { id, files };
}

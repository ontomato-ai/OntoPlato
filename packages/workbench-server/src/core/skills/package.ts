import { readdir, readFile } from "node:fs/promises";
import path from "node:path";
import {
  SKILL_PACKAGE_MAX_BYTES,
  decodeSkillFileUtf8,
  runtimeRegisterSkillRequestSchema,
  type RuntimeSkillRef,
} from "@ontomato/contracts/agent-runtime-skills";
import {
  InvalidSkillPackageError,
  ONTOPLATO_SKILL_CONFIG_FILE,
  parseOntoplatoConfig,
  parseSkillMarkdown,
} from "./manifest";

/** Decode one canonical Base64 skill file as strict UTF-8 text (used only for SKILL.md and ontoplato.json). */
export function decodeSkillPackageText(encoded: string, filePath: string): string {
  const decoded = decodeSkillFileUtf8(encoded);
  if (decoded === null) {
    throw new InvalidSkillPackageError(`Skill file ${filePath} must be valid UTF-8`);
  }
  return decoded;
}

/** A standard package is its transport schema plus a UTF-8 SKILL.md declaring the same name (and optional UTF-8 ontoplato.json). */
export function parseSkillPackage(files: { path: string; content: string }[], skill: RuntimeSkillRef) {
  const result = runtimeRegisterSkillRequestSchema.safeParse({ skill, files });
  if (!result.success) {
    throw new InvalidSkillPackageError(result.error.issues[0]?.message ?? "Invalid standard skill package");
  }
  const request = result.data;
  const skillMdFile = request.files.find((file) => file.path === "SKILL.md")!;
  const parsed = parseSkillMarkdown(decodeSkillPackageText(skillMdFile.content, "SKILL.md"));
  if (!parsed || parsed.manifest.name !== skill.name)
    throw new InvalidSkillPackageError("SKILL.md must declare the package name");
  const configFile = request.files.find((file) => file.path === ONTOPLATO_SKILL_CONFIG_FILE);
  if (configFile) parseOntoplatoConfig(decodeSkillPackageText(configFile.content, ONTOPLATO_SKILL_CONFIG_FILE));
  return request;
}

/** Read exact raw bytes of every regular file as canonical Base64; never omit links or exceed 20 MiB raw bytes. */
export async function readSkillPackage(root: string, skill: RuntimeSkillRef) {
  const files: { path: string; content: string }[] = [];
  let totalBytes = 0;
  async function walk(directory: string, prefix = "") {
    for (const entry of await readdir(directory, { withFileTypes: true })) {
      const relative = prefix + entry.name;
      if (entry.isDirectory()) await walk(path.join(directory, entry.name), relative + "/");
      else if (entry.isFile()) {
        const raw = await readFile(path.join(directory, entry.name));
        totalBytes += raw.byteLength;
        if (totalBytes > SKILL_PACKAGE_MAX_BYTES) {
          throw new InvalidSkillPackageError(`Skill package exceeds maximum size of ${SKILL_PACKAGE_MAX_BYTES} bytes`);
        }
        files.push({ path: relative, content: raw.toString("base64") });
      } else throw new InvalidSkillPackageError("Skill packages must contain regular files, not links");
    }
  }
  await walk(root);
  return parseSkillPackage(files, skill);
}

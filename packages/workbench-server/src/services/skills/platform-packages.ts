import AdmZip from "adm-zip";
import { createHash } from "node:crypto";
import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { readSkillPackage } from "../../core/skills/package";
import { HttpError } from "../../utils/errors";
import { resolveRequestPublicOrigin, type HttpRequestLocation } from "../../utils/request-location";
import { skillRegistryManager } from "./registry-manager";

/**
 * Built-in skills as external Agents install them: one language tree of `skills/{zh,en}`.
 * Installed copies compare each skill's digest with this instance and fetch the package when it differs.
 */
export const PLATFORM_SKILL_LANGUAGES = ["zh", "en"] as const;
export type PlatformSkillLanguage = (typeof PLATFORM_SKILL_LANGUAGES)[number];
export type PlatformSkillRequestLocation = HttpRequestLocation;

export function platformSkillLanguage(value: unknown): PlatformSkillLanguage {
  if (PLATFORM_SKILL_LANGUAGES.includes(value as PlatformSkillLanguage)) return value as PlatformSkillLanguage;
  throw new HttpError(400, `language must be one of: ${PLATFORM_SKILL_LANGUAGES.join(", ")}`, "INVALID_SKILL_LANGUAGE");
}

export function defaultPlatformSkillLanguage(locale?: string): PlatformSkillLanguage {
  return locale?.toLowerCase().startsWith("zh") ? "zh" : "en";
}

/** Matches Java `UserController.createOwnApiKey`: interactive login of a domain member, never an agent or API key session. */
export function canSelfIssueApiKey(
  owner: { domainId?: string | null },
  credentials: { token?: string; apiKey?: string; interactiveLogin?: boolean; headers?: Readonly<Record<string, string>> },
): boolean {
  return Boolean(
    owner.domainId
    && credentials.token
    && !credentials.apiKey
    && credentials.interactiveLogin === true
    && credentials.headers?.[AGENT_EXECUTION_HEADER] === undefined,
  );
}

export function requireInstancePublicUrl(location?: PlatformSkillRequestLocation): string {
  const origin = resolveRequestPublicOrigin(location);
  if (origin) {
    try {
      const parsed = new URL(origin);
      if ((parsed.protocol === "http:" || parsed.protocol === "https:") && parsed.host) return origin;
    } catch {
      // Fall through to the boundary refusal below.
    }
  }
  throw new HttpError(
    500,
    "Unable to resolve the instance URL from the current request",
    "INSTANCE_URL_UNAVAILABLE",
  );
}

function bundleApplicationYml(language: PlatformSkillLanguage, instanceUrl: string, apiKey?: string): string {
  const lines = language === "zh"
    ? [
        "# OntoPlato 外部 Agent 技能包连接配置（本目录下所有 ontoplato-* 技能共用这一份）",
        "# 注意事项：",
        "# 1. 本技能包版本与当前 OntoPlato 实例一致，实例升级后请从技能页重新下载。",
        "# 2. 若下方包含 API Key，该 Key 以你本人身份签发，权限等于你的账号权限；",
        "#    请勿对外转发含密钥的压缩包或此文件，不再使用时可前往成员「API Key」页随时吊销。",
        "# 3. 环境变量 ONTOMATO_URL / ONTOMATO_API_KEY（或工作目录下的 application.yml）优先级高于本文件。",
      ]
    : [
        "# OntoPlato external Agent skill bundle connection configuration (shared by all ontoplato-* skills in this directory)",
        "# Notes:",
        "# 1. This bundle matches the current OntoPlato instance version; download it again from the Skills page after upgrading.",
        "# 2. Any API key below is issued under your own identity with your exact permissions;",
        "#    do not forward an archive or file containing a key, and revoke it anytime on your member \"API keys\" page.",
        "# 3. Environment variables ONTOMATO_URL / ONTOMATO_API_KEY (or a workspace application.yml) take precedence over this file.",
      ];

  lines.push(`envUrl: ${instanceUrl}`);
  lines.push(apiKey ? `apiKey: ${apiKey}` : "# apiKey:");
  return `${lines.join("\n")}\n`;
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

export interface PreparedPlatformSkillBundle {
  language: PlatformSkillLanguage;
  instanceUrl: string;
  zip: AdmZip;
}

/** Resolve instance URL and pack all exact-language built-in `ontoplato-*` skills before any credential side effect. */
export async function preparePlatformSkillBundle(
  language: PlatformSkillLanguage,
  location?: PlatformSkillRequestLocation,
): Promise<PreparedPlatformSkillBundle> {
  const instanceUrl = requireInstancePublicUrl(location);
  const skills = await skillRegistryManager.bundlePublicSkills(language);
  if (!skills || skills.length === 0) {
    throw new HttpError(
      404,
      `Built-in skills for language '${language}' are unavailable on this instance`,
      "PLATFORM_SKILLS_UNAVAILABLE",
    );
  }
  const ordered = [...skills].sort((left, right) => (left.id < right.id ? -1 : left.id > right.id ? 1 : 0));
  const zip = new AdmZip();
  for (const skill of ordered) {
    const { files } = await readSkillPackage(skill.path, platformSkillRef(skill.id));
    const sortedFiles = [...files]
      // A single shared application.yml sits at the bundle root; omit per-skill placeholder templates so they never shadow it.
      .filter((file) => file.path !== "application.yml")
      .sort((left, right) => (left.path < right.path ? -1 : left.path > right.path ? 1 : 0));
    for (const file of sortedFiles) {
      zip.addFile(`${skill.id}/${file.path}`, Buffer.from(file.content, "base64"));
    }
  }
  return { language, instanceUrl, zip };
}

export function finalizePlatformSkillBundle(
  prepared: PreparedPlatformSkillBundle,
  apiKey?: string,
): { filename: string; bytes: Buffer } {
  prepared.zip.addFile(
    "application.yml",
    Buffer.from(bundleApplicationYml(prepared.language, prepared.instanceUrl, apiKey), "utf8"),
  );
  return {
    filename: `ontoplato-skills-${prepared.language}.zip`,
    bytes: prepared.zip.toBuffer(),
  };
}

export async function platformSkillBundle(
  language: PlatformSkillLanguage,
  options?: { location?: PlatformSkillRequestLocation; apiKey?: string },
): Promise<{ filename: string; bytes: Buffer }> {
  const prepared = await preparePlatformSkillBundle(language, options?.location);
  return finalizePlatformSkillBundle(prepared, options?.apiKey);
}

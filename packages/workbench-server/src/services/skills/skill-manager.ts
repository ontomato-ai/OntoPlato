import AdmZip from "adm-zip";
import {
  DOMAIN_SKILL_MAX_PACKAGE_BYTES,
  domainSkillDefinitionSchema,
  type AnalysisAgentSkillReference,
  type DomainSkillFile,
  type SkillCatalog,
  type SkillDeleteResult,
  type SkillFile,
  type SkillInfo,
} from "@ontomato/contracts/skills";
import {
  skillFileBase64ByteLength,
  type OntoplatoSkillConfig,
} from "@ontomato/contracts/agent-runtime-skills";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { skillWriteRestriction, type SkillEntry } from "../../core/skills/types";
import { decodeSkillPackageText, parseSkillPackage } from "../../core/skills/package";
import {
  DEFAULT_ONTOPLATO_SKILL_CONFIG,
  extractSkillHeading,
  InvalidSkillPackageError,
  normalizeSkillPackagePath,
  ONTOPLATO_SKILL_CONFIG_FILE,
  parseOntoplatoConfig,
  parseSkillMarkdown,
} from "../../core/skills/manifest";
import { assertManagement } from "../../identity/management";
import {
  deleteStoredProduct,
  parseProductStorageConflict,
  upsertStoredProduct,
} from "../../infrastructure/product-storage-client";
import { HttpError } from "../../utils/errors";
import { withDomainSkills } from "./operations";
import { tForLocale as skillOperationText } from "../../i18n";
import { readSkillView, type SkillView } from "./view";
import {
  AgentSkillReferenceCleanupError,
  listAnalysisAgentSkillReferences,
  removeAnalysisAgentSkillReferences,
} from "../assistant/skill-references";

interface ReferenceAccess {
  credentials: AssistantCredentials;
  readableAgentIds(ids: readonly string[]): Promise<ReadonlySet<string>>;
}

async function readableReferences(references: readonly AnalysisAgentSkillReference[], access: ReferenceAccess) {
  const readable = await access.readableAgentIds(references.map(({ id }) => id));
  return references.filter(({ id }) => readable.has(id));
}

/** The restriction is null only for a domain skill stored in Java unified storage. */
function requireWritable(skill: SkillEntry) {
  const restriction = skillWriteRestriction(skill);
  if (restriction?.kind === "public") throw new HttpError(403, "Public skills are read-only", "PUBLIC_SKILL_READ_ONLY");
  if (restriction?.kind === "provider")
    throw new HttpError(403, `Skill ${skill.skill.name} is provided by ${restriction.providerName}; change it at its provider`,
      "SKILL_PROVIDER_READ_ONLY", { providerId: restriction.providerId, providerName: restriction.providerName });
  if (skill.source.kind !== "domain") throw new Error(`Skill ${skill.skill.name} is not a writable domain skill`);
  return skill.source;
}

/** Preview result for one file inside a skill package: strict UTF-8 text or binary download-only metadata. */
export type SkillFilePreview =
  | { binary: false; content: string; size: number }
  | { binary: true; content: null; size: number };

const previewUtf8Decoder = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });

function tryDecodeSkillPreviewText(bytes: Buffer): string | null {
  if (bytes.includes(0)) return null;
  try {
    return previewUtf8Decoder.decode(bytes);
  } catch {
    return null;
  }
}

/** Validate and extract the single standard skill package (raw bytes encoded as Base64) from an uploaded ZIP archive. */
function openSkillZip(bytes: Buffer) {
  let zip: AdmZip;
  try { zip = new AdmZip(bytes); }
  catch { throw new InvalidSkillPackageError("Cannot read skill ZIP"); }
  const allEntries = zip.getEntries();
  for (const entry of allEntries) {
    if (!normalizeSkillPackagePath(entry.entryName.replace(/\/$/, "")) ||
        ((entry.attr >>> 16) & 0o170000) === 0o120000)
      throw new InvalidSkillPackageError(`Invalid skill ZIP path: ${entry.entryName}`);
  }
  const entries = allEntries.filter((entry) => !entry.isDirectory);
  const roots = entries.filter((entry) => /^(?:[^/]+\/)?SKILL\.md$/.test(entry.entryName));
  if (roots.length !== 1) throw new InvalidSkillPackageError("ZIP must contain one standard skill package");
  const prefix = roots[0]!.entryName.slice(0, -"SKILL.md".length);

  const paths = new Set<string>();
  const files: DomainSkillFile[] = [];
  let totalBytes = 0;
  for (const entry of entries) {
    if (!entry.entryName.startsWith(prefix)) throw new InvalidSkillPackageError("Files outside the skill directory");
    const relative = normalizeSkillPackagePath(entry.entryName.slice(prefix.length));
    if (!relative || paths.has(relative) || ((entry.attr >>> 16) & 0o170000) === 0o120000)
      throw new InvalidSkillPackageError(`Invalid or repeated skill file: ${entry.entryName}`);
    paths.add(relative);
    if (entry.header.size > DOMAIN_SKILL_MAX_PACKAGE_BYTES - totalBytes) {
      throw new InvalidSkillPackageError(`Domain skill package exceeds maximum size of ${DOMAIN_SKILL_MAX_PACKAGE_BYTES} bytes`);
    }
    const raw = entry.getData();
    totalBytes += raw.byteLength;
    if (totalBytes > DOMAIN_SKILL_MAX_PACKAGE_BYTES) {
      throw new InvalidSkillPackageError(`Domain skill package exceeds maximum size of ${DOMAIN_SKILL_MAX_PACKAGE_BYTES} bytes`);
    }
    files.push({ path: relative, content: raw.toString("base64") });
  }
  files.sort((left, right) => (left.path < right.path ? -1 : left.path > right.path ? 1 : 0));

  const validatedDef = domainSkillDefinitionSchema.safeParse({ files });
  if (!validatedDef.success) {
    throw new InvalidSkillPackageError(validatedDef.error.issues[0]?.message ?? "Invalid domain skill package");
  }

  const skillMd = files.find(file => file.path === "SKILL.md")!;
  const parsed = parseSkillMarkdown(decodeSkillPackageText(skillMd.content, "SKILL.md"));
  if (!parsed) throw new InvalidSkillPackageError("Standard SKILL.md frontmatter is required");
  const id = parsed.manifest.name;
  const displayTitle = extractSkillHeading(parsed.content);
  const configFile = files.find(file => file.path === ONTOPLATO_SKILL_CONFIG_FILE);
  let config: OntoplatoSkillConfig = DEFAULT_ONTOPLATO_SKILL_CONFIG;
  if (configFile) {
    config = parseOntoplatoConfig(decodeSkillPackageText(configFile.content, ONTOPLATO_SKILL_CONFIG_FILE));
    if (config.selectionScope === "system-only") {
      throw new InvalidSkillPackageError("Domain skill packages cannot declare selectionScope: system-only");
    }
  }
  return { id, manifest: parsed.manifest, displayTitle, config, files: validatedDef.data.files };
}

class SkillManager {
  describeSkill(skill: SkillEntry, _locale?: string): SkillInfo {
    const isPublic = skillWriteRestriction(skill)?.kind === "public";
    return {
      id: skill.skill.name,
      skill: skill.skill,
      isPublic,
      ...(skill.source.kind === "public" ? { path: skill.source.path } : {}),
      writeRestriction: skillWriteRestriction(skill),
      title: skill.displayTitle ?? skill.skill.name,
      description: skill.manifest.description,
    };
  }
  describeSkills(entries: readonly SkillEntry[], _locale?: string): SkillInfo[] {
    return entries.map((entry) => this.describeSkill(entry));
  }
  async getAllSkills(domainId: string, credentials: AssistantCredentials): Promise<SkillCatalog> {
    await assertManagement(workbenchManagement.skillLibraryRead, { domainId }, credentials);
    return this.describeLibrary(await readSkillView(domainId, credentials), credentials.locale);
  }
  describeLibrary({ registry }: SkillView, locale?: string): SkillCatalog {
    return { skills: this.describeSkills(registry.getSkills(), locale) };
  }
  async countSkills(domainId: string, credentials: AssistantCredentials): Promise<number> {
    await assertManagement(workbenchManagement.skillLibraryRead, { domainId }, credentials);
    return (await readSkillView(domainId, credentials)).registry.getSkills().length;
  }
  async getSkillInfo(domainId: string, id: string, credentials: AssistantCredentials) {
    return this.describeSkill(await this.requireReadableSkill(domainId, id, credentials), credentials.locale);
  }
  async requireReadableSkill(domainId: string, id: string, credentials: AssistantCredentials) {
    await assertManagement(workbenchManagement.skillLibraryRead, { domainId }, credentials);
    const view = await readSkillView(domainId, credentials);
    return view.requireSkillById(id);
  }
  async requireSkillResource(domainId: string, id: string, credentials: AssistantCredentials) {
    const view = await readSkillView(domainId, credentials);
    const skill = view.requireSkillById(id);
    // Saved outputs still fetch public and provider resources through their source's admission rules.
    if (skill.source.kind === "domain") {
      await assertManagement(workbenchManagement.skillLibraryRead, { domainId }, credentials);
    }
    return skill;
  }
  async searchSkills(domainId: string, query: string, credentials: AssistantCredentials): Promise<SkillCatalog> {
    const needle = query.trim().toLowerCase();
    if (!needle) {
      await assertManagement(workbenchManagement.skillLibraryRead, { domainId }, credentials);
      return { skills: [] };
    }
    const catalogue = await this.getAllSkills(domainId, credentials);
    return this.searchLibrary(catalogue, needle);
  }
  searchLibrary(catalogue: SkillCatalog, query: string): SkillCatalog {
    const needle = query.trim().toLowerCase();
    return { ...catalogue, skills: catalogue.skills.filter(skill =>
      [skill.id, skill.title, skill.description].some(value => value.toLowerCase().includes(needle))) };
  }
  async getSkillReferences(domainId: string, id: string, access: ReferenceAccess) {
    const skill = await this.requireReadableSkill(domainId, id, access.credentials);
    const references = await listAnalysisAgentSkillReferences(domainId, skill.skill);
    return readableReferences(references, access);
  }
  private async requireSkillForChange(domainId: string, id: string, credentials: AssistantCredentials) {
    await assertManagement(workbenchManagement.skillLibraryChange, { domainId }, credentials);
    const view = await readSkillView(domainId, credentials);
    return view.requireSkillById(id);
  }
  async getDeleteSkillRestriction(domainId: string, id: string, credentials: AssistantCredentials) {
    return skillWriteRestriction(await this.requireSkillForChange(domainId, id, credentials));
  }
  async getDeleteSkillRestrictions(domainId: string, ids: readonly string[], credentials: AssistantCredentials) {
    await assertManagement(workbenchManagement.skillLibraryChange, { domainId }, credentials);
    const view = await readSkillView(domainId, credentials);
    return new Map(ids.map(id => {
      try {
        return [id, skillWriteRestriction(view.requireSkillById(id))] as const;
      } catch (error) {
        if (error instanceof HttpError && error.code === "SKILL_NOT_FOUND") return [id, null] as const;
        throw error;
      }
    }));
  }
  async getDeleteSkillReferences(domainId: string, id: string, access: ReferenceAccess) {
    const skill = await this.requireSkillForChange(domainId, id, access.credentials);
    if (skillWriteRestriction(skill)) return null;
    const references = await listAnalysisAgentSkillReferences(domainId, skill.skill);
    return readableReferences(references, access);
  }
  async deleteSkill(domainId: string, id: string, access: ReferenceAccess): Promise<SkillDeleteResult> {
    return withDomainSkills(domainId, async () => {
      const skill = await this.requireSkillForChange(domainId, id, access.credentials);
      requireWritable(skill);
      const references = await listAnalysisAgentSkillReferences(domainId, skill.skill);
      const affectedAgents = await readableReferences(references, access);

      try {
        await removeAnalysisAgentSkillReferences(domainId, id);
      } catch (error) {
        if (error instanceof AgentSkillReferenceCleanupError) {
          const locale = access.credentials.locale ?? "en";
          const message = error.cleanedAgents.length > 0
            ? skillOperationText(locale, "panels.skill.deleteAgentCleanupPartialFailed", {
                skill: id,
                cleanedAgents: new Intl.ListFormat(locale, { type: "conjunction" }).format(
                  error.cleanedAgents.map(agent => agent.name),
                ),
                failedAgent: error.failedAgent.name,
                reason: error.reason,
              })
            : skillOperationText(locale, "panels.skill.deleteAgentCleanupFailed", {
                skill: id,
                failedAgent: error.failedAgent.name,
                reason: error.reason,
              });
          throw new HttpError(409, message, "SKILL_AGENT_CLEANUP_FAILED", {
            skillId: id,
            cleanedAgents: error.cleanedAgents,
            failedAgent: error.failedAgent,
            reason: error.reason,
          });
        }
        throw error;
      }

      try {
        await deleteStoredProduct({
          domainId,
          kind: "SKILL",
          id,
        });
      } catch (error) {
        const conflict = parseProductStorageConflict(error);
        if (conflict?.kind === "OBJECT_NOT_FOUND") {
          throw new HttpError(404, "Skill not found", "SKILL_NOT_FOUND");
        }
        if (conflict?.kind === "OBJECT_IN_USE") {
          throw new HttpError(409, conflict.error.message, "OBJECT_IN_USE", {
            agents: conflict.error.usedBy.agents,
          });
        }
        throw error;
      }

      return { affectedAgents, cleanedAgentCount: affectedAgents.length };
    });
  }

  /** The package's files, relative to its root, with exact decoded raw byte sizes. */
  async listSkillFiles(domainId: string, id: string, credentials: AssistantCredentials): Promise<SkillFile[]> {
    return this.listFilesFromEntry(await this.requireReadableSkill(domainId, id, credentials));
  }
  async listFilesFromEntry(skill: SkillEntry): Promise<SkillFile[]> {
    return (await skill.provide()).files.map((file) => ({
      path: file.path,
      size: skillFileBase64ByteLength(file.content) ?? 0,
    }))
      .sort((a, b) => (a.path < b.path ? -1 : 1));
  }
  /** Exact raw bytes of one file inside the package. */
  async readSkillFileBytes(domainId: string, id: string, requestedPath: string, credentials: AssistantCredentials): Promise<Buffer> {
    return this.readFileBytesFromEntry(await this.requireReadableSkill(domainId, id, credentials), requestedPath);
  }
  async readFileBytesFromEntry(skill: SkillEntry, requestedPath: string): Promise<Buffer> {
    const relative = normalizeSkillPackagePath(requestedPath);
    if (!relative) throw new HttpError(400, `Invalid skill file path: ${requestedPath}`, "INVALID_SKILL_FILE_PATH");
    const encoded = (await skill.provide()).files.find((file) => file.path === relative)?.content;
    if (encoded === undefined) throw new HttpError(404, `Skill file not found: ${relative}`, "SKILL_FILE_NOT_FOUND");
    return Buffer.from(encoded, "base64");
  }
  /** Preview one file inside the package: decodes strict UTF-8 text or marks binary without erroring. */
  async previewSkillFile(domainId: string, id: string, requestedPath: string, credentials: AssistantCredentials): Promise<SkillFilePreview> {
    return this.previewFileFromEntry(await this.requireReadableSkill(domainId, id, credentials), requestedPath);
  }
  async previewFileFromEntry(skill: SkillEntry, requestedPath: string): Promise<SkillFilePreview> {
    const raw = await this.readFileBytesFromEntry(skill, requestedPath);
    const decoded = tryDecodeSkillPreviewText(raw);
    if (decoded === null) {
      return { binary: true, content: null, size: raw.byteLength };
    }
    return { binary: false, content: decoded, size: raw.byteLength };
  }
  async exportSkill(domainId: string, id: string, credentials: AssistantCredentials): Promise<Buffer> {
    const skill = await this.requireReadableSkill(domainId, id, credentials);
    const zip = new AdmZip();
    for (const file of (await skill.provide()).files) zip.addFile(file.path, Buffer.from(file.content, "base64"));
    return zip.toBuffer();
  }
  /** Inspect the replacement for a confirmed overwrite. */
  async inspectImport(domainId: string, bytes: Buffer, credentials: AssistantCredentials, overwrite: boolean) {
    await assertManagement(workbenchManagement.skillLibraryChange, { domainId }, credentials);
    if (!overwrite) return null;
    const { id } = openSkillZip(bytes);
    const existing = (await readSkillView(domainId, credentials)).registry.getSkillById(id);
    if (!existing) return null;
    requireWritable(existing);
    return this.describeSkill(existing, credentials.locale);
  }
  async importSkill(
    domainId: string,
    bytes: Buffer,
    credentials: AssistantCredentials,
    overwrite = false,
    ownerId?: string | null,
  ) {
    return withDomainSkills(domainId, async () => {
      await assertManagement(workbenchManagement.skillLibraryChange, { domainId }, credentials);
      const { id, manifest, displayTitle, config, files } = openSkillZip(bytes);
      const { registry } = await readSkillView(domainId, credentials);
      const existing = registry.getSkillById(id);
      if (!existing && registry.hasRegisteredName(id))
        throw new HttpError(409, "This skill name is unavailable", "SKILL_NAME_UNAVAILABLE");
      let expectedRevision = 0;
      if (existing) {
        const source = requireWritable(existing);
        if (!overwrite) throw new HttpError(409, `Skill already exists: ${id}`, "SKILL_EXISTS", { skillId: id }, { params: { skillId: id } });
        expectedRevision = source.revision;
      }

      const skill = { namespace: { kind: "domain" as const, domainId }, name: id };
      parseSkillPackage(files, skill);

      let recordRevision: number;
      try {
        const { record } = await upsertStoredProduct({
          domainId,
          kind: "SKILL",
          id,
          ownerId: ownerId ?? null,
          name: displayTitle ?? id,
          status: "ACTIVE",
          expectedRevision,
          definition: { files },
          references: [],
        });
        recordRevision = record.revision;
      } catch (error) {
        const conflict = parseProductStorageConflict(error);
        if (conflict?.kind === "REVISION_CONFLICT") {
          if (!overwrite) throw new HttpError(409, `Skill already exists: ${id}`, "SKILL_EXISTS", { skillId: id }, { params: { skillId: id } });
          throw new HttpError(409, "Skill changed concurrently; retry import", "SKILL_CONFLICT");
        }
        throw error;
      }

      return this.describeSkill({
        skill,
        manifest,
        ...(displayTitle ? { displayTitle } : {}),
        config,
        source: { kind: "domain", revision: recordRevision },
        provide: () => Promise.resolve(parseSkillPackage(files, skill)),
      });
    });
  }
}
export const skillManager = new SkillManager();

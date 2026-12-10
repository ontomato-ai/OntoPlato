import { platformSkillRef, runtimeSkillKey, type RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import type { StoredProductRecord } from "@ontomato/contracts/java-product-storage";
import { domainSkillDefinitionSchema } from "@ontomato/contracts/skills";
import { resolveSkillsRootForLocale, skillsRoot } from "../../../content/layout";
import { SkillScanner } from "../discovery/scanner";
import {
  DEFAULT_ONTOPLATO_SKILL_CONFIG,
  extractSkillHeading,
  InvalidSkillPackageError,
  ONTOPLATO_SKILL_CONFIG_FILE,
  parseOntoplatoConfig,
  parseSkillMarkdown,
} from "../manifest";
import { parseSkillPackage, readSkillPackage } from "../package";
import type { SkillEntry, SkillMeta } from "../types";
import { getDomainSkillStoragePort, type DomainSkillStoragePort } from "./storage-port";

export type { DomainSkillStoragePort } from "./storage-port";

export function skillSourceLabel(source: SkillEntry["source"]): string {
  if (source.kind === "public") return `public skill ${source.path}`;
  return `domain skill revision ${source.revision}`;
}

export class SkillRegistryManager {
  private skills: SkillEntry[] = [];
  private names = new Set<string>();
  readonly failedManifests = new Map<string, never>();
  constructor(
    private readonly publicScanner: SkillScanner,
    private readonly domainId: string,
    private readonly storage: DomainSkillStoragePort,
  ) {}

  private publicEntry(meta: SkillMeta): SkillEntry {
    const skill: RuntimeSkillRef = platformSkillRef(meta.id);
    const source = { kind: "public" as const, path: meta.path };
    return {
      skill,
      manifest: meta.manifest,
      ...(meta.displayTitle ? { displayTitle: meta.displayTitle } : {}),
      config: meta.config,
      source,
      ...(meta.config.selectionScope === "system-only" ? { selectionRestricted: true } : {}),
      provide: () => readSkillPackage(source.path, skill),
    };
  }

  private domainEntry(record: StoredProductRecord): SkillEntry {
    const { files } = domainSkillDefinitionSchema.parse(record.definition);
    const skillMd = files.find(file => file.path === "SKILL.md")!;
    const parsed = parseSkillMarkdown(skillMd.content);
    if (!parsed || parsed.manifest.name !== record.id) {
      throw new InvalidSkillPackageError(`Stored domain skill '${record.id}' has mismatched or invalid SKILL.md`);
    }
    const displayTitle = extractSkillHeading(parsed.content);
    const configFile = files.find(file => file.path === ONTOPLATO_SKILL_CONFIG_FILE);
    const config = configFile ? parseOntoplatoConfig(configFile.content) : DEFAULT_ONTOPLATO_SKILL_CONFIG;
    const skill: RuntimeSkillRef = { namespace: { kind: "domain", domainId: this.domainId }, name: record.id };
    return {
      skill,
      manifest: parsed.manifest,
      ...(displayTitle ? { displayTitle } : {}),
      config,
      source: { kind: "domain", revision: record.revision },
      ...(config.selectionScope === "system-only" ? { selectionRestricted: true } : {}),
      provide: () => Promise.resolve(parseSkillPackage(files, skill)),
    };
  }

  async initialize(additionalEntries: readonly SkillEntry[] = []) {
    const [publicMetas, domainIds] = await Promise.all([
      this.publicScanner.scan(),
      this.storage.listDomainSkillIds(this.domainId),
    ]);
    const domainRecords = domainIds.length > 0
      ? await this.storage.getDomainSkills(this.domainId, domainIds)
      : new Map<string, StoredProductRecord>();
    const domainEntries = domainIds
      .map(id => domainRecords.get(id))
      .filter((record): record is StoredProductRecord => record !== undefined)
      .map(record => this.domainEntry(record));

    const entries = [
      ...additionalEntries,
      ...publicMetas.map(meta => this.publicEntry(meta)),
      ...domainEntries,
    ];
    this.names = new Set(entries.map(entry => entry.skill.name));
    const keys = new Set<string>();
    this.skills = entries.filter(entry => {
      const key = runtimeSkillKey(entry.skill);
      if (keys.has(key)) return false;
      keys.add(key);
      return true;
    });
  }

  getSkills() { return this.skills; }
  hasRegisteredName(id: string) { return this.names.has(id); }
  getSkillById(id: string) { return this.skills.find((entry) => entry.skill.name === id) ?? null; }
  getSkillByRef(ref: RuntimeSkillRef) {
    const key = runtimeSkillKey(ref);
    return this.skills.find((entry) => runtimeSkillKey(entry.skill) === key) ?? null;
  }
}

export class DomainSkillRegistryManager {
  constructor(
    private readonly configuredSkillsRoot?: string,
    private readonly configuredStorage?: DomainSkillStoragePort,
  ) {}

  private resolveStorage(): DomainSkillStoragePort {
    return this.configuredStorage ?? getDomainSkillStoragePort();
  }

  private resolvePublicRoot(locale?: string): string {
    return resolveSkillsRootForLocale(this.configuredSkillsRoot ?? skillsRoot(), locale);
  }

  async registeredDomainSkillIds(domainId: string, ids: readonly string[]): Promise<string[]> {
    if (!ids.length) return [];
    return this.resolveStorage().getRegisteredDomainSkillIds(domainId, ids);
  }

  async publicSkills(locale?: string) {
    return new SkillScanner(this.resolvePublicRoot(locale), true).scan();
  }

  async forDomain(domainId: string, locale?: string) {
    const scanner = new SkillScanner(this.resolvePublicRoot(locale), true);
    const registry = new SkillRegistryManager(scanner, domainId, this.resolveStorage());
    await registry.initialize();
    return registry;
  }
}
export const skillRegistryManager = new DomainSkillRegistryManager();

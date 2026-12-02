import path from "node:path";
import { platformSkillRef, runtimeSkillKey, type RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { domainSkillsRoot, resolveSkillsRootForLocale, skillsRoot } from "../../../content/layout";
import { SkillScanner } from "../discovery/scanner";
import { readSkillPackage } from "../package";
import type { SkillEntry, SkillMeta } from "../types";

export function skillSourceLabel(source: SkillEntry["source"]): string {
  if (source.kind === "public") return `public skill ${source.path}`;
  return `domain skill ${source.path}`;
}

export class SkillRegistryManager {
  private skills: SkillEntry[] = [];
  private names = new Set<string>();
  readonly failedManifests = new Map<string, never>();
  constructor(private readonly root: string, private readonly publicScanner: SkillScanner, private readonly domainId: string) {}

  private fileEntry(meta: SkillMeta, source: { kind: "public" | "domain"; path: string }): SkillEntry {
    const skill: RuntimeSkillRef = source.kind === "public"
      ? platformSkillRef(meta.id)
      : { namespace: { kind: "domain", domainId: this.domainId }, name: meta.id };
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

  async initialize(additionalEntries: readonly SkillEntry[] = []) {
    const entries = [
      ...additionalEntries,
      ...(await this.publicScanner.scan()).map((meta) => this.fileEntry(meta, { kind: "public", path: meta.path })),
      ...(await new SkillScanner(this.root).scan()).map((meta) => this.fileEntry(meta, { kind: "domain", path: meta.path })),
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
    private readonly configuredDomainsRoot?: string,
  ) {}

  private resolvePublicRoot(locale?: string): string {
    return resolveSkillsRootForLocale(this.configuredSkillsRoot ?? skillsRoot(), locale);
  }

  private resolveDomainsRoot(): string {
    return this.configuredDomainsRoot ?? domainSkillsRoot();
  }

  getDomainSkillsRoot(domainId: string) {
    if (!domainId.trim()) throw new Error("domainId is required");
    return path.join(this.resolveDomainsRoot(), encodeURIComponent(domainId).replace(/\./g, "%2E"));
  }

  async registeredDomainSkillIds(domainId: string, ids: readonly string[]): Promise<string[]> {
    const requested = new Set(ids);
    return (await new SkillScanner(this.getDomainSkillsRoot(domainId)).scan())
      .map(skill => skill.id).filter(id => requested.has(id));
  }

  async publicSkills(locale?: string) {
    return new SkillScanner(this.resolvePublicRoot(locale), true).scan();
  }

  async forDomain(domainId: string, locale?: string) {
    const scanner = new SkillScanner(this.resolvePublicRoot(locale), true);
    const registry = new SkillRegistryManager(this.getDomainSkillsRoot(domainId), scanner, domainId);
    await registry.initialize();
    return registry;
  }
}
export const skillRegistryManager = new DomainSkillRegistryManager();

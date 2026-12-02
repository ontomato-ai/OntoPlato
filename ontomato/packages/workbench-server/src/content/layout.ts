import fs from "node:fs";
import path from "node:path";
import { resolveLocale } from "../i18n";
import { workbenchServerResourceRoot } from "./resources";

/** One default resource: `from` is the read-only source (file or directory) and `to` the path relative to the target root. */
export interface ResourceCopy {
  from: string;
  to: string;
}

/**
 * Installed by the app before startup according to its own location. Read-only default resources each have an explicit source;
 * runtime data is written only beneath the product runtime root the app provides.
 */
export interface ContentLayout {
  /** Product runtime root: runtime data under its data/, production web pages under its dist/web. */
  runtimeRoot: string;
  /** Default prompts, synced into data/prompts. */
  prompts: readonly ResourceCopy[];
  /** Built-in platform skill packages (either `<root>/{zh,en}/<id>/` or a flat test directory). */
  skillsRoot?: string;
  /** Bundled operations knowledge, read directly in both the workbench and diagnostics. */
  knowledgeRoot: string;
  /** Default resources copied into runtime data/. */
  runtimeResources: readonly ResourceCopy[];
}

function hasDirectory(dir: string): boolean {
  return Boolean(fs.statSync(dir, { throwIfNoEntry: false })?.isDirectory());
}

function effectiveLocale(locale?: string): string {
  try {
    return resolveLocale(locale);
  } catch {
    return locale?.trim() || "en";
  }
}

/**
 * Resolve the platform skills root in order:
 * 1. `ONTOMATO_SKILLS_DIR` environment variable override
 * 2. `<runtimeRoot>/skills` (container image layout `/app/skills`)
 * 3. `<runtimeRoot>/../skills` (monorepo root `skills/`)
 * 4. `<workbenchServerResourceRoot>/../../../skills` (monorepo root when `runtimeRoot` is isolated)
 * 5. fallback `<runtimeRoot>/skills`
 */
export function resolveDefaultSkillsRoot(runtimeRoot: string): string {
  const configured = process.env.ONTOMATO_SKILLS_DIR?.trim();
  if (configured) return path.resolve(configured);
  const bundled = path.join(runtimeRoot, "skills");
  if (fs.existsSync(bundled)) return bundled;
  const monorepo = path.resolve(runtimeRoot, "..", "skills");
  if (fs.existsSync(monorepo)) return monorepo;
  const packageMonorepo = path.resolve(workbenchServerResourceRoot, "../../../skills");
  if (fs.existsSync(packageMonorepo)) return packageMonorepo;
  return bundled;
}

/**
 * Pick the localized skill directory (`zh/` or `en/`) when present; otherwise treat `root`
 * as a flat directory (for example, isolated test fixtures).
 */
export function resolveSkillsRootForLocale(root: string, locale?: string): string {
  const zhDir = path.join(root, "zh");
  const enDir = path.join(root, "en");
  const hasZh = hasDirectory(zhDir);
  const hasEn = hasDirectory(enDir);
  if (!hasZh && !hasEn) return root;
  const preferred = effectiveLocale(locale).toLowerCase().startsWith("zh") ? "zh" : "en";
  if (preferred === "zh" && hasZh) return zhDir;
  if (preferred === "en" && hasEn) return enDir;
  return hasEn ? enDir : zhDir;
}

let layout: ContentLayout | null = null;

export function installContentLayout(next: ContentLayout): void {
  layout = next;
}

function installedLayout(): ContentLayout {
  if (!layout) throw new Error("Workbench content layout is not installed");
  return layout;
}

export function runtimeRoot(): string {
  return installedLayout().runtimeRoot;
}

export function runtimeDataDir(...segments: string[]): string {
  return path.join(installedLayout().runtimeRoot, "data", ...segments);
}

/** Where each domain's own skill packages live, one directory per domain. */
export function domainSkillsRoot(): string {
  return runtimeDataDir("domain-skills");
}

export function bundledAppsSdkDir(...segments: string[]): string {
  return path.join(runtimeRoot(), "dist", "apps-sdk", ...segments);
}

export function webDistDir(): string {
  return path.join(installedLayout().runtimeRoot, "dist", "web");
}

export function promptSources(): readonly ResourceCopy[] {
  return installedLayout().prompts;
}

export function skillsRoot(): string {
  const current = installedLayout();
  return current.skillsRoot ?? resolveDefaultSkillsRoot(current.runtimeRoot);
}

export function skillsRootForLocale(locale?: string): string {
  return resolveSkillsRootForLocale(skillsRoot(), locale);
}

export function runtimeResourceSources(): readonly ResourceCopy[] {
  return installedLayout().runtimeResources;
}

export function echartDir(): string {
  return runtimeDataDir("echart");
}

export function knowledgeDir(): string {
  return installedLayout().knowledgeRoot;
}

export function diagnosisSkillsDir(): string {
  return runtimeDataDir("skills");
}

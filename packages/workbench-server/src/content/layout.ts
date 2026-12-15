import fs from "node:fs";
import path from "node:path";
import { resolveLocale } from "../i18n";
import { workbenchServerResourceRoot } from "./resources";

/** One default resource: `from` is the read-only source (file or directory) and `to` the path relative to the target root. */
export interface ResourceCopy {
  from: string;
  to: string;
}

/** Optional path overrides used by tests to isolate filesystem I/O from the repository root. */
export interface ContentPathOverrides {
  runtimeRoot?: string;
  prompts?: readonly ResourceCopy[];
  skillsRoot?: string;
  knowledgeRoot?: string;
  runtimeResources?: readonly ResourceCopy[];
}

const defaultRuntimeRoot = path.resolve(workbenchServerResourceRoot, "../..");
const defaultPrompts: readonly ResourceCopy[] = [
  { from: path.join(workbenchServerResourceRoot, "prompts"), to: "." },
];
const defaultKnowledgeRoot = path.join(workbenchServerResourceRoot, "data", "knowledge");
const defaultRuntimeResources: readonly ResourceCopy[] = [
  { from: path.join(workbenchServerResourceRoot, "data", "echart", "echarts.min.js"), to: "echart/echarts.min.js" },
];

function hasDirectory(dir: string): boolean {
  return Boolean(fs.statSync(dir, { throwIfNoEntry: false })?.isDirectory());
}

function effectiveLocale(locale?: string): string {
  return resolveLocale(locale);
}

/**
 * Resolve the platform skills root in order:
 * 1. `ONTOMATO_SKILLS_DIR` environment variable override
 * 2. `<runtimeRoot>/skills` (container image layout `/app/skills` or repository root `skills/`)
 * 3. `<workbenchServerResourceRoot>/../../skills` (repository root when `runtimeRoot` is isolated)
 * 4. fallback `<runtimeRoot>/skills`
 */
export function resolveDefaultSkillsRoot(root: string): string {
  const configured = process.env.ONTOMATO_SKILLS_DIR?.trim();
  if (configured) return path.resolve(configured);
  const bundled = path.join(root, "skills");
  if (fs.existsSync(bundled)) return bundled;
  const packageMonorepo = path.resolve(workbenchServerResourceRoot, "../../skills");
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

/** Return the exact localized skill directory (`<root>/<language>`) when present, or `null` if unavailable. */
export function resolveExactSkillsRootForLanguage(root: string, language: "zh" | "en"): string | null {
  const dir = path.join(root, language);
  return hasDirectory(dir) ? dir : null;
}

let overrides: ContentPathOverrides | null = null;

export function overrideContentPaths(next: ContentPathOverrides | null): void {
  overrides = next;
}

export function runtimeRoot(): string {
  return overrides?.runtimeRoot ?? defaultRuntimeRoot;
}

export function runtimeDataDir(...segments: string[]): string {
  return path.join(runtimeRoot(), "data", ...segments);
}

/** Where each domain's own skill packages live, one directory per domain. */
export function domainSkillsRoot(): string {
  return runtimeDataDir("domain-skills");
}

export function bundledAppsSdkDir(...segments: string[]): string {
  return path.join(runtimeRoot(), "dist", "apps-sdk", ...segments);
}

export function webDistDir(): string {
  return path.join(runtimeRoot(), "dist", "web");
}

export function promptSources(): readonly ResourceCopy[] {
  return overrides?.prompts ?? defaultPrompts;
}

export function skillsRoot(): string {
  return overrides?.skillsRoot ?? resolveDefaultSkillsRoot(runtimeRoot());
}

export function skillsRootForLocale(locale?: string): string {
  return resolveSkillsRootForLocale(skillsRoot(), locale);
}

export function runtimeResourceSources(): readonly ResourceCopy[] {
  return overrides?.runtimeResources ?? defaultRuntimeResources;
}

export function echartDir(): string {
  return runtimeDataDir("echart");
}

export function knowledgeDir(): string {
  return overrides?.knowledgeRoot ?? defaultKnowledgeRoot;
}

export function diagnosisSkillsDir(): string {
  return runtimeDataDir("skills");
}

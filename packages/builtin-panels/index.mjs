import { existsSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

export const BUILTIN_PANELS_ROOT = dirname(fileURLToPath(import.meta.url));

export const BUILTIN_PANEL_DOMAINS = Object.freeze([
  "ontology",
  "governance",
  "settings",
  "ops",
  "workspace",
  "agents",
  "schedules",
]);

/** Enumerate every built-in panel directory under a builtin-panels root (default: this package). */
export function listBuiltinPanels(root = BUILTIN_PANELS_ROOT) {
  const panels = [];
  if (!existsSync(root)) return panels;
  for (const domain of readdirSync(root, { withFileTypes: true })) {
    if (!domain.isDirectory() || domain.name === "node_modules" || domain.name.startsWith(".")) continue;
    const domainDir = join(root, domain.name);
    for (const entry of readdirSync(domainDir, { withFileTypes: true })) {
      if (!entry.isDirectory()) continue;
      const dir = join(domainDir, entry.name);
      panels.push({
        domain: domain.name,
        name: entry.name,
        relative: `${domain.name}/${entry.name}`,
        dir,
      });
    }
  }
  return panels.sort((a, b) => a.relative.localeCompare(b.relative));
}

let cachedByName = null;

function indexByName() {
  if (cachedByName) return cachedByName;
  const map = new Map();
  for (const entry of listBuiltinPanels()) {
    if (map.has(entry.name)) {
      throw new Error(
        `Duplicate built-in panel directory name '${entry.name}': ${map.get(entry.name).relative} and ${entry.relative}`,
      );
    }
    map.set(entry.name, entry);
  }
  cachedByName = map;
  return map;
}

/** Resolve the absolute directory path of a built-in panel by folder name (or "domain/name"). */
export function builtinPanelDir(name) {
  if (name.includes("/")) {
    const dir = join(BUILTIN_PANELS_ROOT, name);
    if (!existsSync(join(dir, "panel.json"))) {
      throw new Error(`Built-in panel not found: ${name}`);
    }
    return dir;
  }
  const entry = indexByName().get(name);
  if (!entry) throw new Error(`Built-in panel not found: ${name}`);
  return entry.dir;
}

/** Resolve an absolute file path inside a built-in panel directory. */
export function builtinPanelFile(name, file) {
  return join(builtinPanelDir(name), file);
}

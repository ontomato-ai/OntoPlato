import { existsSync } from "node:fs";
import { readdir } from "node:fs/promises";
import type { HarnessPlugin } from "./contract";
import { defaultEngineId, HarnessRegistry } from "./registry";

function isHarnessPlugin(value: unknown): value is HarnessPlugin {
  return typeof value === "object"
    && value !== null
    && typeof (value as HarnessPlugin).id === "string"
    && typeof (value as HarnessPlugin).displayName === "string"
    && typeof (value as HarnessPlugin).installed === "function"
    && typeof (value as HarnessPlugin).open === "function";
}

/** Load every compiled adapter directory under `adapters/<engine>` in a stable order (default engine first). */
export async function loadCompiledHarnesses(
  directory: URL = new URL(".", import.meta.url),
): Promise<HarnessPlugin[]> {
  const entries = (await readdir(directory, { withFileTypes: true }))
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .sort();
  const plugins: HarnessPlugin[] = [];
  for (const name of entries) {
    const entrypoint = new URL(`${name}/index.ts`, directory);
    if (!existsSync(entrypoint)) continue;
    const mod = (await import(entrypoint.href)) as Record<string, unknown>;
    const found = Object.values(mod).filter(isHarnessPlugin);
    if (found.length !== 1) {
      throw new Error(`Adapter ${name} must export exactly one HarnessPlugin (found ${found.length})`);
    }
    plugins.push(found[0]!);
  }
  plugins.sort((a, b) =>
    a.id === defaultEngineId ? -1 : b.id === defaultEngineId ? 1 : a.id.localeCompare(b.id),
  );
  return plugins;
}

/** Probe every compiled adapter once and register only the engines installed in this deployment. */
export async function discoverInstalledHarnesses(
  plugins?: readonly HarnessPlugin[],
): Promise<HarnessRegistry> {
  const candidates = plugins ?? (await loadCompiledHarnesses());
  const checks = await Promise.all(
    candidates.map(async (plugin) => ({ plugin, available: await plugin.installed() })),
  );
  return new HarnessRegistry(checks.filter((entry) => entry.available).map((entry) => entry.plugin));
}

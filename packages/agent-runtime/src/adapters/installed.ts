import { existsSync } from "node:fs";
import { readdir } from "node:fs/promises";
import type { HarnessPlugin } from "./contract";
import { defaultEngineId, HarnessRegistry } from "./registry";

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
    const mod = (await import(entrypoint.href)) as { default?: HarnessPlugin };
    if (!mod.default) {
      throw new Error(`Adapter ${name} must default-export a HarnessPlugin`);
    }
    plugins.push(mod.default);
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
  const installed = checks.filter((entry) => entry.available).map((entry) => entry.plugin);
  if (!installed.some((plugin) => plugin.id === defaultEngineId)) {
    const found = installed.map((plugin) => plugin.id).join(", ") || "none";
    throw new Error(
      `Default execution engine "${defaultEngineId}" is not installed in this deployment (installed: ${found})`,
    );
  }
  return new HarnessRegistry(installed, candidates);
}

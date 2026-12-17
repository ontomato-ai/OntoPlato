import { existsSync } from "node:fs";
import { readdir } from "node:fs/promises";
import type { HarnessPlugin } from "./contract";
import { defaultEngineId, HarnessRegistry } from "./registry";
import { loadExternalHarnesses, type EngineStartupSnapshot } from "../engine-plugins/manager";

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

export interface DiscoverHarnessesOptions {
  readonly plugins?: readonly HarnessPlugin[];
  readonly root?: string;
  readonly arch?: string;
}

/**
 * Probe every compiled adapter once and load confirmed external engine plugins from `<root>/engine-plugins/`.
 * External plugin failures are isolated per plugin and reported via `startupSnapshots` without blocking startup.
 */
export async function discoverHarnessesWithPlugins(
  options: DiscoverHarnessesOptions = {},
): Promise<{
  readonly registry: HarnessRegistry;
  readonly startupSnapshots: ReadonlyMap<string, EngineStartupSnapshot>;
}> {
  const candidates = options.plugins ?? (await loadCompiledHarnesses());
  const checks = await Promise.all(
    candidates.map(async (plugin) => ({ plugin, available: await plugin.installed() })),
  );
  const installedBuiltIns = checks.filter((entry) => entry.available).map((entry) => entry.plugin);
  if (!installedBuiltIns.some((plugin) => plugin.id === defaultEngineId)) {
    const found = installedBuiltIns.map((plugin) => plugin.id).join(", ") || "none";
    throw new Error(
      `Default execution engine "${defaultEngineId}" is not installed in this deployment (installed: ${found})`,
    );
  }

  const builtInIds = new Set(candidates.map((plugin) => plugin.id));
  const external = options.root
    ? await loadExternalHarnesses({
        root: options.root,
        builtInIds,
        arch: options.arch,
      })
    : {
        loadedPlugins: [],
        externalMounts: new Map(),
        startupSnapshots: new Map<string, EngineStartupSnapshot>(),
      };

  const allInstalled = [...installedBuiltIns, ...external.loadedPlugins].sort((a, b) =>
    a.id === defaultEngineId ? -1 : b.id === defaultEngineId ? 1 : a.id.localeCompare(b.id),
  );
  return {
    registry: new HarnessRegistry(allInstalled, candidates, external.externalMounts),
    startupSnapshots: external.startupSnapshots,
  };
}

/** Probe every compiled adapter once and register only the engines installed in this deployment. */
export async function discoverInstalledHarnesses(
  plugins?: readonly HarnessPlugin[],
  options: Omit<DiscoverHarnessesOptions, "plugins"> = {},
): Promise<HarnessRegistry> {
  return (await discoverHarnessesWithPlugins({ plugins, ...options })).registry;
}

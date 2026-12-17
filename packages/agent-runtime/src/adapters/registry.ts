import type { RuntimeEngineCatalog, RuntimeEngineEntry } from "@ontomato/contracts/agent-runtime";
import type { HarnessEngineId, HarnessPlugin } from "./contract";
import { RuntimeError } from "../errors";

export const defaultEngineId = "pi";

export interface HarnessSandboxMount {
  readonly hostDir: string;
  readonly sandboxDir: string;
}

/**
 * Execution engines known to this runtime, by id. Installed engines can run sessions and appear in the catalog;
 * all compiled engines (plus startup-loaded external plugins) remain available through `describe` so startup
 * history backfill can interpret records for engines whose binaries are not installed in this deployment.
 */
export class HarnessRegistry {
  private readonly plugins: ReadonlyMap<HarnessEngineId, HarnessPlugin>;
  private readonly withdrawn = new Set<HarnessEngineId>();
  private readonly compiled: ReadonlyMap<HarnessEngineId, HarnessPlugin>;
  private readonly builtInIds: ReadonlySet<HarnessEngineId>;
  private readonly externalMounts: ReadonlyMap<HarnessEngineId, HarnessSandboxMount>;

  constructor(
    installed: readonly HarnessPlugin[],
    compiled: readonly HarnessPlugin[] = installed,
    externalMounts?: ReadonlyMap<HarnessEngineId, HarnessSandboxMount>,
  ) {
    this.plugins = new Map(installed.map((plugin) => [plugin.id, plugin]));
    this.compiled = new Map([...compiled, ...installed].map((plugin) => [plugin.id, plugin]));
    this.builtInIds = new Set(compiled.map((plugin) => plugin.id));
    this.externalMounts = new Map(externalMounts ?? []);
  }

  /** An uninstalled engine is a configuration error the caller can fix, not a missing session. */
  get(id: HarnessEngineId): HarnessPlugin {
    const plugin = this.withdrawn.has(id) ? undefined : this.plugins.get(id);
    if (!plugin)
      throw new RuntimeError(422, "ENGINE_NOT_REGISTERED", `Execution engine ${id} is not installed in this deployment`);
    return plugin;
  }

  /** Any compiled or startup-loaded engine, used to interpret stored history even when its binary is absent locally. */
  describe(id: HarnessEngineId): HarnessPlugin {
    const plugin = this.compiled.get(id);
    if (!plugin)
      throw new RuntimeError(422, "ENGINE_NOT_REGISTERED", `Execution engine ${id} is not compiled into this runtime`);
    return plugin;
  }

  hasDescriber(id: HarnessEngineId): boolean {
    return this.compiled.has(id);
  }

  builtInEngineIds(): HarnessEngineId[] {
    return [...this.builtInIds].sort((left, right) => left.localeCompare(right));
  }

  /** Read-only sandbox mount for an external engine loaded at this startup, or undefined for built-in engines. */
  sandboxMount(id: HarnessEngineId): HarnessSandboxMount | undefined {
    return this.externalMounts.get(id);
  }

  /** Immediately hide a pending-removal external engine from catalog and new run admission until restart. */
  markPendingRemove(id: HarnessEngineId): boolean {
    if (this.builtInIds.has(id) || !this.plugins.has(id) || this.withdrawn.has(id)) return false;
    this.withdrawn.add(id);
    return true;
  }

  ids(): HarnessEngineId[] {
    return [...this.plugins.keys()].filter((id) => !this.withdrawn.has(id));
  }

  list(): RuntimeEngineEntry[] {
    return [...this.plugins.values()]
      .filter(({ id }) => !this.withdrawn.has(id))
      .map(({ id, displayName }) => ({ id, displayName }));
  }

  catalog(): RuntimeEngineCatalog {
    return { defaultEngine: defaultEngineId, engines: this.list() };
  }
}

import type { RuntimeEngineCatalog, RuntimeEngineEntry } from "@ontomato/contracts/agent-runtime";
import type { HarnessEngineId, HarnessPlugin } from "./contract";
import { RuntimeError } from "../errors";

export const defaultEngineId = "pi";

/**
 * Execution engines known to this runtime, by id. Installed engines can run sessions and appear in the catalog;
 * all compiled engines remain available through `describe` so startup history backfill can interpret records for
 * engines whose binaries are not installed in this deployment.
 */
export class HarnessRegistry {
  private readonly plugins: ReadonlyMap<HarnessEngineId, HarnessPlugin>;
  private readonly compiled: ReadonlyMap<HarnessEngineId, HarnessPlugin>;
  constructor(installed: readonly HarnessPlugin[], compiled: readonly HarnessPlugin[] = installed) {
    this.plugins = new Map(installed.map((plugin) => [plugin.id, plugin]));
    this.compiled = new Map([...compiled, ...installed].map((plugin) => [plugin.id, plugin]));
  }
  /** An uninstalled engine is a configuration error the caller can fix, not a missing session. */
  get(id: HarnessEngineId): HarnessPlugin {
    const plugin = this.plugins.get(id);
    if (!plugin)
      throw new RuntimeError(422, "ENGINE_NOT_REGISTERED", `Execution engine ${id} is not installed in this deployment`);
    return plugin;
  }
  /** Any compiled engine, used to interpret stored history even when its binary is absent locally. */
  describe(id: HarnessEngineId): HarnessPlugin {
    const plugin = this.compiled.get(id);
    if (!plugin)
      throw new RuntimeError(422, "ENGINE_NOT_REGISTERED", `Execution engine ${id} is not compiled into this runtime`);
    return plugin;
  }
  ids(): HarnessEngineId[] {
    return [...this.plugins.keys()];
  }
  list(): RuntimeEngineEntry[] {
    return [...this.plugins.values()].map(({ id, displayName }) => ({ id, displayName }));
  }
  catalog(): RuntimeEngineCatalog {
    return { defaultEngine: defaultEngineId, engines: this.list() };
  }
}

import type { MarketArtifact, MarketDependencyConstraint, MarketScope } from "@ontomato/contracts/market";
import { marketText } from "./text";
import { HttpError } from "../../utils/errors";
import { compareMarketVersions, satisfiesMarketVersion, supportsMarketPlatform, type MarketManifest, type MarketSource } from "./manifest";

interface Candidate {
  source?: MarketSource;
  manifest: Pick<MarketManifest, "id" | "version" | "platformRange" | "provides">;
}

export interface MarketRequirement extends MarketDependencyConstraint {
  id: string;
  required: boolean;
  source?: MarketSource;
}

interface DependencyGraph<T extends Candidate> {
  ordered: T[];
  selected: ReadonlyMap<string, T>;
  scopes: ReadonlyMap<string, MarketScope["kind"]>;
}

export function marketRequirementRefusal(
  manifest: { version: string; provides: readonly string[] },
  requirement: Pick<MarketRequirement, "scopes" | "versionRange" | "uses">,
  scope: MarketScope["kind"],
): string | undefined {
  if (!requirement.scopes.includes(scope)) return "incompatibleScope";
  if (!satisfiesMarketVersion(manifest.version, requirement.versionRange)) return "requiresVersion";
  if (!requirement.uses.every(item => manifest.provides.includes(item))) return "missingMembers";
}

export function matchesMarketRequirement(candidate: Candidate, requirement: MarketRequirement, scope: MarketScope["kind"]) {
  return (requirement.source === undefined || candidate.source === requirement.source) &&
    marketRequirementRefusal(candidate.manifest, requirement, scope) === undefined;
}

/** Recompute incoming constraints whenever a selected version changes its outgoing dependencies. */
export async function resolveMarketDependencies<T extends Candidate>(
  root: T,
  candidates: readonly T[],
  scope: MarketScope["kind"],
  platformVersion: string,
  requirements: (candidate: T) => Promise<readonly MarketRequirement[]> | readonly MarketRequirement[],
  locale?: string,
  dependencyScope: (demands: readonly MarketRequirement[]) => MarketScope["kind"] | undefined = () => scope,
): Promise<DependencyGraph<T>> {
  const packages = new Map<string, T[]>();
  for (const candidate of candidates) {
    if (!supportsMarketPlatform(candidate.manifest.platformRange, platformVersion)) continue;
    const versions = packages.get(candidate.manifest.id) ?? [];
    versions.push(candidate);
    packages.set(candidate.manifest.id, versions);
  }
  if (!supportsMarketPlatform(root.manifest.platformRange, platformVersion)) {
    throw new HttpError(409, marketText(locale, "platformIncompatible"), "MARKET_PLATFORM_INCOMPATIBLE");
  }
  for (const versions of packages.values()) {
    versions.sort((left, right) => compareMarketVersions(right.manifest.version, left.manifest.version));
  }

  const rootId = root.manifest.id;
  let selected = new Map([[rootId, root]]);
  const seen = new Set<string>();
  for (;;) {
    const incoming = new Map<string, MarketRequirement[]>();
    const visited = new Set<string>();
    async function collect(id: string) {
      const candidate = selected.get(id);
      if (!candidate || visited.has(id)) return;
      visited.add(id);
      for (const demand of await requirements(candidate)) {
        const group = incoming.get(demand.id) ?? [];
        group.push(demand);
        incoming.set(demand.id, group);
        await collect(demand.id);
      }
    }
    await collect(rootId);

    const next = new Map([[rootId, root]]);
    const scopes = new Map([[rootId, scope]]);
    let conflict: HttpError | undefined;
    for (const [id, group] of incoming) {
      const available = id === rootId ? [root] : packages.get(id) ?? [];
      const target = id === rootId ? scope : dependencyScope(group);
      const candidate = target && available.find(item => group.every(demand => matchesMarketRequirement(item, demand, target)));
      if (candidate && target) {
        next.set(id, candidate);
        scopes.set(id, target);
      } else if (group.some(demand => demand.required)) {
        const constraints: MarketDependencyConstraint[] = group.map(({ from, input, versionRange, scopes, uses }) =>
          ({ from, input, versionRange, scopes, uses }));
        conflict ??= new HttpError(409, marketText(locale, "dependencyConflict", { id }),
          "MARKET_DEPENDENCY_CONFLICT", { id, constraints });
      }
    }

    if (next.size === selected.size && [...next].every(([id, item]) => selected.get(id) === item)) {
      if (conflict) throw conflict;
      return { ordered: await order(root, next, scopes, requirements, locale), selected: next, scopes };
    }
    const signature = JSON.stringify([...next.keys()].sort().map(id => [id, next.get(id)!.manifest.version]));
    if (seen.has(signature)) {
      if (conflict) throw conflict;
      // Changing the highest version keeps changing the constraints. No lower-version search is performed.
      const [id, group] = [...incoming].find(([id]) => next.get(id) !== selected.get(id))!;
      const constraints = group.map(({ from, input, versionRange, scopes, uses }) =>
        ({ from, input, versionRange, scopes, uses }));
      throw new HttpError(409, marketText(locale, "dependencyUnsettled", { id }),
        "MARKET_DEPENDENCY_CONFLICT", { id, constraints });
    }
    seen.add(signature);
    selected = next;
  }
}

async function order<T extends Candidate>(
  root: T,
  selected: ReadonlyMap<string, T>,
  scopes: ReadonlyMap<string, MarketScope["kind"]>,
  requirements: (candidate: T) => Promise<readonly MarketRequirement[]> | readonly MarketRequirement[],
  locale?: string,
): Promise<T[]> {
  const ordered: T[] = [];
  const complete = new Set<string>();
  const stack: MarketArtifact[] = [];
  async function visit(candidate: T) {
    const { id, version } = candidate.manifest;
    if (complete.has(id)) return;
    const ancestor = stack.findIndex(item => item.id === id);
    if (ancestor >= 0) {
      const cycle = [...stack.slice(ancestor), { id, version }];
      throw new HttpError(409, marketText(locale, "dependencyCycle"), "MARKET_DEPENDENCY_CYCLE", { cycle });
    }
    stack.push({ id, version });
    for (const demand of await requirements(candidate)) {
      const dependency = selected.get(demand.id);
      if (dependency && matchesMarketRequirement(dependency, demand, scopes.get(demand.id)!)) await visit(dependency);
    }
    stack.pop();
    complete.add(id);
    ordered.push(candidate);
  }
  await visit(root);
  return ordered;
}

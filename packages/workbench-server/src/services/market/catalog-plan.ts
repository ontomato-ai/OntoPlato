import { marketScopeKindSchema } from "@ontomato/contracts/market";
import { resolveMarketDependencies, type MarketRequirement } from "./dependencies";
import {
  MarketPackageError, type MarketCoordinate, type MarketIndex, type MarketIndexVersion, type MarketSource,
} from "./manifest";

export interface MarketCatalogSelection extends MarketCoordinate {
  source: MarketSource;
}

interface CatalogCandidate {
  source: MarketSource;
  manifest: MarketIndexVersion & { id: string };
}

type Scope = typeof marketScopeKindSchema.options[number];

export interface MarketCatalogPlanRequest {
  root: MarketCatalogSelection;
  platformVersion: string;
  scope: Scope;
  versions?: ReadonlyMap<string, string>;
  includeOptional?: (from: MarketCoordinate, key: string) => boolean;
}

/** Plan from directory declarations. Installed supply is resolved separately by the installation owners. */
export async function planMarketCatalog(indexes: readonly MarketIndex[], request: MarketCatalogPlanRequest) {
  const { root, platformVersion, scope, versions, includeOptional } = request;
  const sources = indexes.filter(index => root.source === "private" || index.source === "public");
  const candidates: CatalogCandidate[] = [];
  const coordinates = new Map<string, Set<string>>();
  let rootCandidate: CatalogCandidate | undefined;
  for (const { source, entries } of sources) {
    for (const { id, versions: releases } of entries) {
      const seen = coordinates.get(id) ?? new Set<string>();
      coordinates.set(id, seen);
      for (const release of releases) {
        if (seen.has(release.version)) {
          throw new MarketPackageError(`Market coordinate occurs in more than one index: ${id}@${release.version}`);
        }
        seen.add(release.version);
        const candidate = { source, manifest: { id, ...release } };
        if (source === root.source && id === root.id && release.version === root.version) rootCandidate = candidate;
        const pinned = versions?.get(id);
        if (pinned === undefined ? !release.archived : pinned === release.version) candidates.push(candidate);
      }
    }
  }
  if (!rootCandidate) throw new MarketPackageError(`Market package is absent from the ${root.source} index: ${root.id}@${root.version}`);

  function requirements({ source, manifest }: CatalogCandidate): MarketRequirement[] {
    const from = { id: manifest.id, version: manifest.version };
    return manifest.inputs.flatMap(input => {
      if (input.type !== "package" || (!input.required && !includeOptional?.(from, input.key))) return [];
      return [{ from, id: input.id, input: input.key, required: true, scopes: input.scopes,
        versionRange: input.versionRange, uses: input.uses, ...(source === "public" && { source }) }];
    });
  }

  const scopes = [scope, ...marketScopeKindSchema.options.filter(kind => kind !== scope)];
  const graph = await resolveMarketDependencies(rootCandidate, candidates, scope, platformVersion, requirements, undefined,
    demands => scopes.find(kind => demands.every(demand => demand.scopes.includes(kind))));
  return graph.ordered.map(({ source, manifest }) => ({
    source,
    id: manifest.id,
    version: manifest.version,
    scope: graph.scopes.get(manifest.id)!,
    artifact: manifest.artifact,
    requires: requirements({ source, manifest }),
    siteInputs: manifest.inputs.filter(input => input.type === "site"),
  }));
}

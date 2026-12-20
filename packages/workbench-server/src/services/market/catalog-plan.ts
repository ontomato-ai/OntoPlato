import {
  MARKET_KIND_SCOPES, marketKindSupportsScope, marketScopeKindSchema,
  type MarketDependencyConflictDetails, type MarketKind, type MarketScopeKind,
} from "@ontomato/contracts/market";
import { HttpError } from "../../utils/errors";
import { resolveMarketDependencies, type MarketRequirement } from "./dependencies";
import {
  MarketPackageError, marketKindOf, type MarketCoordinate, type MarketIndex, type MarketIndexVersion,
  type MarketPackageInput, type MarketSource,
} from "./manifest";

export interface MarketCatalogSelection extends MarketCoordinate {
  source: MarketSource;
}

interface CatalogCandidate {
  source: MarketSource;
  kind: MarketKind;
  manifest: MarketIndexVersion & { id: string };
}

type Scope = MarketScopeKind;

export interface MarketCatalogPlanRequest {
  root: MarketCatalogSelection;
  platformVersion: string;
  scope: Scope;
  /** Online install/upgrade hook: skip catalog resolution for package dependencies already satisfied by installed supply. */
  isInstalledSatisfied?: (
    from: { id: string; version: string },
    input: MarketPackageInput,
    allPackageInputs: readonly MarketPackageInput[],
  ) => Promise<boolean> | boolean;
}

/** Full package IDs that have at least one unarchived version in both public and private indexes. */
export function conflictingMarketPackageIds(indexes: readonly MarketIndex[]): Set<string> {
  const active: Record<MarketSource, Set<string>> = { public: new Set(), private: new Set() };
  for (const { source, entries } of indexes) {
    for (const { id, versions } of entries) {
      if (versions.some(release => !release.archived)) active[source].add(id);
    }
  }
  return new Set([...active.public].filter(id => active.private.has(id)));
}

/** Plan from directory declarations. Installed supply is resolved separately by the installation owners. */
export async function planMarketCatalog(indexes: readonly MarketIndex[], request: MarketCatalogPlanRequest) {
  const { root, platformVersion, scope } = request;
  const candidates: CatalogCandidate[] = [];
  const coordinates = new Map<string, Set<string>>();
  let rootCandidate: CatalogCandidate | undefined;
  for (const { source, entries } of indexes) {
    for (const { id, kind, versions: releases } of entries) {
      const seen = coordinates.get(id) ?? new Set<string>();
      coordinates.set(id, seen);
      for (const release of releases) {
        if (seen.has(release.version)) {
          throw new MarketPackageError(`Market coordinate occurs in more than one index: ${id}@${release.version}`);
        }
        seen.add(release.version);
        if (root.source === "public" && source === "private") continue;
        const candidate = { source, kind, manifest: { id, ...release } };
        if (source === root.source && id === root.id && release.version === root.version) rootCandidate = candidate;
        if (!release.archived) candidates.push(candidate);
      }
    }
  }
  if (!rootCandidate) throw new MarketPackageError(`Market package is absent from the ${root.source} index: ${root.id}@${root.version}`);
  if (!marketKindSupportsScope(rootCandidate.kind, scope)) {
    const allowed = MARKET_KIND_SCOPES[rootCandidate.kind].join(", ");
    throw new MarketPackageError(
      `Market package ${root.id} (kind '${rootCandidate.kind}') does not support scope '${scope}'; allowed scopes: ${allowed}`,
    );
  }

  const conflictingIds = conflictingMarketPackageIds(indexes);
  const packageConflict = (id: string) => `Market package ${id} has unarchived versions in both market sources`;
  if (conflictingIds.has(root.id)) throw new MarketPackageError(packageConflict(root.id));

  const requirementsCache = new Map<string, MarketRequirement[]>();
  async function requirements({ source, manifest }: CatalogCandidate): Promise<MarketRequirement[]> {
    const cacheKey = `${source}:${manifest.id}@${manifest.version}`;
    const cached = requirementsCache.get(cacheKey);
    if (cached) return cached;
    const from = { id: manifest.id, version: manifest.version };
    const packageInputs = manifest.inputs.filter(
      (input): input is MarketPackageInput => input.type === "package" && input.required,
    );
    const unresolved: MarketRequirement[] = [];
    for (const input of packageInputs) {
      if (request.isInstalledSatisfied && await request.isInstalledSatisfied(from, input, packageInputs)) {
        continue;
      }
      unresolved.push({
        from, id: input.id, input: input.key, required: true, scopes: input.scopes,
        versionRange: input.versionRange, uses: input.uses, ...(source === "public" && { source }),
      });
    }
    requirementsCache.set(cacheKey, unresolved);
    return unresolved;
  }

  const scopes = [scope, ...marketScopeKindSchema.options.filter(kind => kind !== scope)];
  const eligible = candidates.filter(candidate => !conflictingIds.has(candidate.manifest.id));
  const graph = await resolveMarketDependencies(rootCandidate, eligible, scope, platformVersion, requirements, undefined,
    demands => {
      const depKind = demands[0] ? marketKindOf(demands[0].id) : undefined;
      return scopes.find(candidateScope =>
        depKind !== undefined
        && Object.hasOwn(MARKET_KIND_SCOPES, depKind)
        && marketKindSupportsScope(depKind, candidateScope)
        && demands.every(demand => demand.scopes.includes(candidateScope)),
      );
    }).catch((error: unknown) => {
    if (!(error instanceof HttpError) || error.code !== "MARKET_DEPENDENCY_CONFLICT") throw error;
    const details = error.details as MarketDependencyConflictDetails;
    if (!conflictingIds.has(details.id)) throw error;
    throw new HttpError(error.status, `${error.message} ${packageConflict(details.id)}.`, error.code,
      { ...details, reason: "packageSourceConflict" });
  });
  return graph.ordered.map(({ source, manifest }) => ({
    source,
    id: manifest.id,
    version: manifest.version,
    scope: graph.scopes.get(manifest.id)!,
    artifact: manifest.artifact,
    requires: requirementsCache.get(`${source}:${manifest.id}@${manifest.version}`) ?? [],
    siteInputs: manifest.inputs.filter(input => input.type === "site"),
  }));
}

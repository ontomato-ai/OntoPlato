import AdmZip from "adm-zip";
import semver from "semver";
import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import {
  MARKET_KIND_SCOPES, marketKindSchema, marketKindSupportsScope,
  type MarketApplyRequest, type MarketApplyResponse, type MarketApplySourceRequest, type MarketCatalogCoordinate,
  type MarketCatalogPlanRequestBody, type MarketDependencyConflictDetails, type MarketInputTarget, type MarketInstallation,
  type MarketKind, type MarketPreflightResponse, type MarketScope, type MarketSourcePreflightRequest,
  type MarketUpgradeCandidatesResponse,
} from "@ontomato/contracts/market";
import { PANEL_UPLOAD_MAX_FILES } from "@ontomato/contracts/panel-upload";
import { readBuildInfo } from "../../content/build-info";
import { resolveLocale } from "../../i18n";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { readFirstPublicationOptions } from "../product-governance/authorization";
import { marketBuiltinMap } from "./builtins";
import { planMarketCatalog, type MarketCatalogPlanRequest } from "./catalog-plan";
import { marketRequirementRefusal } from "./dependencies";
import {
  compareMarketVersions, MARKET_PACKAGE_BYTE_LIMIT, MarketPackageError, MarketPlatformVersionError,
  marketKindOf, marketPlatformCore, supportsMarketPlatform,
  type MarketIndex, type MarketIndexEntry, type MarketIndexVersion, type MarketPackage, type MarketSource,
} from "./manifest";
import type { MarketActor, MarketOwnerInputCandidate } from "./owners";
import {
  describeMarketCatalogPlan, describeMarketSourcePrepare, describeMarketUpgrade, marketDraftRequest,
} from "./panel-forms";
import { fetchMarketArtifact, fetchMarketIndex, marketSourcesAvailability, type MarketSourceFetchDeps } from "./sources";
import { marketText } from "./text";
import {
  formatMarketPlanProblem, getMarketOwner, hasMarketOwner, installerActor, marketInstallations, marketInstaller,
  marketReaderAccess, mergeDeploymentInstallations, readDiskPluginInstallationsForKind, type MarketCaller,
} from "./use-cases";

export interface MarketCatalogBrowseQuery {
  source?: MarketSource | "all";
  search?: string;
  kind?: MarketKind | "all";
  deploymentOnly?: boolean;
}

export interface MarketCatalogItemSummary {
  source: MarketSource;
  id: string;
  kind: MarketKind;
  maintainer: MarketIndexEntry["maintainer"];
  version: string;
  title: string;
  description: string;
  platformRange: string;
  provides: readonly string[];
  archived: boolean;
  hasArchivedVersions: boolean;
  versionCount: number;
  compatible: boolean | null;
  installSupported: boolean;
  installUnavailableReason?: string;
  installedCount: number;
  installedVersion?: string;
}

export type MarketCatalogReleaseSummary = Omit<MarketIndexVersion, "artifact">;
export type MarketCatalogEntryHeader = Pick<MarketIndexEntry, "id" | "kind" | "maintainer">;

export interface MarketCatalogPlanStepSummary {
  source: MarketSource;
  id: string;
  kind: MarketKind;
  version: string;
  title: string;
  description: string;
  platformRange: string;
  scope: MarketScope["kind"];
  crossScope: boolean;
  installSupported: boolean;
  installUnavailableReason?: string;
  requires: Awaited<ReturnType<typeof planMarketCatalog>>[number]["requires"];
  siteInputs: Awaited<ReturnType<typeof planMarketCatalog>>[number]["siteInputs"];
}

export interface MarketUpgradeVersionCandidate {
  source: MarketSource;
  release: MarketIndexVersion;
  compatible: boolean | null;
}

function publicRelease({ artifact: _artifact, ...release }: MarketIndexVersion): MarketCatalogReleaseSummary {
  return release;
}

function publicEntryHeader({ id, kind, maintainer }: MarketIndexEntry): MarketCatalogEntryHeader {
  return { id, kind, maintainer };
}

export interface MarketCatalogPlanResult {
  root: MarketCatalogCoordinate;
  platformVersion: string;
  scope: MarketScope["kind"];
  steps: MarketCatalogPlanStepSummary[];
  tooManyFiles: boolean;
  maxFiles: number;
  maxBytes: number;
  crossScopeSteps: Array<{ id: string; version: string; scope: MarketScope["kind"] }>;
}

let marketBundleByteLimitOverride: number | undefined;

/** Single owner of the domain market panel upload ceiling (256 MiB); unaffected by Action file limit changes. */
export const MARKET_DOMAIN_PANEL_UPLOAD_MAX_BYTES = 256 * 1024 * 1024;

/** Upload ceiling enforced by the target scope's file-install entrypoint (256 MiB domain panel vs 512 MiB deployment). */
export function marketUploadByteLimitForScope(scope: MarketScope["kind"]): number {
  return scope === "domain"
    ? MARKET_DOMAIN_PANEL_UPLOAD_MAX_BYTES
    : MARKET_PACKAGE_BYTE_LIMIT;
}

/** Override the offline bundle outer-ZIP byte ceiling (intended for tests). */
export function setMarketBundleByteLimitForTest(limit?: number): void {
  marketBundleByteLimitOverride = limit;
}

export function currentPlatformCompatibility(range: string, buildVersion = readBuildInfo().version): boolean | null {
  return semver.parse(buildVersion) ? supportsMarketPlatform(range, buildVersion) : null;
}

export const DEPLOYMENT_MARKET_KINDS: ReadonlySet<MarketKind> = new Set(
  marketKindSchema.options.filter(kind => marketKindSupportsScope(kind, "deployment")),
);

export function scopeSupportsMarketKind(kind: MarketKind, scope: MarketScope["kind"]): boolean {
  return marketKindSupportsScope(kind, scope);
}

export function naturalMarketScope(kind: MarketKind, callerScope: MarketScope["kind"]): MarketScope["kind"] {
  return marketKindSupportsScope(kind, callerScope) ? callerScope : MARKET_KIND_SCOPES[kind][0];
}

function recommendedRelease(entry: MarketIndexEntry, buildVersion: string): MarketIndexVersion {
  const active = entry.versions.filter(item => !item.archived);
  if (!active.length) return entry.versions[0]!;
  if (semver.parse(buildVersion)) {
    return active.find(item => supportsMarketPlatform(item.platformRange, buildVersion)) ?? active[0]!;
  }
  return active[0]!;
}

function resolveRequestedRelease(
  entry: MarketIndexEntry,
  requestedVersion: string | undefined,
  buildVersion: string,
  locale?: string,
): MarketIndexVersion {
  if (requestedVersion === undefined) return recommendedRelease(entry, buildVersion);
  const found = entry.versions.find(item => item.version === requestedVersion);
  if (!found) throw new HttpError(404, marketText(locale, "catalogVersionNotFound"), "MARKET_VERSION_NOT_FOUND");
  return found;
}

function installedFactsFor(installations: readonly MarketInstallation[] | null, id: string): {
  installedCount: number;
  installedVersion?: string;
} {
  const matches = (installations ?? []).filter(item => item.id === id);
  if (!matches.length) return { installedCount: 0 };
  const versions = [...new Set(matches.map(item => item.version))];
  return { installedCount: matches.length, installedVersion: versions.join(", ") };
}

function sourceReadErrorLine(source: MarketSource, reason: string, locale?: string): string {
  return marketText(locale, "sourceReadError", {
    source: marketText(locale, source === "public" ? "publicSource" : "privateSource"),
    reason,
  });
}

function safeArtifactFilename(id: string, version: string, prefix = ""): string {
  return `${prefix}${id.replaceAll(":", "-")}-${version}.zip`;
}

export function scopeUnsupportedReason(
  kind: MarketKind,
  scope: MarketScope["kind"],
  locale?: string,
): string | undefined {
  if (scopeSupportsMarketKind(kind, scope)) return undefined;
  if (scope === "domain") return marketText(locale, "deploymentOnlyScope");
  return marketText(locale, kind === "skill" ? "skillScope" : "applicationScope");
}

function ownerUnavailableReason(kind: MarketKind, scope: MarketScope["kind"], locale?: string): string | undefined {
  const scopeReason = scopeUnsupportedReason(kind, scope, locale);
  if (scopeReason) return scopeReason;
  return hasMarketOwner(kind) ? undefined : marketText(locale, "ownerUnavailable", { kind });
}

function ensureNotBuiltinForNewInstall(id: string, locale?: string): void {
  if (marketBuiltinMap().has(id)) {
    throw new HttpError(409, marketText(locale, "builtinIncluded", { id }), "MARKET_BUILTIN_INCLUDED");
  }
}

function visibleIndexEntries(index: MarketIndex): MarketIndexEntry[] {
  const builtins = marketBuiltinMap();
  return index.entries.filter(entry => !builtins.has(entry.id));
}

function requireFetchedIndex(
  result: Awaited<ReturnType<typeof fetchMarketIndex>>,
  locale?: string,
): MarketIndex {
  if (result.ok) return result.index;
  if (!result.configured) {
    throw new HttpError(404, marketText(locale, "sourceNotConfigured"), "MARKET_SOURCE_UNCONFIGURED");
  }
  throw new HttpError(502, result.reason, "MARKET_SOURCE_UNAVAILABLE", {
    source: result.source, reasonCode: result.reasonCode,
  });
}

async function fetchIndexesForRoot(
  rootSource: MarketSource,
  locale: string | undefined,
  deps: MarketSourceFetchDeps,
): Promise<{ indexes: MarketIndex[]; rootIndex: MarketIndex; publicUnavailableReason?: string }> {
  if (rootSource === "public") {
    const rootIndex = requireFetchedIndex(await fetchMarketIndex("public", locale, deps), locale);
    return { indexes: [rootIndex], rootIndex };
  }
  const { publicConfigured } = marketSourcesAvailability(deps.env);
  const [privateResult, publicResult] = await Promise.all([
    fetchMarketIndex("private", locale, deps),
    publicConfigured ? fetchMarketIndex("public", locale, deps) : Promise.resolve(null),
  ]);
  const rootIndex = requireFetchedIndex(privateResult, locale);
  const indexes: MarketIndex[] = [rootIndex];
  let publicUnavailableReason: string | undefined;
  if (publicResult) {
    if (publicResult.ok) indexes.push(publicResult.index);
    else if (publicResult.configured) publicUnavailableReason = publicResult.reason;
  }
  return { indexes, rootIndex, publicUnavailableReason };
}

function releaseOf(indexes: readonly MarketIndex[], coordinate: MarketCatalogCoordinate): {
  entry: MarketIndexEntry;
  release: MarketIndexVersion;
} | undefined {
  const index = indexes.find(item => item.source === coordinate.source);
  const entry = index?.entries.find(item => item.id === coordinate.id);
  const release = entry?.versions.find(item => item.version === coordinate.version);
  return entry && release ? { entry, release } : undefined;
}

export async function browseMarketCatalog(
  credentials: AssistantCredentials,
  query: MarketCatalogBrowseQuery = {},
  deps: MarketSourceFetchDeps = {},
): Promise<{
  canChange: boolean;
  items: MarketCatalogItemSummary[];
  diagnostics: string[];
}> {
  const access = await marketReaderAccess(credentials, { includeDiskPlugins: false });
  const availability = marketSourcesAvailability(deps.env);
  const requestedSources: MarketSource[] = [];
  if ((query.source === undefined || query.source === "all" || query.source === "public") && availability.publicConfigured) {
    requestedSources.push("public");
  }
  if ((query.source === undefined || query.source === "all" || query.source === "private") && availability.privateConfigured) {
    requestedSources.push("private");
  }
  const diskKind = query.kind && query.kind !== "all" ? query.kind : undefined;
  const [diskInstallations, results] = await Promise.all([
    access.scope.kind === "deployment" && access.installations !== null
      ? readDiskPluginInstallationsForKind(credentials, diskKind)
      : Promise.resolve<MarketInstallation[] | null>(null),
    Promise.all(requestedSources.map(source => fetchMarketIndex(source, credentials.locale, deps))),
  ]);
  const effectiveInstallations = diskInstallations !== null && access.installations !== null
    ? mergeDeploymentInstallations(access.installations, diskInstallations)
    : access.installations;
  const needle = query.search?.trim().toLowerCase() ?? "";
  const buildVersion = readBuildInfo().version;
  const items: MarketCatalogItemSummary[] = [];
  const diagnostics: string[] = [];

  for (const result of results) {
    if (!result.ok) {
      if (result.configured) diagnostics.push(sourceReadErrorLine(result.source, result.reason, credentials.locale));
      continue;
    }
    for (const entry of visibleIndexEntries(result.index)) {
      if (query.deploymentOnly && !DEPLOYMENT_MARKET_KINDS.has(entry.kind)) continue;
      if (query.kind && query.kind !== "all" && entry.kind !== query.kind) continue;
      const latestActive = entry.versions.find(item => !item.archived);
      const exactIdMatch = needle.length > 0 && needle === entry.id.toLowerCase();
      // Archived-only entries stay hidden in ordinary browsing, but remain reachable by exact package ID lookup.
      if (!latestActive && !exactIdMatch) continue;
      const selected = recommendedRelease(entry, buildVersion);
      if (needle) {
        const haystack = [
          entry.id, selected.title, selected.description, entry.maintainer.name, ...selected.provides,
        ].join("\n").toLowerCase();
        if (!haystack.includes(needle)) continue;
      }
      const unavailableReason = ownerUnavailableReason(entry.kind, access.scope.kind, credentials.locale);
      const installed = installedFactsFor(effectiveInstallations, entry.id);
      items.push({
        source: result.source,
        id: entry.id,
        kind: entry.kind,
        maintainer: entry.maintainer,
        version: selected.version,
        title: selected.title,
        description: selected.description,
        platformRange: selected.platformRange,
        provides: selected.provides,
        archived: latestActive === undefined,
        hasArchivedVersions: entry.versions.some(item => item.archived),
        versionCount: entry.versions.length,
        compatible: currentPlatformCompatibility(selected.platformRange, buildVersion),
        installSupported: unavailableReason === undefined,
        ...(unavailableReason && { installUnavailableReason: unavailableReason }),
        ...installed,
      });
    }
  }
  const locale = resolveLocale(credentials.locale);
  items.sort((left, right) =>
    left.title.localeCompare(right.title, locale)
    || left.id.localeCompare(right.id)
    || left.source.localeCompare(right.source),
  );
  return { canChange: access.canChange, items, diagnostics };
}

export async function readMarketCatalogEntry(
  credentials: AssistantCredentials,
  ref: { source: MarketSource; id: string; version?: string },
  deps: MarketSourceFetchDeps = {},
) {
  const access = await marketReaderAccess(credentials, { includeDiskPlugins: marketKindOf(ref.id) });
  if (marketBuiltinMap().has(ref.id)) {
    throw new HttpError(404, marketText(credentials.locale, "catalogEntryNotFound"), "MARKET_ENTRY_NOT_FOUND");
  }
  const index = requireFetchedIndex(await fetchMarketIndex(ref.source, credentials.locale, deps), credentials.locale);
  const entry = index.entries.find(item => item.id === ref.id);
  if (!entry) {
    throw new HttpError(404, marketText(credentials.locale, "catalogEntryNotFound"), "MARKET_ENTRY_NOT_FOUND");
  }
  const buildVersion = readBuildInfo().version;
  const release = resolveRequestedRelease(entry, ref.version?.trim() || undefined, buildVersion, credentials.locale);
  const unavailableReason = ownerUnavailableReason(entry.kind, access.scope.kind, credentials.locale);
  const installed = installedFactsFor(access.installations, entry.id);
  return {
    canChange: access.canChange,
    scope: access.scope,
    source: ref.source,
    entry: publicEntryHeader(entry),
    release: publicRelease(release),
    hasArchivedVersions: entry.versions.some(item => item.archived),
    versionCount: entry.versions.length,
    hasOtherVersions: entry.versions.length > 1,
    compatible: currentPlatformCompatibility(release.platformRange, buildVersion),
    installSupported: unavailableReason === undefined,
    ...(unavailableReason && { installUnavailableReason: unavailableReason }),
    ...installed,
  };
}

export async function readMarketCatalogVersions(
  credentials: AssistantCredentials,
  ref: { source: MarketSource; id: string },
  deps: MarketSourceFetchDeps = {},
) {
  const access = await marketReaderAccess(credentials, { includeDiskPlugins: false });
  if (marketBuiltinMap().has(ref.id)) {
    throw new HttpError(404, marketText(credentials.locale, "catalogEntryNotFound"), "MARKET_ENTRY_NOT_FOUND");
  }
  const index = requireFetchedIndex(await fetchMarketIndex(ref.source, credentials.locale, deps), credentials.locale);
  const entry = index.entries.find(item => item.id === ref.id);
  if (!entry) {
    throw new HttpError(404, marketText(credentials.locale, "catalogEntryNotFound"), "MARKET_ENTRY_NOT_FOUND");
  }
  const buildVersion = readBuildInfo().version;
  const recommended = recommendedRelease(entry, buildVersion);
  return {
    source: ref.source,
    entry: publicEntryHeader(entry),
    installSupported: ownerUnavailableReason(entry.kind, access.scope.kind, credentials.locale) === undefined,
    versions: entry.versions.map(release => ({
      ...publicRelease(release),
      recommended: release.version === recommended.version,
      compatible: currentPlatformCompatibility(release.platformRange, buildVersion),
    })),
  };
}

function sameInputTarget(a: MarketInputTarget, b: MarketInputTarget): boolean {
  const sameScope = a.scope.kind === b.scope.kind
    && (a.scope.kind !== "domain" || (b.scope.kind === "domain" && a.scope.domainId === b.scope.domainId));
  if (!sameScope) return false;
  if (a.installationId && b.installationId) return a.installationId === b.installationId;
  return a.id === b.id && a.installationId === b.installationId;
}

function createInstalledDependencyMatcher(
  actor: MarketActor,
  choices?: MarketApplyRequest["choices"],
): MarketCatalogPlanRequest["isInstalledSatisfied"] {
  const cache = new Map<string, Promise<ReadonlyMap<string, readonly MarketOwnerInputCandidate[]>>>();
  return async (from, input, allPackageInputs) => {
    const owner = getMarketOwner(marketKindOf(from.id));
    if (!owner?.installedPackageCandidates) return false;
    const cacheKey = `${from.id}@${from.version}`;
    let pending = cache.get(cacheKey);
    if (!pending) {
      pending = owner.installedPackageCandidates(actor, allPackageInputs);
      cache.set(cacheKey, pending);
    }
    const candidatesByKey = await pending;
    const qualified = (candidatesByKey.get(input.key) ?? []).filter(candidate =>
      !candidate.unavailable
      && candidate.package?.id === input.id
      && marketRequirementRefusal(candidate.package, input, candidate.target.scope.kind) === undefined);
    if (!qualified.length) return false;
    const explicitInputs = choices?.[from.id]?.inputs;
    if (explicitInputs && Object.hasOwn(explicitInputs, input.key)) {
      const requested = explicitInputs[input.key];
      if (!requested) return false;
      return qualified.some(candidate => sameInputTarget(candidate.target, requested));
    }
    return true;
  };
}

async function runPlanOnIndexes(
  request: MarketCatalogPlanRequestBody,
  indexes: readonly MarketIndex[],
  rootIndex: MarketIndex,
  publicUnavailableReason: string | undefined,
  locale: string | undefined,
  isInstalledSatisfied?: MarketCatalogPlanRequest["isInstalledSatisfied"],
): Promise<MarketCatalogPlanResult> {
  let planned: Awaited<ReturnType<typeof planMarketCatalog>>;
  try {
    planned = await planMarketCatalog(indexes, {
      root: { source: request.source, id: request.id, version: request.version },
      platformVersion: request.platformVersion,
      scope: request.scope,
      ...(isInstalledSatisfied && { isInstalledSatisfied }),
    });
  } catch (error) {
    if (error instanceof HttpError && error.code === "MARKET_DEPENDENCY_CONFLICT" && request.source === "private" && publicUnavailableReason) {
      const details = error.details as MarketDependencyConflictDetails;
      if (!rootIndex.entries.some(entry => entry.id === details.id)) {
        throw new HttpError(502, marketText(locale, "dependencySourceUnavailable", {
          id: details.id, reason: publicUnavailableReason,
        }), "MARKET_SOURCE_UNAVAILABLE", { source: "public", id: details.id });
      }
    }
    if (error instanceof MarketPackageError) {
      throw new HttpError(409, error.message, "MARKET_CATALOG_PLAN_INVALID");
    }
    if (error instanceof MarketPlatformVersionError) {
      throw new HttpError(400, error.message, "MARKET_PLATFORM_VERSION_INVALID");
    }
    throw error;
  }
  const steps: MarketCatalogPlanStepSummary[] = planned.map(step => {
    const found = releaseOf(indexes, step)!;
    const unavailableReason = ownerUnavailableReason(found.entry.kind, step.scope, locale);
    return {
      source: step.source,
      id: step.id,
      kind: found.entry.kind,
      version: step.version,
      title: found.release.title,
      description: found.release.description,
      platformRange: found.release.platformRange,
      scope: step.scope,
      crossScope: step.scope !== request.scope,
      installSupported: unavailableReason === undefined,
      ...(unavailableReason && { installUnavailableReason: unavailableReason }),
      requires: step.requires,
      siteInputs: step.siteInputs,
    };
  });
  const crossScopeSteps = steps.filter(step => step.crossScope).map(({ id, version, scope }) => ({ id, version, scope }));
  return {
    root: { source: request.source, id: request.id, version: request.version },
    platformVersion: request.platformVersion,
    scope: request.scope,
    steps,
    tooManyFiles: steps.length > PANEL_UPLOAD_MAX_FILES,
    maxFiles: PANEL_UPLOAD_MAX_FILES,
    maxBytes: marketUploadByteLimitForScope(request.scope),
    crossScopeSteps,
  };
}

async function resolvePlanWithIndexes(
  request: MarketCatalogPlanRequestBody,
  locale: string | undefined,
  deps: MarketSourceFetchDeps,
): Promise<{ plan: MarketCatalogPlanResult; indexes: MarketIndex[] }> {
  const { indexes, rootIndex, publicUnavailableReason } = await fetchIndexesForRoot(request.source, locale, deps);
  const plan = await runPlanOnIndexes(request, indexes, rootIndex, publicUnavailableReason, locale);
  return { indexes, plan };
}

export async function computeMarketCatalogPlan(
  credentials: AssistantCredentials,
  request: MarketCatalogPlanRequestBody,
  deps: MarketSourceFetchDeps = {},
): Promise<MarketCatalogPlanResult> {
  await marketReaderAccess(credentials, { includeDiskPlugins: false });
  return (await resolvePlanWithIndexes(request, credentials.locale, deps)).plan;
}

function enforceBundleFileCount(
  count: number,
  crossScopeSteps: readonly { id: string; version: string; scope: MarketScope["kind"] }[],
  locale?: string,
): void {
  if (count < 1) {
    throw new HttpError(400, marketText(locale, "bundleEmpty"), "MARKET_BUNDLE_EMPTY");
  }
  if (count > PANEL_UPLOAD_MAX_FILES) {
    const crossHint = crossScopeSteps.length
      ? ` ${marketText(locale, "bundleCrossScopeHint", {
        packages: crossScopeSteps.map(step => `${step.id}@${step.version} (${marketText(locale, step.scope)})`).join(", "),
      })}`
      : "";
    throw new HttpError(
      409,
      `${marketText(locale, "bundleTooManyFiles", { count: String(count), max: String(PANEL_UPLOAD_MAX_FILES) })}${crossHint}`,
      "MARKET_BUNDLE_TOO_MANY_FILES",
      { count, maxFiles: PANEL_UPLOAD_MAX_FILES, crossScopeSteps },
    );
  }
}

async function downloadVerifiedCoordinates(
  indexes: readonly MarketIndex[],
  coordinates: readonly MarketCatalogCoordinate[],
  locale: string | undefined,
  deps: MarketSourceFetchDeps,
  maxTotalBytes = MARKET_PACKAGE_BYTE_LIMIT,
): Promise<Array<{ coordinate: MarketCatalogCoordinate; package: MarketPackage; bytes: Buffer }>> {
  let remaining = maxTotalBytes;
  const results: Array<{ coordinate: MarketCatalogCoordinate; package: MarketPackage; bytes: Buffer }> = [];
  for (const coordinate of coordinates) {
    const found = releaseOf(indexes, coordinate);
    if (!found) {
      throw new HttpError(409, marketText(locale, "sourceSnapshotChanged"), "MARKET_SOURCE_SNAPSHOT_CHANGED");
    }
    const fetched = await fetchMarketArtifact(coordinate.source, coordinate.id, found.release, {
      locale, maxBytes: remaining, reportedMaxBytes: maxTotalBytes, deps,
    });
    remaining -= fetched.bytes.byteLength;
    results.push({ coordinate, ...fetched });
  }
  return results;
}

export async function downloadMarketBundle(
  credentials: AssistantCredentials,
  request: MarketCatalogPlanRequestBody,
  deps: MarketSourceFetchDeps = {},
): Promise<{ bytes: Buffer; mime: "application/zip"; suggestedName: string }> {
  await marketReaderAccess(credentials, { includeDiskPlugins: false });
  const { plan, indexes } = await resolvePlanWithIndexes(request, credentials.locale, deps);
  enforceBundleFileCount(plan.steps.length, plan.crossScopeSteps, credentials.locale);
  const maxBundleBytes = marketBundleByteLimitOverride ?? marketUploadByteLimitForScope(request.scope);
  const downloaded = await downloadVerifiedCoordinates(indexes, plan.steps, credentials.locale, deps, maxBundleBytes);
  const zip = new AdmZip();
  downloaded.forEach(({ coordinate, bytes }, position) => {
    const prefix = `${String(position + 1).padStart(2, "0")}-`;
    zip.addFile(safeArtifactFilename(coordinate.id, coordinate.version, prefix), bytes);
  });
  const bundleBytes = zip.toBuffer();
  if (bundleBytes.byteLength > maxBundleBytes) {
    throw new HttpError(
      413,
      marketText(credentials.locale, "bundleTooLarge", {
        limitMiB: String(Math.round(maxBundleBytes / (1024 * 1024))),
      }),
      "MARKET_BUNDLE_TOO_LARGE",
      { maxBytes: maxBundleBytes },
    );
  }
  return {
    bytes: bundleBytes,
    mime: "application/zip",
    suggestedName: `${request.id.replaceAll(":", "-")}-${request.version}-bundle.zip`,
  };
}

async function resolveAndFetchForSourceInstall(
  caller: MarketCaller,
  request: MarketApplySourceRequest,
  deps: MarketSourceFetchDeps,
): Promise<{
  actor: Awaited<ReturnType<typeof installerActor>>;
  applyRequest: MarketApplyRequest;
  packages: MarketPackage[];
}> {
  const actor = await installerActor(caller);
  const { locale } = actor.credentials;
  const rootKind = marketKindOf(request.artifact.id);
  const scopeReason = scopeUnsupportedReason(rootKind, actor.scope.kind, locale);
  if (scopeReason) {
    throw new HttpError(422, scopeReason, "MARKET_SCOPE_UNSUPPORTED");
  }
  if (!hasMarketOwner(rootKind)) {
    throw new HttpError(422, marketText(locale, "ownerUnavailable", { kind: rootKind }), "MARKET_OWNER_UNAVAILABLE");
  }
  if (request.operation === "install") ensureNotBuiltinForNewInstall(request.artifact.id, locale);
  if (request.coordinates.length > PANEL_UPLOAD_MAX_FILES) {
    throw new HttpError(409, marketText(locale, "bundleTooManyFiles", {
      count: String(request.coordinates.length), max: String(PANEL_UPLOAD_MAX_FILES),
    }), "MARKET_BUNDLE_TOO_MANY_FILES", { count: request.coordinates.length, maxFiles: PANEL_UPLOAD_MAX_FILES });
  }
  if (request.source === "public" && request.coordinates.some(item => item.source !== "public")) {
    throw new HttpError(409, marketText(locale, "sourceSnapshotChanged"), "MARKET_SOURCE_SNAPSHOT_CHANGED");
  }
  if (!request.coordinates.some(item =>
    item.source === request.source && item.id === request.artifact.id && item.version === request.artifact.version)) {
    throw new HttpError(400, marketText(locale, "rootMissing"), "MARKET_PACKAGE_MISSING");
  }

  const { indexes } = await fetchIndexesForRoot(request.source, locale, deps);
  const planned = await planMarketCatalog(indexes, {
    root: { source: request.source, id: request.artifact.id, version: request.artifact.version },
    platformVersion: readBuildInfo().version,
    scope: actor.scope.kind,
    isInstalledSatisfied: createInstalledDependencyMatcher(actor, request.choices),
  }).catch(error => {
    if (error instanceof MarketPackageError) {
      throw new HttpError(409, marketText(locale, "sourceSnapshotChanged"), "MARKET_SOURCE_SNAPSHOT_CHANGED");
    }
    throw error;
  });
  // Verify every planned coordinate matches the exact confirmed source and version set.
  if (planned.length !== request.coordinates.length) {
    throw new HttpError(409, marketText(locale, "sourceSnapshotChanged"), "MARKET_SOURCE_SNAPSHOT_CHANGED");
  }
  for (const step of planned) {
    const match = request.coordinates.find(item => item.id === step.id);
    if (!match || match.source !== step.source || match.version !== step.version) {
      throw new HttpError(409, marketText(locale, "sourceSnapshotChanged"), "MARKET_SOURCE_SNAPSHOT_CHANGED");
    }
  }
  const downloaded = await downloadVerifiedCoordinates(indexes, request.coordinates, locale, deps);
  const applyRequest: MarketApplyRequest = request.operation === "upgrade"
    ? { operation: "upgrade", instanceId: request.instanceId, artifact: request.artifact, choices: request.choices }
    : { operation: "install", artifact: request.artifact, choices: request.choices };
  return { actor, applyRequest, packages: downloaded.map(item => item.package) };
}

export async function prepareMarketCatalogPlanForm(
  credentials: AssistantCredentials,
  ref: { source: MarketSource; id: string; version?: string },
  incoming: RuntimeJsonObject,
  deps: MarketSourceFetchDeps = {},
) {
  const access = await marketReaderAccess(credentials, { includeDiskPlugins: false });
  const { locale } = credentials;
  if (marketBuiltinMap().has(ref.id)) {
    throw new HttpError(404, marketText(locale, "catalogEntryNotFound"), "MARKET_ENTRY_NOT_FOUND");
  }
  const { indexes, rootIndex, publicUnavailableReason } = await fetchIndexesForRoot(ref.source, locale, deps);
  const entry = rootIndex.entries.find(item => item.id === ref.id);
  if (!entry) throw new HttpError(404, marketText(locale, "catalogEntryNotFound"), "MARKET_ENTRY_NOT_FOUND");
  const buildVersion = readBuildInfo().version;
  // Version is selected at the catalog detail level; ignore any stale hidden draft value.
  const requestedVersion = ref.version?.trim() || undefined;
  const selectedRelease = resolveRequestedRelease(entry, requestedVersion, buildVersion, locale);
  const defaultPlatform = semver.parse(buildVersion) ? marketPlatformCore(buildVersion) : "";
  const platformVersion = typeof incoming.platformVersion === "string"
    ? incoming.platformVersion.trim()
    : defaultPlatform;
  const scope = naturalMarketScope(entry.kind, access.scope.kind);

  let plan: MarketCatalogPlanResult | undefined;
  let problem: string | undefined;
  if (!platformVersion) {
    problem = marketText(locale, "targetPlatformVersionRequired");
  } else {
    try {
      plan = await runPlanOnIndexes({
        source: ref.source, id: entry.id, version: selectedRelease.version, platformVersion, scope,
      }, indexes, rootIndex, publicUnavailableReason, locale);
    } catch (error) {
      problem = formatMarketPlanProblem(error, locale);
    }
  }
  return describeMarketCatalogPlan({
    source: ref.source, entry, selectedVersion: selectedRelease.version, platformVersion, scope,
    plan, problem, locale,
  });
}

export async function prepareMarketSourceForm(
  caller: MarketCaller,
  target: { source: MarketSource; id: string; version?: string },
  incoming: RuntimeJsonObject,
  deps: MarketSourceFetchDeps = {},
) {
  const actor = await installerActor(caller);
  const { locale } = actor.credentials;
  ensureNotBuiltinForNewInstall(target.id, locale);
  const { indexes, rootIndex, publicUnavailableReason } = await fetchIndexesForRoot(target.source, locale, deps);
  const entry = rootIndex.entries.find(item => item.id === target.id);
  if (!entry) throw new HttpError(404, marketText(locale, "catalogEntryNotFound"), "MARKET_ENTRY_NOT_FOUND");
  const buildVersion = readBuildInfo().version;
  // Version is selected at the catalog detail level; ignore any stale hidden draft value.
  const requestedVersion = target.version?.trim() || undefined;
  const selectedRelease = resolveRequestedRelease(entry, requestedVersion, buildVersion, locale);

  let plan: MarketPreflightResponse = [];
  let coordinates: MarketCatalogCoordinate[] = [];
  let problem: string | undefined;
  const unavailableReason = ownerUnavailableReason(entry.kind, actor.scope.kind, locale);
  if (unavailableReason) {
    problem = unavailableReason;
  } else {
    try {
      const draftRequest = marketDraftRequest(incoming, { id: entry.id, version: selectedRelease.version }, undefined);
      const catalogPlan = await runPlanOnIndexes({
        source: target.source, id: entry.id, version: selectedRelease.version,
        platformVersion: buildVersion, scope: actor.scope.kind,
      }, indexes, rootIndex, publicUnavailableReason, locale, createInstalledDependencyMatcher(actor, draftRequest.choices));
      enforceBundleFileCount(catalogPlan.steps.length, catalogPlan.crossScopeSteps, locale);
      coordinates = catalogPlan.steps.map(({ source, id, version }) => ({ source, id, version }));
      const downloaded = await downloadVerifiedCoordinates(indexes, coordinates, locale, deps);
      plan = await marketInstaller.preflight(
        actor,
        draftRequest,
        downloaded.map(item => item.package),
      );
    } catch (error) {
      problem = formatMarketPlanProblem(error, locale);
    }
  }
  const publication = actor.scope.kind === "domain"
    && (entry.kind === "application" || entry.kind === "component-package")
    ? await readFirstPublicationOptions(caller.credentials) : undefined;
  return describeMarketSourcePrepare({
    source: target.source, entry, selectedVersion: selectedRelease.version,
    coordinates, incoming, plan, publication, problem, locale,
  });
}

async function discoverUpgradeCandidates(
  actor: Awaited<ReturnType<typeof installerActor>>,
  instanceId: string,
  deps: MarketSourceFetchDeps,
) {
  const { locale } = actor.credentials;
  const installation = await marketInstallations.get(actor.credentials, instanceId);
  const availability = marketSourcesAvailability(deps.env);
  const configuredSources: MarketSource[] = [
    ...(availability.publicConfigured ? ["public" as const] : []),
    ...(availability.privateConfigured ? ["private" as const] : []),
  ];
  const fetched = await Promise.all(
    configuredSources.map(source => fetchMarketIndex(source, locale, deps)),
  );
  const indexes: MarketIndex[] = [];
  const sourceErrors: string[] = [];
  let publicUnavailableReason: string | undefined;
  for (const result of fetched) {
    if (result.ok) {
      indexes.push(result.index);
    } else if (result.configured) {
      sourceErrors.push(sourceReadErrorLine(result.source, result.reason, locale));
      if (result.source === "public") publicUnavailableReason = result.reason;
    }
  }

  const buildVersion = readBuildInfo().version;
  const candidates: MarketUpgradeVersionCandidate[] = [];
  const seenVersions = new Set<string>();
  let duplicateVersionConflict: string | undefined;
  for (const index of indexes) {
    const entry = index.entries.find(item => item.id === installation.id);
    if (!entry) continue;
    for (const release of entry.versions) {
      if (seenVersions.has(release.version)) {
        duplicateVersionConflict = `Market coordinate occurs in more than one index: ${installation.id}@${release.version}`;
        continue;
      }
      seenVersions.add(release.version);
      if (release.archived || compareMarketVersions(release.version, installation.version) <= 0) continue;
      candidates.push({
        source: index.source,
        release,
        compatible: currentPlatformCompatibility(release.platformRange, buildVersion),
      });
    }
  }
  candidates.sort((left, right) => compareMarketVersions(right.release.version, left.release.version));
  const recommended = candidates.find(candidate => candidate.compatible !== false);
  return { installation, indexes, sourceErrors, publicUnavailableReason, buildVersion, candidates, recommended, duplicateVersionConflict };
}

export async function listMarketUpgradeCandidates(
  caller: MarketCaller,
  instanceId: string,
  deps: MarketSourceFetchDeps = {},
): Promise<MarketUpgradeCandidatesResponse> {
  const actor = await installerActor(caller);
  const { installation, candidates, recommended, sourceErrors } = await discoverUpgradeCandidates(actor, instanceId, deps);
  return {
    installation,
    recommendedVersion: recommended?.release.version ?? null,
    candidates: candidates.map(({ source, release, compatible }) => ({
      source,
      version: release.version,
      platformRange: release.platformRange,
      title: release.title,
      description: release.description,
      compatible,
    })),
    sourceErrors,
  };
}

export async function preflightMarketSource(
  caller: MarketCaller,
  request: MarketSourcePreflightRequest,
  deps: MarketSourceFetchDeps = {},
): Promise<{
  source: MarketSource;
  artifact: { id: string; version: string };
  coordinates: MarketCatalogCoordinate[];
  plan: MarketPreflightResponse;
}> {
  const actor = await installerActor(caller);
  const { locale } = actor.credentials;
  const rootKind = marketKindOf(request.id);
  const scopeReason = scopeUnsupportedReason(rootKind, actor.scope.kind, locale);
  if (scopeReason) {
    throw new HttpError(422, scopeReason, "MARKET_SCOPE_UNSUPPORTED");
  }
  if (!hasMarketOwner(rootKind)) {
    throw new HttpError(422, marketText(locale, "ownerUnavailable", { kind: rootKind }), "MARKET_OWNER_UNAVAILABLE");
  }
  if (request.operation === "install") ensureNotBuiltinForNewInstall(request.id, locale);
  const { indexes, rootIndex, publicUnavailableReason } = await fetchIndexesForRoot(request.source, locale, deps);
  const catalogPlan = await runPlanOnIndexes({
    source: request.source,
    id: request.id,
    version: request.version,
    platformVersion: readBuildInfo().version,
    scope: actor.scope.kind,
  }, indexes, rootIndex, publicUnavailableReason, locale, createInstalledDependencyMatcher(actor, request.choices));
  enforceBundleFileCount(catalogPlan.steps.length, catalogPlan.crossScopeSteps, locale);
  const coordinates = catalogPlan.steps.map(({ source, id, version }) => ({ source, id, version }));
  const downloaded = await downloadVerifiedCoordinates(indexes, coordinates, locale, deps);
  const applyRequest: MarketApplyRequest = request.operation === "upgrade"
    ? { operation: "upgrade", instanceId: request.instanceId, artifact: { id: request.id, version: request.version }, choices: request.choices }
    : { operation: "install", artifact: { id: request.id, version: request.version }, choices: request.choices };
  const plan = await marketInstaller.preflight(actor, applyRequest, downloaded.map(item => item.package));
  return {
    source: request.source,
    artifact: { id: request.id, version: request.version },
    coordinates,
    plan,
  };
}

export async function prepareMarketUpgradeForm(
  caller: MarketCaller,
  instanceId: string,
  incoming: RuntimeJsonObject,
  deps: MarketSourceFetchDeps = {},
) {
  const actor = await installerActor(caller);
  const { locale } = actor.credentials;
  const {
    installation, indexes, sourceErrors, publicUnavailableReason, buildVersion, candidates, recommended, duplicateVersionConflict,
  } = await discoverUpgradeCandidates(actor, instanceId, deps);
  const requestedVersion = typeof incoming.version === "string" && incoming.version.trim()
    ? incoming.version.trim()
    : undefined;
  let selected: MarketUpgradeVersionCandidate | undefined;
  if (requestedVersion !== undefined) {
    selected = candidates.find(candidate => candidate.release.version === requestedVersion);
    if (!selected) {
      throw new HttpError(404, marketText(locale, "catalogVersionNotFound"), "MARKET_VERSION_NOT_FOUND");
    }
  } else {
    selected = recommended;
  }

  let plan: MarketPreflightResponse = [];
  let coordinates: MarketCatalogCoordinate[] = [];
  let problem: string | undefined = duplicateVersionConflict;
  const unavailableReason = ownerUnavailableReason(marketKindOf(installation.id), actor.scope.kind, locale);
  if (unavailableReason) {
    problem = unavailableReason;
  } else if (!selected) {
    if (!problem) {
      if (candidates.length > 0) {
        const latest = candidates[0]!.release;
        problem = marketText(locale, "upgradeNoCompatibleVersion", {
          latest: latest.version, range: latest.platformRange,
        });
      } else if (sourceErrors.length > 0) {
        problem = [marketText(locale, "upgradeSourceUnavailable"), ...sourceErrors].join("\n");
      } else {
        problem = marketText(locale, "upgradeAlreadyLatest", { version: installation.version });
      }
    }
  } else if (!problem) {
    const rootIndex = indexes.find(index => index.source === selected.source)!;
    const planIndexes = selected.source === "public" ? [rootIndex] : indexes;
    try {
      const draftRequest = marketDraftRequest(incoming, { id: installation.id, version: selected.release.version }, instanceId);
      const catalogPlan = await runPlanOnIndexes({
        source: selected.source, id: installation.id, version: selected.release.version,
        platformVersion: buildVersion, scope: actor.scope.kind,
      }, planIndexes, rootIndex, selected.source === "private" ? publicUnavailableReason : undefined, locale,
      createInstalledDependencyMatcher(actor, draftRequest.choices));
      enforceBundleFileCount(catalogPlan.steps.length, catalogPlan.crossScopeSteps, locale);
      coordinates = catalogPlan.steps.map(({ source, id, version }) => ({ source, id, version }));
      const downloaded = await downloadVerifiedCoordinates(planIndexes, coordinates, locale, deps);
      plan = await marketInstaller.preflight(
        actor,
        draftRequest,
        downloaded.map(item => item.package),
      );
    } catch (error) {
      problem = formatMarketPlanProblem(error, locale);
    }
  }

  return describeMarketUpgrade({
    installation,
    candidates,
    recommendedVersion: recommended?.release.version,
    selected,
    coordinates,
    incoming,
    plan,
    problem,
    sourceErrors: selected ? sourceErrors : [],
    locale,
  });
}

export async function applyMarketFromSource(
  caller: MarketCaller,
  request: MarketApplySourceRequest,
  deps: MarketSourceFetchDeps = {},
): Promise<MarketApplyResponse> {
  const { actor, applyRequest, packages } = await resolveAndFetchForSourceInstall(caller, request, deps);
  return marketInstaller.apply(actor, applyRequest, packages, "source");
}

export { fetchIndexesForRoot, enforceBundleFileCount, downloadVerifiedCoordinates, ensureNotBuiltinForNewInstall };

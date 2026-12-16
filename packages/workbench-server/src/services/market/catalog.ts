import AdmZip from "adm-zip";
import semver from "semver";
import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import {
  marketScopeKindSchema,
  type MarketApplyRequest, type MarketApplyResponse, type MarketApplySourceRequest, type MarketCatalogCoordinate,
  type MarketCatalogPlanRequestBody, type MarketDependencyConflictDetails, type MarketKind, type MarketPreflightResponse,
  type MarketScope, type MarketSourceState,
} from "@ontomato/contracts/market";
import { PANEL_UPLOAD_MAX_FILES } from "@ontomato/contracts/panel-upload";
import { readBuildInfo } from "../../content/build-info";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { readFirstPublicationOptions } from "../product-governance/authorization";
import { marketBuiltinMap } from "./builtins";
import { planMarketCatalog } from "./catalog-plan";
import {
  MARKET_PACKAGE_BYTE_LIMIT, MarketPackageError, MarketPlatformVersionError, marketKindOf, marketPlatformCore,
  supportsMarketPlatform,
  type MarketIndex, type MarketIndexEntry, type MarketIndexVersion, type MarketPackage, type MarketSource,
} from "./manifest";
import {
  describeMarketCatalogPlan, describeMarketSourcePrepare, marketDraftPins, marketDraftRequest, parseFlag,
} from "./panel-forms";
import { fetchMarketArtifact, fetchMarketIndex, marketSourcesAvailability, type MarketSourceFetchDeps } from "./sources";
import { marketText } from "./text";
import {
  formatMarketPlanProblem, hasMarketOwner, installerActor, marketInstaller, marketReaderAccess, type MarketCaller,
} from "./use-cases";

export interface MarketCatalogBrowseQuery {
  source: MarketSource;
  search?: string;
  kind?: MarketKind | "all";
  includeArchived?: boolean;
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
}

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
  artifact: MarketIndexVersion["artifact"];
  requires: Awaited<ReturnType<typeof planMarketCatalog>>[number]["requires"];
  siteInputs: Awaited<ReturnType<typeof planMarketCatalog>>[number]["siteInputs"];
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

export function currentPlatformCompatibility(range: string, buildVersion = readBuildInfo().version): boolean | null {
  return semver.parse(buildVersion) ? supportsMarketPlatform(range, buildVersion) : null;
}

function safeArtifactFilename(id: string, version: string, prefix = ""): string {
  return `${prefix}${id.replaceAll(":", "-")}-${version}.zip`;
}

function ownerUnavailableReason(kind: MarketKind, locale?: string): string | undefined {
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

export async function readMarketSourceState(
  credentials: AssistantCredentials,
  source: MarketSource,
  deps: MarketSourceFetchDeps = {},
): Promise<MarketSourceState> {
  await marketReaderAccess(credentials);
  const result = await fetchMarketIndex(source, credentials.locale, deps);
  if (!result.ok) {
    if (!result.configured) {
      return { source, configured: false, status: "unavailable", entryCount: 0 };
    }
    return {
      source, configured: true, status: "unavailable", entryCount: 0,
      reasonCode: result.reasonCode, reason: result.reason,
    };
  }
  const visible = visibleIndexEntries(result.index);
  return {
    source, configured: true,
    status: visible.length === 0 ? "empty" : "available",
    entryCount: visible.length,
  };
}

export async function readMarketSources(
  credentials: AssistantCredentials,
  deps: MarketSourceFetchDeps = {},
): Promise<MarketSourceState[]> {
  await marketReaderAccess(credentials);
  const { publicConfigured, privateConfigured } = marketSourcesAvailability(deps.env);
  const sources: MarketSource[] = [
    ...(publicConfigured ? ["public" as const] : []),
    ...(privateConfigured ? ["private" as const] : []),
  ];
  return Promise.all(sources.map(source => readMarketSourceState(credentials, source, deps)));
}

export async function browseMarketCatalog(
  credentials: AssistantCredentials,
  query: MarketCatalogBrowseQuery,
  deps: MarketSourceFetchDeps = {},
): Promise<{
  canChange: boolean;
  source: MarketSource;
  items: MarketCatalogItemSummary[];
}> {
  const access = await marketReaderAccess(credentials);
  const index = requireFetchedIndex(await fetchMarketIndex(query.source, credentials.locale, deps), credentials.locale);
  const needle = query.search?.trim().toLowerCase() ?? "";
  const buildVersion = readBuildInfo().version;
  const items: MarketCatalogItemSummary[] = [];
  for (const entry of visibleIndexEntries(index)) {
    if (query.kind && query.kind !== "all" && entry.kind !== query.kind) continue;
    const latestActive = entry.versions.find(item => !item.archived);
    const hasArchivedVersions = entry.versions.some(item => item.archived);
    if (!latestActive && !query.includeArchived) continue;
    const selected = latestActive ?? entry.versions[0]!;
    if (needle) {
      const haystack = [
        entry.id, selected.title, selected.description, entry.maintainer.name, ...selected.provides,
      ].join("\n").toLowerCase();
      if (!haystack.includes(needle)) continue;
    }
    const unavailableReason = ownerUnavailableReason(entry.kind, credentials.locale);
    items.push({
      source: query.source,
      id: entry.id,
      kind: entry.kind,
      maintainer: entry.maintainer,
      version: selected.version,
      title: selected.title,
      description: selected.description,
      platformRange: selected.platformRange,
      provides: selected.provides,
      archived: latestActive === undefined,
      hasArchivedVersions,
      versionCount: query.includeArchived ? entry.versions.length : entry.versions.filter(item => !item.archived).length,
      compatible: currentPlatformCompatibility(selected.platformRange, buildVersion),
      installSupported: unavailableReason === undefined,
      ...(unavailableReason && { installUnavailableReason: unavailableReason }),
    });
  }
  return { canChange: access.canChange, source: query.source, items };
}

export async function readMarketCatalogEntry(
  credentials: AssistantCredentials,
  ref: { source: MarketSource; id: string; version?: string },
  deps: MarketSourceFetchDeps = {},
) {
  const access = await marketReaderAccess(credentials);
  if (marketBuiltinMap().has(ref.id)) {
    throw new HttpError(404, marketText(credentials.locale, "catalogEntryNotFound"), "MARKET_ENTRY_NOT_FOUND");
  }
  const index = requireFetchedIndex(await fetchMarketIndex(ref.source, credentials.locale, deps), credentials.locale);
  const entry = index.entries.find(item => item.id === ref.id);
  if (!entry) {
    throw new HttpError(404, marketText(credentials.locale, "catalogEntryNotFound"), "MARKET_ENTRY_NOT_FOUND");
  }
  const release = ref.version
    ? entry.versions.find(item => item.version === ref.version)
    : (entry.versions.find(item => !item.archived) ?? entry.versions[0]);
  if (!release) {
    throw new HttpError(404, marketText(credentials.locale, "catalogVersionNotFound"), "MARKET_ENTRY_NOT_FOUND");
  }
  const unavailableReason = ownerUnavailableReason(entry.kind, credentials.locale);
  return {
    canChange: access.canChange,
    scope: access.scope,
    source: ref.source,
    entry,
    release,
    hasArchivedVersions: entry.versions.some(item => item.archived),
    compatible: currentPlatformCompatibility(release.platformRange),
    installSupported: unavailableReason === undefined,
    ...(unavailableReason && { installUnavailableReason: unavailableReason }),
  };
}

export async function readMarketCatalogVersions(
  credentials: AssistantCredentials,
  ref: { source: MarketSource; id: string; includeArchived?: boolean },
  deps: MarketSourceFetchDeps = {},
) {
  const detail = await readMarketCatalogEntry(credentials, { source: ref.source, id: ref.id }, deps);
  const buildVersion = readBuildInfo().version;
  const versions = ref.includeArchived ? detail.entry.versions : detail.entry.versions.filter(item => !item.archived);
  return {
    source: detail.source,
    entry: detail.entry,
    installSupported: detail.installSupported,
    versions: versions.map(release => ({
      ...release,
      compatible: currentPlatformCompatibility(release.platformRange, buildVersion),
    })),
  };
}

async function runPlanOnIndexes(
  request: MarketCatalogPlanRequestBody,
  indexes: readonly MarketIndex[],
  rootIndex: MarketIndex,
  publicUnavailableReason: string | undefined,
  locale: string | undefined,
): Promise<MarketCatalogPlanResult> {
  const pinnedVersions = request.versions && Object.keys(request.versions).length
    ? new Map(Object.entries(request.versions))
    : undefined;
  let planned: Awaited<ReturnType<typeof planMarketCatalog>>;
  try {
    planned = await planMarketCatalog(indexes, {
      root: { source: request.source, id: request.id, version: request.version },
      platformVersion: request.platformVersion,
      scope: request.scope,
      versions: pinnedVersions,
      includeOptional: request.includeOptional ? () => true : undefined,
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
    const unavailableReason = ownerUnavailableReason(found.entry.kind, locale);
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
      artifact: step.artifact,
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
    maxBytes: MARKET_PACKAGE_BYTE_LIMIT,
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
  await marketReaderAccess(credentials);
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
): Promise<Array<{ coordinate: MarketCatalogCoordinate; package: MarketPackage; bytes: Buffer }>> {
  let remaining = MARKET_PACKAGE_BYTE_LIMIT;
  let totalBytes = 0;
  const results: Array<{ coordinate: MarketCatalogCoordinate; package: MarketPackage; bytes: Buffer }> = [];
  for (const coordinate of coordinates) {
    const found = releaseOf(indexes, coordinate);
    if (!found) {
      throw new HttpError(409, marketText(locale, "sourceSnapshotChanged"), "MARKET_SOURCE_SNAPSHOT_CHANGED");
    }
    const fetched = await fetchMarketArtifact(coordinate.source, coordinate.id, found.release, {
      locale, maxBytes: remaining, deps,
    });
    totalBytes += fetched.bytes.byteLength;
    remaining -= fetched.bytes.byteLength;
    if (totalBytes > MARKET_PACKAGE_BYTE_LIMIT) {
      throw new HttpError(413, marketText(locale, "bundleTooLarge", {
        limitMiB: String(Math.round(MARKET_PACKAGE_BYTE_LIMIT / (1024 * 1024))),
      }), "MARKET_BUNDLE_TOO_LARGE", { totalBytes, maxBytes: MARKET_PACKAGE_BYTE_LIMIT, count: coordinates.length });
    }
    results.push({ coordinate, ...fetched });
  }
  return results;
}

export async function downloadMarketBundle(
  credentials: AssistantCredentials,
  request: MarketCatalogPlanRequestBody,
  deps: MarketSourceFetchDeps = {},
): Promise<{ bytes: Buffer; mime: "application/zip"; suggestedName: string }> {
  await marketReaderAccess(credentials);
  const { plan, indexes } = await resolvePlanWithIndexes(request, credentials.locale, deps);
  enforceBundleFileCount(plan.steps.length, plan.crossScopeSteps, credentials.locale);
  const downloaded = await downloadVerifiedCoordinates(indexes, plan.steps, credentials.locale, deps);
  const zip = new AdmZip();
  downloaded.forEach(({ coordinate, bytes }, position) => {
    const prefix = `${String(position + 1).padStart(2, "0")}-`;
    zip.addFile(safeArtifactFilename(coordinate.id, coordinate.version, prefix), bytes);
  });
  return {
    bytes: zip.toBuffer(),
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
  const pinned = new Map(request.coordinates.map(item => [item.id, item.version]));
  const packageInputTargetId = (from: { id: string; version: string }, key: string) => {
    for (const index of indexes) {
      const release = index.entries.find(entry => entry.id === from.id)?.versions.find(item => item.version === from.version);
      const input = release?.inputs.find(item => item.key === key && item.type === "package");
      if (input?.type === "package") return input.id;
    }
    return undefined;
  };
  const planned = await planMarketCatalog(indexes, {
    root: { source: request.source, id: request.artifact.id, version: request.artifact.version },
    platformVersion: readBuildInfo().version,
    scope: actor.scope.kind,
    versions: pinned,
    includeOptional: (from, key) => {
      const targetId = packageInputTargetId(from, key);
      return targetId !== undefined && pinned.has(targetId);
    },
  }).catch(error => {
    if (error instanceof MarketPackageError) {
      throw new HttpError(409, marketText(locale, "sourceSnapshotChanged"), "MARKET_SOURCE_SNAPSHOT_CHANGED");
    }
    throw error;
  });
  // Verify every requested coordinate exists in the fresh index and matches its exact source and version.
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

export async function preflightMarketFromSource(
  caller: MarketCaller,
  request: MarketApplySourceRequest,
  deps: MarketSourceFetchDeps = {},
): Promise<MarketPreflightResponse> {
  const { actor, applyRequest, packages } = await resolveAndFetchForSourceInstall(caller, request, deps);
  return marketInstaller.preflight(actor, applyRequest, packages);
}

export async function prepareMarketCatalogPlanForm(
  credentials: AssistantCredentials,
  ref: { source: MarketSource; id: string },
  incoming: RuntimeJsonObject,
  deps: MarketSourceFetchDeps = {},
) {
  const access = await marketReaderAccess(credentials);
  const { locale } = credentials;
  if (marketBuiltinMap().has(ref.id)) {
    throw new HttpError(404, marketText(locale, "catalogEntryNotFound"), "MARKET_ENTRY_NOT_FOUND");
  }
  const { indexes, rootIndex, publicUnavailableReason } = await fetchIndexesForRoot(ref.source, locale, deps);
  const entry = rootIndex.entries.find(item => item.id === ref.id);
  if (!entry) throw new HttpError(404, marketText(locale, "catalogEntryNotFound"), "MARKET_ENTRY_NOT_FOUND");
  const defaultRelease = entry.versions.find(item => !item.archived) ?? entry.versions[0]!;
  const incomingVersion = typeof incoming.version === "string" ? incoming.version : undefined;
  const selectedRelease = (incomingVersion ? entry.versions.find(item => item.version === incomingVersion) : undefined) ?? defaultRelease;
  const showArchived = parseFlag(incoming.showArchived, false) || selectedRelease.archived;
  const includeOptional = parseFlag(incoming.includeOptional, false);
  const buildVersion = readBuildInfo().version;
  const defaultPlatform = semver.parse(buildVersion) ? marketPlatformCore(buildVersion) : "5.0.0";
  const platformVersion = typeof incoming.platformVersion === "string" && incoming.platformVersion.trim()
    ? incoming.platformVersion.trim() : defaultPlatform;
  const scope = marketScopeKindSchema.safeParse(incoming.scope).data ?? access.scope.kind;
  const pins = marketDraftPins(incoming);

  let plan: MarketCatalogPlanResult | undefined;
  let problem: string | undefined;
  try {
    plan = await runPlanOnIndexes({
      source: ref.source, id: entry.id, version: selectedRelease.version, platformVersion, scope,
      ...(Object.keys(pins).length > 0 && { versions: pins }),
      includeOptional,
    }, indexes, rootIndex, publicUnavailableReason, locale);
  } catch (error) {
    problem = formatMarketPlanProblem(error, locale);
  }
  return describeMarketCatalogPlan({
    source: ref.source, entry, indexes, selectedVersion: selectedRelease.version, platformVersion, scope,
    showArchived, includeOptional, pins, plan, problem, locale,
  });
}

export async function prepareMarketSourceForm(
  caller: MarketCaller,
  target: { source: MarketSource; id: string; version?: string; instanceId?: string },
  incoming: RuntimeJsonObject,
  deps: MarketSourceFetchDeps = {},
) {
  const actor = await installerActor(caller);
  const { locale } = actor.credentials;
  if (!target.instanceId) ensureNotBuiltinForNewInstall(target.id, locale);
  const { indexes, rootIndex, publicUnavailableReason } = await fetchIndexesForRoot(target.source, locale, deps);
  const entry = rootIndex.entries.find(item => item.id === target.id);
  if (!entry) throw new HttpError(404, marketText(locale, "catalogEntryNotFound"), "MARKET_ENTRY_NOT_FOUND");
  const defaultRelease = entry.versions.find(item => !item.archived) ?? entry.versions[0]!;
  const requestedVersion = (typeof incoming.version === "string" ? incoming.version : target.version);
  const selectedRelease = (requestedVersion ? entry.versions.find(item => item.version === requestedVersion) : undefined) ?? defaultRelease;
  const showArchived = parseFlag(incoming.showArchived, false) || selectedRelease.archived;
  const includeOptional = parseFlag(incoming.includeOptional, false);
  const hasOptionalDeps = selectedRelease.inputs.some(input => input.type === "package" && !input.required);

  let plan: MarketPreflightResponse = [];
  let coordinates: MarketCatalogCoordinate[] = [];
  let problem: string | undefined;
  const unavailableReason = ownerUnavailableReason(entry.kind, locale);
  if (unavailableReason) {
    problem = unavailableReason;
  } else {
    try {
      const catalogPlan = await runPlanOnIndexes({
        source: target.source, id: entry.id, version: selectedRelease.version,
        platformVersion: readBuildInfo().version, scope: actor.scope.kind, includeOptional,
      }, indexes, rootIndex, publicUnavailableReason, locale);
      enforceBundleFileCount(catalogPlan.steps.length, catalogPlan.crossScopeSteps, locale);
      coordinates = catalogPlan.steps.map(({ source, id, version }) => ({ source, id, version }));
      const downloaded = await downloadVerifiedCoordinates(indexes, coordinates, locale, deps);
      plan = await marketInstaller.preflight(
        actor,
        marketDraftRequest(incoming, { id: entry.id, version: selectedRelease.version }, target.instanceId),
        downloaded.map(item => item.package),
      );
    } catch (error) {
      problem = formatMarketPlanProblem(error, locale);
    }
  }
  const publication = !target.instanceId && actor.scope.kind === "domain"
    ? await readFirstPublicationOptions(caller.credentials) : undefined;
  return describeMarketSourcePrepare({
    source: target.source, entry, selectedVersion: selectedRelease.version, showArchived, includeOptional,
    hasOptionalDeps, coordinates, instanceId: target.instanceId, incoming, plan, publication, problem, locale,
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

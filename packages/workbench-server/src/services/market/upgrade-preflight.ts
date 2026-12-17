import {
  marketPlatformUpgradePreflightRequestSchema,
  type MarketArchitecture,
  type MarketBuiltinEntry,
  type MarketInstallation,
  type MarketPlatformUpgradePreflightResponse,
  type MarketPluginRuntimeFact,
  type MarketSourceState,
  type MarketTargetPluginSpi,
  type MarketUpgradeBuiltinHandoff,
  type MarketUpgradeCandidate,
  type MarketUpgradePreflightRow,
  type MarketUpgradeUnconfirmedFact,
} from "@ontomato/contracts/market";
import { readBuildInfo } from "../../content/build-info";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { conflictingMarketPackageIds } from "./catalog-plan";
import { diskPluginInstanceId } from "./disk-plugin-id";
import {
  installedExecutionEngineId,
  readDeploymentPluginRuntimes,
  type DeploymentPluginsSnapshot,
} from "./execution-engine-owner";
import { inspectExecutionEnginePackage } from "./execution-engine-package";
import { readMarketUpgradeInventory, type MarketUpgradeInventory } from "./installation-store";
import { installedJavaPluginId } from "./java-plugin-owners";
import { inspectJavaPluginPackage } from "./java-plugin-package";
import {
  compareMarketVersions,
  marketKindOf,
  supportsMarketPlatform,
  type MarketIndex,
  type MarketPackage,
  type MarketSource,
} from "./manifest";
import { marketKindLabel } from "./panel-rows";
import { fetchMarketIndex, marketSourcesAvailability, type MarketSourceFetchDeps } from "./sources";
import { marketText } from "./text";
import { marketArchivesAsync, mergeDeploymentInstallations } from "./use-cases";

export interface MarketUpgradePreflightDeps {
  readInventory?: (credentials: AssistantCredentials) => Promise<MarketUpgradeInventory>;
  readDiskPlugins?: (credentials: AssistantCredentials) => Promise<DeploymentPluginsSnapshot>;
  currentVersion?: () => string;
  sourceDeps?: MarketSourceFetchDeps;
}

function installedDiskPluginId(installation: Pick<MarketInstallation, "id" | "products">): string | undefined {
  return marketKindOf(installation.id) === "execution-engine-adapter"
    ? installedExecutionEngineId(installation)
    : installedJavaPluginId(installation);
}

function parseUpgradeRequest(rawInput: unknown, locale?: string) {
  const parsed = marketPlatformUpgradePreflightRequestSchema.safeParse(rawInput);
  if (parsed.success) return parsed.data;
  const first = parsed.error.issues[0];
  const rootField = first?.path[0];
  if (rootField === "targetRelease") {
    throw new HttpError(400, marketText(locale, "upgradeInvalidTargetRelease"), "MARKET_TARGET_RELEASE_INVALID");
  }
  if (rootField === "targetVersion") {
    throw new HttpError(400, marketText(locale, "upgradeInvalidTargetVersion"), "MARKET_TARGET_VERSION_INVALID");
  }
  if (rootField === "targetBuiltins") {
    throw new HttpError(400, marketText(locale, "upgradeInvalidTargetBuiltins"), "MARKET_TARGET_BUILTINS_INVALID");
  }
  throw new HttpError(400, first?.message ?? "Invalid platform upgrade preflight request", "INVALID_REQUEST");
}

function buildBuiltinHandoff(
  entry: MarketBuiltinEntry,
  installation: MarketInstallation,
  locale?: string,
): MarketUpgradeBuiltinHandoff {
  const checklist: string[] = [];
  const installedProducts = installation.products
    .filter(product => product.ownership === "installed")
    .map(product => `${product.kind}:${product.id}`);
  if (installedProducts.length > 0) {
    checklist.push(marketText(locale, "upgradeChecklistReferences", {
      products: installedProducts.join(", "),
      builtinId: entry.builtinId,
    }));
  }
  const inputKeys = Object.keys(installation.inputs);
  if (inputKeys.length > 0) {
    checklist.push(marketText(locale, "upgradeChecklistInputs", {
      inputs: inputKeys.join(", "),
      builtinId: entry.builtinId,
    }));
  }
  if (installation.grants.length > 0) {
    checklist.push(marketText(locale, "upgradeChecklistGrants", {
      count: String(installation.grants.length),
      builtinId: entry.builtinId,
    }));
  }
  checklist.push(marketText(locale, "upgradeChecklistRetire", { builtinId: entry.builtinId }));
  return {
    builtinId: entry.builtinId,
    guidance: entry.handoff,
    checklist,
  };
}

function findCompatibleCandidates(
  installation: MarketInstallation,
  suppliedById: ReadonlyMap<string, readonly MarketPackage[]>,
  indexes: readonly MarketIndex[],
  conflictingIds: ReadonlySet<string>,
  targetVersion: string,
  targetPluginSpi: MarketTargetPluginSpi,
  targetArchitecture?: MarketArchitecture,
): MarketUpgradeCandidate[] {
  const kind = marketKindOf(installation.id);
  const candidates: MarketUpgradeCandidate[] = [];
  const seenVersions = new Set<string>();

  for (const pack of suppliedById.get(installation.id) ?? []) {
    const { version, platformRange } = pack.manifest;
    if (compareMarketVersions(version, installation.version) <= 0) continue;
    if (!supportsMarketPlatform(platformRange, targetVersion)) continue;
    if (seenVersions.has(version)) continue;

    let matchLevel: MarketUpgradeCandidate["matchLevel"] = "artifact_checked";
    let ownerConfirmed = false;
    let unconfirmedFacts: MarketUpgradeUnconfirmedFact[] = [];
    if (kind === "identity-plugin" || kind === "data-adapter") {
      const targetSpiVersion = kind === "identity-plugin"
        ? targetPluginSpi.identityApiVersion
        : targetPluginSpi.adapterApiVersion;
      let inspected;
      try {
        inspected = inspectJavaPluginPackage(pack, {
          checkApiCompatibility: false,
          ...(targetSpiVersion !== undefined ? { expectedApiVersion: targetSpiVersion } : {}),
        });
      } catch {
        continue;
      }
      if (targetSpiVersion !== undefined) {
        if (!inspected.apiCompatible) continue;
        ownerConfirmed = true;
      } else {
        matchLevel = "range_only";
        unconfirmedFacts = ["owner_spi"];
      }
    } else if (kind === "execution-engine-adapter") {
      const expectedEngineId = installedExecutionEngineId(installation);
      const targetSpiVersion = targetPluginSpi.executionEngineApiVersion;
      let inspected;
      try {
        inspected = inspectExecutionEnginePackage(pack, {
          checkApiCompatibility: false,
          ...(targetSpiVersion !== undefined ? { expectedApiVersion: targetSpiVersion } : {}),
        });
      } catch {
        continue;
      }
      if (expectedEngineId && inspected.engineId !== expectedEngineId) continue;
      if (targetSpiVersion !== undefined && !inspected.apiCompatible) continue;
      if (
        inspected.architectures?.length
        && targetArchitecture !== undefined
        && !inspected.architectures.includes(targetArchitecture)
      ) {
        continue;
      }
      const spiMissing = targetSpiVersion === undefined;
      const archMissing = Boolean(inspected.architectures?.length) && targetArchitecture === undefined;
      if (spiMissing || archMissing) {
        matchLevel = "range_only";
        ownerConfirmed = false;
        unconfirmedFacts = ["owner_engine"];
      } else {
        ownerConfirmed = true;
      }
    }

    seenVersions.add(version);
    candidates.push({
      source: "file",
      id: installation.id,
      version,
      platformRange,
      matchLevel,
      ownerConfirmed,
      unconfirmedFacts,
      unmappedInputs: [],
      dependencyIssues: [],
      requiredDependencies: [],
    });
  }

  if (!conflictingIds.has(installation.id)) {
    const allowedSources: MarketSource[] = installation.sourceLevel === "public" ? ["public"] : ["private", "public"];
    for (const source of allowedSources) {
      const entry = indexes.find(item => item.source === source)?.entries.find(item => item.id === installation.id);
      if (!entry) continue;
      for (const release of entry.versions) {
        if (release.archived) continue;
        if (compareMarketVersions(release.version, installation.version) <= 0) continue;
        if (!supportsMarketPlatform(release.platformRange, targetVersion)) continue;
        if (seenVersions.has(release.version)) continue;
        seenVersions.add(release.version);
        candidates.push({
          source,
          id: installation.id,
          version: release.version,
          platformRange: release.platformRange,
          matchLevel: "range_only",
          ownerConfirmed: false,
          unconfirmedFacts: ["range_only_candidate"],
          unmappedInputs: [],
          dependencyIssues: [],
          requiredDependencies: [],
        });
      }
    }
  }

  candidates.sort((left, right) => compareMarketVersions(right.version, left.version));
  return candidates;
}

export async function runPlatformUpgradePreflight(
  credentials: AssistantCredentials,
  rawInput: unknown,
  preparedFiles: readonly Buffer[] = [],
  deps: MarketUpgradePreflightDeps = {},
): Promise<MarketPlatformUpgradePreflightResponse> {
  const { locale } = credentials;
  const request = parseUpgradeRequest(rawInput, locale);
  const preparedPackages = preparedFiles.length > 0 ? await marketArchivesAsync(preparedFiles, locale) : [];
  const currentVersion = (deps.currentVersion ?? (() => readBuildInfo().version))();
  const effectiveTargetSpi: MarketTargetPluginSpi = {
    ...request.targetBuiltins.targetPluginSpi,
    ...request.targetPluginSpi,
  };

  const inventory = await (deps.readInventory ?? readMarketUpgradeInventory)(credentials);
  const diskSnapshot = inventory.scope.kind === "deployment"
    ? await (deps.readDiskPlugins ?? readDeploymentPluginRuntimes)(credentials)
    : undefined;
  if (
    inventory.scope.kind === "deployment"
    && (!diskSnapshot?.pluginRuntime.readable || diskSnapshot.pluginRuntime.executionEngineReadable === false)
  ) {
    throw new HttpError(
      503,
      !diskSnapshot?.pluginRuntime.readable
        ? (diskSnapshot?.pluginRuntime.error ?? marketText(locale, "pluginRuntimeUnavailable"))
        : (diskSnapshot.pluginRuntime.executionEngineError ?? marketText(locale, "executionEngineRuntimeUnavailable")),
      "MARKET_PLUGIN_RUNTIME_UNAVAILABLE",
    );
  }
  const installations = inventory.scope.kind === "deployment" && diskSnapshot
    ? mergeDeploymentInstallations(inventory.installations, diskSnapshot.installations)
    : inventory.installations;

  // Fail closed (503) if an execution engine has a diskProblem that prevented synthesizing a valid installation
  // (e.g., corrupt/missing slot JSON or missing/corrupt ontoplato-market.json).
  // When ontoplato-market.json is valid (installation exists) and only payload/adapter.json is corrupt,
  // handle that single row as candidate_unconfirmed(["owner_engine"]) without blocking healthy plugins.
  if (inventory.scope.kind === "deployment" && diskSnapshot) {
    const installationInstanceIds = new Set(installations.map(item => item.instanceId));
    const installationKeys = new Set(installations.map(item => {
      const k = marketKindOf(item.id);
      return `${k}:${installedDiskPluginId(item) ?? ""}`;
    }));
    const unidentifiableBrokenEngine = diskSnapshot.pluginRuntime.plugins.find(fact =>
      fact.kind === "execution-engine-adapter"
      && Boolean(fact.diskProblem)
      && !(fact.instanceId && installationInstanceIds.has(fact.instanceId))
      && !installationKeys.has(`${fact.kind}:${fact.pluginId}`),
    );
    if (unidentifiableBrokenEngine) {
      throw new HttpError(
        503,
        `${unidentifiableBrokenEngine.pluginId}: ${unidentifiableBrokenEngine.diskProblem!}`,
        "MARKET_PLUGIN_RUNTIME_UNAVAILABLE",
      );
    }
  }

  const pluginRuntime = diskSnapshot?.pluginRuntime;
  const runtimeByInstance = new Map<string, MarketPluginRuntimeFact>();
  const runtimeByKey = new Map<string, MarketPluginRuntimeFact>();
  for (const fact of pluginRuntime?.plugins ?? []) {
    if (fact.instanceId) runtimeByInstance.set(fact.instanceId, fact);
    runtimeByKey.set(`${fact.kind}:${fact.pluginId}`, fact);
  }

  const availability = marketSourcesAvailability(deps.sourceDeps?.env);
  const configuredSources: MarketSource[] = [
    ...(availability.publicConfigured ? (["public"] as const) : []),
    ...(availability.privateConfigured ? (["private"] as const) : []),
  ];
  const fetched = await Promise.all(configuredSources.map(source => fetchMarketIndex(source, locale, deps.sourceDeps)));

  const sources: MarketSourceState[] = [];
  const indexes: MarketIndex[] = [];
  const unavailableSources = new Set<MarketSource>();
  for (const result of fetched) {
    if (result.ok) {
      indexes.push(result.index);
      sources.push({
        source: result.source,
        configured: true,
        status: result.index.entries.length === 0 ? "empty" : "available",
        entryCount: result.index.entries.length,
      });
    } else if (result.configured) {
      unavailableSources.add(result.source);
      sources.push({
        source: result.source,
        configured: true,
        status: "unavailable",
        entryCount: 0,
        reasonCode: result.reasonCode,
        reason: result.reason,
      });
    }
  }

  const conflictingIds = conflictingMarketPackageIds(indexes);
  const targetBuiltinMap = new Map(request.targetBuiltins.builtins.map(entry => [entry.id, entry]));
  const targetBuiltinExecutionEngines = request.targetBuiltins.builtinExecutionEngines !== undefined
    ? new Set(request.targetBuiltins.builtinExecutionEngines)
    : undefined;

  const suppliedById = new Map<string, MarketPackage[]>();
  for (const pack of preparedPackages) {
    const list = suppliedById.get(pack.manifest.id) ?? [];
    list.push(pack);
    suppliedById.set(pack.manifest.id, list);
  }
  for (const list of suppliedById.values()) {
    list.sort((left, right) => compareMarketVersions(right.manifest.version, left.manifest.version));
  }

  const rows: MarketUpgradePreflightRow[] = [];

  for (const installation of installations) {
    const kind = marketKindOf(installation.id);
    const base = {
      scope: installation.scope,
      instanceId: installation.instanceId,
      id: installation.id,
      kind,
      title: installation.title ?? installation.id,
      installedVersion: installation.version,
      platformRange: installation.platformRange,
      targetVersion: request.targetVersion,
    };

    // 1. Target release absorbed this package as a built-in.
    const builtin = targetBuiltinMap.get(installation.id);
    if (builtin) {
      rows.push({
        ...base,
        verdict: "builtin_absorbed",
        reason: marketText(locale, "upgradeReasonBuiltinAbsorbed", {
          builtinId: builtin.builtinId,
          targetVersion: request.targetVersion,
        }),
        candidates: [],
        unconfirmedFacts: [],
        handoff: buildBuiltinHandoff(builtin, installation, locale),
      });
      continue;
    }

    // 1b. External execution engine adapter colliding with a target built-in engine slot name (not same-ID absorption).
    if (kind === "execution-engine-adapter") {
      const engineId = installedExecutionEngineId(installation);
      if (engineId && targetBuiltinExecutionEngines?.has(engineId)) {
        rows.push({
          ...base,
          verdict: "platform_incompatible",
          reason: marketText(locale, "upgradeReasonExecutionEngineBuiltinConflict", {
            engineId,
            targetVersion: request.targetVersion,
          }),
          candidates: [],
          unconfirmedFacts: [],
        });
        continue;
      }
    }

    const relevantSourceUnavailable = unavailableSources.has(installation.sourceLevel)
      || (installation.sourceLevel === "private" && unavailableSources.has("public"));

    // 2. Installed version's platformRange does not support the target platform version.
    if (!supportsMarketPlatform(installation.platformRange, request.targetVersion)) {
      const candidates = findCompatibleCandidates(
        installation, suppliedById, indexes, conflictingIds, request.targetVersion, effectiveTargetSpi, request.targetArchitecture,
      );
      const unconfirmedFacts: MarketUpgradeUnconfirmedFact[] =
        relevantSourceUnavailable && candidates.length === 0 ? ["source_unavailable"] : [];
      const reasonKey = candidates.length > 0
        ? "upgradeReasonPlatformIncompatibleWithCandidates"
        : relevantSourceUnavailable
          ? "upgradeReasonPlatformIncompatibleSourceUnavailable"
          : "upgradeReasonPlatformIncompatibleNoCandidates";
      rows.push({
        ...base,
        verdict: "platform_incompatible",
        reason: marketText(locale, reasonKey, {
          installedVersion: installation.version,
          platformRange: installation.platformRange,
          targetVersion: request.targetVersion,
        }),
        candidates,
        unconfirmedFacts,
      });
      continue;
    }

    // 3. Java plugins: compare every on-disk plugin JAR's SPI version against targetPluginSpi (never fall back to startup SPI).
    if (kind === "identity-plugin" || kind === "data-adapter") {
      const pluginId = installedJavaPluginId(installation);
      const runtimeFact = runtimeByInstance.get(installation.instanceId)
        ?? (pluginId ? runtimeByKey.get(`${kind}:${pluginId}`) : undefined);
      const targetSpiVersion = kind === "identity-plugin"
        ? effectiveTargetSpi.identityApiVersion
        : effectiveTargetSpi.adapterApiVersion;
      const diskUnreadable = !pluginRuntime?.readable || !runtimeFact
        || runtimeFact.runtimeStatus === "unavailable"
        || runtimeFact.pendingStatus === null
        || runtimeFact.diskPresent === false;

      if (diskUnreadable) {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: runtimeFact?.failureReason ?? marketText(locale, "upgradeReasonPluginRuntimeUnconfirmed", {
            targetVersion: request.targetVersion,
            kind: marketKindLabel(kind, locale),
          }),
          candidates: [],
          unconfirmedFacts: ["runtime_facts"],
        });
        continue;
      }

      const diskApiVersions = runtimeFact.diskDeclaredApiVersions !== undefined
        ? runtimeFact.diskDeclaredApiVersions
        : runtimeFact.diskDeclaredApiVersion !== undefined
          ? [runtimeFact.diskDeclaredApiVersion]
          : [];
      const mismatchedApi = targetSpiVersion !== undefined
        ? diskApiVersions.find(declared => declared !== String(targetSpiVersion))
        : undefined;

      if (mismatchedApi !== undefined) {
        const candidates = findCompatibleCandidates(
          installation, suppliedById, indexes, conflictingIds, request.targetVersion, effectiveTargetSpi, request.targetArchitecture,
        );
        rows.push({
          ...base,
          verdict: "platform_incompatible",
          reason: marketText(locale, "upgradeReasonPluginSpiIncompatible", {
            declared: mismatchedApi,
            expected: String(targetSpiVersion!),
            targetVersion: request.targetVersion,
          }),
          candidates,
          unconfirmedFacts: relevantSourceUnavailable && candidates.length === 0 ? ["source_unavailable"] : [],
        });
        continue;
      }

      if (runtimeFact.diskMissingApiVersionHeader === true || diskApiVersions.length === 0 || targetSpiVersion === undefined) {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: marketText(locale, "upgradeReasonPluginTargetSpiUnconfirmed", {
            targetVersion: request.targetVersion,
            kind: marketKindLabel(kind, locale),
          }),
          candidates: [],
          unconfirmedFacts: ["owner_spi"],
        });
        continue;
      }
    }

    // 3b. Execution engine adapters: compare on-disk SPI version and architectures against target release facts.
    if (kind === "execution-engine-adapter") {
      const engineId = installedExecutionEngineId(installation);
      const runtimeFact = runtimeByInstance.get(installation.instanceId)
        ?? (engineId ? runtimeByKey.get(`${kind}:${engineId}`) : undefined);
      if (runtimeFact?.diskProblem) {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: runtimeFact.diskProblem,
          candidates: [],
          unconfirmedFacts: ["owner_engine"],
        });
        continue;
      }
      const targetSpiVersion = effectiveTargetSpi.executionEngineApiVersion;
      const diskUnreadable = pluginRuntime?.executionEngineReadable === false || !runtimeFact
        || runtimeFact.runtimeStatus === "unavailable"
        || runtimeFact.pendingStatus === null
        || runtimeFact.diskPresent === false;

      if (diskUnreadable) {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: runtimeFact?.failureReason ?? marketText(locale, "upgradeReasonPluginRuntimeUnconfirmed", {
            targetVersion: request.targetVersion,
            kind: marketKindLabel(kind, locale),
          }),
          candidates: [],
          unconfirmedFacts: ["runtime_facts"],
        });
        continue;
      }

      if (
        targetSpiVersion !== undefined
        && runtimeFact.diskDeclaredApiVersion !== undefined
        && runtimeFact.diskDeclaredApiVersion !== String(targetSpiVersion)
      ) {
        const candidates = findCompatibleCandidates(
          installation, suppliedById, indexes, conflictingIds, request.targetVersion, effectiveTargetSpi, request.targetArchitecture,
        );
        rows.push({
          ...base,
          verdict: "platform_incompatible",
          reason: marketText(locale, "upgradeReasonPluginSpiIncompatible", {
            declared: runtimeFact.diskDeclaredApiVersion,
            expected: String(targetSpiVersion),
            targetVersion: request.targetVersion,
          }),
          candidates,
          unconfirmedFacts: relevantSourceUnavailable && candidates.length === 0 ? ["source_unavailable"] : [],
        });
        continue;
      }

      if (
        runtimeFact.diskArchitectures?.length
        && request.targetArchitecture !== undefined
        && !runtimeFact.diskArchitectures.includes(request.targetArchitecture)
      ) {
        const candidates = findCompatibleCandidates(
          installation, suppliedById, indexes, conflictingIds, request.targetVersion, effectiveTargetSpi, request.targetArchitecture,
        );
        rows.push({
          ...base,
          verdict: "platform_incompatible",
          reason: marketText(locale, "upgradeReasonExecutionEngineArchIncompatible", {
            engineId: engineId ?? installation.id,
            supported: runtimeFact.diskArchitectures.join(", "),
            targetArchitecture: request.targetArchitecture,
            targetVersion: request.targetVersion,
          }),
          candidates,
          unconfirmedFacts: relevantSourceUnavailable && candidates.length === 0 ? ["source_unavailable"] : [],
        });
        continue;
      }

      if (targetSpiVersion === undefined || runtimeFact.diskDeclaredApiVersion === undefined) {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: marketText(locale, "upgradeReasonPluginTargetSpiUnconfirmed", {
            targetVersion: request.targetVersion,
            kind: marketKindLabel(kind, locale),
          }),
          candidates: [],
          unconfirmedFacts: ["owner_engine"],
        });
        continue;
      }

      if (runtimeFact.diskArchitectures?.length && request.targetArchitecture === undefined) {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: marketText(locale, "upgradeReasonExecutionEngineArchUnconfirmed", {
            engineId: engineId ?? installation.id,
            architectures: runtimeFact.diskArchitectures.join(", "),
            targetVersion: request.targetVersion,
          }),
          candidates: [],
          unconfirmedFacts: ["owner_engine"],
        });
        continue;
      }

      if (targetBuiltinExecutionEngines === undefined) {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: marketText(locale, "upgradeReasonExecutionEngineBuiltinsUnconfirmed", {
            engineId: engineId ?? installation.id,
            targetVersion: request.targetVersion,
          }),
          candidates: [],
          unconfirmedFacts: ["owner_engine"],
        });
        continue;
      }
    }

    // 4. Compatible.
    rows.push({
      ...base,
      verdict: "compatible",
      reason: marketText(locale, "upgradeReasonCompatible", { targetVersion: request.targetVersion }),
      candidates: [],
      unconfirmedFacts: [],
    });
  }

  // Never swallow unreadable plugin directories (e.g., symlinks, corrupt slots, or I/O errors) omitted from synthesized installations.
  if (inventory.scope.kind === "deployment" && pluginRuntime) {
    const coveredKeys = new Set(installations.map(item => {
      const k = marketKindOf(item.id);
      return `${k}:${installedDiskPluginId(item) ?? ""}`;
    }));
    for (const fact of pluginRuntime.plugins) {
      if (coveredKeys.has(`${fact.kind}:${fact.pluginId}`)) continue;
      const unreadableEngineSlot = fact.kind === "execution-engine-adapter"
        && fact.diskPresent === true
        && !fact.diskMarketId;
      if (!unreadableEngineSlot && fact.pendingStatus !== null && fact.runtimeStatus !== "unavailable") continue;
      if (fact.marketId) {
        rows.push({
          scope: { kind: "deployment" },
          instanceId: fact.instanceId ?? diskPluginInstanceId(fact.kind, fact.pluginId, fact.marketId),
          id: fact.marketId,
          kind: fact.kind,
          title: fact.displayName ?? fact.pluginId,
          installedVersion: fact.loadedVersion ?? "unknown",
          platformRange: "*",
          targetVersion: request.targetVersion,
          verdict: "candidate_unconfirmed",
          reason: fact.failureReason ?? marketText(locale, "upgradeReasonPluginRuntimeUnconfirmed", {
            targetVersion: request.targetVersion,
            kind: marketKindLabel(fact.kind, locale),
          }),
          candidates: [],
          unconfirmedFacts: ["runtime_facts"],
        });
      } else {
        throw new HttpError(
          503,
          fact.failureReason ? `${fact.pluginId}: ${fact.failureReason}` : marketText(locale, "pluginRuntimeUnavailable"),
          "MARKET_PLUGIN_RUNTIME_UNAVAILABLE",
        );
      }
    }
  }

  return {
    currentVersion,
    targetRelease: request.targetRelease,
    targetVersion: request.targetVersion,
    callerScope: inventory.scope,
    sources,
    rows,
  };
}

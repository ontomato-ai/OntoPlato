import semver from "semver";
import {
  marketPlatformUpgradePreflightRequestSchema,
  type MarketBuiltinEntry,
  type MarketCatalogCoordinate,
  type MarketInstallation,
  type MarketKind,
  type MarketPlatformUpgradePreflightResponse,
  type MarketPluginRuntimeFact,
  type MarketPluginRuntimeReport,
  type MarketScope,
  type MarketSourceState,
  type MarketUpgradeBuiltinHandoff,
  type MarketUpgradeCandidate,
  type MarketUpgradePreflightRow,
  type MarketUpgradeUnconfirmedFact,
  type MarketUpgradeVerdict,
} from "@ontomato/contracts/market";
import { readBuildInfo } from "../../content/build-info";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { inspectApplicationPayload } from "../app-builder/application-package";
import { validateApplicationInputs } from "../app-builder/market-inputs";
import { readCurrentAppSdkRelease } from "../app-builder/sdk";
import { inspectMarketComponentPackage } from "../component-packages/market-owner";
import { inspectMarketSkillPackage } from "../skills/market-owner";
import { conflictingMarketPackageIds, planMarketCatalog } from "./catalog-plan";
import { installedJavaPluginId, readJavaPluginRuntimes } from "./java-plugin-owners";
import {
  inspectJavaPluginPackage,
  JAVA_ADAPTER_API_VERSION,
  JAVA_IDENTITY_API_VERSION,
  type JavaPluginMarketKind,
} from "./java-plugin-package";
import {
  readMarketUpgradeInventory,
  type MarketDeploymentDependencyFact,
  type MarketUpgradeInventory,
} from "./installation-store";
import {
  compareMarketVersions,
  marketKindOf,
  marketPlatformCore,
  satisfiesMarketVersion,
  supportsMarketPlatform,
  type MarketIndex,
  type MarketIndexVersion,
  type MarketManifest,
  type MarketPackage,
  type MarketSource,
} from "./manifest";
import { marketKindLabel } from "./panel-rows";
import { fetchMarketIndex, marketSourcesAvailability, type MarketSourceFetchDeps } from "./sources";
import { marketText } from "./text";
import { hasMarketOwner, marketArchives } from "./use-cases";

export interface MarketUpgradePreflightDeps {
  readInventory?: (credentials: AssistantCredentials) => Promise<MarketUpgradeInventory>;
  readPluginRuntime?: (
    credentials: AssistantCredentials,
    installations: readonly MarketInstallation[],
  ) => Promise<MarketPluginRuntimeReport>;
  currentVersion?: () => string;
  sourceDeps?: MarketSourceFetchDeps;
  checkApplicationPayload?: (pack: MarketPackage, locale?: string) => Promise<void>;
}

type InstalledDependencyFact = {
  instanceId: string;
  id: string;
  version: string;
  platformRange: string;
  checksum: string;
  sourceLevel: MarketSource;
  scope: MarketScope;
};

type ManifestInput = MarketManifest["inputs"][number];
type PackageInput = Extract<ManifestInput, { type: "package" }>;

const APPLICATION_SDK_ERROR_CODE = "APPLICATION_PACKAGE_INCOMPATIBLE_SDK";

function uniqueFacts(facts: readonly MarketUpgradeUnconfirmedFact[]): MarketUpgradeUnconfirmedFact[] {
  return [...new Set(facts)];
}

function ownerFactsForKind(kind: MarketKind): MarketUpgradeUnconfirmedFact[] {
  switch (kind) {
    case "application":
      return ["target_sdk", "runtime_facts"];
    case "component-package":
      return ["owner_sdk", "runtime_facts"];
    case "identity-plugin":
    case "data-adapter":
      return ["owner_spi", "runtime_facts"];
    case "execution-engine-adapter":
      return ["owner_engine", "runtime_facts"];
    case "skill":
      return ["runtime_facts"];
  }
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

async function defaultCheckApplicationPayload(pack: MarketPackage, locale?: string): Promise<void> {
  const { manifest: sdk } = await readCurrentAppSdkRelease();
  const application = inspectApplicationPayload(pack.files, sdk, locale);
  validateApplicationInputs(application, pack.manifest.inputs);
}

function resolveTargetPluginSpiVersion(
  kind: JavaPluginMarketKind,
  targetPluginSpi: { identityApiVersion?: number; adapterApiVersion?: number } | undefined,
  sameCorePlatform: boolean,
): number | undefined {
  if (kind === "identity-plugin") {
    return targetPluginSpi?.identityApiVersion ?? (sameCorePlatform ? JAVA_IDENTITY_API_VERSION : undefined);
  }
  return targetPluginSpi?.adapterApiVersion ?? (sameCorePlatform ? JAVA_ADAPTER_API_VERSION : undefined);
}

function evaluateJavaPluginArtifact(
  pack: MarketPackage,
  targetSpiVersion: number | undefined,
  sameCorePlatform: boolean,
): {
  ok: boolean;
  spiIncompatible: boolean;
  declaredApiVersion?: string;
  ownerConfirmed: boolean;
  unconfirmedFacts: MarketUpgradeUnconfirmedFact[];
  errorMessage?: string;
} {
  try {
    const inspected = inspectJavaPluginPackage(pack, {
      checkApiCompatibility: false,
      ...(targetSpiVersion !== undefined ? { expectedApiVersion: targetSpiVersion } : {}),
    });
    if (targetSpiVersion !== undefined) {
      const incompatibleJars = inspected.pluginJars.filter(
        jar => Number(jar.declaredApiVersion) !== targetSpiVersion,
      );
      if (incompatibleJars.length > 0) {
        const label = inspected.kind === "identity-plugin" ? "identity" : "adapter";
        const detail = incompatibleJars
          .map(jar => `'${jar.jarName}' declares ${jar.declaredApiVersion}`)
          .join(", ");
        return {
          ok: false,
          spiIncompatible: true,
          declaredApiVersion: incompatibleJars[0]!.declaredApiVersion,
          ownerConfirmed: false,
          unconfirmedFacts: [],
          errorMessage: `Incompatible ${label} API version (${detail}, expected ${targetSpiVersion})`,
        };
      }
      return {
        ok: true,
        spiIncompatible: false,
        declaredApiVersion: inspected.declaredApiVersion,
        ownerConfirmed: sameCorePlatform,
        unconfirmedFacts: sameCorePlatform ? [] : ["runtime_facts"],
      };
    }
    return {
      ok: true,
      spiIncompatible: false,
      declaredApiVersion: inspected.declaredApiVersion,
      ownerConfirmed: false,
      unconfirmedFacts: ["owner_spi", "runtime_facts"],
    };
  } catch (error) {
    return {
      ok: false,
      spiIncompatible: false,
      ownerConfirmed: false,
      unconfirmedFacts: targetSpiVersion !== undefined && sameCorePlatform ? [] : ["owner_spi", "runtime_facts"],
      errorMessage: error instanceof Error ? error.message : String(error),
    };
  }
}

function findUnmappedInputs(
  manifestInputs: readonly ManifestInput[],
  existingInputs: MarketInstallation["inputs"],
): string[] {
  const unmapped: string[] = [];
  for (const decl of manifestInputs) {
    const existing = existingInputs[decl.key];
    if (!existing) {
      if (decl.required) unmapped.push(decl.key);
      continue;
    }
    if (decl.type === "site" && existing.inputType && existing.inputType !== decl.inputType) {
      unmapped.push(decl.key);
    } else if (decl.type === "package" && existing.inputType && existing.inputType !== "PACKAGE") {
      unmapped.push(decl.key);
    }
  }
  return [...new Set(unmapped)];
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

function visibleDependencyPool(
  installation: MarketInstallation,
  allInstallations: readonly MarketInstallation[],
  deploymentDependencies: readonly MarketDeploymentDependencyFact[],
): InstalledDependencyFact[] {
  const deploymentItems: InstalledDependencyFact[] = [
    ...allInstallations.filter(item => item.scope.kind === "deployment"),
    ...deploymentDependencies,
  ];
  if (installation.scope.kind === "deployment") {
    return deploymentItems;
  }
  const targetDomainId = installation.scope.domainId;
  const sameDomain = allInstallations.filter(
    item => item.scope.kind === "domain" && item.scope.domainId === targetDomainId,
  );
  return [...sameDomain, ...deploymentItems];
}

function providesOfInstalled(
  dep: InstalledDependencyFact,
  suppliedOriginalByKey: ReadonlyMap<string, MarketPackage>,
  indexes: readonly MarketIndex[],
): readonly string[] | undefined {
  const original = suppliedOriginalByKey.get(`${dep.id}@${dep.version}@${dep.checksum}`);
  if (original) return original.manifest.provides;
  for (const index of indexes) {
    if (dep.sourceLevel === "public" && index.source !== "public") continue;
    const release = index.entries.find(entry => entry.id === dep.id)?.versions.find(v => v.version === dep.version);
    if (release) return release.provides;
  }
  return undefined;
}

function checkDeclaredPackageDependencies(
  installation: MarketInstallation,
  packageInputs: readonly PackageInput[],
  depPool: readonly InstalledDependencyFact[],
  suppliedOriginalByKey: ReadonlyMap<string, MarketPackage>,
  indexes: readonly MarketIndex[],
  targetVersion: string,
  targetBuiltinMap: ReadonlyMap<string, MarketBuiltinEntry>,
): string[] {
  const issues: string[] = [];
  for (const decl of packageInputs) {
    const mapped = installation.inputs[decl.key];
    if (!mapped) {
      if (decl.required) issues.push(`${decl.id} (${decl.versionRange}) is not mapped`);
      continue;
    }
    const target = (mapped.installationId
      ? depPool.find(item => item.instanceId === mapped.installationId)
      : undefined)
      ?? depPool.find(item => item.id === decl.id && item.scope.kind === mapped.scope.kind);
    if (!target) {
      issues.push(`${decl.id} (referenced by input ${decl.key}) is missing`);
      continue;
    }
    if (!decl.scopes.includes(target.scope.kind)) {
      issues.push(`${target.id}@${target.version} scope ${target.scope.kind} does not satisfy ${decl.scopes.join("/")}`);
    }
    if (!satisfiesMarketVersion(target.version, decl.versionRange)) {
      issues.push(`${target.id}@${target.version} does not satisfy ${decl.versionRange}`);
    }
    if (!targetBuiltinMap.has(target.id) && !supportsMarketPlatform(target.platformRange, targetVersion)) {
      issues.push(`${target.id}@${target.version} (platformRange ${target.platformRange}) does not support ${targetVersion}`);
    }
    const provides = providesOfInstalled(target, suppliedOriginalByKey, indexes);
    if (provides && !decl.uses.every(member => provides.includes(member))) {
      issues.push(`${target.id}@${target.version} does not provide all required members (${decl.uses.join(", ")})`);
    }
  }
  return issues;
}

function checkRecordedPackageDependencies(
  installation: MarketInstallation,
  depPool: readonly InstalledDependencyFact[],
  targetVersion: string,
  targetBuiltinMap: ReadonlyMap<string, MarketBuiltinEntry>,
): { recordedCount: number; issues: string[] } {
  const recorded = Object.entries(installation.inputs).filter(
    ([, target]) => target.inputType === "PACKAGE" || target.installationId !== undefined,
  );
  const issues: string[] = [];
  for (const [key, mapped] of recorded) {
    const target = (mapped.installationId
      ? depPool.find(item => item.instanceId === mapped.installationId)
      : undefined)
      ?? depPool.find(item => item.id === mapped.id && item.scope.kind === mapped.scope.kind);
    if (!target) {
      issues.push(`${mapped.id} (input ${key}) is missing`);
      continue;
    }
    if (!targetBuiltinMap.has(target.id) && !supportsMarketPlatform(target.platformRange, targetVersion)) {
      issues.push(`${target.id}@${target.version} (platformRange ${target.platformRange}) does not support ${targetVersion}`);
    }
  }
  return { recordedCount: recorded.length, issues };
}

function checkFileCandidateDependencies(
  pack: MarketPackage,
  depPool: readonly InstalledDependencyFact[],
  suppliedById: ReadonlyMap<string, readonly MarketPackage[]>,
  indexes: readonly MarketIndex[],
  targetVersion: string,
  targetBuiltinMap: ReadonlyMap<string, MarketBuiltinEntry>,
  conflictingIds: ReadonlySet<string>,
): { issues: string[]; requiredDependencies: MarketCatalogCoordinate[] } {
  const issues: string[] = [];
  const requiredDependencies: MarketCatalogCoordinate[] = [];
  const allowedSources: MarketSource[] = pack.manifest.sourceLevel === "public" ? ["public"] : ["private", "public"];
  for (const input of pack.manifest.inputs) {
    if (input.type !== "package" || !input.required) continue;
    if (targetBuiltinMap.has(input.id)) continue;
    const installedMatch = depPool.find(dep =>
      dep.id === input.id
      && input.scopes.includes(dep.scope.kind)
      && satisfiesMarketVersion(dep.version, input.versionRange)
      && supportsMarketPlatform(dep.platformRange, targetVersion),
    );
    if (installedMatch) continue;
    const suppliedMatch = (suppliedById.get(input.id) ?? []).find(candidate =>
      (pack.manifest.sourceLevel !== "public" || candidate.manifest.sourceLevel === "public")
      && satisfiesMarketVersion(candidate.manifest.version, input.versionRange)
      && supportsMarketPlatform(candidate.manifest.platformRange, targetVersion)
      && input.uses.every(member => candidate.manifest.provides.includes(member)),
    );
    if (suppliedMatch) continue;
    if (conflictingIds.has(input.id)) {
      issues.push(`Market package ${input.id} has unarchived versions in both market sources`);
      continue;
    }
    let matchedIndex: { source: MarketSource; release: MarketIndexVersion } | undefined;
    for (const source of allowedSources) {
      const index = indexes.find(item => item.source === source);
      const entry = index?.entries.find(item => item.id === input.id);
      const release = entry?.versions.find(candidate =>
        !candidate.archived
        && satisfiesMarketVersion(candidate.version, input.versionRange)
        && supportsMarketPlatform(candidate.platformRange, targetVersion)
        && input.uses.every(member => candidate.provides.includes(member)),
      );
      if (release) {
        matchedIndex = { source, release };
        break;
      }
    }
    if (matchedIndex) {
      requiredDependencies.push({
        source: matchedIndex.source,
        id: input.id,
        version: matchedIndex.release.version,
      });
    } else {
      issues.push(`${input.id} (${input.versionRange}) has no compatible candidate for ${targetVersion}`);
    }
  }
  return { issues, requiredDependencies };
}

async function evaluateApplicationArtifact(
  pack: MarketPackage,
  sameCorePlatform: boolean,
  checkApplicationPayload: (pack: MarketPackage, locale?: string) => Promise<void>,
  locale?: string,
): Promise<{ ok: boolean; ownerConfirmed: boolean; unconfirmedFacts: MarketUpgradeUnconfirmedFact[]; errorMessage?: string }> {
  try {
    await checkApplicationPayload(pack, locale);
    return {
      ok: true,
      ownerConfirmed: true,
      unconfirmedFacts: sameCorePlatform ? [] : ["target_sdk", "runtime_facts"],
    };
  } catch (error) {
    if (!sameCorePlatform && error instanceof HttpError && error.code === APPLICATION_SDK_ERROR_CODE) {
      return {
        ok: true,
        ownerConfirmed: false,
        unconfirmedFacts: ["target_sdk", "runtime_facts"],
      };
    }
    const detail = error instanceof Error ? error.message : String(error);
    return {
      ok: false,
      ownerConfirmed: false,
      unconfirmedFacts: sameCorePlatform ? [] : ["target_sdk", "runtime_facts"],
      errorMessage: detail,
    };
  }
}

async function evaluateCandidatesFor(
  installation: MarketInstallation,
  depPool: readonly InstalledDependencyFact[],
  suppliedById: ReadonlyMap<string, readonly MarketPackage[]>,
  indexes: readonly MarketIndex[],
  conflictingIds: ReadonlySet<string>,
  targetVersion: string,
  targetBuiltinMap: ReadonlyMap<string, MarketBuiltinEntry>,
  sameCorePlatform: boolean,
  targetPluginSpi: { identityApiVersion?: number; adapterApiVersion?: number } | undefined,
  checkApplicationPayload: (pack: MarketPackage, locale?: string) => Promise<void>,
  locale?: string,
): Promise<MarketUpgradeCandidate[]> {
  const kind = marketKindOf(installation.id);
  const candidates: MarketUpgradeCandidate[] = [];
  const seenVersions = new Set<string>();

  // 1. Evaluate supplied prepared artifacts for this package first (offline verification).
  for (const pack of suppliedById.get(installation.id) ?? []) {
    const { version, platformRange, inputs } = pack.manifest;
    if (version === installation.version && pack.manifest.checksum === installation.checksum) continue;
    if (compareMarketVersions(version, installation.version) <= 0) continue;
    if (!supportsMarketPlatform(platformRange, targetVersion)) continue;
    if (seenVersions.has(version)) continue;

    let ownerConfirmed = false;
    let unconfirmedFacts: MarketUpgradeUnconfirmedFact[];
    const dependencyIssues: string[] = [];

    if (kind === "application") {
      const check = await evaluateApplicationArtifact(pack, sameCorePlatform, checkApplicationPayload, locale);
      if (!check.ok) {
        dependencyIssues.push(marketText(locale, "upgradeReasonArtifactInvalid", { detail: check.errorMessage ?? "" }));
      }
      ownerConfirmed = check.ownerConfirmed;
      unconfirmedFacts = check.unconfirmedFacts;
    } else if (kind === "component-package") {
      try {
        await inspectMarketComponentPackage(pack);
        ownerConfirmed = true;
        unconfirmedFacts = sameCorePlatform ? [] : ["owner_sdk", "runtime_facts"];
      } catch (error) {
        dependencyIssues.push(marketText(locale, "upgradeReasonArtifactInvalid", {
          detail: error instanceof Error ? error.message : String(error),
        }));
        ownerConfirmed = false;
        unconfirmedFacts = sameCorePlatform ? [] : ["owner_sdk", "runtime_facts"];
      }
    } else if (kind === "skill") {
      try {
        inspectMarketSkillPackage(pack);
        ownerConfirmed = true;
        unconfirmedFacts = sameCorePlatform ? [] : ["runtime_facts"];
      } catch (error) {
        dependencyIssues.push(marketText(locale, "upgradeReasonArtifactInvalid", {
          detail: error instanceof Error ? error.message : String(error),
        }));
        ownerConfirmed = false;
        unconfirmedFacts = sameCorePlatform ? [] : ["runtime_facts"];
      }
    } else if (kind === "identity-plugin" || kind === "data-adapter") {
      const targetSpiVersion = resolveTargetPluginSpiVersion(kind, targetPluginSpi, sameCorePlatform);
      const check = evaluateJavaPluginArtifact(pack, targetSpiVersion, sameCorePlatform);
      if (!check.ok) {
        dependencyIssues.push(marketText(locale, "upgradeReasonArtifactInvalid", {
          detail: check.errorMessage ?? "",
        }));
      }
      ownerConfirmed = check.ownerConfirmed;
      unconfirmedFacts = check.unconfirmedFacts;
    } else {
      unconfirmedFacts = ownerFactsForKind(kind);
    }

    const depCheck = checkFileCandidateDependencies(
      pack, depPool, suppliedById, indexes, targetVersion, targetBuiltinMap, conflictingIds,
    );
    dependencyIssues.push(...depCheck.issues);
    const unmappedInputs = findUnmappedInputs(inputs, installation.inputs);

    seenVersions.add(version);
    candidates.push({
      source: "file",
      id: installation.id,
      version,
      platformRange,
      matchLevel: "artifact_checked",
      ownerConfirmed,
      unconfirmedFacts: uniqueFacts(unconfirmedFacts),
      unmappedInputs,
      dependencyIssues,
      requiredDependencies: depCheck.requiredDependencies,
    });
  }

  // 2. Evaluate catalog index candidates respecting source isolation.
  if (!conflictingIds.has(installation.id)) {
    const allowedSources: MarketSource[] = installation.sourceLevel === "public" ? ["public"] : ["private", "public"];
    for (const source of allowedSources) {
      const index = indexes.find(item => item.source === source);
      const entry = index?.entries.find(item => item.id === installation.id);
      if (!entry) continue;
      for (const release of entry.versions) {
        if (release.archived) continue;
        if (compareMarketVersions(release.version, installation.version) <= 0) continue;
        if (!supportsMarketPlatform(release.platformRange, targetVersion)) continue;
        if (seenVersions.has(release.version)) continue;

        const dependencyIssues: string[] = [];
        const requiredDependencies: MarketCatalogCoordinate[] = [];
        const hasPackageDeps = release.inputs.some(input => input.type === "package" && input.required);
        if (hasPackageDeps) {
          try {
            const planned = await planMarketCatalog(indexes, {
              root: { source, id: installation.id, version: release.version },
              platformVersion: targetVersion,
              scope: installation.scope.kind,
            });
            for (const step of planned) {
              if (step.id === installation.id && step.version === release.version) continue;
              if (targetBuiltinMap.has(step.id)) continue;
              const alreadySatisfied = depPool.some(dep =>
                dep.id === step.id && dep.version === step.version && supportsMarketPlatform(dep.platformRange, targetVersion),
              );
              if (!alreadySatisfied) {
                requiredDependencies.push({ source: step.source, id: step.id, version: step.version });
              }
            }
          } catch (error) {
            dependencyIssues.push(error instanceof Error ? error.message : String(error));
          }
        }

        seenVersions.add(release.version);
        candidates.push({
          source,
          id: installation.id,
          version: release.version,
          platformRange: release.platformRange,
          matchLevel: "range_only",
          ownerConfirmed: false,
          unconfirmedFacts: uniqueFacts(["range_only_candidate", ...ownerFactsForKind(kind)]),
          unmappedInputs: findUnmappedInputs(release.inputs, installation.inputs),
          dependencyIssues,
          requiredDependencies,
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
  const preparedPackages = preparedFiles.length > 0 ? marketArchives(preparedFiles, locale) : [];
  const currentVersion = (deps.currentVersion ?? (() => readBuildInfo().version))();
  const targetCore = marketPlatformCore(request.targetVersion);
  const currentCore = semver.parse(currentVersion) ? marketPlatformCore(currentVersion) : undefined;
  const sameCorePlatform = currentCore !== undefined && currentCore === targetCore;

  const readInventory = deps.readInventory ?? readMarketUpgradeInventory;
  const checkApplicationPayload = deps.checkApplicationPayload ?? defaultCheckApplicationPayload;
  const inventory = await readInventory(credentials);
  const hasJavaPlugins = inventory.scope.kind === "deployment" && inventory.installations.some(item => {
    const kind = marketKindOf(item.id);
    return kind === "identity-plugin" || kind === "data-adapter";
  });
  const pluginRuntimeReport = hasJavaPlugins
    ? await (deps.readPluginRuntime ?? readJavaPluginRuntimes)(credentials, inventory.installations)
    : undefined;
  const runtimeByInstance = new Map<string, MarketPluginRuntimeFact>();
  const runtimeByKey = new Map<string, MarketPluginRuntimeFact>();
  if (pluginRuntimeReport) {
    for (const fact of pluginRuntimeReport.plugins) {
      if (fact.instanceId) runtimeByInstance.set(fact.instanceId, fact);
      runtimeByKey.set(`${fact.kind}:${fact.pluginId}`, fact);
    }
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

  const suppliedOriginalByKey = new Map<string, MarketPackage>();
  const suppliedById = new Map<string, MarketPackage[]>();
  for (const pack of preparedPackages) {
    const { id, version, checksum } = pack.manifest;
    suppliedOriginalByKey.set(`${id}@${version}@${checksum}`, pack);
    const list = suppliedById.get(id) ?? [];
    list.push(pack);
    suppliedById.set(id, list);
  }
  for (const list of suppliedById.values()) {
    list.sort((left, right) => compareMarketVersions(right.manifest.version, left.manifest.version));
  }

  const rows: MarketUpgradePreflightRow[] = [];

  for (const installation of inventory.installations) {
    const kind = marketKindOf(installation.id);
    const title = installation.title ?? installation.id;
    const base = {
      scope: installation.scope,
      instanceId: installation.instanceId,
      id: installation.id,
      kind,
      title,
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

    const depPool = visibleDependencyPool(installation, inventory.installations, inventory.deploymentDependencies);
    const platformCompatible = supportsMarketPlatform(installation.platformRange, request.targetVersion);
    const relevantSourceUnavailable = unavailableSources.has(installation.sourceLevel)
      || (installation.sourceLevel === "private" && unavailableSources.has("public"));

    // 2. Installed version's platformRange does not support the target platform version.
    if (!platformCompatible) {
      const candidates = await evaluateCandidatesFor(
        installation, depPool, suppliedById, indexes, conflictingIds,
        request.targetVersion, targetBuiltinMap, sameCorePlatform, request.targetPluginSpi, checkApplicationPayload, locale,
      );
      const preparedCandidate = candidates.find(candidate => candidate.source === "file");
      if (preparedCandidate) {
        if (preparedCandidate.dependencyIssues.length > 0) {
          rows.push({
            ...base,
            verdict: "dependency_mismatch",
            reason: marketText(locale, "upgradeReasonDependencyMismatch", {
              targetVersion: request.targetVersion,
              detail: preparedCandidate.dependencyIssues.join("; "),
            }),
            candidates,
            unconfirmedFacts: preparedCandidate.unconfirmedFacts,
          });
          continue;
        }
        if (preparedCandidate.unmappedInputs.length > 0) {
          rows.push({
            ...base,
            verdict: "input_mapping_required",
            reason: marketText(locale, "upgradeReasonInputMappingRequired", {
              inputs: preparedCandidate.unmappedInputs.join(", "),
            }),
            candidates,
            unconfirmedFacts: preparedCandidate.unconfirmedFacts,
            unmappedInputs: preparedCandidate.unmappedInputs,
          });
          continue;
        }
      }

      const rowUnconfirmed = uniqueFacts([
        ...(relevantSourceUnavailable && candidates.length === 0 ? (["source_unavailable"] as const) : []),
        ...candidates.flatMap(candidate => candidate.unconfirmedFacts),
      ]);
      const reason = candidates.length > 0
        ? marketText(locale, "upgradeReasonPlatformIncompatibleWithCandidates", {
          installedVersion: installation.version,
          platformRange: installation.platformRange,
          targetVersion: request.targetVersion,
        })
        : relevantSourceUnavailable
          ? marketText(locale, "upgradeReasonPlatformIncompatibleSourceUnavailable", {
            installedVersion: installation.version,
            platformRange: installation.platformRange,
            targetVersion: request.targetVersion,
          })
          : marketText(locale, "upgradeReasonPlatformIncompatibleNoCandidates", {
            installedVersion: installation.version,
            platformRange: installation.platformRange,
            targetVersion: request.targetVersion,
          });
      rows.push({
        ...base,
        verdict: "platform_incompatible",
        reason,
        candidates,
        unconfirmedFacts: rowUnconfirmed,
      });
      continue;
    }

    // 3. Installed version's platformRange supports the target platform version.
    const originalPack = suppliedOriginalByKey.get(`${installation.id}@${installation.version}@${installation.checksum}`);
    const recordedDeps = checkRecordedPackageDependencies(installation, depPool, request.targetVersion, targetBuiltinMap);

    if (recordedDeps.issues.length > 0) {
      const candidates = await evaluateCandidatesFor(
        installation, depPool, suppliedById, indexes, conflictingIds,
        request.targetVersion, targetBuiltinMap, sameCorePlatform, request.targetPluginSpi, checkApplicationPayload, locale,
      );
      rows.push({
        ...base,
        verdict: "dependency_mismatch",
        reason: marketText(locale, "upgradeReasonDependencyMismatch", {
          targetVersion: request.targetVersion,
          detail: recordedDeps.issues.join("; "),
        }),
        candidates,
        unconfirmedFacts: uniqueFacts(candidates.flatMap(candidate => candidate.unconfirmedFacts)),
      });
      continue;
    }

    // Check supplied original declaration when available.
    if (originalPack) {
      if (kind === "application") {
        const appCheck = await evaluateApplicationArtifact(originalPack, sameCorePlatform, checkApplicationPayload, locale);
        if (!appCheck.ok) {
          rows.push({
            ...base,
            verdict: "candidate_unconfirmed",
            reason: marketText(locale, "upgradeReasonArtifactInvalid", { detail: appCheck.errorMessage ?? "" }),
            candidates: [],
            unconfirmedFacts: uniqueFacts(appCheck.unconfirmedFacts),
          });
          continue;
        }
      } else if (kind === "component-package") {
        try {
          await inspectMarketComponentPackage(originalPack);
        } catch (error) {
          rows.push({
            ...base,
            verdict: "candidate_unconfirmed",
            reason: marketText(locale, "upgradeReasonArtifactInvalid", {
              detail: error instanceof Error ? error.message : String(error),
            }),
            candidates: [],
            unconfirmedFacts: sameCorePlatform ? [] : ["owner_sdk", "runtime_facts"],
          });
          continue;
        }
      } else if (kind === "skill") {
        try {
          inspectMarketSkillPackage(originalPack);
        } catch (error) {
          rows.push({
            ...base,
            verdict: "candidate_unconfirmed",
            reason: marketText(locale, "upgradeReasonArtifactInvalid", {
              detail: error instanceof Error ? error.message : String(error),
            }),
            candidates: [],
            unconfirmedFacts: sameCorePlatform ? [] : ["runtime_facts"],
          });
          continue;
        }
      } else if (kind === "identity-plugin" || kind === "data-adapter") {
        const targetSpiVersion = resolveTargetPluginSpiVersion(kind, request.targetPluginSpi, sameCorePlatform);
        const pluginCheck = evaluateJavaPluginArtifact(originalPack, targetSpiVersion, sameCorePlatform);
        if (!pluginCheck.ok) {
          if (pluginCheck.spiIncompatible && targetSpiVersion !== undefined) {
            const candidates = await evaluateCandidatesFor(
              installation, depPool, suppliedById, indexes, conflictingIds,
              request.targetVersion, targetBuiltinMap, sameCorePlatform, request.targetPluginSpi, checkApplicationPayload, locale,
            );
            rows.push({
              ...base,
              verdict: "platform_incompatible",
              reason: marketText(locale, "upgradeReasonPluginSpiIncompatible", {
                declared: pluginCheck.declaredApiVersion ?? "?",
                expected: String(targetSpiVersion),
                targetVersion: request.targetVersion,
              }),
              candidates,
              unconfirmedFacts: uniqueFacts(candidates.flatMap(candidate => candidate.unconfirmedFacts)),
            });
            continue;
          }
          rows.push({
            ...base,
            verdict: "candidate_unconfirmed",
            reason: marketText(locale, "upgradeReasonArtifactInvalid", {
              detail: pluginCheck.errorMessage ?? "",
            }),
            candidates: [],
            unconfirmedFacts: uniqueFacts(
              pluginCheck.unconfirmedFacts.length > 0 ? pluginCheck.unconfirmedFacts : ["owner_spi"],
            ),
          });
          continue;
        }
      }
      const packageInputs = originalPack.manifest.inputs.filter((item): item is PackageInput => item.type === "package");
      const depIssues = checkDeclaredPackageDependencies(
        installation, packageInputs, depPool, suppliedOriginalByKey, indexes, request.targetVersion, targetBuiltinMap,
      );
      if (depIssues.length > 0) {
        const candidates = await evaluateCandidatesFor(
          installation, depPool, suppliedById, indexes, conflictingIds,
          request.targetVersion, targetBuiltinMap, sameCorePlatform, request.targetPluginSpi, checkApplicationPayload, locale,
        );
        rows.push({
          ...base,
          verdict: "dependency_mismatch",
          reason: marketText(locale, "upgradeReasonDependencyMismatch", {
            targetVersion: request.targetVersion,
            detail: depIssues.join("; "),
          }),
          candidates,
          unconfirmedFacts: uniqueFacts(candidates.flatMap(candidate => candidate.unconfirmedFacts)),
        });
        continue;
      }
      const unmapped = findUnmappedInputs(originalPack.manifest.inputs, installation.inputs);
      if (unmapped.length > 0) {
        rows.push({
          ...base,
          verdict: "input_mapping_required",
          reason: marketText(locale, "upgradeReasonInputMappingRequired", { inputs: unmapped.join(", ") }),
          candidates: [],
          unconfirmedFacts: [],
          unmappedInputs: unmapped,
        });
        continue;
      }
    }

    // If the caller explicitly supplied a newer prepared upgrade artifact for this installation, validate it too.
    const suppliedUpgrades = (suppliedById.get(installation.id) ?? []).filter(
      pack => compareMarketVersions(pack.manifest.version, installation.version) > 0
        && supportsMarketPlatform(pack.manifest.platformRange, request.targetVersion),
    );
    if (suppliedUpgrades.length > 0) {
      const candidates = await evaluateCandidatesFor(
        installation, depPool, suppliedById, indexes, conflictingIds,
        request.targetVersion, targetBuiltinMap, sameCorePlatform, request.targetPluginSpi, checkApplicationPayload, locale,
      );
      const topPrepared = candidates.find(candidate => candidate.source === "file");
      if (topPrepared?.dependencyIssues.length) {
        rows.push({
          ...base,
          verdict: "dependency_mismatch",
          reason: marketText(locale, "upgradeReasonDependencyMismatch", {
            targetVersion: request.targetVersion,
            detail: topPrepared.dependencyIssues.join("; "),
          }),
          candidates,
          unconfirmedFacts: topPrepared.unconfirmedFacts,
        });
        continue;
      }
      if (topPrepared?.unmappedInputs.length) {
        rows.push({
          ...base,
          verdict: "input_mapping_required",
          reason: marketText(locale, "upgradeReasonInputMappingRequired", {
            inputs: topPrepared.unmappedInputs.join(", "),
          }),
          candidates,
          unconfirmedFacts: topPrepared.unconfirmedFacts,
          unmappedInputs: topPrepared.unmappedInputs,
        });
        continue;
      }
    }

    // Missing original declaration when package dependencies are recorded.
    if (!originalPack && recordedDeps.recordedCount > 0) {
      rows.push({
        ...base,
        verdict: "candidate_unconfirmed",
        reason: marketText(locale, "upgradeReasonMissingOriginalDeclaration"),
        candidates: [],
        unconfirmedFacts: uniqueFacts([
          "original_declaration",
          ...(!hasMarketOwner(kind) ? ownerFactsForKind(kind) : []),
        ]),
      });
      continue;
    }

    if (!hasMarketOwner(kind)) {
      rows.push({
        ...base,
        verdict: "candidate_unconfirmed",
        reason: marketText(locale, "upgradeReasonOwnerUnconfirmed", {
          targetVersion: request.targetVersion,
          kind: marketKindLabel(kind, locale),
        }),
        candidates: [],
        unconfirmedFacts: ownerFactsForKind(kind),
      });
      continue;
    }

    if (kind === "identity-plugin" || kind === "data-adapter") {
      const pluginId = installedJavaPluginId(installation);
      const targetSpiVersion = resolveTargetPluginSpiVersion(kind, request.targetPluginSpi, sameCorePlatform);
      const runtimeFact = runtimeByInstance.get(installation.instanceId)
        ?? (pluginId ? runtimeByKey.get(`${kind}:${pluginId}`) : undefined);
      const runtimeReadable = pluginRuntimeReport?.readable === true
        && runtimeFact !== undefined
        && runtimeFact.runtimeStatus !== "unavailable";
      const runtimeSpiMismatch = Boolean(
        targetSpiVersion !== undefined
        && runtimeFact?.declaredApiVersion
        && runtimeFact.declaredApiVersion !== String(targetSpiVersion),
      );

      if (runtimeSpiMismatch) {
        const candidates = await evaluateCandidatesFor(
          installation, depPool, suppliedById, indexes, conflictingIds,
          request.targetVersion, targetBuiltinMap, sameCorePlatform, request.targetPluginSpi, checkApplicationPayload, locale,
        );
        rows.push({
          ...base,
          verdict: "platform_incompatible",
          reason: marketText(locale, "upgradeReasonPluginSpiIncompatible", {
            declared: runtimeFact!.declaredApiVersion!,
            expected: String(targetSpiVersion!),
            targetVersion: request.targetVersion,
          }),
          candidates,
          unconfirmedFacts: uniqueFacts(candidates.flatMap(candidate => candidate.unconfirmedFacts)),
        });
        continue;
      }

      if (!runtimeReadable) {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: marketText(locale, "upgradeReasonPluginRuntimeUnconfirmed", {
            targetVersion: request.targetVersion,
            kind: marketKindLabel(kind, locale),
          }),
          candidates: [],
          unconfirmedFacts: uniqueFacts([
            ...(targetSpiVersion === undefined || !originalPack ? (["owner_spi"] as const) : []),
            "runtime_facts",
          ]),
        });
        continue;
      }

      if (runtimeFact.runtimeStatus === "failed") {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: marketText(locale, "upgradeReasonPluginRuntimeFailed", {
            detail: runtimeFact.failureReason ?? marketText(locale, "pluginRuntimeUnavailable"),
          }),
          candidates: [],
          unconfirmedFacts: uniqueFacts([
            "runtime_facts",
            ...(targetSpiVersion === undefined ? (["owner_spi"] as const) : []),
          ]),
        });
        continue;
      }

      if (runtimeFact.pendingStatus === null || runtimeFact.pendingStatus !== "active") {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: marketText(locale, "upgradeReasonPluginPendingRestart", {
            status: runtimeFact.pendingStatus ?? "unreadable",
          }),
          candidates: [],
          unconfirmedFacts: uniqueFacts([
            "runtime_facts",
            ...(targetSpiVersion === undefined ? (["owner_spi"] as const) : []),
          ]),
        });
        continue;
      }

      // Missing on-disk directory or on-disk/loaded checksum drift must never be reported as compatible.
      const diskMatchesRecord = runtimeFact.diskPresent === true
        && runtimeFact.runtimeStatus !== "not_found"
        && Boolean(runtimeFact.diskChecksum && runtimeFact.diskChecksum === installation.checksum)
        && (runtimeFact.runtimeStatus !== "loaded" || runtimeFact.loadedChecksum === installation.checksum);
      if (!diskMatchesRecord) {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: marketText(locale, "upgradeReasonPluginRuntimeUnconfirmed", {
            targetVersion: request.targetVersion,
            kind: marketKindLabel(kind, locale),
          }),
          candidates: [],
          unconfirmedFacts: uniqueFacts([
            ...(targetSpiVersion === undefined || !originalPack ? (["owner_spi"] as const) : []),
            "runtime_facts",
          ]),
        });
        continue;
      }

      if (targetSpiVersion === undefined) {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: marketText(locale, "upgradeReasonPluginTargetSpiUnconfirmed", {
            targetVersion: request.targetVersion,
            kind: marketKindLabel(kind, locale),
          }),
          candidates: [],
          unconfirmedFacts: ["owner_spi", "runtime_facts"],
        });
        continue;
      }

      const spiConfirmed = Boolean(originalPack)
        || runtimeFact.declaredApiVersion === String(targetSpiVersion);
      if (!spiConfirmed) {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: marketText(locale, "upgradeReasonPluginRuntimeUnconfirmed", {
            targetVersion: request.targetVersion,
            kind: marketKindLabel(kind, locale),
          }),
          candidates: [],
          unconfirmedFacts: ["owner_spi", "runtime_facts"],
        });
        continue;
      }

      if (!sameCorePlatform) {
        rows.push({
          ...base,
          verdict: "candidate_unconfirmed",
          reason: marketText(locale, "upgradeReasonPluginTargetSpiUnconfirmed", {
            targetVersion: request.targetVersion,
            kind: marketKindLabel(kind, locale),
          }),
          candidates: [],
          unconfirmedFacts: ["runtime_facts"],
        });
        continue;
      }

      if (runtimeFact.runtimeStatus === "loaded") {
        rows.push({
          ...base,
          verdict: "compatible",
          reason: marketText(locale, "upgradeReasonCompatible", { targetVersion: request.targetVersion }),
          candidates: [],
          unconfirmedFacts: [],
        });
        continue;
      }

      if (runtimeFact.runtimeStatus === "unconfigured") {
        rows.push({
          ...base,
          verdict: "compatible",
          reason: marketText(locale, "upgradeReasonCompatible", { targetVersion: request.targetVersion }),
          candidates: [],
          unconfirmedFacts: ["runtime_facts"],
        });
        continue;
      }

      rows.push({
        ...base,
        verdict: "candidate_unconfirmed",
        reason: marketText(locale, "upgradeReasonPluginRuntimeUnconfirmed", {
          targetVersion: request.targetVersion,
          kind: marketKindLabel(kind, locale),
        }),
        candidates: [],
        unconfirmedFacts: ["owner_spi", "runtime_facts"],
      });
      continue;
    }

    const compatibleUnconfirmed: MarketUpgradeUnconfirmedFact[] = sameCorePlatform ? [] : ["target_sdk"];
    const verdict: MarketUpgradeVerdict = "compatible";
    rows.push({
      ...base,
      verdict,
      reason: sameCorePlatform
        ? marketText(locale, "upgradeReasonCompatible", { targetVersion: request.targetVersion })
        : marketText(locale, "upgradeReasonCompatibleTargetSdkUnconfirmed", { targetVersion: request.targetVersion }),
      candidates: [],
      unconfirmedFacts: compatibleUnconfirmed,
    });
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

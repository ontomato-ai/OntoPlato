import type {
  MarketApplyRequest, MarketDependencyConflictDetails, MarketInstallation, MarketOperationErrorResponse,
  MarketPackageInspection, MarketPreflightResponse,
} from "@ontomato/contracts/market";
import { readBuildInfo } from "../../content/build-info";
import { normalizeErrorBody } from "../../utils/error-normalizer";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { applicationMarketOwner, applicationMarketCall } from "../app-builder/market-owner";
import { componentPackageMarketOwner } from "../component-packages/market-owner";
import { skillMarketOwner } from "../skills/market-owner";
import { readFirstPublicationOptions } from "../product-governance/authorization";
import { MarketApplyFailure, MarketInstaller } from "./installer";
import { javaMarketInstallations, readMarketAccess, type MarketInstallationStore } from "./installation-store";
import {
  executionEngineMarketOwner,
  readDeploymentPluginRuntimes,
  readExecutionEngineDiskAndRuntime,
} from "./execution-engine-owner";
import {
  dataAdapterMarketOwner,
  identityPluginMarketOwner,
  readJavaPluginDiskAndRuntime,
} from "./java-plugin-owners";
import { marketText } from "./text";
import { describeMarketPrepare, marketDraftRequest, selectedMarketRoot } from "./panel-forms";
import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { PANEL_UPLOAD_MAX_FILES, type PanelFileInput } from "@ontomato/contracts/panel-upload";
import type { PanelUploadedFile } from "../product-panels/upload-store";
import {
  inspectMarketUploadArchive, MARKET_PACKAGE_BYTE_LIMIT, marketKindOf, MarketPackageError, MarketPlatformVersionError,
  readMarketPackage, readMarketPackageAsync, type MarketKind, type MarketPackage,
} from "./manifest";
import type { MarketOwner } from "./owners";

function isDiskPluginKind(kind: MarketKind): boolean {
  return kind === "identity-plugin" || kind === "data-adapter" || kind === "execution-engine-adapter";
}

function isDiskPluginInstallation(installation: Pick<MarketInstallation, "id">): boolean {
  return isDiskPluginKind(marketKindOf(installation.id));
}

export function mergeDeploymentInstallations(
  dbInstallations: readonly MarketInstallation[],
  diskInstallations: readonly MarketInstallation[],
): MarketInstallation[] {
  return [
    ...dbInstallations.filter(item => !isDiskPluginInstallation(item)),
    ...diskInstallations,
  ].sort((left, right) => left.id.localeCompare(right.id) || left.instanceId.localeCompare(right.instanceId));
}

export async function readDiskPluginInstallationsForKind(
  credentials: AssistantCredentials,
  kind?: MarketKind,
): Promise<MarketInstallation[]> {
  if (kind === "application" || kind === "component-package" || kind === "skill") return [];
  if (kind === "identity-plugin" || kind === "data-adapter") {
    return (await readJavaPluginDiskAndRuntime(credentials, kind)).installations;
  }
  if (kind === "execution-engine-adapter") {
    return (await readExecutionEngineDiskAndRuntime(credentials)).installations;
  }
  return (await readDeploymentPluginRuntimes(credentials)).installations;
}

async function findDiskPluginInstallation(
  credentials: AssistantCredentials,
  instanceId: string,
  hintKind?: MarketKind,
): Promise<MarketInstallation | undefined> {
  if (hintKind === "identity-plugin" || hintKind === "data-adapter") {
    const java = await readJavaPluginDiskAndRuntime(credentials, hintKind);
    return java.installations.find(item => item.instanceId === instanceId);
  }
  if (hintKind === "execution-engine-adapter") {
    const engine = await readExecutionEngineDiskAndRuntime(credentials);
    return engine.installations.find(item => item.instanceId === instanceId);
  }
  // Query Java plugins and execution engines in parallel and return immediately once either side matches,
  // aborting the lingering engine runtime read so a hung agent-runtime never stalls or leaks sockets.
  const engineAbort = new AbortController();
  const javaPromise = readJavaPluginDiskAndRuntime(credentials)
    .then(snapshot => snapshot.installations.find(item => item.instanceId === instanceId))
    .catch(() => undefined);
  const enginePromise = readExecutionEngineDiskAndRuntime(credentials, { signal: engineAbort.signal })
    .then(snapshot => snapshot.installations.find(item => item.instanceId === instanceId))
    .catch(() => undefined);
  return new Promise<MarketInstallation | undefined>(resolve => {
    let remaining = 2;
    let settled = false;
    const onResult = (found: MarketInstallation | undefined) => {
      if (settled) return;
      if (found) {
        settled = true;
        engineAbort.abort();
        resolve(found);
        return;
      }
      remaining -= 1;
      if (remaining === 0) {
        settled = true;
        resolve(undefined);
      }
    };
    void javaPromise.then(onResult);
    void enginePromise.then(onResult);
  });
}

export const marketInstallations: MarketInstallationStore = {
  async list(credentials, options) {
    if (options?.scope === "deployment" && options.kind && isDiskPluginKind(options.kind)) {
      return {
        scope: { kind: "deployment" },
        installations: await readDiskPluginInstallationsForKind(credentials, options.kind),
      };
    }
    const result = await javaMarketInstallations.list(credentials);
    if (result.scope.kind !== "deployment") return result;
    const diskInstallations = await readDiskPluginInstallationsForKind(credentials, options?.kind);
    return {
      scope: result.scope,
      installations: mergeDeploymentInstallations(result.installations, diskInstallations),
    };
  },
  async get(credentials, instanceId, options) {
    if (options?.kind && isDiskPluginKind(options.kind) && options.scope === "deployment") {
      const found = await findDiskPluginInstallation(credentials, instanceId, options.kind);
      if (found) return found;
      throw new HttpError(404, "Market installation not found", "MARKET_INSTANCE_NOT_FOUND");
    }
    if (options?.kind && !isDiskPluginKind(options.kind)) {
      return javaMarketInstallations.get(credentials, instanceId);
    }
    let dbError: unknown;
    let legacyKind: MarketKind | undefined;
    try {
      const found = await javaMarketInstallations.get(credentials, instanceId);
      // Ignore legacy Java DB rows for disk-backed plugins; plugin directories on disk are the single source of truth.
      if (!(found.scope.kind === "deployment" && isDiskPluginInstallation(found))) {
        return found;
      }
      legacyKind = marketKindOf(found.id);
      dbError = new HttpError(404, "Market installation not found", "MARKET_INSTANCE_NOT_FOUND");
    } catch (error) {
      if (!(error instanceof HttpError) || error.status !== 404) throw error;
      dbError = error;
    }
    try {
      const found = await findDiskPluginInstallation(credentials, instanceId, legacyKind);
      if (found) return found;
    } catch {
      throw dbError;
    }
    throw dbError;
  },
  save: javaMarketInstallations.save,
  delete: javaMarketInstallations.delete,
};

const marketOwners = new Map<MarketKind, MarketOwner>([
  ["application", applicationMarketOwner],
  ["component-package", componentPackageMarketOwner],
  ["skill", skillMarketOwner],
  ["identity-plugin", identityPluginMarketOwner],
  ["data-adapter", dataAdapterMarketOwner],
  ["execution-engine-adapter", executionEngineMarketOwner],
]);
export const marketInstaller = new MarketInstaller(marketOwners, marketInstallations, () => readBuildInfo().version);

export function hasMarketOwner(kind: MarketKind): boolean {
  return marketOwners.has(kind);
}

export function getMarketOwner(kind: MarketKind): MarketOwner | undefined {
  return marketOwners.get(kind);
}

export interface MarketCaller {
  userId: string;
  credentials: AssistantCredentials;
}

export async function readMarketInventory(credentials: AssistantCredentials) {
  const access = await readMarketAccess(credentials);
  const firstPublicationOptions = access.scope.kind === "domain" && access.canChange
    ? await readFirstPublicationOptions(credentials)
    : null;
  if (!access.canRead || access.scope.kind !== "deployment" || access.installations === null) {
    return { ...access, firstPublicationOptions };
  }
  const disk = await readDeploymentPluginRuntimes(credentials);
  return {
    ...access,
    installations: mergeDeploymentInstallations(access.installations, disk.installations),
    firstPublicationOptions,
    pluginRuntime: disk.pluginRuntime,
  };
}

function isBackendUnavailableForDeploymentInventory(error: unknown): boolean {
  if (error instanceof HttpError) {
    return error.status === 502 || error.status === 503 || error.status === 504;
  }
  return true;
}

export async function readDeploymentMarketInventory(
  credentials: AssistantCredentials,
  options: { deploymentAuthorized?: boolean } = {},
) {
  try {
    return await readMarketInventory(credentials);
  } catch (error) {
    if (
      options.deploymentAuthorized === true
      && credentials.executionKind !== "preview"
      && isBackendUnavailableForDeploymentInventory(error)
    ) {
      const unavailableMessage = marketText(credentials.locale, "pluginRuntimeUnavailable");
      // After superAdmin authorization succeeds, preserve healthy agent-runtime execution engine facts when Java market endpoints are unavailable (502/503/504).
      const engine = await readExecutionEngineDiskAndRuntime(credentials);
      return {
        canRead: true,
        canChange: false,
        scope: { kind: "deployment" as const },
        installations: engine.readable ? engine.installations : null,
        firstPublicationOptions: null,
        pluginRuntime: {
          readable: false,
          error: unavailableMessage,
          executionEngineReadable: engine.readable,
          ...(engine.error ? { executionEngineError: engine.error } : {}),
          ...(engine.runtimeArchitecture ? { runtimeArchitecture: engine.runtimeArchitecture } : {}),
          plugins: engine.plugins,
        },
      };
    }
    throw error;
  }
}

export const marketChangeRefusal = { reason: "Market changes require market.change" };
export const marketReadRefusal = { reason: "Market catalog requires market.read" };

export async function marketReaderAccess(
  credentials: AssistantCredentials,
  options: { includeDiskPlugins?: boolean | MarketKind } = {},
) {
  const access = await readMarketAccess(credentials);
  if (!access.canRead) throw new HttpError(403, marketReadRefusal.reason, "MANAGEMENT_FORBIDDEN");
  if (access.scope.kind === "deployment" && access.installations !== null && options.includeDiskPlugins !== false) {
    const kind = typeof options.includeDiskPlugins === "string" ? options.includeDiskPlugins : undefined;
    const diskInstallations = await readDiskPluginInstallationsForKind(credentials, kind);
    return {
      ...access,
      installations: mergeDeploymentInstallations(access.installations, diskInstallations),
    };
  }
  return access;
}

export async function installerActor(caller: MarketCaller) {
  const { scope, canChange } = await readMarketAccess(caller.credentials);
  if (!canChange) throw new HttpError(403, marketChangeRefusal.reason, "MANAGEMENT_FORBIDDEN");
  return { ...caller, scope };
}

export function formatMarketPlanProblem(error: unknown, locale?: string): string {
  if (!(error instanceof HttpError) || ![400, 409, 413, 422, 502].includes(error.status)) throw error;
  let problem = error.message;
  if (error.code === "MARKET_DEPENDENCY_CONFLICT") {
    const { constraints } = error.details as MarketDependencyConflictDetails;
    problem = [problem, ...constraints.map(({ from, versionRange, scopes, uses }) =>
      marketText(locale, "dependencyConstraint", {
        artifact: `${from.id}@${from.version}`, range: versionRange,
        scopes: scopes.map(scope => marketText(locale, scope)).join(", "), uses: uses.join(", "),
      }))].join("\n");
  }
  return problem;
}

function createMarketArchiveAccumulator(files: readonly Buffer[], locale?: string) {
  if (files.reduce((total, file) => total + file.length, 0) > MARKET_PACKAGE_BYTE_LIMIT) {
    throw new HttpError(413, "Market packages exceed the upload limit", "UPLOAD_TOO_LARGE", { maxBytes: MARKET_PACKAGE_BYTE_LIMIT });
  }
  const keys = new Set<string>();
  const packages: MarketPackage[] = [];
  let totalPackageBytes = 0;

  return {
    packages,
    checkFileCount(adding: number) {
      const count = packages.length + adding;
      if (count > PANEL_UPLOAD_MAX_FILES) {
        throw new HttpError(
          413,
          marketText(locale, "bundleTooManyFiles", { count: String(count), max: String(PANEL_UPLOAD_MAX_FILES) }),
          "MARKET_BUNDLE_TOO_MANY_FILES",
          { count, maxFiles: PANEL_UPLOAD_MAX_FILES },
        );
      }
    },
    addPackage(pack: MarketPackage, byteLength: number) {
      totalPackageBytes += byteLength;
      if (totalPackageBytes > MARKET_PACKAGE_BYTE_LIMIT) {
        throw new HttpError(413, "Market packages exceed the upload limit", "UPLOAD_TOO_LARGE", { maxBytes: MARKET_PACKAGE_BYTE_LIMIT });
      }
      const { id, version } = pack.manifest;
      const key = `${id}@${version}`;
      if (keys.has(key)) throw new HttpError(400, `Duplicate supplied artifact: ${key}`, "MARKET_PACKAGE_DUPLICATE");
      keys.add(key);
      packages.push(pack);
    },
  };
}

export function marketArchives(files: readonly Buffer[], locale?: string): MarketPackage[] {
  const acc = createMarketArchiveAccumulator(files, locale);
  for (const file of files) {
    try {
      const inspected = inspectMarketUploadArchive(file);
      if (inspected.kind === "bundle") {
        acc.checkFileCount(inspected.entryCount);
        // Unpack only one outer bundle layer; each inner ZIP must itself be a verified market package.
        for (const innerBytes of inspected.readInnerPackages()) {
          acc.addPackage(readMarketPackage(innerBytes), innerBytes.byteLength);
        }
      } else {
        acc.checkFileCount(1);
        acc.addPackage(inspected.readPackage(), file.byteLength);
      }
    } catch (error) {
      if (!(error instanceof MarketPackageError)) throw error;
      throw new HttpError(400, error.message, "MARKET_PACKAGE_INVALID");
    }
  }
  return acc.packages;
}

export async function marketArchivesAsync(files: readonly Buffer[], locale?: string): Promise<MarketPackage[]> {
  const acc = createMarketArchiveAccumulator(files, locale);
  for (const file of files) {
    try {
      const inspected = inspectMarketUploadArchive(file);
      if (inspected.kind === "bundle") {
        acc.checkFileCount(inspected.entryCount);
        // Unpack only one outer bundle layer; each inner ZIP must itself be a verified market package.
        for (const innerBytes of inspected.readInnerPackages()) {
          acc.addPackage(await readMarketPackageAsync(innerBytes), innerBytes.byteLength);
        }
      } else {
        acc.checkFileCount(1);
        acc.addPackage(await inspected.readPackageAsync(), file.byteLength);
      }
    } catch (error) {
      if (!(error instanceof MarketPackageError)) throw error;
      throw new HttpError(400, error.message, "MARKET_PACKAGE_INVALID");
    }
  }
  return acc.packages;
}

/** Identify a unique root package from parsed dependency declarations, or list installable root candidates when ambiguous. */
export function resolveMarketRootCandidates(packages: readonly MarketPackage[]): {
  autoRoot?: MarketPackage;
  candidates: readonly MarketPackage[];
} {
  if (packages.length === 1) return { autoRoot: packages[0], candidates: packages };
  const dependedIds = new Set<string>();
  for (const pack of packages) {
    for (const input of pack.manifest.inputs) {
      if (input.type === "package" && input.id !== pack.manifest.id) dependedIds.add(input.id);
    }
  }
  const topLevel = packages.filter(pack => !dependedIds.has(pack.manifest.id));
  if (topLevel.length === 1) return { autoRoot: topLevel[0], candidates: topLevel };
  const pool = topLevel.length > 0 ? topLevel : packages;
  const installable = pool.filter(pack => hasMarketOwner(pack.manifest.kind));
  return { candidates: installable.length > 0 ? installable : pool };
}

export async function inspectMarketArchives(caller: MarketCaller, files: readonly Buffer[]): Promise<MarketPackageInspection> {
  await installerActor(caller);
  const parsed = await marketArchivesAsync(files, caller.credentials.locale);
  const { autoRoot } = resolveMarketRootCandidates(parsed);
  return {
    packages: parsed.map(({ manifest: { id, version, kind, title, description } }) =>
      ({ id, version, kind, title, description })),
    root: autoRoot ? { id: autoRoot.manifest.id, version: autoRoot.manifest.version } : null,
  };
}

export async function prepareMarketForm(caller: MarketCaller, selection: {
  references: PanelFileInput[];
  files: PanelUploadedFile[];
}, instanceId: string | undefined, incoming: RuntimeJsonObject) {
  const actor = await installerActor(caller);
  const { locale } = actor.credentials;
  const packages = await marketArchivesAsync(selection.files.map(file => file.bytes), locale);
  let previousInputs: Readonly<Record<string, unknown>> | undefined;
  let autoRoot: MarketPackage | undefined;
  let candidates: readonly MarketPackage[];
  let problem: string | undefined;
  if (instanceId) {
    const previous = await marketInstallations.get(actor.credentials, instanceId);
    previousInputs = previous.inputs;
    const matching = packages.filter(pack => pack.manifest.id === previous.id);
    if (matching.length === 1) {
      autoRoot = matching[0];
      candidates = matching;
    } else if (matching.length > 1) {
      candidates = matching;
    } else {
      candidates = [];
      problem = marketText(locale, "upgradeMismatch");
    }
  } else {
    ({ autoRoot, candidates } = resolveMarketRootCandidates(packages));
  }
  const roots = candidates.map(({ manifest: { id, version, title, description } }) => ({ id, version, title, description }));
  const selected = autoRoot
    ? { id: autoRoot.manifest.id, version: autoRoot.manifest.version }
    : selectedMarketRoot(roots, incoming.root);
  let plan: MarketPreflightResponse = [];
  if (selected && !problem) {
    try {
      plan = await marketInstaller.preflight(actor, marketDraftRequest(incoming, selected, instanceId), packages);
    } catch (error) {
      problem = formatMarketPlanProblem(error, locale);
    }
  }
  const needsPublication = !instanceId && actor.scope.kind === "domain"
    && (!selected || marketKindOf(selected.id) !== "skill");
  const publication = needsPublication ? await readFirstPublicationOptions(caller.credentials) : undefined;
  return describeMarketPrepare({
    references: selection.references, instanceId, incoming, selected, roots,
    showRootPicker: autoRoot === undefined && roots.length > 0,
    plan, publication, previousInputs, problem, locale,
  });
}

export async function preflightMarket(caller: MarketCaller, request: MarketApplyRequest, files: readonly Buffer[]) {
  const actor = await installerActor(caller);
  return marketInstaller.preflight(actor, request, await marketArchivesAsync(files, actor.credentials.locale));
}

export async function applyMarket(caller: MarketCaller, request: MarketApplyRequest, files: readonly Buffer[]) {
  const actor = await installerActor(caller);
  return marketInstaller.apply(actor, request, await marketArchivesAsync(files, actor.credentials.locale), "file");
}

export async function preflightMarketUninstall(caller: MarketCaller, instanceId: string) {
  return marketInstaller.preflightUninstall(await installerActor(caller), instanceId);
}

export async function uninstallFromMarket(caller: MarketCaller, instanceId: string) {
  return marketInstaller.uninstall(await installerActor(caller), instanceId);
}

export function transferMarketApplication(credentials: AssistantCredentials, appId: string) {
  return applicationMarketCall("local-maintenance", appId, credentials, {});
}

export function marketError(error: unknown): { cause: unknown; status: number; body: MarketOperationErrorResponse } {
  const cause = error instanceof MarketApplyFailure ? error.cause : error instanceof MarketPlatformVersionError
    ? new HttpError(503, error.message, "MARKET_PLATFORM_VERSION_UNAVAILABLE")
    : error;
  const status = cause instanceof HttpError ? cause.status : 500;
  const details = error instanceof MarketApplyFailure
    ? { completed: error.completed, failed: error.failed, ownerApplied: error.ownerApplied }
    : cause instanceof HttpError ? cause.details as MarketOperationErrorResponse["details"] : undefined;
  return {
    cause, status,
    body: { success: false, error: normalizeErrorBody(cause, { status, source: "workbench" }),
      ...(details !== undefined && { details }) },
  };
}

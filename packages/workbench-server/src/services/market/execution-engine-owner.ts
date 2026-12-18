import { z } from "zod";
import {
  RUNTIME_ENGINE_PLUGIN_PATHS,
  enginePluginIssueSchema,
  enginePluginPreflightResultSchema,
  enginePluginRuntimeReportSchema,
  enginePluginStageResultSchema,
  enginePluginUninstallPreflightResultSchema,
  enginePluginUninstallResultSchema,
  type EnginePluginIssue,
  type EnginePluginRuntimeStatus,
  type EnginePluginTransferQuery,
} from "@ontomato/contracts/execution-engine-plugins";
import {
  isCanonicalMarketSemver,
  isValidMarketSemverRange,
  type MarketArchitecture,
  type MarketInstallation,
  type MarketIssue,
  type MarketPluginRuntimeFact,
  type MarketPluginRuntimeReport,
  type MarketPostInstallGuidance,
} from "@ontomato/contracts/market";
import {
  correlationId as normalizeCorrelationId,
  getServiceLogContext,
  logHeaders,
} from "@ontomato/service-logging";
import { environment } from "../../config/environment";
import { postStorage } from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { diskPluginInstanceId } from "./disk-plugin-id";
import {
  inspectExecutionEnginePackage,
  type InspectedExecutionEnginePackage,
} from "./execution-engine-package";
import {
  readJavaPluginDiskAndRuntime,
  type DiskJavaPluginsSnapshot,
} from "./java-plugin-owners";
import { MarketPackageError, type MarketPackage } from "./manifest";
import type { MarketActor, MarketOwner } from "./owners";
import { marketText } from "./text";

const ENGINE_USAGE_PATH = "/internal/product-storage/market-installations/execution-engine-usage";

export const DEFAULT_EXECUTION_ENGINE_RUNTIME_TIMEOUT_MS = 10_000;
export const DEFAULT_EXECUTION_ENGINE_TRANSFER_TIMEOUT_MS = 300_000;
let executionEngineRuntimeTimeoutMs = DEFAULT_EXECUTION_ENGINE_RUNTIME_TIMEOUT_MS;

/** Override the read-only `GET /v1/engine-plugins/runtime` timeout (intended for tests). */
export function setExecutionEngineRuntimeTimeoutMsForTest(timeoutMs: number): void {
  executionEngineRuntimeTimeoutMs = timeoutMs;
}

const executionEngineAgentUsageSchema = z.object({
  engineId: z.string().min(1),
  agents: z.array(z.object({
    domainId: z.string().min(1),
    domainName: z.string().min(1),
    agentId: z.string().min(1),
    agentName: z.string().min(1),
  })),
});

interface PreparedExecutionEngineInstall {
  inspected: InspectedExecutionEnginePackage;
  expectedEngineId: string;
}

export interface DiskExecutionEnginesSnapshot {
  installations: MarketInstallation[];
  readable: boolean;
  error?: string;
  runtimeArchitecture?: MarketArchitecture;
  plugins: MarketPluginRuntimeFact[];
}

export type DeploymentPluginsSnapshot = DiskJavaPluginsSnapshot;

type EngineOperation = "install" | "upgrade" | "uninstall";

function requireDeploymentScope(actor: MarketActor): void {
  if (actor.scope.kind !== "deployment") {
    throw new HttpError(422, marketText(actor.credentials.locale, "deploymentOnlyScope"), "MARKET_SCOPE_UNSUPPORTED");
  }
}

export function installedExecutionEngineId(installation: Pick<MarketInstallation, "id" | "products">): string | undefined {
  const owned = installation.products.find(
    product => product.ownership === "installed"
      && (product.kind === "execution-engine-adapter" || product.kind === "EXECUTION_ENGINE_ADAPTER"),
  );
  return owned?.id ?? installation.id.split(":")[2];
}

function inspectForOwner(pack: MarketPackage): InspectedExecutionEnginePackage {
  try {
    return inspectExecutionEnginePackage(pack, { checkApiCompatibility: false });
  } catch (error) {
    if (error instanceof MarketPackageError) throw new HttpError(400, error.message, "MARKET_PACKAGE_INVALID");
    throw error;
  }
}

function packageArchiveBytes(pack: MarketPackage): Buffer {
  if (!pack.archiveBytes) {
    throw new HttpError(400, "Original market package ZIP archive is required", "MARKET_PACKAGE_INVALID");
  }
  return pack.archiveBytes;
}

function isFetchNetworkOrTimeoutError(error: unknown): boolean {
  if (error instanceof TypeError) return true;
  if (error instanceof Error && (error.name === "TimeoutError" || error.name === "AbortError")) return true;
  return typeof DOMException !== "undefined"
    && error instanceof DOMException
    && (error.name === "TimeoutError" || error.name === "AbortError");
}

function localizeEnginePluginIssue(
  issue: EnginePluginIssue,
  locale?: string,
  operation?: EngineOperation,
): MarketIssue {
  const params = issue.params ?? undefined;
  const engineId = params?.engineId ?? "";
  let message = issue.message;
  let resolution = issue.resolution ?? undefined;

  switch (issue.code) {
    case "ENGINE_PLUGIN_API_VERSION_INCOMPATIBLE":
      if (engineId && params?.declaredApiVersion && params?.expectedApiVersion) {
        message = marketText(locale, "executionEngineApiVersionIncompatible", {
          engineId,
          declaredApiVersion: params.declaredApiVersion,
          expectedApiVersion: params.expectedApiVersion,
        });
      }
      break;
    case "ENGINE_PLUGIN_ARCHITECTURE_INCOMPATIBLE":
      if (engineId && params?.runtimeArchitecture && params?.supportedArchitectures) {
        message = marketText(locale, "executionEngineArchitectureIncompatible", {
          engineId,
          runtimeArchitecture: params.runtimeArchitecture,
          supportedArchitectures: params.supportedArchitectures,
        });
      }
      break;
    case "ENGINE_PLUGIN_BUILTIN_CONFLICT":
      if (engineId) message = marketText(locale, "executionEngineBuiltinConflict", { engineId });
      break;
    case "ENGINE_PLUGIN_BUILTIN_PROTECTED":
      if (engineId) message = marketText(locale, "executionEngineBuiltinProtected", { engineId });
      break;
    case "ENGINE_PLUGIN_MARKET_ID_MISMATCH":
      if (engineId && params?.marketId && params?.expectedMarketId) {
        message = marketText(locale, "executionEngineMarketIdMismatch", {
          engineId,
          marketId: params.marketId,
          expectedMarketId: params.expectedMarketId,
        });
      }
      break;
    case "ENGINE_PLUGIN_VERSION_MISMATCH":
      if (engineId && params?.version && params?.expectedVersion) {
        message = marketText(locale, "executionEngineVersionMismatch", {
          engineId,
          version: params.version,
          expectedVersion: params.expectedVersion,
        });
      }
      break;
    case "ENGINE_PLUGIN_CHECKSUM_MISMATCH":
      if (engineId) message = marketText(locale, "executionEngineChecksumMismatch", { engineId });
      break;
    case "ENGINE_PLUGIN_ENGINE_ID_MISMATCH":
      if (engineId && params?.expectedEngineId) {
        message = marketText(locale, "executionEngineIdMismatch", {
          engineId,
          expectedEngineId: params.expectedEngineId,
        });
      }
      break;
    case "ENGINE_PLUGIN_SLOT_CORRUPT":
      if (engineId) message = marketText(locale, "executionEngineSlotCorrupt", { engineId });
      break;
    case "ENGINE_PLUGIN_PENDING_REMOVE":
      if (engineId) {
        message = marketText(locale, "executionEnginePendingRemove", { engineId });
        resolution = marketText(locale, "executionEnginePendingRemoveResolution");
      }
      break;
    case "ENGINE_PLUGIN_SLOT_CONFLICT":
      if (engineId && params?.existingMarketId) {
        message = marketText(locale, "executionEngineSlotConflict", {
          engineId,
          existingMarketId: params.existingMarketId,
        });
      }
      break;
    case "ENGINE_PLUGIN_ALREADY_INSTALLED":
      if (engineId) message = marketText(locale, "executionEngineAlreadyInstalled", { engineId });
      break;
    case "ENGINE_PLUGIN_NOT_INSTALLED":
      if (engineId) message = marketText(locale, "executionEngineNotInstalled", { engineId });
      break;
    case "ENGINE_PLUGIN_NOT_FOUND":
      if (engineId) message = marketText(locale, "executionEngineNotFound", { engineId });
      break;
    case "ENGINE_PLUGIN_ENGINE_ID_CHANGED":
      if (engineId && params?.existingEngineId && params?.marketId) {
        message = marketText(locale, "executionEngineIdChanged", {
          marketId: params.marketId,
          existingEngineId: params.existingEngineId,
          engineId,
        });
      }
      break;
    case "ENGINE_PLUGIN_IN_USE":
      if (engineId && params?.blockingRunCount) {
        message = marketText(locale, "executionEngineActiveRunsInUse", {
          engineId,
          count: params.blockingRunCount,
        });
        resolution = marketText(locale, "executionEngineActiveRunsInUseResolution");
      }
      break;
    case "ENGINE_PLUGIN_HISTORICAL_SESSIONS":
      if (engineId && params?.historicalSessionCount) {
        message = marketText(locale, "executionEngineHistoricalSessionsImpact", {
          engineId,
          count: params.historicalSessionCount,
        });
      }
      break;
    case "ENGINE_PLUGIN_RESTART_REQUIRED":
      if (engineId) {
        if (operation === "uninstall") {
          message = marketText(locale, "executionEngineUninstallRestartImpact", { engineId });
        } else if (operation === "upgrade" && params?.version) {
          message = marketText(locale, "executionEngineUpgradeRestartImpact", { engineId, version: params.version });
        } else if (params?.version) {
          message = marketText(locale, "executionEngineInstallRestartImpact", { engineId, version: params.version });
        }
      }
      break;
    case "ENGINE_PLUGIN_IMMEDIATE_REMOVE":
      if (engineId) {
        message = marketText(locale, "executionEngineImmediateRemoveImpact", { engineId });
      }
      break;
    default:
      break;
  }

  return {
    code: issue.code,
    message,
    ...(issue.reference ? { reference: issue.reference } : {}),
    ...(resolution ? { resolution } : {}),
  };
}

function runtimeBaseUrlAndHeaders(locale?: string, contentType?: string): { baseUrl: string; headers: Record<string, string> } {
  const config = environment.agentRuntime();
  if (!config.token) {
    throw new HttpError(503, marketText(locale, "executionEngineRuntimeUnavailable"), "DEPENDENCY_UNAVAILABLE");
  }
  const logContext = getServiceLogContext();
  const correlation = normalizeCorrelationId(logContext.correlationId ?? undefined);
  const headers: Record<string, string> = {
    authorization: `Bearer ${config.token}`,
    "x-correlation-id": correlation,
    ...logHeaders({ ...logContext, correlationId: correlation }),
  };
  if (logContext.userId) headers["x-ontomato-user-id"] = logContext.userId;
  if (contentType) headers["content-type"] = contentType;
  return { baseUrl: config.url.replace(/\/$/u, ""), headers };
}

function buildTransferQueryString(query: EnginePluginTransferQuery): string {
  const params = new URLSearchParams();
  params.set("operation", query.operation);
  if (query.expectedMarketId) params.set("expectedMarketId", query.expectedMarketId);
  if (query.expectedVersion) params.set("expectedVersion", query.expectedVersion);
  if (query.expectedChecksum) params.set("expectedChecksum", query.expectedChecksum);
  if (query.expectedEngineId) params.set("expectedEngineId", query.expectedEngineId);
  return params.toString();
}

async function mapRuntimeErrorResponse(
  response: Response,
  locale?: string,
  operation?: EngineOperation,
  engineId?: string,
): Promise<never> {
  let payload: Record<string, unknown> | undefined;
  try {
    const parsed = await response.json();
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      payload = parsed as Record<string, unknown>;
    }
  } catch { /* fallback to generic error message */ }
  const errorObj = payload?.error && typeof payload.error === "object" && !Array.isArray(payload.error)
    ? payload.error as Record<string, unknown>
    : undefined;
  const detailsObj = payload?.details && typeof payload.details === "object" && !Array.isArray(payload.details)
    ? payload.details as Record<string, unknown>
    : undefined;
  const code = typeof errorObj?.code === "string" && errorObj.code ? errorObj.code : "ENGINE_PLUGIN_ERROR";
  const parsedIssues = Array.isArray(detailsObj?.issues)
    ? enginePluginIssueSchema.array().safeParse(detailsObj.issues)
    : undefined;
  const localizedIssues = parsedIssues?.success
    ? parsedIssues.data.map(item => localizeEnginePluginIssue(item, locale, operation))
    : undefined;
  const rawMessage = typeof errorObj?.message === "string" && errorObj.message
    ? errorObj.message
    : marketText(locale, "executionEngineRuntimeUnavailable");
  const localizedFallback = engineId
    ? localizeEnginePluginIssue({ code, message: rawMessage, params: { engineId } }, locale, operation).message
    : rawMessage;
  const message = localizedIssues?.[0]?.message ?? localizedFallback;
  const details = localizedIssues ? { issues: localizedIssues } : detailsObj;
  throw new HttpError(response.status, message, code, details);
}

async function callRuntimeJson<T>(
  path: string,
  method: "GET" | "POST",
  body: unknown | undefined,
  locale: string | undefined,
  parse: (raw: unknown) => T,
  operation?: EngineOperation,
  engineId?: string,
  timeoutMs?: number,
  externalSignal?: AbortSignal,
): Promise<T> {
  const { baseUrl, headers } = runtimeBaseUrlAndHeaders(
    locale,
    body === undefined ? undefined : "application/json",
  );
  const signals: AbortSignal[] = [];
  if (timeoutMs !== undefined) signals.push(AbortSignal.timeout(timeoutMs));
  if (externalSignal) signals.push(externalSignal);
  const signal = signals.length === 0 ? undefined : signals.length === 1 ? signals[0] : AbortSignal.any(signals);
  let response: Response;
  try {
    response = await fetch(`${baseUrl}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      ...(signal ? { signal } : {}),
    });
  } catch (error) {
    if (isFetchNetworkOrTimeoutError(error)) {
      throw new HttpError(503, marketText(locale, "executionEngineRuntimeUnavailable"), "DEPENDENCY_UNAVAILABLE");
    }
    throw error;
  }
  if (!response.ok) return mapRuntimeErrorResponse(response, locale, operation, engineId);
  return parse(await response.json());
}

async function callRuntimeZip<T>(
  path: string,
  query: EnginePluginTransferQuery,
  zipBytes: Buffer,
  locale: string | undefined,
  parse: (raw: unknown) => T,
  operation?: EngineOperation,
  engineId?: string,
): Promise<T> {
  const { baseUrl, headers } = runtimeBaseUrlAndHeaders(locale, "application/zip");
  const url = `${baseUrl}${path}?${buildTransferQueryString(query)}`;
  const bodyView = new Uint8Array(zipBytes.buffer as ArrayBuffer, zipBytes.byteOffset, zipBytes.byteLength);
  let response: Response;
  try {
    response = await fetch(url, {
      method: "POST",
      headers,
      body: bodyView,
      signal: AbortSignal.timeout(DEFAULT_EXECUTION_ENGINE_TRANSFER_TIMEOUT_MS),
    });
  } catch (error) {
    if (isFetchNetworkOrTimeoutError(error)) {
      throw new HttpError(503, marketText(locale, "executionEngineRuntimeUnavailable"), "DEPENDENCY_UNAVAILABLE");
    }
    throw error;
  }
  if (!response.ok) return mapRuntimeErrorResponse(response, locale, operation, engineId);
  return parse(await response.json());
}

function buildExecutionEngineInstallGuidance(
  engineId: string,
  displayName: string,
  replacing: boolean,
  locale?: string,
): MarketPostInstallGuidance {
  const settingsPath = marketText(locale, "executionEngineSettingsPath");
  const restartHint = marketText(locale, "executionEngineRestartHint");
  return {
    message: marketText(locale, replacing ? "executionEngineUpgradedGuidance" : "executionEngineInstalledGuidance", {
      engineId,
      displayName,
    }),
    settingsPath,
    targets: [],
    restartService: "agent-runtime",
    restartHint,
    steps: [
      restartHint,
      marketText(locale, "executionEngineStepSelect", { displayName, engineId, settingsPath }),
    ],
  };
}

function buildExecutionEngineUninstallGuidance(
  engineId: string,
  restartRequired: boolean,
  locale?: string,
): MarketPostInstallGuidance {
  const settingsPath = marketText(locale, "executionEngineSettingsPath");
  if (!restartRequired) {
    return {
      message: marketText(locale, "executionEngineUninstallImmediateGuidance", { engineId }),
      settingsPath,
      targets: [],
    };
  }
  const restartHint = marketText(locale, "executionEngineUninstallRestartHint");
  return {
    message: marketText(locale, "executionEngineUninstallGuidance", { engineId }),
    settingsPath,
    targets: [],
    restartService: "agent-runtime",
    restartHint,
    steps: [restartHint],
  };
}

async function evaluateUninstallChecks(
  engineId: string,
  expectedMarketId: string,
  credentials: AssistantCredentials,
): Promise<{ issues: MarketIssue[]; impacts: MarketIssue[] }> {
  const { locale } = credentials;
  const [agentUsageRaw, runtimePreflight] = await Promise.all([
    postStorage("market-execution-engine-usage", ENGINE_USAGE_PATH, { engineId }, credentials),
    callRuntimeJson(
      RUNTIME_ENGINE_PLUGIN_PATHS.uninstallPreflight,
      "POST",
      { engineId, expectedMarketId },
      locale,
      raw => enginePluginUninstallPreflightResultSchema.parse(raw),
      "uninstall",
      engineId,
    ),
  ]);
  const agentUsage = executionEngineAgentUsageSchema.parse(agentUsageRaw);
  const settingsPath = marketText(locale, "executionEngineSettingsPath");
  const agentIssues: MarketIssue[] = agentUsage.agents.map(agent => {
    const domain = agent.domainName !== agent.domainId
      ? `${agent.domainName} (${agent.domainId})`
      : agent.domainId;
    const agentLabel = agent.agentName !== agent.agentId
      ? `${agent.agentName} (${agent.agentId})`
      : agent.agentId;
    return {
      code: "ENGINE_PLUGIN_AGENT_IN_USE",
      message: marketText(locale, "executionEngineAgentInUse", { domain, agent: agentLabel, engineId }),
      reference: `${domain} / ${agentLabel}`,
      resolution: marketText(locale, "executionEngineAgentInUseResolution", { settingsPath }),
    };
  });
  return {
    issues: [
      ...agentIssues,
      ...runtimePreflight.issues.map(item => localizeEnginePluginIssue(item, locale, "uninstall")),
    ],
    impacts: runtimePreflight.impacts.map(item => localizeEnginePluginIssue(item, locale, "uninstall")),
  };
}

export const executionEngineMarketOwner: MarketOwner = {
  recording: "disk",
  instanceIdFor(pack) {
    const engineId = pack.manifest.provides[0] ?? pack.manifest.id.split(":")[2] ?? pack.manifest.id;
    return diskPluginInstanceId("execution-engine-adapter", engineId, pack.manifest.id);
  },

  async preflight({ actor, package: pack, previous }) {
    requireDeploymentScope(actor);
    const inspected = inspectForOwner(pack);
    const operation: "install" | "upgrade" = previous ? "upgrade" : "install";
    const expectedEngineId = previous ? (installedExecutionEngineId(previous) ?? inspected.engineId) : inspected.engineId;
    const locale = actor.credentials.locale;
    const result = await callRuntimeZip(
      RUNTIME_ENGINE_PLUGIN_PATHS.preflight,
      {
        operation,
        expectedMarketId: pack.manifest.id,
        expectedVersion: pack.manifest.version,
        expectedChecksum: pack.manifest.checksum,
        expectedEngineId,
      },
      packageArchiveBytes(pack),
      locale,
      raw => enginePluginPreflightResultSchema.parse(raw),
      operation,
      inspected.engineId,
    );
    return {
      prepared: { inspected, expectedEngineId } satisfies PreparedExecutionEngineInstall,
      candidates: new Map(),
      issues: result.issues.map(item => localizeEnginePluginIssue(item, locale, operation)),
      impacts: result.impacts.map(item => localizeEnginePluginIssue(item, locale, operation)),
    };
  },

  async installOrReplace({ actor, package: pack, previous, prepared }) {
    requireDeploymentScope(actor);
    const { inspected, expectedEngineId } = (prepared as PreparedExecutionEngineInstall | undefined) ?? {
      inspected: inspectForOwner(pack),
      expectedEngineId: previous ? (installedExecutionEngineId(previous) ?? pack.manifest.provides[0] ?? "") : (pack.manifest.provides[0] ?? ""),
    };
    const operation: "install" | "upgrade" = previous ? "upgrade" : "install";
    const locale = actor.credentials.locale;
    const staged = await callRuntimeZip(
      RUNTIME_ENGINE_PLUGIN_PATHS.stage,
      {
        operation,
        expectedMarketId: pack.manifest.id,
        expectedVersion: pack.manifest.version,
        expectedChecksum: pack.manifest.checksum,
        expectedEngineId,
      },
      packageArchiveBytes(pack),
      locale,
      raw => enginePluginStageResultSchema.parse(raw),
      operation,
      inspected.engineId,
    );
    return {
      products: [{
        kind: "execution-engine-adapter",
        id: staged.engineId,
        version: pack.manifest.version,
        ownership: "installed",
      }],
      grants: [],
      restartRequired: staged.restartRequired,
      guidance: buildExecutionEngineInstallGuidance(
        staged.engineId,
        staged.displayName || inspected.displayName,
        previous !== undefined,
        locale,
      ),
    };
  },

  async preflightUninstall({ actor, installation }) {
    requireDeploymentScope(actor);
    const engineId = installedExecutionEngineId(installation) ?? installation.id;
    return evaluateUninstallChecks(engineId, installation.id, actor.credentials);
  },

  async uninstall({ actor, installation }) {
    requireDeploymentScope(actor);
    const engineId = installedExecutionEngineId(installation) ?? installation.id;
    const locale = actor.credentials.locale;
    // MarketInstaller.uninstall already ran one fresh dual-side preflightUninstall immediately before calling uninstall();
    // agent-runtime also re-verifies active runs under its per-engine lock before mutating the slot.
    const result = await callRuntimeJson(
      RUNTIME_ENGINE_PLUGIN_PATHS.uninstall,
      "POST",
      { engineId, expectedMarketId: installation.id },
      locale,
      raw => enginePluginUninstallResultSchema.parse(raw),
      "uninstall",
      engineId,
    );
    return {
      restartRequired: result.restartRequired,
      guidance: buildExecutionEngineUninstallGuidance(engineId, result.restartRequired, locale),
    };
  },
};

/** Synthesizes a MarketInstallation strictly from a valid on-disk execution engine `ontoplato-market.json`. */
export function synthesizeDiskExecutionEngineInstallation(
  raw: EnginePluginRuntimeStatus,
): MarketInstallation | undefined {
  if (!raw.diskPresent || !raw.diskMarketId || !raw.diskVersion || !raw.diskPlatformRange
      || !raw.diskSourceLevel || !raw.diskChecksum) {
    return undefined;
  }
  if (!isCanonicalMarketSemver(raw.diskVersion) || !isValidMarketSemverRange(raw.diskPlatformRange)) {
    return undefined;
  }
  const title = raw.diskTitle ?? raw.displayName;
  return {
    instanceId: diskPluginInstanceId("execution-engine-adapter", raw.engineId, raw.diskMarketId),
    id: raw.diskMarketId,
    ...(title ? { title } : {}),
    version: raw.diskVersion,
    platformRange: raw.diskPlatformRange,
    checksum: raw.diskChecksum,
    sourceLevel: raw.diskSourceLevel,
    scope: { kind: "deployment" },
    inputs: {},
    products: [{ kind: "execution-engine-adapter", id: raw.engineId, version: raw.diskVersion, ownership: "installed" }],
    grants: [],
  };
}

function toExecutionEngineRuntimeFact(
  raw: EnginePluginRuntimeStatus,
  runtimeArchitecture: MarketArchitecture | null,
  synthesized?: MarketInstallation,
): MarketPluginRuntimeFact {
  const isLoaded = raw.runtimeStatus === "loaded";
  const marketId = synthesized?.id ?? (isLoaded ? raw.loadedMarketId : undefined) ?? raw.diskMarketId ?? undefined;
  return {
    kind: "execution-engine-adapter",
    pluginId: raw.engineId,
    ...(raw.displayName && { displayName: raw.displayName }),
    ...(synthesized && { instanceId: synthesized.instanceId }),
    ...(marketId && { marketId }),
    runtimeStatus: raw.runtimeStatus,
    ...(isLoaded && raw.loadedMarketId && { loadedMarketId: raw.loadedMarketId }),
    ...(isLoaded && raw.loadedVersion && { loadedVersion: raw.loadedVersion }),
    ...(isLoaded && raw.loadedChecksum && { loadedChecksum: raw.loadedChecksum }),
    ...(raw.declaredApiVersion && { declaredApiVersion: raw.declaredApiVersion }),
    expectedApiVersion: raw.expectedApiVersion,
    ...(raw.failureReason && { failureReason: raw.failureReason }),
    pendingStatus: raw.pendingStatus,
    diskPresent: raw.diskPresent,
    ...(raw.diskMarketId && { diskMarketId: raw.diskMarketId }),
    ...(raw.diskVersion && { diskVersion: raw.diskVersion }),
    ...(raw.diskChecksum && { diskChecksum: raw.diskChecksum }),
    ...(raw.diskDeclaredApiVersion && { diskDeclaredApiVersion: raw.diskDeclaredApiVersion }),
    ...(raw.diskArchitectures && { diskArchitectures: raw.diskArchitectures }),
    ...(raw.diskProblem && { diskProblem: raw.diskProblem }),
    ...(raw.architectures && { architectures: raw.architectures }),
    ...(runtimeArchitecture && { runtimeArchitecture }),
    restartRequired: raw.restartRequired,
    restartService: "agent-runtime",
  };
}

/** Reads live execution engine runtime status from `agent-runtime` and synthesizes on-disk installations. */
export async function readExecutionEngineDiskAndRuntime(
  credentials: AssistantCredentials,
  options: { timeoutMs?: number; signal?: AbortSignal } = {},
): Promise<DiskExecutionEnginesSnapshot> {
  const timeoutMs = options.timeoutMs ?? executionEngineRuntimeTimeoutMs;
  try {
    const report = await callRuntimeJson(
      RUNTIME_ENGINE_PLUGIN_PATHS.runtime,
      "GET",
      undefined,
      credentials.locale,
      raw => enginePluginRuntimeReportSchema.parse(raw),
      undefined,
      undefined,
      timeoutMs,
      options.signal,
    );
    const installations: MarketInstallation[] = [];
    const plugins: MarketPluginRuntimeFact[] = [];
    for (const raw of report.plugins) {
      const synthesized = synthesizeDiskExecutionEngineInstallation(raw);
      if (synthesized) installations.push(synthesized);
      plugins.push(toExecutionEngineRuntimeFact(raw, report.runtimeArchitecture, synthesized));
    }
    installations.sort((a, b) => a.id.localeCompare(b.id) || a.instanceId.localeCompare(b.instanceId));
    plugins.sort((a, b) => a.pluginId.localeCompare(b.pluginId));
    return {
      installations,
      readable: true,
      ...(report.runtimeArchitecture ? { runtimeArchitecture: report.runtimeArchitecture } : {}),
      plugins,
    };
  } catch {
    return {
      installations: [],
      readable: false,
      error: marketText(credentials.locale, "executionEngineRuntimeUnavailable"),
      plugins: [],
    };
  }
}

/**
 * Reads Java plugins from `data-engine` and execution engine plugins from `agent-runtime` in parallel.
 * An outage in one service never blocks reading or rendering the other service's plugins.
 */
export async function readDeploymentPluginRuntimes(
  credentials: AssistantCredentials,
): Promise<DeploymentPluginsSnapshot> {
  const [java, engine] = await Promise.all([
    readJavaPluginDiskAndRuntime(credentials),
    readExecutionEngineDiskAndRuntime(credentials),
  ]);
  const installations = [...java.installations, ...engine.installations]
    .sort((a, b) => a.id.localeCompare(b.id) || a.instanceId.localeCompare(b.instanceId));
  const plugins = [...java.pluginRuntime.plugins, ...engine.plugins]
    .sort((a, b) => a.kind.localeCompare(b.kind) || a.pluginId.localeCompare(b.pluginId));
  const pluginRuntime: MarketPluginRuntimeReport = {
    readable: java.pluginRuntime.readable,
    ...(java.pluginRuntime.error ? { error: java.pluginRuntime.error } : {}),
    executionEngineReadable: engine.readable,
    ...(engine.error ? { executionEngineError: engine.error } : {}),
    ...(engine.runtimeArchitecture ? { runtimeArchitecture: engine.runtimeArchitecture } : {}),
    plugins,
  };
  return { installations, pluginRuntime };
}

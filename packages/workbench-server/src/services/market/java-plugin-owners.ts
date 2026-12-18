import semver from "semver";
import { z } from "zod";
import {
  JAVA_DATA_ADAPTER_MARKET_PATHS,
  JAVA_IDENTITY_PLUGIN_MARKET_PATHS,
  javaDataAdapterPreflightResultSchema,
  javaDataAdapterRuntimeReportSchema,
  javaDataAdapterUninstallPreflightSchema,
  javaIdentityPluginPreflightResultSchema,
  javaIdentityPluginRuntimeReportSchema,
  javaIdentityPluginUninstallPreflightSchema,
  javaPluginIssueSchema,
  type JavaPluginIssue,
  type JavaPluginRuntimeStatus,
} from "@ontomato/contracts/java-plugins";
import type {
  MarketInstallation,
  MarketIssue,
  MarketPluginRuntimeFact,
  MarketPluginRuntimeReport,
  MarketPostInstallGuidance,
} from "@ontomato/contracts/market";
import { postStorage } from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { BackendResponseError } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import { diskPluginInstanceId } from "./disk-plugin-id";
import {
  deriveJavaPluginId,
  inspectJavaPluginPackage,
  type InspectedJavaPluginPackage,
  type JavaPluginMarketKind,
} from "./java-plugin-package";
import { marketKindOf, MarketPackageError, type MarketPackage } from "./manifest";
import type { MarketActor, MarketOwner } from "./owners";
import { marketText } from "./text";

const IDENTITY_CAPABILITIES = new Set(["password", "redirect", "directory"]);
/** Matches data-engine's MarketPluginDirectory.MAX_PACKAGE_BYTES and spring.servlet.multipart.max-request-size (256 MiB). */
export const JAVA_PLUGIN_MAX_PACKAGE_BYTES = 256 * 1024 * 1024;
const MULTIPART_PART_OVERHEAD_BYTES = 256;
let javaPluginMaxPackageBytes = JAVA_PLUGIN_MAX_PACKAGE_BYTES;

/** Override the Java plugin multipart payload ceiling (intended for tests). */
export function setJavaPluginMaxPackageBytesForTest(maxBytes = JAVA_PLUGIN_MAX_PACKAGE_BYTES): void {
  javaPluginMaxPackageBytes = maxBytes;
}
const javaIdentitySaveResultSchema = z.object({ runtime: z.unknown().optional(), restartRequired: z.boolean() });
const javaAdapterSaveResultSchema = z.object({
  runtime: z.unknown().optional(),
  providerTypes: z.array(z.string().min(1)),
  restartRequired: z.boolean(),
});

interface PreparedJavaPluginInstall {
  inspected: InspectedJavaPluginPackage;
  targetSlot: string;
  configuredInYaml?: boolean;
}

export interface DiskJavaPluginsSnapshot {
  installations: MarketInstallation[];
  pluginRuntime: MarketPluginRuntimeReport;
}

function localizeJavaPluginIssue(issue: JavaPluginIssue, locale?: string): { message: string; resolution?: string } {
  const params = issue.params ?? undefined;
  if (issue.code === "DATA_ADAPTER_IN_USE" && params) {
    const settingsPath = marketText(locale, "dataAdapterSettingsPath");
    const isUpgrade = params.operation === "upgrade";
    const domainDisplay = params.domainName?.trim() || params.domainId;
    const adapterType = params.adapterType;
    if (params.mode === "multi" && domainDisplay && params.sourceId && adapterType) {
      const source = params.sourceLabel ? `${params.sourceId} (${params.sourceLabel})` : params.sourceId;
      return {
        message: marketText(locale, "dataAdapterInUseMulti", { domainId: domainDisplay, source, adapterType }),
        resolution: marketText(locale, isUpgrade ? "dataAdapterInUseMultiUpgradeResolution" : "dataAdapterInUseMultiUninstallResolution",
          { domainId: domainDisplay, sourceId: params.sourceId, adapterType, settingsPath }),
      };
    }
    if (params.mode === "single" && domainDisplay && adapterType) {
      return {
        message: marketText(locale, "dataAdapterInUseSingle", { domainId: domainDisplay, adapterType }),
        resolution: marketText(locale, isUpgrade ? "dataAdapterInUseSingleUpgradeResolution" : "dataAdapterInUseSingleUninstallResolution",
          { domainId: domainDisplay, adapterType, settingsPath }),
      };
    }
  }
  if (issue.code === "IDENTITY_PLUGIN_IN_USE" && params?.pluginId && params.capability) {
    const { pluginId, capability } = params;
    if (capability === "password") {
      return {
        message: marketText(locale, "identityPluginInUsePassword", { pluginId }),
        resolution: marketText(locale, "identityPluginInUsePasswordResolution", { pluginId }),
      };
    }
    if (capability === "redirect") {
      return {
        message: marketText(locale, "identityPluginInUseRedirect", {
          pluginId, callbackPath: params.callbackPath ?? `/sso/identity-plugins/${pluginId}/callback`,
        }),
        resolution: marketText(locale, "identityPluginInUseRedirectResolution", { pluginId }),
      };
    }
    if (capability === "directory") {
      const details = [params.cron ? `cron: ${params.cron}` : undefined, params.targetDomains].filter(Boolean);
      return {
        message: details.length
          ? marketText(locale, "identityPluginInUseDirectoryDetail", { pluginId, detail: details.join(", ") })
          : marketText(locale, "identityPluginInUseDirectory", { pluginId }),
        resolution: marketText(locale, "identityPluginInUseDirectoryResolution", { pluginId }),
      };
    }
    if (capability === "enabled") {
      return {
        message: marketText(locale, "identityPluginInUseEnabled", { pluginId }),
        resolution: marketText(locale, "identityPluginInUseEnabledResolution", { pluginId }),
      };
    }
  }
  if (issue.code === "DATA_ADAPTER_TYPE_CONFLICT" && params?.adapterType) {
    if (params.conflictKind === "builtin") {
      return { message: marketText(locale, "dataAdapterTypeConflictBuiltIn", { adapterType: params.adapterType }) };
    }
    if (params.conflictKind === "external" && params.otherDir) {
      return {
        message: marketText(locale, "dataAdapterTypeConflictExternal", {
          adapterType: params.adapterType, otherDir: params.otherDir,
        }),
      };
    }
  }
  if (issue.code === "MARKET_SLOT_CONFLICT" && params) {
    const pluginId = params.pluginId || params.pluginDir;
    if (pluginId) {
      const kind = marketText(locale, params.kind === "data-adapter" ? "kindDataAdapter" : "kindIdentityPlugin");
      if (params.reason === "unmanaged") {
        return { message: marketText(locale, "pluginSlotConflictUnmanaged", { kind, pluginId }) };
      }
      if (params.reason === "symlink") {
        return { message: marketText(locale, "pluginSlotConflictSymlink", { kind, pluginId }) };
      }
      if (params.reason === "mismatch" && params.existingMarketId && params.expectedMarketId) {
        return {
          message: marketText(locale, "pluginSlotConflictMismatch", {
            kind, pluginId, existingMarketId: params.existingMarketId, expectedMarketId: params.expectedMarketId,
          }),
        };
      }
      if (params.existingMarketId) {
        return {
          message: marketText(locale, "pluginSlotConflictOccupied", {
            kind, pluginId, existingMarketId: params.existingMarketId,
          }),
        };
      }
    }
  }
  if (issue.code === "DATA_ADAPTER_RESTART_REQUIRED" && params?.pluginDir) {
    return {
      message: marketText(locale, "dataAdapterRestartRequiredImpact", {
        pluginDir: params.pluginDir, settingsPath: marketText(locale, "dataAdapterSettingsPath"),
      }),
    };
  }
  if (issue.code === "DATA_ADAPTER_REMOVE_DIRECTORY" && params?.pluginDir) {
    return { message: marketText(locale, "dataAdapterRemoveDirectoryImpact", { pluginDir: params.pluginDir }) };
  }
  if (issue.code === "IDENTITY_PLUGIN_CONFIG_PRESERVED" && params?.pluginId) {
    return { message: marketText(locale, "identityPluginConfigPreservedImpact", { pluginId: params.pluginId }) };
  }
  if (issue.code === "IDENTITY_PLUGIN_RESTART_REQUIRED" && params?.pluginId) {
    return { message: marketText(locale, "identityPluginRestartRequiredImpact", { pluginId: params.pluginId }) };
  }
  if (issue.code === "IDENTITY_PLUGIN_REMOVE_DIRECTORY" && params?.pluginId) {
    return { message: marketText(locale, "identityPluginRemoveDirectoryImpact", { pluginId: params.pluginId }) };
  }
  return { message: issue.message, ...(issue.resolution ? { resolution: issue.resolution } : {}) };
}

function toMarketIssue(issue: JavaPluginIssue, locale?: string): MarketIssue {
  const localized = localizeJavaPluginIssue(issue, locale);
  return {
    code: issue.code,
    message: localized.message,
    ...(issue.reference ? { reference: issue.reference } : {}),
    ...(localized.resolution ? { resolution: localized.resolution } : {}),
  };
}

function requireDeploymentScope(actor: MarketActor): void {
  if (actor.scope.kind !== "deployment") {
    throw new HttpError(422, marketText(actor.credentials.locale, "deploymentOnlyScope"), "MARKET_SCOPE_UNSUPPORTED");
  }
}

function estimatePluginMultipartBytes(metadata: unknown, files: ReadonlyMap<string, Uint8Array>): number {
  let total = Buffer.byteLength(JSON.stringify(metadata), "utf8") + MULTIPART_PART_OVERHEAD_BYTES;
  for (const [filePath, bytes] of files) {
    total += bytes.byteLength + Buffer.byteLength(filePath, "utf8") + MULTIPART_PART_OVERHEAD_BYTES;
  }
  return total;
}

function assertJavaPluginMultipartWithinLimit(
  kind: JavaPluginMarketKind,
  metadata: unknown,
  files: ReadonlyMap<string, Uint8Array>,
  locale?: string,
): void {
  const maxBytes = javaPluginMaxPackageBytes;
  if (estimatePluginMultipartBytes(metadata, files) > maxBytes) {
    const kindLabel = marketText(locale, kind === "identity-plugin" ? "kindIdentityPlugin" : "kindDataAdapter");
    const limitMiB = String(Math.round(maxBytes / (1024 * 1024)));
    throw new HttpError(
      413,
      marketText(locale, "javaPluginPayloadTooLarge", { kind: kindLabel, limitMiB }),
      "UPLOAD_TOO_LARGE",
      { maxBytes },
    );
  }
}

function buildPluginMultipart(
  kind: JavaPluginMarketKind,
  metadata: unknown,
  files: ReadonlyMap<string, Uint8Array>,
  locale?: string,
): FormData {
  assertJavaPluginMultipartWithinLimit(kind, metadata, files, locale);
  const form = new FormData();
  form.set("metadata", new Blob([JSON.stringify(metadata)], { type: "application/json" }), "metadata.json");
  for (const [filePath, bytes] of files) {
    const view = new Uint8Array(bytes.buffer as ArrayBuffer, bytes.byteOffset, bytes.byteLength);
    form.append("files", new Blob([view]), filePath);
  }
  return form;
}

function mapJavaPluginError(error: unknown, locale?: string): never {
  if (error instanceof BackendResponseError) {
    let parsed: Record<string, unknown> | undefined;
    try {
      const candidate = error.detail ? JSON.parse(error.detail) : undefined;
      if (candidate && typeof candidate === "object" && !Array.isArray(candidate)) parsed = candidate as Record<string, unknown>;
    } catch { /* fallback to error.message */ }
    const code = typeof parsed?.code === "string" && parsed.code ? parsed.code : error.code ?? "JAVA_PLUGIN_ERROR";
    const parsedIssues = Array.isArray(parsed?.issues) ? javaPluginIssueSchema.array().safeParse(parsed.issues) : undefined;
    const localizedIssues = parsedIssues?.success ? parsedIssues.data.map(item => toMarketIssue(item, locale)) : undefined;
    const message = localizedIssues?.[0]?.message ?? (typeof parsed?.message === "string" && parsed.message ? parsed.message : error.message);
    const details = localizedIssues ? { issues: localizedIssues } : parsed?.issues ? { issues: parsed.issues } : undefined;
    throw new HttpError(error.status, message, code, details);
  }
  throw error;
}

function inspectForOwner(pack: MarketPackage): InspectedJavaPluginPackage {
  try {
    return inspectJavaPluginPackage(pack, { checkApiCompatibility: true });
  } catch (error) {
    if (error instanceof MarketPackageError) throw new HttpError(400, error.message, "MARKET_PACKAGE_INVALID");
    throw error;
  }
}

function defaultIdentityYamlSnippet(pluginId: string, capabilities: readonly string[]): string {
  const caps = capabilities.length ? capabilities : ["redirect"];
  const lines = ["plugins:", `  - id: ${pluginId}`, "    enabled: true", "    order: 10", `    allowedCapabilities: [${caps.join(", ")}]`];
  if (caps.includes("password") || caps.includes("redirect")) {
    lines.push("    authPolicy:", "      autoProvision: false", "      provisionDomainIds: []", "      provisionRoleNames: []", "      allowedDomains: []");
  }
  if (caps.includes("directory")) {
    lines.push("    directoryPolicy:", '      cron: "-"', "      targetDomainIds: []", "      allowDomainMembershipRevoke: false", "      allowGlobalAccountDelete: false");
  }
  lines.push("    settings: {}");
  return lines.join("\n");
}

function buildIdentityPluginGuidance(
  pluginId: string, inspected: InspectedJavaPluginPackage, provides: readonly string[], replacing: boolean, configuredInYaml: boolean, locale?: string,
): MarketPostInstallGuidance {
  const envVars = [...new Set(["ONTOMATO_IDENTITY_PLUGINS_CONFIG", ...inspected.exampleEnvVars])];
  const configSnippet = inspected.exampleConfigYaml?.trim()
    || defaultIdentityYamlSnippet(pluginId, provides.filter(item => IDENTITY_CAPABILITIES.has(item)));
  const settingsPath = marketText(locale, "identityPluginSettingsPath");
  const restartHint = marketText(locale, "identityPluginRestartHint");
  const keepExisting = replacing || configuredInYaml;
  return {
    message: marketText(locale, keepExisting ? "identityPluginUpgradedGuidance" : "identityPluginInstalledGuidance", { pluginId }),
    settingsPath,
    targets: [],
    restartService: "data-engine",
    restartHint,
    configFile: "backend_data/identity-plugins.yaml",
    configSnippet,
    envVars,
    steps: [
      marketText(locale, keepExisting ? "identityPluginStepReviewYaml" : "identityPluginStepRegisterYaml", { pluginId }),
      marketText(locale, "identityPluginStepEnvVars", { envVars: envVars.join(", ") }),
      restartHint,
      marketText(locale, "identityPluginStepVerify", { settingsPath }),
    ],
    verifyPath: "/super-admin?section=identity-plugins",
  };
}

function buildDataAdapterGuidance(
  pluginDir: string, providerTypes: readonly string[], replacing: boolean, locale?: string,
): MarketPostInstallGuidance {
  const types = providerTypes.join(", ");
  const settingsPath = marketText(locale, "dataAdapterSettingsPath");
  const restartHint = marketText(locale, "dataAdapterRestartHint");
  return {
    message: marketText(locale, replacing ? "dataAdapterUpgradedGuidance" : "dataAdapterInstalledGuidance", { pluginDir, types }),
    settingsPath,
    targets: [],
    restartService: "data-engine",
    restartHint,
    steps: [restartHint, marketText(locale, "dataAdapterStepConfigure", { types, settingsPath })],
    verifyPath: "/settings/system-config/data-adapters",
  };
}

function buildPluginUninstallGuidance(kind: JavaPluginMarketKind, pluginId: string, locale?: string): MarketPostInstallGuidance {
  const isIdentity = kind === "identity-plugin";
  const restartHint = marketText(locale, "javaPluginUninstallRestartHint");
  return {
    message: marketText(locale, "javaPluginUninstallGuidance", {
      kind: marketText(locale, isIdentity ? "kindIdentityPlugin" : "kindDataAdapter"),
      pluginId,
    }),
    settingsPath: marketText(locale, isIdentity ? "identityPluginSettingsPath" : "dataAdapterSettingsPath"),
    targets: [],
    restartService: "data-engine",
    restartHint,
    steps: [restartHint],
    verifyPath: isIdentity ? "/super-admin?section=identity-plugins" : "/settings/system-config/data-adapters",
  };
}

export function installedJavaPluginId(installation: Pick<MarketInstallation, "id" | "products">): string | undefined {
  const kind = marketKindOf(installation.id);
  const legacyProductKind = kind === "identity-plugin" ? "IDENTITY_PLUGIN" : "DATA_ADAPTER";
  const owned = installation.products.find(
    product => product.ownership === "installed" && (product.kind === kind || product.kind === legacyProductKind),
  );
  return owned?.id ?? installation.id.split(":")[2];
}

function createJavaPluginOwner(kind: JavaPluginMarketKind): MarketOwner {
  const isIdentity = kind === "identity-plugin";
  const paths = isIdentity ? JAVA_IDENTITY_PLUGIN_MARKET_PATHS : JAVA_DATA_ADAPTER_MARKET_PATHS;
  const idField = isIdentity ? "pluginId" : "pluginDir";
  const prefix = isIdentity ? "identity-plugin-market" : "data-adapter-market";
  const call = <T>(op: string, path: string, body: unknown, credentials: AssistantCredentials, parse: (raw: unknown) => T): Promise<T> =>
    postStorage(`${prefix}-${op}`, path, body, credentials).then(parse, err => mapJavaPluginError(err, credentials.locale));

  return {
    recording: "transactional",
    instanceIdFor: pack => diskPluginInstanceId(kind, deriveJavaPluginId(pack.manifest.id, kind), pack.manifest.id),

    async preflight({ actor, package: pack, previous }) {
      requireDeploymentScope(actor);
      const inspected = inspectForOwner(pack);
      const targetSlot = previous ? (installedJavaPluginId(previous) ?? inspected.pluginId) : inspected.pluginId;
      const metadata = {
        [idField]: targetSlot, marketId: pack.manifest.id, version: pack.manifest.version,
        checksum: pack.manifest.checksum, replacing: previous !== undefined,
        ...(!isIdentity && { provides: pack.manifest.provides }),
      };
      const locale = actor.credentials.locale;
      // Validate against the full save metadata (including manifestJson) during preflight so apply never hits a late Spring 413.
      assertJavaPluginMultipartWithinLimit(
        kind,
        { ...metadata, manifestJson: JSON.stringify(pack.manifest, null, 2) },
        pack.files,
        locale,
      );
      const form = buildPluginMultipart(kind, metadata, pack.files, locale);
      if (isIdentity) {
        const result = await call("preflight", paths.preflight, form, actor.credentials, raw => javaIdentityPluginPreflightResultSchema.parse(raw));
        return {
          prepared: { inspected, targetSlot, configuredInYaml: result.configuredInYaml } satisfies PreparedJavaPluginInstall,
          candidates: new Map(),
          issues: result.issues.map(item => toMarketIssue(item, locale)),
          impacts: result.impacts.map(item => toMarketIssue(item, locale)),
        };
      }
      const result = await call("preflight", paths.preflight, form, actor.credentials, raw => javaDataAdapterPreflightResultSchema.parse(raw));
      return {
        prepared: { inspected, targetSlot } satisfies PreparedJavaPluginInstall,
        candidates: new Map(),
        issues: result.issues.map(item => toMarketIssue(item, locale)),
        impacts: result.impacts.map(item => toMarketIssue(item, locale)),
      };
    },

    async installOrReplace({ actor, package: pack, previous, prepared }) {
      requireDeploymentScope(actor);
      const { inspected, targetSlot, configuredInYaml } = prepared as PreparedJavaPluginInstall;
      const metadata = {
        [idField]: targetSlot, marketId: pack.manifest.id, version: pack.manifest.version,
        checksum: pack.manifest.checksum, manifestJson: JSON.stringify(pack.manifest, null, 2),
        replacing: previous !== undefined, ...(!isIdentity && { provides: pack.manifest.provides }),
      };
      const locale = actor.credentials.locale;
      const form = buildPluginMultipart(kind, metadata, pack.files, locale);
      const replacing = previous !== undefined;
      const products = [{ kind, id: targetSlot, version: pack.manifest.version, ownership: "installed" as const }];
      if (isIdentity) {
        const saved = await call("save", paths.save, form, actor.credentials, raw => javaIdentitySaveResultSchema.parse(raw));
        return {
          products, grants: [], restartRequired: saved.restartRequired,
          guidance: buildIdentityPluginGuidance(targetSlot, inspected, pack.manifest.provides, replacing, configuredInYaml === true, locale),
        };
      }
      const saved = await call("save", paths.save, form, actor.credentials, raw => javaAdapterSaveResultSchema.parse(raw));
      return {
        products, grants: [], restartRequired: saved.restartRequired,
        guidance: buildDataAdapterGuidance(targetSlot, saved.providerTypes, replacing, locale),
      };
    },

    async preflightUninstall({ actor, installation }) {
      requireDeploymentScope(actor);
      const pluginId = installedJavaPluginId(installation) ?? installation.id;
      const schema = isIdentity ? javaIdentityPluginUninstallPreflightSchema : javaDataAdapterUninstallPreflightSchema;
      const parsed = await call("uninstall-preflight", paths.uninstallPreflight,
        { [idField]: pluginId, expectedMarketId: installation.id }, actor.credentials, raw => schema.parse(raw));
      const locale = actor.credentials.locale;
      return {
        issues: parsed.issues.map(item => toMarketIssue(item, locale)),
        impacts: parsed.impacts.map(item => toMarketIssue(item, locale)),
      };
    },

    async uninstall({ actor, installation }) {
      requireDeploymentScope(actor);
      const pluginId = installedJavaPluginId(installation) ?? installation.id;
      await call("delete", paths.delete,
        { [idField]: pluginId, expectedMarketId: installation.id }, actor.credentials, () => undefined);
      return { restartRequired: true, guidance: buildPluginUninstallGuidance(kind, pluginId, actor.credentials.locale) };
    },
  };
}

export const identityPluginMarketOwner: MarketOwner = createJavaPluginOwner("identity-plugin");
export const dataAdapterMarketOwner: MarketOwner = createJavaPluginOwner("data-adapter");

/** Synthesizes a MarketInstallation strictly from a valid on-disk `ontoplato-market.json` (no partial or invalid SemVer fallbacks). */
export function synthesizeDiskPluginInstallation(raw: JavaPluginRuntimeStatus): MarketInstallation | undefined {
  if (!raw.diskPresent || !raw.diskMarketId || !raw.diskVersion || !raw.diskPlatformRange
      || !raw.diskSourceLevel || !raw.diskChecksum) {
    return undefined;
  }
  const parsedVersion = semver.parse(raw.diskVersion);
  const canonicalVersion = parsedVersion
    ? parsedVersion.version + (parsedVersion.build.length ? `+${parsedVersion.build.join(".")}` : "")
    : undefined;
  if (!canonicalVersion || raw.diskVersion !== canonicalVersion || semver.validRange(raw.diskPlatformRange) === null) {
    return undefined;
  }
  return {
    instanceId: diskPluginInstanceId(raw.kind, raw.pluginId, raw.diskMarketId),
    id: raw.diskMarketId,
    ...(raw.diskTitle ? { title: raw.diskTitle } : {}),
    version: raw.diskVersion,
    platformRange: raw.diskPlatformRange,
    checksum: raw.diskChecksum,
    sourceLevel: raw.diskSourceLevel,
    scope: { kind: "deployment" },
    inputs: {},
    products: [{ kind: raw.kind, id: raw.pluginId, version: raw.diskVersion, ownership: "installed" }],
    grants: [],
  };
}

function toRuntimeFact(raw: JavaPluginRuntimeStatus, synthesized?: MarketInstallation): MarketPluginRuntimeFact {
  const marketId = synthesized?.id ?? raw.loadedMarketId ?? raw.diskMarketId ?? undefined;
  return {
    kind: raw.kind,
    pluginId: raw.pluginId,
    ...(synthesized && { instanceId: synthesized.instanceId }),
    ...(marketId && { marketId }),
    runtimeStatus: raw.runtimeStatus,
    ...(raw.nativeStatus && { nativeStatus: raw.nativeStatus }),
    ...(raw.loadedMarketId && { loadedMarketId: raw.loadedMarketId }),
    ...(raw.loadedVersion && { loadedVersion: raw.loadedVersion }),
    ...(raw.loadedChecksum && { loadedChecksum: raw.loadedChecksum }),
    ...(raw.jarName && { jarName: raw.jarName }),
    ...(raw.declaredApiVersion && { declaredApiVersion: raw.declaredApiVersion }),
    expectedApiVersion: raw.expectedApiVersion,
    ...(raw.failureReason && { failureReason: raw.failureReason }),
    ...(raw.capabilities && { capabilities: raw.capabilities }),
    ...(raw.adapterTypes && { adapterTypes: raw.adapterTypes }),
    pendingStatus: raw.pendingStatus,
    diskPresent: raw.diskPresent,
    ...(raw.diskMarketId && { diskMarketId: raw.diskMarketId }),
    ...(raw.diskVersion && { diskVersion: raw.diskVersion }),
    ...(raw.diskChecksum && { diskChecksum: raw.diskChecksum }),
    ...(raw.diskDeclaredApiVersion && { diskDeclaredApiVersion: raw.diskDeclaredApiVersion }),
    ...(raw.diskDeclaredApiVersions && { diskDeclaredApiVersions: raw.diskDeclaredApiVersions }),
    ...(raw.diskMissingApiVersionHeader !== undefined && raw.diskMissingApiVersionHeader !== null
      && { diskMissingApiVersionHeader: raw.diskMissingApiVersionHeader }),
    restartRequired: raw.restartRequired,
    restartService: "data-engine",
  };
}

/**
 * Reads live two-column runtime status from data-engine and synthesizes MarketInstallation entries
 * directly from on-disk `ontoplato-market.json` metadata (no mirrored DB rows required).
 */
export async function readJavaPluginDiskAndRuntime(
  credentials: AssistantCredentials,
  kind?: JavaPluginMarketKind,
): Promise<DiskJavaPluginsSnapshot> {
  try {
    const readIdentity = kind === undefined || kind === "identity-plugin";
    const readAdapter = kind === undefined || kind === "data-adapter";
    const [identityRaw, adapterRaw] = await Promise.all([
      readIdentity
        ? postStorage("identity-plugin-market-runtime", JAVA_IDENTITY_PLUGIN_MARKET_PATHS.runtime, {}, credentials)
        : Promise.resolve(undefined),
      readAdapter
        ? postStorage("data-adapter-market-runtime", JAVA_DATA_ADAPTER_MARKET_PATHS.runtime, {}, credentials)
        : Promise.resolve(undefined),
    ]);
    const rawPlugins: JavaPluginRuntimeStatus[] = [
      ...(identityRaw !== undefined ? javaIdentityPluginRuntimeReportSchema.parse(identityRaw).plugins : []),
      ...(adapterRaw !== undefined ? javaDataAdapterRuntimeReportSchema.parse(adapterRaw).plugins : []),
    ];
    const installations: MarketInstallation[] = [];
    const plugins: MarketPluginRuntimeFact[] = [];
    for (const raw of rawPlugins) {
      const synthesized = synthesizeDiskPluginInstallation(raw);
      if (synthesized) installations.push(synthesized);
      plugins.push(toRuntimeFact(raw, synthesized));
    }
    installations.sort((a, b) => a.id.localeCompare(b.id) || a.instanceId.localeCompare(b.instanceId));
    plugins.sort((a, b) => a.kind.localeCompare(b.kind) || a.pluginId.localeCompare(b.pluginId));
    return { installations, pluginRuntime: { readable: true, plugins } };
  } catch (error) {
    if (error instanceof HttpError && (error.status === 401 || error.status === 403)) throw error;
    const unavailableMessage = marketText(credentials.locale, "pluginRuntimeUnavailable");
    return { installations: [], pluginRuntime: { readable: false, error: unavailableMessage, plugins: [] } };
  }
}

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
  javaPluginAdoptableResponseSchema,
  javaPluginAdoptPreflightResultSchema,
  type JavaPluginAdoptableDirectory,
  type JavaPluginIssue,
  type JavaPluginRuntimeStatus,
} from "@ontomato/contracts/java-plugins";
import type {
  MarketAdoptableAsset,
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
import { fromJavaMarketInstallation, javaMarketInstallationSchema } from "./installation-store";
import { marketKindOf, MarketPackageError, type MarketPackage } from "./manifest";
import {
  inspectJavaPluginPackage,
  type InspectedJavaPluginPackage,
  type JavaPluginMarketKind,
} from "./java-plugin-package";
import type { MarketActor, MarketOwner } from "./owners";
import { marketText } from "./text";

const IDENTITY_CAPABILITIES = new Set(["password", "redirect", "directory"]);

const javaIdentitySaveResultSchema = z.object({
  installation: javaMarketInstallationSchema,
  runtime: z.unknown().optional(),
  restartRequired: z.boolean(),
});

const javaAdapterSaveResultSchema = z.object({
  installation: javaMarketInstallationSchema,
  runtime: z.unknown().optional(),
  providerTypes: z.array(z.string().min(1)),
  restartRequired: z.boolean(),
});

interface PreparedIdentityPluginInstall {
  inspected: InspectedJavaPluginPackage;
  configuredInYaml: boolean;
  configuredCapabilities: readonly string[];
}

interface PreparedDataAdapterInstall {
  inspected: InspectedJavaPluginPackage;
  providerTypes: readonly string[];
}

function toMarketIssue(issue: JavaPluginIssue): MarketIssue {
  return {
    code: issue.code,
    message: issue.message,
    ...(issue.reference ? { reference: issue.reference } : {}),
    ...(issue.resolution ? { resolution: issue.resolution } : {}),
  };
}

function requireDeploymentScope(actor: MarketActor): void {
  if (actor.scope.kind !== "deployment") {
    throw new HttpError(
      422,
      marketText(actor.credentials.locale, "deploymentOnlyScope"),
      "MARKET_SCOPE_UNSUPPORTED",
    );
  }
}

function buildPluginMultipart(metadata: unknown, files: ReadonlyMap<string, Uint8Array>): FormData {
  const form = new FormData();
  form.set("metadata", new Blob([JSON.stringify(metadata)], { type: "application/json" }), "metadata.json");
  for (const [filePath, bytes] of files) {
    form.append("files", new Blob([Buffer.from(bytes)]), filePath);
  }
  return form;
}

function mapJavaPluginError(error: unknown): never {
  if (error instanceof BackendResponseError) {
    let parsed: Record<string, unknown> | undefined;
    try {
      const candidate = error.detail ? JSON.parse(error.detail) : undefined;
      if (candidate && typeof candidate === "object" && !Array.isArray(candidate)) {
        parsed = candidate as Record<string, unknown>;
      }
    } catch {
      // Fall back to BackendResponseError message/code.
    }
    const code = typeof parsed?.code === "string" && parsed.code ? parsed.code : error.code ?? "JAVA_PLUGIN_ERROR";
    const message = typeof parsed?.message === "string" && parsed.message ? parsed.message : error.message;
    const details = parsed?.issues ? { issues: parsed.issues } : undefined;
    throw new HttpError(error.status, message, code, details);
  }
  throw error;
}

function inspectForOwner(pack: MarketPackage): InspectedJavaPluginPackage {
  try {
    return inspectJavaPluginPackage(pack, { checkApiCompatibility: true });
  } catch (error) {
    if (error instanceof MarketPackageError) {
      throw new HttpError(400, error.message, "MARKET_PACKAGE_INVALID");
    }
    throw error;
  }
}

function defaultIdentityYamlSnippet(pluginId: string, capabilities: readonly string[]): string {
  const caps = capabilities.length > 0 ? capabilities : ["redirect"];
  const lines = [
    "plugins:",
    `  - id: ${pluginId}`,
    "    enabled: true",
    "    order: 10",
    `    allowedCapabilities: [${caps.join(", ")}]`,
  ];
  if (caps.includes("password") || caps.includes("redirect")) {
    lines.push(
      "    authPolicy:",
      "      autoProvision: false",
      "      provisionDomainIds: []",
      "      provisionRoleNames: []",
      "      allowedDomains: []",
    );
  }
  if (caps.includes("directory")) {
    lines.push(
      "    directoryPolicy:",
      '      cron: "-"',
      "      targetDomainIds: []",
      "      allowDomainMembershipRevoke: false",
      "      allowGlobalAccountDelete: false",
    );
  }
  lines.push("    settings: {}");
  return lines.join("\n");
}

function buildIdentityPluginGuidance(
  inspected: InspectedJavaPluginPackage,
  provides: readonly string[],
  replacing: boolean,
  configuredInYaml: boolean,
  locale?: string,
): MarketPostInstallGuidance {
  const declaredCaps = provides.filter(item => IDENTITY_CAPABILITIES.has(item));
  const envVars = [...new Set(["ONTOMATO_IDENTITY_PLUGINS_CONFIG", ...inspected.exampleEnvVars])];
  const configSnippet = inspected.exampleConfigYaml?.trim()
    || defaultIdentityYamlSnippet(inspected.pluginId, declaredCaps);
  const settingsPath = marketText(locale, "identityPluginSettingsPath");
  const restartHint = marketText(locale, "identityPluginRestartHint");
  const message = replacing || configuredInYaml
    ? marketText(locale, "identityPluginUpgradedGuidance", { pluginId: inspected.pluginId })
    : marketText(locale, "identityPluginInstalledGuidance", { pluginId: inspected.pluginId });
  const steps = [
    replacing || configuredInYaml
      ? marketText(locale, "identityPluginStepReviewYaml", { pluginId: inspected.pluginId })
      : marketText(locale, "identityPluginStepRegisterYaml", { pluginId: inspected.pluginId }),
    marketText(locale, "identityPluginStepEnvVars", { envVars: envVars.join(", ") }),
    restartHint,
    marketText(locale, "identityPluginStepVerify", { settingsPath }),
  ];
  return {
    message,
    settingsPath,
    targets: [],
    restartService: "data-engine",
    restartHint,
    configFile: "backend_data/identity-plugins.yaml",
    configSnippet,
    envVars,
    steps,
    verifyPath: "/super-admin?section=identity-plugins",
  };
}

function buildDataAdapterGuidance(
  pluginDir: string,
  providerTypes: readonly string[],
  replacing: boolean,
  locale?: string,
): MarketPostInstallGuidance {
  const typesText = providerTypes.join(", ");
  const settingsPath = marketText(locale, "dataAdapterSettingsPath");
  const restartHint = marketText(locale, "dataAdapterRestartHint");
  const message = replacing
    ? marketText(locale, "dataAdapterUpgradedGuidance", { pluginDir, types: typesText })
    : marketText(locale, "dataAdapterInstalledGuidance", { pluginDir, types: typesText });
  const steps = [
    restartHint,
    marketText(locale, "dataAdapterStepConfigure", { types: typesText, settingsPath }),
  ];
  return {
    message,
    settingsPath,
    targets: [],
    restartService: "data-engine",
    restartHint,
    steps,
    verifyPath: "/settings/system-config/data-adapters",
  };
}

function buildPluginUninstallGuidance(
  kind: JavaPluginMarketKind,
  pluginId: string,
  locale?: string,
): MarketPostInstallGuidance {
  const isIdentity = kind === "identity-plugin";
  const settingsPath = marketText(locale, isIdentity ? "identityPluginSettingsPath" : "dataAdapterSettingsPath");
  const restartHint = marketText(locale, "dataAdapterRestartHint");
  const message = marketText(locale, "javaPluginUninstallGuidance", {
    kind: marketText(locale, isIdentity ? "kindIdentityPlugin" : "kindDataAdapter"),
    pluginId,
  });
  return {
    message,
    settingsPath,
    targets: [],
    restartService: "data-engine",
    restartHint,
    steps: [restartHint],
    verifyPath: isIdentity ? "/super-admin?section=identity-plugins" : "/settings/system-config/data-adapters",
  };
}

export function installedJavaPluginId(
  installation: Pick<MarketInstallation, "id" | "products">,
): string | undefined {
  const kind = marketKindOf(installation.id);
  const targetProductKind = kind === "identity-plugin" ? "IDENTITY_PLUGIN" : "DATA_ADAPTER";
  const owned = installation.products.find(
    product => product.ownership === "installed" && product.kind === targetProductKind,
  );
  return owned?.id ?? installation.id.split(":")[2];
}

export const identityPluginMarketOwner: MarketOwner = {
  recording: "transactional",

  async preflight(context) {
    const { actor, package: pack, previous } = context;
    requireDeploymentScope(actor);
    const inspected = inspectForOwner(pack);
    const form = buildPluginMultipart({
      pluginId: inspected.pluginId,
      marketId: pack.manifest.id,
      version: pack.manifest.version,
      checksum: pack.manifest.checksum,
      replacingInstanceId: previous?.instanceId ?? null,
    }, pack.files);
    const raw = await postStorage(
      "identity-plugin-market-preflight",
      JAVA_IDENTITY_PLUGIN_MARKET_PATHS.preflight,
      form,
      actor.credentials,
    ).catch(mapJavaPluginError);
    const result = javaIdentityPluginPreflightResultSchema.parse(raw);
    const prepared: PreparedIdentityPluginInstall = {
      inspected,
      configuredInYaml: result.configuredInYaml,
      configuredCapabilities: result.configuredCapabilities,
    };
    return {
      prepared,
      candidates: new Map(),
      issues: result.issues.map(toMarketIssue),
      impacts: result.impacts.map(toMarketIssue),
    };
  },

  async installOrReplace(command) {
    requireDeploymentScope(command.actor);
    const prepared = command.prepared as PreparedIdentityPluginInstall;
    const { scope: _scope, ...artifact } = command.installation;
    const manifestJson = JSON.stringify(command.package.manifest, null, 2);
    const form = buildPluginMultipart({
      pluginId: prepared.inspected.pluginId,
      manifestJson,
      replacing: command.previous !== undefined,
      artifact,
    }, command.package.files);
    const raw = await postStorage(
      "identity-plugin-market-save",
      JAVA_IDENTITY_PLUGIN_MARKET_PATHS.save,
      form,
      command.actor.credentials,
    ).catch(mapJavaPluginError);
    const saved = javaIdentitySaveResultSchema.parse(raw);
    const record = fromJavaMarketInstallation(saved.installation);
    return {
      products: record.products,
      grants: record.grants,
      restartRequired: saved.restartRequired,
      guidance: buildIdentityPluginGuidance(
        prepared.inspected,
        command.package.manifest.provides,
        command.previous !== undefined,
        prepared.configuredInYaml,
        command.actor.credentials.locale,
      ),
    };
  },

  async preflightUninstall({ actor, installation }) {
    requireDeploymentScope(actor);
    const raw = await postStorage(
      "identity-plugin-market-uninstall-preflight",
      JAVA_IDENTITY_PLUGIN_MARKET_PATHS.uninstallPreflight,
      { instanceId: installation.instanceId },
      actor.credentials,
    ).catch(mapJavaPluginError);
    const parsed = javaIdentityPluginUninstallPreflightSchema.parse(raw);
    return {
      issues: parsed.issues.map(toMarketIssue),
      impacts: parsed.impacts.map(toMarketIssue),
    };
  },

  async uninstall({ actor, installation }) {
    requireDeploymentScope(actor);
    const pluginId = installedJavaPluginId(installation) ?? installation.id;
    await postStorage(
      "identity-plugin-market-delete",
      JAVA_IDENTITY_PLUGIN_MARKET_PATHS.delete,
      { instanceId: installation.instanceId },
      actor.credentials,
    ).catch(mapJavaPluginError);
    return {
      restartRequired: true,
      guidance: buildPluginUninstallGuidance("identity-plugin", pluginId, actor.credentials.locale),
    };
  },
};

export const dataAdapterMarketOwner: MarketOwner = {
  recording: "transactional",

  async preflight(context) {
    const { actor, package: pack, previous } = context;
    requireDeploymentScope(actor);
    const inspected = inspectForOwner(pack);
    const form = buildPluginMultipart({
      pluginDir: inspected.pluginId,
      marketId: pack.manifest.id,
      version: pack.manifest.version,
      checksum: pack.manifest.checksum,
      provides: pack.manifest.provides,
      replacingInstanceId: previous?.instanceId ?? null,
    }, pack.files);
    const raw = await postStorage(
      "data-adapter-market-preflight",
      JAVA_DATA_ADAPTER_MARKET_PATHS.preflight,
      form,
      actor.credentials,
    ).catch(mapJavaPluginError);
    const result = javaDataAdapterPreflightResultSchema.parse(raw);
    const prepared: PreparedDataAdapterInstall = {
      inspected,
      providerTypes: result.providerTypes,
    };
    return {
      prepared,
      candidates: new Map(),
      issues: result.issues.map(toMarketIssue),
      impacts: result.impacts.map(toMarketIssue),
    };
  },

  async installOrReplace(command) {
    requireDeploymentScope(command.actor);
    const prepared = command.prepared as PreparedDataAdapterInstall;
    const { scope: _scope, ...artifact } = command.installation;
    const manifestJson = JSON.stringify(command.package.manifest, null, 2);
    const form = buildPluginMultipart({
      pluginDir: prepared.inspected.pluginId,
      manifestJson,
      provides: command.package.manifest.provides,
      replacing: command.previous !== undefined,
      artifact,
    }, command.package.files);
    const raw = await postStorage(
      "data-adapter-market-save",
      JAVA_DATA_ADAPTER_MARKET_PATHS.save,
      form,
      command.actor.credentials,
    ).catch(mapJavaPluginError);
    const saved = javaAdapterSaveResultSchema.parse(raw);
    const record = fromJavaMarketInstallation(saved.installation);
    return {
      products: record.products,
      grants: record.grants,
      restartRequired: saved.restartRequired,
      guidance: buildDataAdapterGuidance(
        prepared.inspected.pluginId,
        saved.providerTypes,
        command.previous !== undefined,
        command.actor.credentials.locale,
      ),
    };
  },

  async preflightUninstall({ actor, installation }) {
    requireDeploymentScope(actor);
    const raw = await postStorage(
      "data-adapter-market-uninstall-preflight",
      JAVA_DATA_ADAPTER_MARKET_PATHS.uninstallPreflight,
      { instanceId: installation.instanceId },
      actor.credentials,
    ).catch(mapJavaPluginError);
    const parsed = javaDataAdapterUninstallPreflightSchema.parse(raw);
    return {
      issues: parsed.issues.map(toMarketIssue),
      impacts: parsed.impacts.map(toMarketIssue),
    };
  },

  async uninstall({ actor, installation }) {
    requireDeploymentScope(actor);
    const pluginId = installedJavaPluginId(installation) ?? installation.id;
    await postStorage(
      "data-adapter-market-delete",
      JAVA_DATA_ADAPTER_MARKET_PATHS.delete,
      { instanceId: installation.instanceId },
      actor.credentials,
    ).catch(mapJavaPluginError);
    return {
      restartRequired: true,
      guidance: buildPluginUninstallGuidance("data-adapter", pluginId, actor.credentials.locale),
    };
  },
};

function toRuntimeFact(
  raw: JavaPluginRuntimeStatus,
  matched?: MarketInstallation,
): MarketPluginRuntimeFact {
  return {
    kind: raw.kind,
    pluginId: raw.pluginId,
    ...(matched && { instanceId: matched.instanceId, marketId: matched.id }),
    ...(!matched && raw.loadedMarketId && { marketId: raw.loadedMarketId }),
    ...(!matched && !raw.loadedMarketId && raw.diskMarketId && { marketId: raw.diskMarketId }),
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
    restartRequired: raw.restartRequired,
  };
}

function isAuthError(error: unknown): boolean {
  return error instanceof HttpError && (error.status === 401 || error.status === 403);
}

/**
 * Reads live two-column runtime and pending-restart facts from Java's identity plugin
 * and data adapter owners. Never reads runtime status from persisted installation rows;
 * reports {@code readable: false} honestly if data-engine runtime endpoints cannot be reached.
 */
export async function readJavaPluginRuntimes(
  credentials: AssistantCredentials,
  installations: readonly MarketInstallation[],
): Promise<MarketPluginRuntimeReport> {
  const pluginInstallations = installations.filter(item => {
    const kind = marketKindOf(item.id);
    return kind === "identity-plugin" || kind === "data-adapter";
  });
  const installationByKey = new Map<string, MarketInstallation>();
  for (const installation of pluginInstallations) {
    const kind = marketKindOf(installation.id);
    const pluginId = installedJavaPluginId(installation);
    if (pluginId) {
      installationByKey.set(`${kind}:${pluginId}`, installation);
    }
  }

  try {
    const [identityRaw, adapterRaw] = await Promise.all([
      postStorage("identity-plugin-market-runtime", JAVA_IDENTITY_PLUGIN_MARKET_PATHS.runtime, {}, credentials),
      postStorage("data-adapter-market-runtime", JAVA_DATA_ADAPTER_MARKET_PATHS.runtime, {}, credentials),
    ]);
    const identityReport = javaIdentityPluginRuntimeReportSchema.parse(identityRaw);
    const adapterReport = javaDataAdapterRuntimeReportSchema.parse(adapterRaw);

    const seenKeys = new Set<string>();
    const plugins: MarketPluginRuntimeFact[] = [];
    for (const raw of [...identityReport.plugins, ...adapterReport.plugins]) {
      const key = `${raw.kind}:${raw.pluginId}`;
      seenKeys.add(key);
      plugins.push(toRuntimeFact(raw, installationByKey.get(key)));
    }
    // Ensure any managed Java plugin installation whose directory disappeared before startup still gets a clear fact.
    for (const [key, installation] of installationByKey) {
      if (seenKeys.has(key)) continue;
      const kind = marketKindOf(installation.id) as JavaPluginMarketKind;
      const pluginId = installedJavaPluginId(installation)!;
      plugins.push({
        kind,
        pluginId,
        instanceId: installation.instanceId,
        marketId: installation.id,
        runtimeStatus: "not_found",
        pendingStatus: "active",
        diskPresent: false,
        restartRequired: false,
      });
    }
    plugins.sort((left, right) =>
      left.kind.localeCompare(right.kind) || left.pluginId.localeCompare(right.pluginId),
    );
    return { readable: true, plugins };
  } catch (error) {
    if (isAuthError(error)) throw error;
    const unavailableMessage = marketText(credentials.locale, "pluginRuntimeUnavailable");
    const plugins: MarketPluginRuntimeFact[] = pluginInstallations.map(installation => {
      const kind = marketKindOf(installation.id) as JavaPluginMarketKind;
      return {
        kind,
        pluginId: installedJavaPluginId(installation) ?? installation.id,
        instanceId: installation.instanceId,
        marketId: installation.id,
        runtimeStatus: "unavailable",
        pendingStatus: null,
        restartRequired: false,
        failureReason: unavailableMessage,
      };
    });
    return {
      readable: false,
      error: unavailableMessage,
      plugins,
    };
  }
}

function toAdoptableAsset(kind: JavaPluginMarketKind, raw: JavaPluginAdoptableDirectory): MarketAdoptableAsset {
  return {
    kind,
    assetId: raw.assetId,
    label: raw.label,
    ...(raw.version ? { version: raw.version } : {}),
    ...(raw.digest ? { digest: raw.digest } : {}),
    ...(raw.members && raw.members.length > 0 ? { members: raw.members } : {}),
    ...(raw.marketId ? { marketId: raw.marketId } : {}),
    ...(raw.jarName ? { jarName: raw.jarName } : {}),
    ...(raw.declaredApiVersion ? { declaredApiVersion: raw.declaredApiVersion } : {}),
    expectedApiVersion: raw.expectedApiVersion,
    spiCompatible: raw.spiCompatible,
  };
}

export async function listAdoptableJavaPlugins(
  credentials: AssistantCredentials,
  kindFilter?: JavaPluginMarketKind,
): Promise<MarketAdoptableAsset[]> {
  const assets: MarketAdoptableAsset[] = [];
  const wantIdentity = !kindFilter || kindFilter === "identity-plugin";
  const wantAdapter = !kindFilter || kindFilter === "data-adapter";
  const [identityRaw, adapterRaw] = await Promise.all([
    wantIdentity
      ? postStorage("identity-plugin-market-adoptable", JAVA_IDENTITY_PLUGIN_MARKET_PATHS.adoptable, {}, credentials)
        .catch(mapJavaPluginError)
      : Promise.resolve(null),
    wantAdapter
      ? postStorage("data-adapter-market-adoptable", JAVA_DATA_ADAPTER_MARKET_PATHS.adoptable, {}, credentials)
        .catch(mapJavaPluginError)
      : Promise.resolve(null),
  ]);
  if (identityRaw !== null) {
    for (const item of javaPluginAdoptableResponseSchema.parse(identityRaw).assets) {
      assets.push(toAdoptableAsset("identity-plugin", item));
    }
  }
  if (adapterRaw !== null) {
    for (const item of javaPluginAdoptableResponseSchema.parse(adapterRaw).assets) {
      assets.push(toAdoptableAsset("data-adapter", item));
    }
  }
  return assets;
}

export async function preflightAdoptJavaPlugin(
  actor: MarketActor,
  kind: JavaPluginMarketKind,
  assetId: string,
  pack: MarketPackage,
): Promise<{
  asset: MarketAdoptableAsset;
  issues: MarketIssue[];
  impacts: MarketIssue[];
  liveChecksum?: string;
}> {
  requireDeploymentScope(actor);
  const locale = actor.credentials.locale;
  const issues: MarketIssue[] = [];
  if (pack.manifest.kind !== kind) {
    issues.push({
      code: "MARKET_ADOPT_KIND_MISMATCH",
      message: marketText(locale, "adoptKindMismatch", {
        actual: pack.manifest.kind,
        expected: kind,
      }),
      reference: pack.manifest.id,
    });
  } else {
    inspectForOwner(pack);
  }
  const path = kind === "identity-plugin"
    ? JAVA_IDENTITY_PLUGIN_MARKET_PATHS.adoptPreflight
    : JAVA_DATA_ADAPTER_MARKET_PATHS.adoptPreflight;
  const body = kind === "identity-plugin"
    ? {
        assetId,
        marketId: pack.manifest.id,
        version: pack.manifest.version,
        checksum: pack.manifest.checksum,
      }
    : {
        assetId,
        marketId: pack.manifest.id,
        version: pack.manifest.version,
        checksum: pack.manifest.checksum,
        provides: pack.manifest.provides,
      };
  const raw = await postStorage(`${kind}-market-adopt-preflight`, path, body, actor.credentials)
    .catch(mapJavaPluginError);
  const parsed = javaPluginAdoptPreflightResultSchema.parse(raw);
  const asset = toAdoptableAsset(kind, parsed.asset);
  const javaIssues = parsed.issues.map(toMarketIssue);
  const combinedIssues = issues.length > 0 ? issues : javaIssues;
  return {
    asset,
    issues: combinedIssues,
    impacts: combinedIssues.length === 0 ? parsed.impacts.map(toMarketIssue) : [],
    liveChecksum: parsed.asset.digest ?? undefined,
  };
}

export async function commitAdoptJavaPlugin(
  actor: MarketActor,
  kind: JavaPluginMarketKind,
  assetId: string,
  expectedChecksum: string,
  pack: MarketPackage,
  artifact: Record<string, unknown>,
): Promise<MarketInstallation> {
  requireDeploymentScope(actor);
  const path = kind === "identity-plugin"
    ? JAVA_IDENTITY_PLUGIN_MARKET_PATHS.adopt
    : JAVA_DATA_ADAPTER_MARKET_PATHS.adopt;
  const body = kind === "identity-plugin"
    ? { assetId, expectedChecksum, artifact }
    : { assetId, expectedChecksum, provides: pack.manifest.provides, artifact };
  const raw = await postStorage(`${kind}-market-adopt`, path, body, actor.credentials)
    .catch(mapJavaPluginError);
  return fromJavaMarketInstallation(javaMarketInstallationSchema.parse(raw));
}

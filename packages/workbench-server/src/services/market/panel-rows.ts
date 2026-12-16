import {
  encodeMarketCatalogRef, type MarketAccess, type MarketInstallation, type MarketIssue, type MarketKind,
  type MarketPlatformUpgradePreflightResponse, type MarketSourceState, type MarketUpgradeCandidate,
  type MarketUpgradeUnconfirmedFact, type MarketUpgradeVerdict,
} from "@ontomato/contracts/market";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import { APPLICATION, APPLICATION_PANEL_USE, PRODUCT_PANEL, PRODUCT_PROJECTION } from "@ontomato/contracts/platform-object-types";
import { resolveLocale } from "../../i18n";
import type { ProductOwner } from "../product-governance/service-authentication";
import type { PanelFieldTone, PanelRecord } from "@ontomato/contracts/panel-projection";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { installedApplicationId } from "../app-builder/market-owner";
import { applicationCatalogueClient } from "../product-panels/application-catalogue";
import { readCurrentPanel, readCurrentProjectionRecords } from "../product-panels/current";
import { resolveObjectTypeLabel } from "../product-panels/asset-graph";
import type { MarketCatalogEntryHeader, MarketCatalogItemSummary, MarketCatalogReleaseSummary } from "./catalog";
import { marketText } from "./text";
import { marketKindOf, type MarketSource } from "./manifest";

export const marketReadRefusal = { reason: "Market inventory requires market.read" };

function absentProduct(error: unknown): undefined {
  if (error instanceof HttpError && (error.status === 403 || error.status === 404)) return undefined;
  throw error;
}

const productTypes: Readonly<Record<string, string>> = {
  APPLICATION, ENTRY: APPLICATION_PANEL_USE, PANEL: PRODUCT_PANEL, PROJECTION: PRODUCT_PROJECTION,
};

export async function marketInventoryRows(access: MarketAccess, owner: ProductOwner, credentials: AssistantCredentials): Promise<PanelRecord[]> {
  if (!access.canRead) throw new HttpError(403, marketReadRefusal.reason, "MANAGEMENT_FORBIDDEN");
  const installations = access.installations!;
  const products = installations.flatMap(installation => installation.products);
  const ids = (kind: string) => [...new Set(products.filter(product => product.kind === kind).map(product => product.id))];
  const applications = applicationCatalogueClient(credentials);
  const [apps, panels, projections] = await Promise.all([
    Promise.all(ids("APPLICATION").map(async id => [id, await applications.record(id).catch(absentProduct)] as const)),
    Promise.all(ids("PANEL").map(async id => [id, await readCurrentPanel(owner, credentials, id).catch(absentProduct)] as const)),
    readCurrentProjectionRecords(owner, credentials, ids("PROJECTION")),
  ]);
  const locale = resolveLocale(credentials.locale);
  const applicationRecords = new Map(apps);
  const names = new Map<string, string>();
  for (const [id, app] of apps) {
    if (!app) continue;
    const label = localizedApplicationText(app.names, locale);
    if (label) names.set(`APPLICATION:${id}`, label);
    for (const entry of app.panelUses) {
      const label = localizedApplicationText(entry.names, locale);
      if (label) names.set(`ENTRY:${entry.id}`, label);
    }
  }
  for (const [id, panel] of panels) {
    if (panel?.name) names.set(`PANEL:${id}`, panel.name);
  }
  for (const [id, result] of projections) {
    if (!result.ok) absentProduct(result.error);
    else if (result.projection.name) names.set(`PROJECTION:${id}`, result.projection.name);
  }
  return installations.map(installation => {
    const appId = installedApplicationId(installation.products);
    const canMaintain = appId !== undefined && access.canChange && applicationRecords.get(appId)?.canMaintain === true;
    return inventoryRow(installation, access.canChange, names, locale, appId, canMaintain);
  });
}

export async function canMaintainApplication(id: string, credentials: AssistantCredentials): Promise<boolean> {
  const app = await applicationCatalogueClient(credentials).record(id).catch(absentProduct);
  return app?.canMaintain === true;
}

export function inventoryRow(installation: MarketInstallation, canChange: boolean, names: ReadonlyMap<string, string>,
  locale: string, appId?: string, canMaintain = false): PanelRecord {
  const { instanceId, id, version, platformRange, sourceLevel, acquisition, products } = installation;
  const title = installation.title ?? (appId && names.get(`APPLICATION:${appId}`)) ?? id;
  return {
    primaryKey: instanceId, label: `${title} · ${version}`,
    fields: {
      id, title, version, platformRange, sourceLevel, acquisition, kind: marketKindOf(id),
      products: products.map(product => {
        const type = resolveObjectTypeLabel(productTypes[product.kind], locale) ?? marketText(locale, "product");
        return [type, names.get(`${product.kind}:${product.id}`), product.version].filter(Boolean).join(" · ");
      }),
      canChange, canMaintain, ...(appId && { appId }),
    },
    valueLabels: { sourceLevel: marketText(locale, sourceLevel), acquisition: marketText(locale, acquisition) },
  };
}

export function marketUsageRows(issues: readonly MarketIssue[], impacts: readonly MarketIssue[] = []): PanelRecord[] {
  return [...issues, ...impacts].map(({ message, reference, resolution, entry }, index) => ({
    primaryKey: String(index), label: reference ?? message,
    fields: {
      usePoint: reference ?? message,
      problem: message,
      blocking: index < issues.length,
      ...(resolution && { resolution }),
      ...(entry && { location: { kind: "reference", ...entry, label: reference ?? entry.primaryKey } }),
    },
  }));
}

const kindLabelKeys: Readonly<Record<MarketKind, string>> = {
  application: "kindApplication",
  "component-package": "kindComponentPackage",
  skill: "kindSkill",
  "identity-plugin": "kindIdentityPlugin",
  "data-adapter": "kindDataAdapter",
  "execution-engine-adapter": "kindExecutionEngineAdapter",
};

export function marketKindLabel(kind: MarketKind, locale?: string): string {
  return marketText(locale, kindLabelKeys[kind]);
}

function sourceStatusLabel(status: MarketSourceState["status"], locale?: string): string {
  if (status === "available") return marketText(locale, "sourceAvailable");
  if (status === "empty") return marketText(locale, "sourceEmpty");
  return marketText(locale, "sourceUnavailable");
}

export function marketSourceStatusRecord(state: MarketSourceState, locale?: string): PanelRecord {
  const sourceLabel = marketText(locale, state.source === "public" ? "publicSource" : "privateSource");
  const statusTone: PanelFieldTone = state.status === "available" ? "success"
    : state.status === "empty" ? "info" : "danger";
  const message = state.status === "unavailable"
    ? state.reason
    : state.status === "empty" ? marketText(locale, "sourceEmptyMessage") : undefined;
  return {
    primaryKey: state.source,
    label: sourceLabel,
    fields: {
      source: state.source,
      status: state.status,
      entryCount: state.entryCount,
      tone: statusTone,
      ...(state.reasonCode && { reasonCode: state.reasonCode }),
      ...(state.reason && { reason: state.reason }),
      ...(message && { message }),
    },
    tones: {
      status: statusTone,
      ...(message && { message: statusTone }),
    },
    valueLabels: {
      source: marketText(locale, state.source),
      status: sourceStatusLabel(state.status, locale),
    },
    outputs: {
      configured: state.configured,
      status: state.status,
      entryCount: state.entryCount,
    },
  };
}

export function marketCatalogRows(
  items: readonly MarketCatalogItemSummary[],
  canChange: boolean,
  locale?: string,
): PanelRecord[] {
  return items.map(item => {
    const compatibilityTone: PanelFieldTone | undefined = item.compatible === null ? undefined
      : item.compatible ? "success" : "warning";
    const statusValue = item.archived ? "archived" : "active";
    return {
      primaryKey: encodeMarketCatalogRef(item.source, item.id),
      label: item.title,
      fields: {
        source: item.source,
        id: item.id,
        kind: item.kind,
        title: item.title,
        description: item.description,
        version: item.version,
        platformRange: item.platformRange,
        maintainer: item.maintainer.name,
        maintainerContact: item.maintainer.contact,
        provides: [...item.provides],
        archived: item.archived,
        hasArchivedVersions: item.hasArchivedVersions,
        versionCount: item.versionCount,
        status: statusValue,
        ...(item.compatible !== null && { compatible: item.compatible }),
        installSupported: item.installSupported,
        ...(item.installUnavailableReason && { installUnavailableReason: item.installUnavailableReason }),
        canChange,
      },
      tones: {
        source: item.source === "private" ? "warning" : "info",
        status: item.archived ? "warning" : "success",
        ...(compatibilityTone && { compatible: compatibilityTone }),
      },
      valueLabels: {
        source: marketText(locale, item.source),
        kind: marketKindLabel(item.kind, locale),
        status: marketText(locale, statusValue),
        ...(item.compatible !== null && {
          compatible: marketText(locale, item.compatible ? "compatible" : "incompatible"),
        }),
      },
    };
  });
}

export function marketCatalogEntryRecord(detail: {
  source: MarketSource;
  entry: MarketCatalogEntryHeader;
  release: MarketCatalogReleaseSummary;
  hasArchivedVersions: boolean;
  compatible: boolean | null;
  installSupported: boolean;
  installUnavailableReason?: string;
  canChange: boolean;
}, locale?: string): PanelRecord {
  const { source, entry, release, hasArchivedVersions, compatible, installSupported, installUnavailableReason, canChange } = detail;
  const statusValue = release.archived ? "archived" : installSupported ? "active" : "bundleOnly";
  const statusTone: PanelFieldTone = release.archived ? "warning" : installSupported ? "success" : "info";
  const dependencies = release.inputs
    .filter((input): input is Extract<MarketCatalogReleaseSummary["inputs"][number], { type: "package" }> => input.type === "package")
    .map(input => `${input.id} (${input.versionRange}, ${marketText(locale, input.required ? "required" : "optional")})`);
  const siteInputs = release.inputs
    .filter((input): input is Extract<MarketCatalogReleaseSummary["inputs"][number], { type: "site" }> => input.type === "site")
    .map(input => `${input.title} (${input.inputType}, ${marketText(locale, input.required ? "required" : "optional")})`);
  return {
    primaryKey: encodeMarketCatalogRef(source, entry.id),
    label: `${release.title} · ${release.version}`,
    fields: {
      source,
      id: entry.id,
      kind: entry.kind,
      title: release.title,
      description: release.description,
      version: release.version,
      platformRange: release.platformRange,
      maintainer: entry.maintainer.name,
      maintainerContact: entry.maintainer.contact,
      provides: [...release.provides],
      dependencies,
      siteInputs,
      archived: release.archived,
      hasArchivedVersions,
      status: statusValue,
      ...(compatible !== null && { compatible }),
      installSupported,
      ...(installUnavailableReason && { installUnavailableReason }),
      canChange,
    },
    tones: {
      source: source === "private" ? "warning" : "info",
      status: statusTone,
      ...(compatible !== null && { compatible: compatible ? "success" : "warning" }),
    },
    valueLabels: {
      source: marketText(locale, source),
      kind: marketKindLabel(entry.kind, locale),
      status: marketText(locale, statusValue),
      ...(compatible !== null && {
        compatible: marketText(locale, compatible ? "compatible" : "incompatible"),
      }),
    },
    outputs: {
      source,
      packageId: entry.id,
      kind: entry.kind,
      version: release.version,
      installSupported,
      ...(installUnavailableReason && { installUnavailableReason }),
      canChange,
      hasArchivedVersions,
      archived: release.archived,
    },
  };
}

export function marketCatalogVersionRows(data: {
  source: MarketSource;
  entry: MarketCatalogEntryHeader;
  installSupported: boolean;
  versions: ReadonlyArray<MarketCatalogReleaseSummary & { compatible: boolean | null }>;
}, locale?: string): PanelRecord[] {
  return data.versions.map(release => {
    const statusValue = release.archived ? "archived" : "active";
    return {
      primaryKey: release.version,
      label: release.version,
      fields: {
        source: data.source,
        id: data.entry.id,
        kind: data.entry.kind,
        version: release.version,
        title: release.title,
        description: release.description,
        platformRange: release.platformRange,
        provides: [...release.provides],
        archived: release.archived,
        status: statusValue,
        ...(release.compatible !== null && { compatible: release.compatible }),
        installSupported: data.installSupported,
      },
      tones: {
        status: release.archived ? "warning" : "success",
        ...(release.compatible !== null && { compatible: release.compatible ? "success" : "warning" }),
      },
      valueLabels: {
        source: marketText(locale, data.source),
        status: marketText(locale, statusValue),
        ...(release.compatible !== null && {
          compatible: marketText(locale, release.compatible ? "compatible" : "incompatible"),
        }),
      },
    };
  });
}

const verdictLabelKeys: Readonly<Record<MarketUpgradeVerdict, string>> = {
  compatible: "upgradeVerdictCompatible",
  platform_incompatible: "upgradeVerdictPlatformIncompatible",
  dependency_mismatch: "upgradeVerdictDependencyMismatch",
  input_mapping_required: "upgradeVerdictInputMappingRequired",
  candidate_unconfirmed: "upgradeVerdictCandidateUnconfirmed",
  builtin_absorbed: "upgradeVerdictBuiltinAbsorbed",
};

const verdictTones: Readonly<Record<MarketUpgradeVerdict, PanelFieldTone>> = {
  compatible: "success",
  builtin_absorbed: "info",
  candidate_unconfirmed: "warning",
  input_mapping_required: "warning",
  platform_incompatible: "danger",
  dependency_mismatch: "danger",
};

const unconfirmedFactLabelKeys: Readonly<Record<MarketUpgradeUnconfirmedFact, string>> = {
  original_declaration: "upgradeFactOriginalDeclaration",
  range_only_candidate: "upgradeFactRangeOnlyCandidate",
  target_sdk: "upgradeFactTargetSdk",
  owner_sdk: "upgradeFactOwnerSdk",
  owner_spi: "upgradeFactOwnerSpi",
  owner_engine: "upgradeFactOwnerEngine",
  runtime_facts: "upgradeFactRuntimeFacts",
  source_unavailable: "upgradeFactSourceUnavailable",
};

function formatUpgradeCandidate(candidate: MarketUpgradeCandidate, locale?: string): string {
  const sourceLabel = candidate.source === "file"
    ? marketText(locale, "upgradeCandidateFile")
    : marketText(locale, candidate.source);
  const matchLabel = marketText(
    locale,
    candidate.matchLevel === "artifact_checked" ? "upgradeCandidateArtifactChecked" : "upgradeCandidateRangeOnly",
  );
  const extras: string[] = [matchLabel];
  if (candidate.requiredDependencies.length > 0) {
    extras.push(`+${candidate.requiredDependencies.map(dep => `${dep.source}:${dep.id}@${dep.version}`).join(", ")}`);
  }
  if (candidate.unmappedInputs.length > 0) {
    extras.push(`inputs:${candidate.unmappedInputs.join(",")}`);
  }
  return `${sourceLabel}: ${candidate.id}@${candidate.version} (${extras.join("; ")})`;
}

export async function marketUpgradePreflightRows(
  report: MarketPlatformUpgradePreflightResponse,
  installations: readonly MarketInstallation[],
  credentials: AssistantCredentials,
): Promise<PanelRecord[]> {
  const locale = resolveLocale(credentials.locale);
  const installationById = new Map(installations.map(item => [item.instanceId, item]));
  const openableApps = new Map<string, string>();
  if (report.callerScope.kind === "domain") {
    const callerDomainId = report.callerScope.domainId;
    const applications = applicationCatalogueClient(credentials);
    const appIds = [...new Set(installations.flatMap(item => {
      if (item.scope.kind !== "domain" || item.scope.domainId !== callerDomainId) return [];
      const appId = installedApplicationId(item.products);
      return appId ? [appId] : [];
    }))];
    await Promise.all(appIds.map(async appId => {
      const record = await applications.record(appId).catch(absentProduct);
      if (record) openableApps.set(appId, localizedApplicationText(record.names, locale) ?? appId);
    }));
  }

  return report.rows.map(row => {
    const scopeValue = row.scope.kind === "deployment" ? "deployment" : row.scope.domainId;
    const scopeLabel = row.scope.kind === "deployment"
      ? marketText(locale, "upgradeScopeDeployment")
      : marketText(locale, "upgradeScopeDomain", { domainId: row.scope.domainId });
    const installation = installationById.get(row.instanceId);
    const appId = installation && row.scope.kind === "domain" && report.callerScope.kind === "domain"
      && row.scope.domainId === report.callerScope.domainId
      ? installedApplicationId(installation.products)
      : undefined;
    const appLabel = appId ? openableApps.get(appId) : undefined;
    const formattedCandidates = row.candidates.map(candidate => formatUpgradeCandidate(candidate, locale));
    const formattedUnconfirmed = row.unconfirmedFacts.map(fact => marketText(locale, unconfirmedFactLabelKeys[fact]));
    return {
      primaryKey: row.instanceId,
      label: `${row.title} · ${row.installedVersion}`,
      fields: {
        scope: scopeValue,
        scopeKind: row.scope.kind,
        ...(row.scope.kind === "domain" && { domainId: row.scope.domainId }),
        instanceId: row.instanceId,
        id: row.id,
        kind: row.kind,
        title: row.title,
        installedVersion: row.installedVersion,
        platformRange: row.platformRange,
        currentVersion: report.currentVersion,
        targetRelease: report.targetRelease,
        targetVersion: row.targetVersion,
        verdict: row.verdict,
        reason: row.reason,
        candidates: formattedCandidates,
        ...(formattedUnconfirmed.length > 0 && { unconfirmedFacts: formattedUnconfirmed }),
        ...(row.unmappedInputs && row.unmappedInputs.length > 0 && { unmappedInputs: [...row.unmappedInputs] }),
        ...(row.handoff && {
          builtinId: row.handoff.builtinId,
          handoffGuidance: row.handoff.guidance,
          handoffChecklist: [...row.handoff.checklist],
        }),
        ...(appId && appLabel && {
          location: { kind: "reference" as const, className: APPLICATION, primaryKey: appId, label: appLabel },
        }),
      },
      tones: {
        verdict: verdictTones[row.verdict],
      },
      valueLabels: {
        scope: scopeLabel,
        kind: marketKindLabel(row.kind, locale),
        verdict: marketText(locale, verdictLabelKeys[row.verdict]),
      },
    };
  });
}

import {
  encodeMarketCatalogRef, type MarketAccess, type MarketAdoptableAsset, type MarketInstallation, type MarketKind,
  type MarketUninstallPreflight,
} from "@ontomato/contracts/market";
import { parseComponentPackageRef } from "@ontomato/contracts/component-reference";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import {
  APPLICATION, APPLICATION_PANEL_USE, PRODUCT_PANEL, PRODUCT_PROJECTION, SDK_COMPONENT, SKILL,
} from "@ontomato/contracts/platform-object-types";
import { resolveLocale } from "../../i18n";
import type { ProductOwner } from "../product-governance/service-authentication";
import type { PanelFieldTone, PanelRecord, PanelRecordQuery } from "@ontomato/contracts/panel-projection";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { installedApplicationId } from "../app-builder/market-owner";
import { applicationCatalogueClient } from "../product-panels/application-catalogue";
import { readCurrentPanel, readCurrentProjectionRecords } from "../product-panels/current";
import { resolveObjectTypeLabel } from "../product-panels/asset-graph";
import { readSkillView } from "../skills/view";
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
  COMPONENT: SDK_COMPONENT, SKILL,
};

function formatProductLabel(
  product: MarketInstallation["products"][number],
  names: ReadonlyMap<string, string>,
  locale: string,
): string {
  const isComponentPackage = product.kind === "PLATFORM_COMPONENT_PACKAGE"
    || product.kind === "DOMAIN_COMPONENT_PACKAGE"
    || product.kind === "COMPONENT_PACKAGE";
  const type = isComponentPackage
    ? marketText(locale, "kindComponentPackage")
    : product.kind === "IDENTITY_PLUGIN"
      ? marketText(locale, "kindIdentityPlugin")
      : product.kind === "DATA_ADAPTER" || product.kind === "DATA_ADAPTER_TYPE"
        ? marketText(locale, "kindDataAdapter")
        : resolveObjectTypeLabel(productTypes[product.kind], locale) ?? marketText(locale, "product");
  const fallbackName = isComponentPackage
    ? product.sourceId ?? parseComponentPackageRef(product.id).name
    : product.kind === "COMPONENT" || product.kind === "SKILL"
      || product.kind === "IDENTITY_PLUGIN" || product.kind === "DATA_ADAPTER" || product.kind === "DATA_ADAPTER_TYPE"
      ? product.sourceId ?? product.id
      : undefined;
  return [type, names.get(`${product.kind}:${product.id}`) ?? fallbackName, product.version].filter(Boolean).join(" · ");
}

function formatInstallationInputsSummary(inputs: MarketInstallation["inputs"]): string {
  return Object.entries(inputs)
    .map(([key, target]) => `${key}: ${target.objectType ? `${target.objectType}.${target.id}` : target.id}`)
    .join(", ");
}

export async function resolveInstalledProductNames(
  installations: readonly MarketInstallation[],
  owner: ProductOwner,
  credentials: AssistantCredentials,
): Promise<{
  names: Map<string, string>;
  applicationRecords: Map<string, Awaited<ReturnType<ReturnType<typeof applicationCatalogueClient>["record"]>> | undefined>;
}> {
  const products = installations.flatMap(installation => installation.products);
  const ids = (kind: string) => [...new Set(products.filter(product => product.kind === kind).map(product => product.id))];
  const applications = applicationCatalogueClient(credentials);
  const skillIds = ids("SKILL");
  const [apps, panels, projections, skillView] = await Promise.all([
    Promise.all(ids("APPLICATION").map(async id => [id, await applications.record(id).catch(absentProduct)] as const)),
    Promise.all(ids("PANEL").map(async id => [id, await readCurrentPanel(owner, credentials, id).catch(absentProduct)] as const)),
    readCurrentProjectionRecords(owner, credentials, ids("PROJECTION")),
    skillIds.length ? readSkillView(owner.domainId, credentials).catch(() => undefined) : Promise.resolve(undefined),
  ]);
  const locale = resolveLocale(credentials.locale);
  const applicationRecords = new Map(apps);
  const names = new Map<string, string>();
  for (const [id, app] of apps) {
    if (!app) continue;
    const label = localizedApplicationText(app.names, locale);
    if (label) names.set(`APPLICATION:${id}`, label);
    for (const entry of app.panelUses) {
      const entryLabel = localizedApplicationText(entry.names, locale);
      if (entryLabel) names.set(`ENTRY:${entry.id}`, entryLabel);
    }
  }
  for (const [id, panel] of panels) {
    if (panel?.name) names.set(`PANEL:${id}`, panel.name);
  }
  for (const [id, result] of projections) {
    if (!result.ok) absentProduct(result.error);
    else if (result.projection.name) names.set(`PROJECTION:${id}`, result.projection.name);
  }
  if (skillView) {
    for (const id of skillIds) {
      const entry = skillView.registry.getSkillById(id);
      if (entry) names.set(`SKILL:${id}`, entry.displayTitle ?? entry.skill.name);
    }
  }
  return { names, applicationRecords };
}

export async function marketInventoryRows(access: MarketAccess, owner: ProductOwner, credentials: AssistantCredentials): Promise<PanelRecord[]> {
  if (!access.canRead) throw new HttpError(403, marketReadRefusal.reason, "MANAGEMENT_FORBIDDEN");
  const installations = access.installations!;
  const locale = resolveLocale(credentials.locale);
  const { names, applicationRecords } = await resolveInstalledProductNames(installations, owner, credentials);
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
  const { instanceId, id, version, platformRange, sourceLevel, acquisition, scope, products, inputs } = installation;
  const appName = appId ? names.get(`APPLICATION:${appId}`) : undefined;
  const title = installation.title ?? appName ?? id;
  const scopeLabel = marketText(locale, scope.kind);
  const inputsSummary = formatInstallationInputsSummary(inputs);
  const subtitle = [
    appName && appName !== title ? appName : undefined,
    scopeLabel,
    inputsSummary || undefined,
    id,
  ].filter(Boolean).join(" · ") || undefined;
  return {
    primaryKey: instanceId,
    label: `${title} · ${version}`,
    ...(subtitle && { subtitle }),
    fields: {
      id, title, version, platformRange, sourceLevel, acquisition,
      scope: scope.kind,
      kind: marketKindOf(id),
      products: products.map(product => formatProductLabel(product, names, locale)),
      canChange, canMaintain,
      ...(subtitle && { subtitle }),
      ...(appId && { appId }),
      ...(appName && { appName }),
      ...(inputsSummary && { inputsSummary }),
    },
    valueLabels: {
      sourceLevel: marketText(locale, sourceLevel),
      acquisition: marketText(locale, acquisition),
      scope: scopeLabel,
    },
  };
}

export function marketUninstallPreflightQuery(
  preflight: MarketUninstallPreflight,
  names: ReadonlyMap<string, string>,
  locale?: string,
): PanelRecordQuery {
  const language = resolveLocale(locale);
  const rows: PanelRecord[] = [];
  let rowIndex = 0;

  for (const { message, reference, resolution, entry } of preflight.issues) {
    rows.push({
      primaryKey: `blocker-${rowIndex++}`,
      label: reference ?? message,
      fields: {
        category: "blocker",
        usePoint: reference ?? message,
        problem: message,
        blocking: true,
        ...(resolution && { resolution }),
        ...(entry && { location: { kind: "reference", ...entry, label: reference ?? entry.primaryKey } }),
      },
      tones: { category: "danger" },
      valueLabels: { category: marketText(language, "uninstallBlocker") },
    });
  }

  for (const product of preflight.installation.products) {
    if (product.ownership !== "installed") continue;
    const label = formatProductLabel(product, names, language);
    rows.push({
      primaryKey: `remove-product-${rowIndex++}`,
      label,
      fields: {
        category: "removeProduct",
        usePoint: label,
        problem: marketText(language, "uninstallWillRemoveProduct"),
        blocking: false,
      },
      tones: { category: "warning" },
      valueLabels: { category: marketText(language, "uninstallRemoveProduct") },
    });
  }

  if (preflight.installation.grants.length > 0) {
    const label = marketText(language, "uninstallGrantsSummary", { count: String(preflight.installation.grants.length) });
    rows.push({
      primaryKey: `remove-grant-${rowIndex++}`,
      label,
      fields: {
        category: "removeGrant",
        usePoint: label,
        problem: marketText(language, "uninstallWillRemoveGrants"),
        blocking: false,
      },
      tones: { category: "warning" },
      valueLabels: { category: marketText(language, "uninstallRemoveGrant") },
    });
  }

  for (const { message, reference, resolution, entry } of preflight.impacts) {
    rows.push({
      primaryKey: `impact-${rowIndex++}`,
      label: reference ?? message,
      fields: {
        category: "impact",
        usePoint: reference ?? message,
        problem: message,
        blocking: false,
        ...(resolution && { resolution }),
        ...(entry && { location: { kind: "reference", ...entry, label: reference ?? entry.primaryKey } }),
      },
      tones: { category: "info" },
      valueLabels: { category: marketText(language, "uninstallImpact") },
    });
  }

  const diagnostics: string[] = [];
  if (preflight.issues.length > 0) {
    diagnostics.push(marketText(language, "uninstallBlockedSummary", { count: String(preflight.issues.length) }));
  } else if (preflight.installation.products.some(product => product.ownership === "reused")) {
    diagnostics.push(marketText(language, "uninstallPreservedNote"));
  }

  return {
    rows,
    total: rows.length,
    ...(diagnostics.length > 0 && { diagnostics }),
  };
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

function installedSummaryText(installedCount: number, installedVersion: string | undefined, locale?: string): string {
  if (installedCount === 0 || !installedVersion) return marketText(locale, "notInstalled");
  if (installedCount === 1) return marketText(locale, "installedVersion", { version: installedVersion });
  return marketText(locale, "installedInstances", { version: installedVersion, count: String(installedCount) });
}

export function marketCatalogQueryResult(
  items: readonly MarketCatalogItemSummary[],
  canChange: boolean,
  diagnostics: readonly string[] = [],
  locale?: string,
): PanelRecordQuery {
  const rows: PanelRecord[] = items.map(item => {
    const compatibilityTone: PanelFieldTone | undefined = item.compatible === null ? undefined
      : item.compatible ? "success" : "warning";
    const statusValue = item.archived ? "archived" : "active";
    const installed = item.installedCount > 0;
    const installedSummary = installedSummaryText(item.installedCount, item.installedVersion, locale);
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
        installed,
        installedCount: item.installedCount,
        ...(item.installedVersion && { installedVersion: item.installedVersion }),
        installedSummary,
        canChange,
      },
      tones: {
        source: item.source === "private" ? "warning" : "info",
        status: item.archived ? "warning" : "success",
        ...(compatibilityTone && { compatible: compatibilityTone }),
        ...(installed && { installedSummary: "info" }),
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
  return {
    rows,
    total: rows.length,
    ...(diagnostics.length > 0 && { diagnostics: [...diagnostics] }),
  };
}

export function marketCatalogEntryRecord(detail: {
  source: MarketSource;
  entry: MarketCatalogEntryHeader;
  release: MarketCatalogReleaseSummary;
  hasArchivedVersions: boolean;
  versionCount: number;
  hasOtherVersions: boolean;
  compatible: boolean | null;
  installSupported: boolean;
  installUnavailableReason?: string;
  installedCount: number;
  installedVersion?: string;
  canChange: boolean;
}, locale?: string): PanelRecord {
  const {
    source, entry, release, hasArchivedVersions, versionCount, hasOtherVersions,
    compatible, installSupported, installUnavailableReason, installedCount, installedVersion, canChange,
  } = detail;
  const statusValue = release.archived ? "archived" : installSupported ? "active" : "bundleOnly";
  const statusTone: PanelFieldTone = release.archived ? "warning" : installSupported ? "success" : "info";
  const installed = installedCount > 0;
  const installedSummary = installedSummaryText(installedCount, installedVersion, locale);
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
      versionCount,
      hasOtherVersions,
      installed,
      installedCount,
      ...(installedVersion && { installedVersion }),
      installedSummary,
      status: statusValue,
      ...(compatible !== null && { compatible }),
      installSupported,
      ...(installUnavailableReason && { installUnavailableReason }),
      canChange,
    },
    fieldLabels: {
      source: marketText(locale, "fieldSource"),
      kind: marketText(locale, "fieldKind"),
      version: marketText(locale, "fieldVersion"),
      platformRange: marketText(locale, "fieldPlatformRange"),
      compatible: marketText(locale, "fieldCompatible"),
      installedSummary: marketText(locale, "fieldInstalledSummary"),
      maintainer: marketText(locale, "fieldMaintainer"),
    },
    tones: {
      source: source === "private" ? "warning" : "info",
      status: statusTone,
      ...(compatible !== null && { compatible: compatible ? "success" : "warning" }),
      ...(installed && { installedSummary: "info" }),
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
      hasOtherVersions,
      installed,
      installedCount,
    },
  };
}

export function marketCatalogVersionRows(data: {
  source: MarketSource;
  entry: MarketCatalogEntryHeader;
  installSupported: boolean;
  versions: ReadonlyArray<MarketCatalogReleaseSummary & { recommended: boolean; compatible: boolean | null }>;
}, locale?: string): PanelRecord[] {
  return data.versions.map(release => {
    const statusValue = release.archived ? "archived" : release.recommended ? "recommended" : "active";
    const groupValue = release.recommended ? "recommended" : "other";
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
        recommended: release.recommended,
        group: groupValue,
        status: statusValue,
        ...(release.compatible !== null && { compatible: release.compatible }),
        installSupported: data.installSupported,
      },
      tones: {
        status: release.archived ? "warning" : release.recommended ? "info" : "success",
        ...(release.compatible !== null && { compatible: release.compatible ? "success" : "warning" }),
      },
      valueLabels: {
        source: marketText(locale, data.source),
        group: marketText(locale, release.recommended ? "recommended" : "otherVersions"),
        status: marketText(locale, statusValue),
        ...(release.compatible !== null && {
          compatible: marketText(locale, release.compatible ? "compatible" : "incompatible"),
        }),
      },
    };
  });
}

export function marketAdoptableRows(
  assets: readonly MarketAdoptableAsset[],
  canChange: boolean,
  locale?: string,
): PanelRecordQuery {
  const rows: PanelRecord[] = assets.map(asset => ({
    primaryKey: `${asset.kind}:${asset.assetId}`,
    label: asset.label,
    fields: {
      kind: asset.kind,
      assetId: asset.assetId,
      label: asset.label,
      ...(asset.version && { version: asset.version }),
      ...(asset.revision !== undefined && { revision: asset.revision }),
      ...(asset.digest && { digest: asset.digest }),
      ...(asset.members && { members: [...asset.members] }),
      canChange,
    },
    valueLabels: {
      kind: marketKindLabel(asset.kind, locale),
    },
  }));
  return { rows, total: rows.length };
}

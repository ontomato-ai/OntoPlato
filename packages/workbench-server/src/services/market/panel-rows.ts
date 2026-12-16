import type { MarketAccess, MarketInstallation, MarketIssue } from "@ontomato/contracts/market";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import { APPLICATION, APPLICATION_PANEL_USE, PRODUCT_PANEL, PRODUCT_PROJECTION } from "@ontomato/contracts/platform-object-types";
import { resolveLocale } from "../../i18n";
import type { ProductOwner } from "../product-governance/service-authentication";
import type { PanelRecord } from "@ontomato/contracts/panel-projection";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { installedApplicationId } from "../app-builder/market-owner";
import { applicationCatalogueClient } from "../product-panels/application-catalogue";
import { readCurrentPanel, readCurrentProjectionRecords } from "../product-panels/current";
import { resolveObjectTypeLabel } from "../product-panels/asset-graph";
import { marketText } from "./text";
import { marketKindOf } from "./manifest";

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

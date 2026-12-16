import type { MarketAccess, MarketInstallation, MarketIssue } from "@ontomato/contracts/market";
import type { PanelRecord } from "@ontomato/contracts/panel-projection";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { HttpError } from "../../utils/errors";
import { installedApplicationId } from "../app-builder/market-owner";
import { applicationCatalogueClient } from "../product-panels/application-catalogue";
import { marketKindOf } from "./manifest";

export const marketReadRefusal = { reason: "Market inventory requires market.read" };

export async function marketInventoryRows(access: MarketAccess, credentials: AssistantCredentials): Promise<PanelRecord[]> {
  if (!access.canRead) throw new HttpError(403, marketReadRefusal.reason, "MANAGEMENT_FORBIDDEN");
  return Promise.all(access.installations!.map(async (installation) => {
    const appId = installedApplicationId(installation.products);
    const canMaintain = access.canChange && appId !== undefined && await canMaintainApplication(appId, credentials);
    return inventoryRow(installation, access.canChange, appId, canMaintain);
  }));
}

export function canMaintainApplication(id: string, credentials: AssistantCredentials): Promise<boolean> {
  return applicationCatalogueClient(credentials).record(id).then(record => record.canMaintain, error => {
    if (error instanceof HttpError && (error.status === 403 || error.status === 404)) return false;
    throw error;
  });
}

export function inventoryRow(installation: MarketInstallation, canChange: boolean, appId?: string, canMaintain = false): PanelRecord {
  const { instanceId, id, version, platformRange, sourceLevel, acquisition, products } = installation;
  return {
    primaryKey: instanceId, label: id,
    fields: {
      id, version, platformRange, sourceLevel, acquisition, kind: marketKindOf(id),
      products: products.map(product => `${product.kind} · ${product.id} · ${product.version}`),
      canChange, canMaintain, ...(appId && { appId }),
    },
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

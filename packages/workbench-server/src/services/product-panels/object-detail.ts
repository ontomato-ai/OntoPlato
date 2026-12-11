import { productPanelSchema } from "@ontomato/contracts/product-panels";
import { currentProductRecord, findCurrentProduct } from "../../infrastructure/product-current";
import { getStoredProduct, listStoredProducts } from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import type { ProductOwner } from "../product-governance/service-authentication";
import { requireCurrentDefinitionUse } from "./access";
import { objectDetailOperationText } from "./object-detail-operation-locales";

type ObjectDetailResolution = { kind: "configured"; panelId: string } | { kind: "unconfigured" };
type ObjectDetailPanelMapping = { className: string; panelId: string };

export async function findObjectDetailPanelId(domainId: string, className: string, _client?: unknown): Promise<string | null> {
  const record = await getStoredProduct(domainId, "OBJECT_DETAIL", className);
  const panelId = record?.definition?.panelId;
  return typeof panelId === "string" && panelId.length > 0 ? panelId : null;
}

export async function findDetailPanel(domainId: string, panelId: string, _client?: unknown) {
  const panel = await findCurrentProduct(domainId, "panel", panelId);
  if (!panel) return { status: "missing" } as const;
  const parsed = productPanelSchema.safeParse(currentProductRecord(panel, false));
  if (!parsed.success) return { status: "invalid" } as const;
  return { status: "available", panel: parsed.data } as const;
}

export async function requireDetailPanel(domainId: string, panelId: string, locale: string | undefined, _client?: unknown) {
  const result = await findDetailPanel(domainId, panelId);
  if (result.status === "missing") throw new HttpError(404, objectDetailOperationText(locale, "panels.objectDetail.missingTarget"), "PRODUCT_NOT_FOUND");
  if (result.status === "invalid") throw new HttpError(404, objectDetailOperationText(locale, "panels.objectDetail.invalidTarget"), "PRODUCT_UNAVAILABLE");
  return result.panel;
}

export async function resolveObjectDetail(
  owner: ProductOwner,
  credentials: AssistantCredentials,
  className: string,
): Promise<ObjectDetailResolution> {
  const panelId = await findObjectDetailPanelId(owner.domainId, className);
  if (panelId === null) return { kind: "unconfigured" };
  const panel = await requireDetailPanel(owner.domainId, panelId, credentials.locale);
  await requireCurrentDefinitionUse("panel", panel, owner.domainId, credentials);
  return { kind: "configured", panelId };
}

export async function classesUsingDetailPanel(
  domainId: string,
  panelId: string,
  _client?: unknown,
): Promise<string[]> {
  const response = await listStoredProducts({
    domainId,
    allDomains: false,
    kind: "OBJECT_DETAIL",
    targetFilter: { targetKind: "PANEL", targetIds: [panelId], usage: "object-detail.panel" },
    includeDefinition: false,
  });
  return response.items.map(item => item.id).sort((left, right) => left.localeCompare(right));
}

export async function listObjectDetailPanelMappings(
  domainId: string,
  _client?: unknown,
): Promise<ObjectDetailPanelMapping[]> {
  const response = await listStoredProducts({
    domainId,
    allDomains: false,
    kind: "OBJECT_DETAIL",
    includeDefinition: true,
  });
  return response.items.flatMap(item => {
    const panelId = item.definition?.panelId;
    return typeof panelId === "string" && panelId.length > 0 ? [{ className: item.id, panelId }] : [];
  });
}

import { z } from "zod";
import type { applicationCatalogueRecordSchema } from "@ontomato/contracts/application-catalogue";
import { isApplicationPanelUse, type ProductPanelUsedBy, type ProductProjectionUsedBy } from "@ontomato/contracts/product-panels";
import { isBuiltinProductId } from "@ontomato/contracts/product-record-id";
import { findCurrentProducts, type CurrentProductKind, type CurrentProductRow } from "../../infrastructure/product-current";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { applicationOperationText } from "./application-operation-text";
import { HttpError } from "../../utils/errors";
import type { ProductOwner } from "../product-governance/service-authentication";
import { usableCurrentIds } from "./access";
import { deleteCurrentProduct } from "./catalog";
import { storedPanelTargets } from "./references";
import { panelsUsingProjection, panelUsers } from "./used-by";

export const applicationProductSchema = z.object({
  kind: z.enum(["panel", "projection"]),
  id: z.string().min(1),
  name: z.string(),
}).strict();
export type ApplicationProduct = z.infer<typeof applicationProductSchema>;
type ApplicationReferences = Pick<z.infer<typeof applicationCatalogueRecordSchema>, "id" | "framePanelId" | "panelUses" | "delivery">;

const key = ({ kind, id }: Pick<ApplicationProduct, "kind" | "id">) => `${kind}:${id}`;
const storedName = z.object({ name: z.string().trim().min(1) });
const nameOf = (row: CurrentProductRow) => storedName.safeParse(row.definition).data?.name ?? row.id;

/**
 * What the application uses, as panel references reach it from its frame, entry panels and delivery list: the domain's
 * own panels and projections the deleter can see. A panel the deleter cannot see is not followed.
 */
async function reachedProducts(domainId: string, credentials: AssistantCredentials, application: ApplicationReferences) {
  const reached = new Map<string, ApplicationProduct>();
  let frontier: Record<CurrentProductKind, string[]> = {
    panel: [
      ...application.framePanelId ? [application.framePanelId] : [],
      ...application.panelUses.filter(isApplicationPanelUse).map(use => use.panelId),
      ...application.delivery?.panels ?? [],
    ],
    projection: [...application.delivery?.projections ?? []],
  };
  while (frontier.panel.length || frontier.projection.length) {
    const next: Record<CurrentProductKind, string[]> = { panel: [], projection: [] };
    for (const kind of ["panel", "projection"] as const) {
      const ids = [...new Set(frontier[kind])].filter(id => !isBuiltinProductId(id) && !reached.has(key({ kind, id })));
      if (!ids.length) continue;
      const [rows, usable] = await Promise.all([
        findCurrentProducts(domainId, kind, ids), usableCurrentIds(kind, domainId, ids, credentials),
      ]);
      for (const row of rows.values()) {
        if (!usable.has(row.id)) continue;
        reached.set(key({ kind, id: row.id }), { kind, id: row.id, name: nameOf(row) });
        if (kind === "panel") for (const target of storedPanelTargets(row.id, row.definition)) next[target.kind].push(target.id);
      }
    }
    frontier = next;
  }
  return reached;
}

/**
 * The panels and projections only this application uses: what it reaches, less each item something outside it still
 * uses. The application's own entries and frame and the reached items' references to each other do not count; an item
 * kept because of an outside user keeps, in turn, what it uses. The single-item delete's users are the ones counted.
 */
export async function applicationOnlyProducts(
  owner: ProductOwner, credentials: AssistantCredentials, application: ApplicationReferences,
): Promise<ApplicationProduct[]> {
  const reached = await reachedProducts(owner.domainId, credentials, application);
  const users = new Map(await Promise.all([...reached].map(async ([itemKey, { kind, id }]) => {
    const usage: ProductPanelUsedBy | ProductProjectionUsedBy = kind === "panel"
      ? await panelUsers(owner.domainId, id, credentials, undefined, id)
      : await panelsUsingProjection(owner.domainId, id, credentials);
    return [itemKey, usage] as const;
  })));
  const kept = new Set<string>();
  const inside = (panelId: string) => reached.has(key({ kind: "panel", id: panelId })) && !kept.has(key({ kind: "panel", id: panelId }));
  const usedOutside = (usage: ProductPanelUsedBy | ProductProjectionUsedBy) => usage.hiddenCount > 0
    || usage.panels.some(panel => !inside(panel.id))
    || ("applicationEntries" in usage && (usage.classNames.length > 0
      || [...usage.applicationEntries, ...usage.applicationFrames].some(use => use.applicationId !== application.id)));
  for (let changed = true; changed;) {
    changed = false;
    for (const itemKey of reached.keys()) {
      if (kept.has(itemKey) || !usedOutside(users.get(itemKey)!)) continue;
      kept.add(itemKey);
      changed = true;
    }
  }
  return [...reached].filter(([itemKey]) => !kept.has(itemKey)).map(([, item]) => item)
    .sort((left, right) => left.kind.localeCompare(right.kind) || left.name.localeCompare(right.name) || left.id.localeCompare(right.id));
}

export type ApplicationProductDeletion = {
  deleted: ApplicationProduct[];
  kept: (ApplicationProduct & { reason: string })[];
};

/**
 * Deletes the listed panels and projections one by one through the single-item delete, so each is judged again on its
 * own users and the deleter's edit access at this moment. A delete refused because another listed item still uses it is
 * tried again once something else is gone; what is still refused at the end is kept, with the owner's reason.
 */
export async function deleteApplicationProducts(
  owner: ProductOwner, credentials: AssistantCredentials, listed: readonly ApplicationProduct[],
): Promise<ApplicationProductDeletion> {
  const confirmedProjectionIds = new Set(listed.filter(item => item.kind === "projection").map(item => item.id));
  const deleted: ApplicationProduct[] = [];
  let remaining = [...listed];
  let refusals = new Map<string, HttpError>();
  for (let progressed = true; progressed && remaining.length;) {
    progressed = false;
    refusals = new Map();
    for (const item of remaining) {
      // A panel's delete also removes the projections only it used; those are gone already.
      if (deleted.some(gone => key(gone) === key(item))) continue;
      try {
        const result = await deleteCurrentProduct(owner, credentials, item.kind, item.id, undefined, confirmedProjectionIds);
        deleted.push(item);
        progressed = true;
        const cascaded = "deletedProjectionIds" in result ? result.deletedProjectionIds : [];
        for (const id of cascaded) {
          const projection = listed.find(other => other.kind === "projection" && other.id === id);
          if (projection) deleted.push(projection);
        }
      } catch (error) {
        if (!(error instanceof HttpError) || error.status < 400 || error.status >= 500) throw error;
        refusals.set(key(item), error);
      }
    }
    remaining = remaining.filter(item => refusals.has(key(item)));
  }
  return {
    deleted,
    kept: remaining.map(item => ({ ...item, reason: keptReason(refusals.get(key(item))!, credentials.locale) })),
  };
}

function keptReason(refusal: HttpError, locale?: string) {
  return refusal.status === 403 ? applicationOperationText(locale, "panels.productCatalog.application.productNotEditable") : refusal.message;
}

import { parseComponentReference } from "@ontomato/contracts/component-reference";
import { getStoredProducts } from "../../infrastructure/product-storage-client";
import { storedRecordToCurrentProductRow } from "../../infrastructure/product-current";
import { domainPackageMembers } from "../component-packages/domain-read";
import { currentDefinitionAccess } from "./access";
import type { ProductPanelResponse } from "@ontomato/contracts/product-panels";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import type { ProductOwner } from "../product-governance/service-authentication";
import { validateProjectionComponent, type ComponentScope } from "./component-catalogue";
import { readCurrentProjectionRecords, type CurrentProjectionBatchItem } from "./current";

interface OpeningProjectionAccess {
  records: ReadonlyMap<string, CurrentProjectionBatchItem>;
  componentUsable: NonNullable<ComponentScope["componentUsable"]>;
}

export async function readBundledPanelProjections(
  owner: ProductOwner, credentials: AssistantCredentials, ids: readonly string[],
  opening?: OpeningProjectionAccess,
): Promise<NonNullable<ProductPanelResponse["projections"]>> {
  if (!ids.length) return {};
  // The opening's records cover both roots; only return this panel's declared projections.
  const loaded = opening ? ids.map(id => [id, opening.records.get(id)!] as const)
    : await readCurrentProjectionRecords(owner, credentials, ids);
  const records = [...loaded];
  const memberIds = new Set<string>();
  for (const [, item] of records) {
    if (item.ok && parseComponentReference(item.projection.componentId).source === "domain-package")
      memberIds.add(item.projection.componentId);
  }
  let packageMembers: ComponentScope["packageMembers"];
  if (memberIds.size) {
    const stored = await getStoredProducts(owner.domainId, "COMPONENT", [...memberIds]);
    const rows = [...stored.values()].map(storedRecordToCurrentProductRow);
    // Filter the batch first so a refused member does not suppress the permitted projections.
    const decisions = opening ? rows.map(row => ({ allowed: opening.componentUsable(row) }))
      : (await currentDefinitionAccess("component", rows, owner.domainId, credentials, false)).decisions;
    packageMembers = await domainPackageMembers(owner.domainId, credentials, rows.filter((_, i) => decisions[i].allowed).map(row => row.id));
  }
  const entries = await Promise.all(records.map(async ([id, item]) => {
    try {
      if (!item.ok) throw item.error;
      const { projection } = item;
      const domainComponent = await validateProjectionComponent(
        id, projection, undefined, { domainId: projection.domainId, credentials, packageMembers, componentUsable: opening?.componentUsable },
      );
      return [id, { status: "ready", projection, ...(domainComponent && { domainComponent }) }] as const;
    } catch (error) {
      if (error instanceof HttpError && (error.status === 403 || error.status === 404)) {
        return [id, { status: "unavailable", httpStatus: error.status, message: error.message }] as const;
      }
      // A broken component is reported by its own render request.
      if (error instanceof HttpError && error.status === 400) return undefined;
      throw error;
    }
  }));
  return Object.fromEntries(entries.filter(entry => entry !== undefined));
}

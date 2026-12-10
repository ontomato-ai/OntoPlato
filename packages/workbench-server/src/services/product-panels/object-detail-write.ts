import { extractObjectDetailReferenceEdges } from "@ontomato/contracts/product-reference-edges";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { assertManagement } from "../../identity/management";
import { transaction } from "../../infrastructure/postgres-transaction";
import {
  deleteStoredProduct,
  parseProductStorageConflict,
  upsertStoredProduct,
} from "../../infrastructure/product-storage-client";
import { lockProducts } from "../../infrastructure/product-write-lock";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import type { ProductOwner } from "../product-governance/service-authentication";
import { requireCurrentDefinitionUse } from "./access";
import { findObjectDetailPanelId, requireDetailPanel } from "./object-detail";
import { validateObjectDetailPanelMapping } from "./references";
import { compileRegisteredPanelRoots, queueDependencyPublication } from "./entry-dependency-store";
import { deliverEntryDependencyPublications } from "./entry-dependency-publication";

async function writeObjectDetail(
  owner: ProductOwner,
  credentials: AssistantCredentials,
  className: string,
  panelId: string | null,
): Promise<void> {
  await assertManagement(workbenchManagement.objectDetailsChange, owner, credentials);
  await transaction(async client => {
    await lockProducts(client, owner);
    const source = { kind: "object-detail" as const, id: className, actorId: owner.userId };
    if (panelId === null) {
      const before = await findObjectDetailPanelId(owner.domainId, className, client);
      if (before === null) return;
      try {
        await deleteStoredProduct({
          domainId: owner.domainId,
          kind: "OBJECT_DETAIL",
          id: className,
          expectedRevision: null,
          enforceUserAuthorization: true,
        }, credentials);
      } catch (error) {
        if (parseProductStorageConflict(error)?.kind === "OBJECT_NOT_FOUND") return;
        throw error;
      }
      await queueDependencyPublication(client, owner.domainId, {
        source, panels: [], detail: { before, after: null },
      });
      return;
    }
    const panel = await requireDetailPanel(owner.domainId, panelId, credentials.locale, client);
    await requireCurrentDefinitionUse("panel", panel, owner.domainId, credentials);
    await validateObjectDetailPanelMapping(owner.domainId, className, panelId, client, credentials.locale);
    const before = await findObjectDetailPanelId(owner.domainId, className, client);
    await compileRegisteredPanelRoots(client, owner.domainId, [panelId]);
    await upsertStoredProduct({
      domainId: owner.domainId,
      kind: "OBJECT_DETAIL",
      id: className,
      ownerId: owner.userId,
      name: className,
      status: "ACTIVE",
      expectedRevision: null,
      definition: { panelId },
      references: extractObjectDetailReferenceEdges(className, panelId),
      enforceUserAuthorization: true,
    }, credentials);
    if (before !== panelId) await queueDependencyPublication(client, owner.domainId, {
      source, panels: [], detail: { before, after: panelId },
    });
  });
  await deliverEntryDependencyPublications(owner.domainId);
}

export async function setObjectDetail(
  owner: ProductOwner,
  credentials: AssistantCredentials,
  className: string,
  panelId: string,
): Promise<void> {
  await writeObjectDetail(owner, credentials, className, panelId);
}

export async function clearObjectDetail(
  owner: ProductOwner,
  credentials: AssistantCredentials,
  className: string,
): Promise<void> {
  await writeObjectDetail(owner, credentials, className, null);
}

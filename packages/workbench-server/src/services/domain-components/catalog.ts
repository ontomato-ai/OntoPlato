import { randomUUID } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
import {
  type DomainComponentInput, type registerDomainComponentRequestSchema, type updateDomainComponentRequestSchema,
} from "@ontomato/contracts/domain-components";
import type { ProductStorageUsedBy } from "@ontomato/contracts/java-product-storage";
import { checkAuthoringDirectApiCalls, componentModuleImports, readModuleFacts } from "@ontomato/contracts/panel-module";
import { DOMAIN_COMPONENT_PREFIX } from "@ontomato/contracts/product-record-id";
import type { z } from "zod";
import { getPostgresPool } from "../../infrastructure/postgres";
import { storedRecordToCurrentProductRow } from "../../infrastructure/product-current";
import {
  deleteStoredProduct,
  parseProductStorageConflict,
  readStoredProductUsedBy,
  toStorageFirstPublication,
  upsertStoredProduct,
} from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import type { ProductOwner } from "../product-governance/service-authentication";
import { requireAllowed, requireObject } from "../product-governance/authorization";
import { currentDefinition, currentDefinitionAccess } from "../product-panels/access";
import { declarationChanges, findComponentUsers } from "../product-panels/component-users";
import { validateComponentResultReferences } from "../product-panels/component-catalogue";
import { productReferenceKey } from "../product-panels/references";
import { domainComponentRecord, findDomainComponent, listVisibleDomainComponents } from "./store";

const unavailable = () => new HttpError(404, "Component is unavailable in this domain", "COMPONENT_UNAVAILABLE");

export async function listDomainComponents(owner: ProductOwner, credentials: AssistantCredentials) {
  return listVisibleDomainComponents(owner.domainId, credentials);
}

export async function readDomainComponent(owner: ProductOwner, credentials: AssistantCredentials, id: string) {
  const row = await findDomainComponent(owner.domainId, id);
  if (!row) throw unavailable();
  const { decisions, editable } = await currentDefinitionAccess("component", [row], owner.domainId, credentials);
  requireAllowed(decisions[0]);
  return domainComponentRecord(row, editable.has(id));
}

export async function checkDomainComponentSource({ source }: DomainComponentInput) {
  if (source.module === undefined) return;
  try {
    await componentModuleImports(source.module, { allowRelative: false });
    const directApiViolations = checkAuthoringDirectApiCalls(source.module, "source.module");
    if (directApiViolations.length > 0) throw new Error(directApiViolations[0]!.message);
    const { exports } = await readModuleFacts(source.module);
    if (!exports.some(entry => "name" in entry && entry.name === "default")) throw new Error("The module must export a Vue component as default");
  } catch (cause) {
    throw new HttpError(400, `field 'source.module': ${cause instanceof Error ? cause.message : String(cause)}`, "INVALID_REQUEST");
  }
}

export async function registerDomainComponent(
  owner: ProductOwner, credentials: AssistantCredentials, request: z.infer<typeof registerDomainComponentRequestSchema>,
) {
  await requireObject({ create: "COMPONENT" }, credentials);
  const { publicationAccess, ...definition } = request;
  const id = definition.declaration.componentId ?? DOMAIN_COMPONENT_PREFIX + randomUUID();
  const input = { ...definition, declaration: { ...definition.declaration, componentId: id } };
  if (input.declaration.data) validateComponentResultReferences(id, input.declaration.data);
  await checkDomainComponentSource(input);
  try {
    const { record } = await upsertStoredProduct({
      domainId: owner.domainId,
      kind: "COMPONENT",
      id,
      ownerId: owner.userId,
      name: input.name ?? "",
      status: "ACTIVE",
      expectedRevision: 0,
      definition: input as unknown as Record<string, unknown>,
      references: [],
      firstPublication: toStorageFirstPublication(publicationAccess),
      enforceUserAuthorization: true,
    }, credentials);
    return domainComponentRecord(storedRecordToCurrentProductRow(record), true);
  } catch (error) {
    if (parseProductStorageConflict(error)?.kind === "ID_CONFLICT") {
      throw new HttpError(409, "Component ID already belongs to a current definition", "PRODUCT_ID_CONFLICT");
    }
    throw error;
  }
}

async function currentForChange(owner: ProductOwner, credentials: AssistantCredentials, id: string, revision: number) {
  const row = await findDomainComponent(owner.domainId, id);
  if (!row) throw unavailable();
  await requireObject({ ...currentDefinition("component", row, owner.domainId), verb: "EDIT" }, credentials);
  if (row.revision !== revision) throw new HttpError(409, "Definition changed; reload before editing", "PRODUCT_CONFLICT");
  return row;
}

function presentComponentUsage(usedBy: ProductStorageUsedBy) {
  return {
    projections: usedBy.projections.map(({ id }) => ({ id })),
    panels: usedBy.panels.map(({ id }) => ({ id })),
    hiddenProjectionCount: usedBy.hiddenCounts.projections,
    hiddenPanelCount: usedBy.hiddenCounts.panels,
  };
}

export async function domainComponentUsedBy(owner: ProductOwner, credentials: AssistantCredentials, id: string) {
  await readDomainComponent(owner, credentials, id);
  const usedBy = await readStoredProductUsedBy({
    domainId: owner.domainId,
    targetKind: "COMPONENT",
    targetId: id,
    allDomains: false,
    filterByViewer: true,
  }, credentials);
  return presentComponentUsage(usedBy);
}

export async function updateDomainComponent(
  owner: ProductOwner, credentials: AssistantCredentials, id: string, { revision, ...input }: z.infer<typeof updateDomainComponentRequestSchema>,
) {
  if (input.declaration.componentId !== id)
    throw new HttpError(400, "field 'declaration.componentId' must match the component being updated", "INVALID_REQUEST");
  if (input.declaration.data) validateComponentResultReferences(id, input.declaration.data);
  await checkDomainComponentSource(input);
  const current = domainComponentRecord(await currentForChange(owner, credentials, id, revision), true);
  if (!isDeepStrictEqual(current.declaration, input.declaration)) {
    const usage = await findComponentUsers([id], getPostgresPool(), owner.domainId);
    const changes = usage.rows.flatMap(row => {
      const panels = usage.users.get(productReferenceKey(row))?.values() ?? [];
      return declarationChanges(row.definition, current.declaration, input.declaration, panels);
    });
    if (changes.length) {
      const usedBy = await readStoredProductUsedBy({
        domainId: owner.domainId,
        targetKind: "COMPONENT",
        targetId: id,
        allDomains: false,
        filterByViewer: true,
      }, credentials);
      throw new HttpError(409, "Component declaration changes fields that are in use", "COMPONENT_INCOMPATIBLE", {
        ...presentComponentUsage(usedBy), fields: [...new Set(changes.map(change => change.field))],
      });
    }
  }
  try {
    const { record } = await upsertStoredProduct({
      domainId: owner.domainId,
      kind: "COMPONENT",
      id,
      ownerId: owner.userId,
      name: input.name ?? "",
      status: "ACTIVE",
      expectedRevision: revision,
      definition: input as unknown as Record<string, unknown>,
      references: [],
      enforceUserAuthorization: true,
    }, credentials);
    return domainComponentRecord(storedRecordToCurrentProductRow(record), true);
  } catch (error) {
    if (parseProductStorageConflict(error)?.kind === "REVISION_CONFLICT") {
      throw new HttpError(409, "Definition changed; reload before editing", "PRODUCT_CONFLICT");
    }
    throw error;
  }
}

export async function deleteDomainComponent(owner: ProductOwner, credentials: AssistantCredentials, id: string, revision: number) {
  await currentForChange(owner, credentials, id, revision);
  try {
    await deleteStoredProduct({
      domainId: owner.domainId,
      kind: "COMPONENT",
      id,
      expectedRevision: revision,
      enforceUserAuthorization: true,
    }, credentials);
  } catch (error) {
    const conflict = parseProductStorageConflict(error);
    if (conflict?.kind === "OBJECT_NOT_FOUND") throw unavailable();
    if (conflict?.kind === "REVISION_CONFLICT") {
      throw new HttpError(409, "Definition changed; reload before editing", "PRODUCT_CONFLICT");
    }
    if (conflict?.kind === "OBJECT_IN_USE") {
      throw new HttpError(409, "Component is in use", "COMPONENT_IN_USE", presentComponentUsage(conflict.error.usedBy));
    }
    throw error;
  }
}

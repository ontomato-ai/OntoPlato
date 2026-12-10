import { randomUUID } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
import {
  type DomainComponentInput, type registerDomainComponentRequestSchema, type updateDomainComponentRequestSchema,
} from "@ontomato/contracts/domain-components";
import { checkAuthoringDirectApiCalls, componentModuleImports, readModuleFacts } from "@ontomato/contracts/panel-module";
import { DOMAIN_COMPONENT_PREFIX } from "@ontomato/contracts/product-record-id";
import { extractDomainComponentReferenceEdges } from "@ontomato/contracts/product-reference-edges";
import type { z } from "zod";
import { getPostgresPool } from "../../infrastructure/postgres";
import { findCurrentProducts, storedRecordToCurrentProductRow } from "../../infrastructure/product-current";
import {
  deleteStoredProduct,
  parseProductStorageConflict,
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
      references: extractDomainComponentReferenceEdges(input),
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

async function visibleUsage(
  { rows, users, directPanels }: Awaited<ReturnType<typeof findComponentUsers>>,
  domainId: string, credentials: AssistantCredentials,
) {
  const panels = new Map<string, { domainId: string | null; id: string }>(
    rows.flatMap(row => [...users.get(productReferenceKey(row))?.entries() ?? []]),
  );
  for (const panel of directPanels) {
    panels.set(productReferenceKey(panel), panel);
  }
  const [projections, panelRows] = await Promise.all([
    findCurrentProducts(domainId, "projection", rows.map(({ id }) => id)),
    findCurrentProducts(domainId, "panel", [...panels.values()].filter(panel => panel.domainId === null || panel.domainId === domainId).map(({ id }) => id)),
  ]);
  const projectionFacts = [...projections.values()];
  const panelFacts = [...panelRows.values()];
  const [projectionAccess, panelAccess] = await Promise.all([
    currentDefinitionAccess("projection", projectionFacts, domainId, credentials, false),
    currentDefinitionAccess("panel", panelFacts, domainId, credentials, false),
  ]);
  const visibleProjections = projectionFacts.filter((_, index) => projectionAccess.decisions[index].allowed).map(({ id }) => ({ id }));
  const visiblePanels = panelFacts.filter((_, index) => panelAccess.decisions[index].allowed).map(({ id }) => ({ id }));
  return {
    projections: visibleProjections,
    panels: visiblePanels,
    hiddenProjectionCount: rows.length - visibleProjections.length,
    hiddenPanelCount: panels.size - visiblePanels.length,
  };
}

export async function domainComponentUsedBy(owner: ProductOwner, credentials: AssistantCredentials, id: string) {
  await readDomainComponent(owner, credentials, id);
  return visibleUsage(await findComponentUsers([id], getPostgresPool(), owner.domainId), owner.domainId, credentials);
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
    if (changes.length) throw new HttpError(409, "Component declaration changes fields that are in use", "COMPONENT_INCOMPATIBLE", {
      ...await visibleUsage(usage, owner.domainId, credentials), fields: [...new Set(changes.map(change => change.field))],
    });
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
      references: extractDomainComponentReferenceEdges(input),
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
  const usage = await findComponentUsers([id], getPostgresPool(), owner.domainId);
  if (usage.rows.length || usage.directPanels.length) {
    throw new HttpError(409, "Component is in use", "COMPONENT_IN_USE", await visibleUsage(usage, owner.domainId, credentials));
  }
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
      const latest = await findComponentUsers([id], getPostgresPool(), owner.domainId);
      throw new HttpError(409, "Component is in use", "COMPONENT_IN_USE", await visibleUsage(latest, owner.domainId, credentials));
    }
    throw error;
  }
}

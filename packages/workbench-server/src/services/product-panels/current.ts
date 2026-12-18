import { themeOverrideProblems } from "@ontomato/design-tokens/theme-overrides";
import {
  extractPanelReferenceEdges,
  extractProjectionReferenceEdges,
  type ProductReferenceEdge,
} from "@ontomato/contracts/product-reference-edges";
import {
  AGENT_CHAT_COMPONENT, METRIC_CHART_COMPONENT, PLATFORM_CONVERSATION_PANEL_ID, builtinProductPanelInputSchema, chartProjectionSchema, productPanelInputSchema, productPanelSchema, productProjectionSchema,
  type ApplicationPanelReferencesRequest, type ProductPanel, type ProductProjection,
  type ProductPanelInput, type ProductProjectionInput, type RegisterProductProjectionRequest,
} from "@ontomato/contracts/product-panels";
import { domainProductIdSchema } from "@ontomato/contracts/product-record-id";
import { matchesDirectPanelValue, panelPortAccepts } from "@ontomato/contracts/panel-manifest";
import type { PoolClient } from "pg";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import {
  currentProductRecord,
  findCurrentProduct,
  findCurrentProducts,
  listCurrentProductRows,
  storedRecordToCurrentProductRow,
  toGovernedKind,
  type CurrentProductKind,
  type CurrentProductRow,
} from "../../infrastructure/product-current";
import {
  parseProductStorageConflict,
  toStorageFirstPublication,
  upsertStoredProduct,
} from "../../infrastructure/product-storage-client";
import { transaction } from "../../infrastructure/postgres-transaction";
import { lockProducts } from "../../infrastructure/product-write-lock";
import { HttpError } from "../../utils/errors";
import { tForLocale } from "../../i18n";
import type { ProductOwner } from "../product-governance/service-authentication";
import type { FirstPublicationAccess } from "@ontomato/contracts/object-publication";
import { decideObjects, requireAllowed, requireObject } from "../product-governance/authorization";
import { applicationAssetsStore } from "../application-assets/store";
import { assertPanelAssetReferencesExist, type PanelAssetCheckTarget } from "../application-assets/validate";
import { scanPanelContentAssetReferences } from "@ontomato/contracts/application-assets";
import { currentDefinition, currentDefinitionAccess, definitionVisibleInRange, panelUseForbidden, requireCurrentDefinitionUse, requireCurrentUseAllowed, type ProductUseRanges } from "./access";
import { notifyProductDefinitionChanged } from "./definition-stream";
import { assistantStore } from "../assistant/store";
import { configuredAssistantSkills } from "../assistant/skill-selection";
import { skillsDeclareCallback } from "../assistant/skills";
import { resolveDefaultAgent } from "../assistant/default-agents";
import { collectReferences, findPanelUsers, validateCurrentProductReferences } from "./references";
import { requireProjectionComponentUse, validateProjectionComponent } from "./component-catalogue";
import { panelDefinition, projectionDefinition } from "./render-definitions";
import { declaredProjectionAgents } from "./projection-conversation-targets";
import { storedPanelAuthoringDefinition } from "./stored-panel-definition";
import { readCandidateEntryDependencies } from "./entry-dependencies";

type CurrentDefinition = ProductPanelInput | ProductProjectionInput;

export function extractCurrentProductReferences(kind: CurrentProductKind, input: CurrentDefinition): ProductReferenceEdge[] {
  return kind === "panel"
    ? extractPanelReferenceEdges(input)
    : extractProjectionReferenceEdges(input);
}

export function translateStorageWriteConflict(error: unknown, kind: CurrentProductKind, id: string): never {
  const conflict = parseProductStorageConflict(error);
  if (conflict?.kind === "ID_CONFLICT") {
    const otherKind: CurrentProductKind = kind === "panel" ? "projection" : "panel";
    throw new HttpError(
      409,
      `Product ID '${id}' is already used by another ${otherKind} or definition; panels, projections and components share one ID space`,
      "PRODUCT_ID_CONFLICT",
    );
  }
  if (conflict?.kind === "REVISION_CONFLICT") {
    throw new HttpError(409, "Definition changed; reload before saving", "PRODUCT_CONFLICT");
  }
  if (conflict?.kind === "RESOURCE_OWNED_BY_ANOTHER_APP") {
    throw new HttpError(409, conflict.message, "RESOURCE_OWNED_BY_ANOTHER_APP");
  }
  if (conflict?.kind === "RESOURCE_NOT_OWNED_BY_APP") {
    throw new HttpError(409, conflict.message, "RESOURCE_NOT_OWNED_BY_APP");
  }
  throw error;
}

export async function loadCurrentProduct(domainId: string, kind: CurrentProductKind, id: string) {
  const row = await findCurrentProduct(domainId, kind, id);
  if (!row) throw new HttpError(404, "Current product definition not found", "PRODUCT_UNAVAILABLE");
  return row;
}

export async function requireCurrentProduct(owner: ProductOwner, credentials: AssistantCredentials,
  kind: CurrentProductKind, id: string, verb: "use" | "edit") {
  const row = await loadCurrentProduct(owner.domainId, kind, id);
  if (verb === "use") await requireCurrentDefinitionUse(kind, row, owner.domainId, credentials);
  else {
    if (row.domainId === null) throw new HttpError(403, "Platform definitions are read-only", "OBJECT_FORBIDDEN");
    await requireObject({ ...currentDefinition(kind, row, owner.domainId), verb: "EDIT" }, credentials);
  }
  return row;
}

export function requireOrdinaryProjection(input: Pick<ProductProjectionInput, "componentId">) {
  if (input.componentId === METRIC_CHART_COMPONENT)
    throw new HttpError(400, "Register a chart through its source card", "CHART_SOURCE_REGISTRATION_REQUIRED");
}
async function readCurrentRecord(
  owner: ProductOwner, credentials: AssistantCredentials, kind: CurrentProductKind, id: string, management: boolean,
) {
  const row = await findCurrentProduct(owner.domainId, kind, id);
  if (!row) {
    const label = kind === "panel" ? "Panel" : "Projection";
    throw new HttpError(404, management ? `${label} '${id}' does not exist` : "Current product definition not found", "PRODUCT_UNAVAILABLE");
  }
  if (kind === "panel" && management) {
    const { allowed, editable } = await readPanelManagementAccess(owner, credentials, row);
    if (!allowed) throw panelUseForbidden(credentials.locale);
    return { row, editable };
  }
  const { decisions, editable } = await currentDefinitionAccess(kind, [row], owner.domainId, credentials);
  const canEdit = editable.has(id);
  if (!management || !canEdit) requireCurrentUseAllowed(kind, decisions[0], credentials.locale);
  return { row, editable: canEdit };
}

export async function readCurrentContentInRange(
  domainId: string, kind: CurrentProductKind, id: string, { USE, EDIT }: ProductUseRanges, locale?: string,
) {
  const row = await loadCurrentProduct(domainId, kind, id);
  if (!definitionVisibleInRange(row, USE, domainId)) {
    requireCurrentUseAllowed(kind, {
      allowed: false,
      code: "OBJECT_FORBIDDEN",
      reason: row.domainId === null ? "This platform definition cannot be used." : "You do not have the required permission for this object.",
    }, locale);
  }
  const editable = EDIT !== undefined && row.domainId !== null && definitionVisibleInRange(row, EDIT, domainId);
  return { row, editable };
}

export async function readPanelManagementAccess(owner: ProductOwner, credentials: AssistantCredentials, row: CurrentProductRow) {
  const panel = currentDefinition("panel", row, owner.domainId);
  const [view, edit] = await decideObjects([{ ...panel, verb: "VIEW" }, { ...panel, verb: "EDIT" }], credentials);
  return { allowed: view.allowed, editable: row.domainId !== null && edit.allowed };
}
export async function readCurrentProjection(owner: ProductOwner, credentials: AssistantCredentials, id: string, reportMissingToAuthor = false) {
  const { row, editable } = await readCurrentRecord(owner, credentials, "projection", id, reportMissingToAuthor);
  return projectionDefinition(row, editable);
}

export type CurrentProjectionBatchItem =
  | { ok: true; projection: ProductProjection }
  | { ok: false; error: unknown };

/**
 * Reads multiple projection records for render using one batch grant check, one storage lookup, and at most one
 * edit-grant lookup for domain-owned rows, preserving per-projection 403/404 isolation.
 */
export async function readCurrentProjectionRecords(
  owner: ProductOwner, credentials: AssistantCredentials, ids: readonly string[],
): Promise<Map<string, CurrentProjectionBatchItem>> {
  const uniqueIds = [...new Set(ids)];
  const results = new Map<string, CurrentProjectionBatchItem>();
  if (!uniqueIds.length) return results;

  const rows = await findCurrentProducts(owner.domainId, "projection", uniqueIds);
  const available = [...rows.values()];
  const { decisions, editable } = await currentDefinitionAccess("projection", available, owner.domainId, credentials);
  const byId = new Map(available.map((row, index) => [row.id, decisions[index]]));
  for (const id of uniqueIds) {
    const row = rows.get(id);
    if (!row) {
      results.set(id, { ok: false, error: new HttpError(404, "Current product definition not found", "PRODUCT_UNAVAILABLE") });
      continue;
    }
    try {
      requireAllowed(byId.get(id)!);
      results.set(id, { ok: true, projection: projectionDefinition(row, editable.has(id)) });
    } catch (error) {
      results.set(id, { ok: false, error });
    }
  }
  return results;
}
export async function readCurrentPanel(owner: ProductOwner, credentials: AssistantCredentials, id: string, reportMissingToAuthor = false) {
  const { row, editable } = await readCurrentRecord(owner, credentials, "panel", id, reportMissingToAuthor);
  return panelDefinition(row, editable);
}

export async function readCurrentDefinitionRows(domainId: string, kind: CurrentProductKind) {
  const rows = await listCurrentProductRows(domainId, kind, { includeBuiltins: true });
  return rows.sort((left, right) => left.id.localeCompare(right.id));
}

export async function readAccessibleCurrentDefinitions(
  owner: ProductOwner, credentials: AssistantCredentials, kind: CurrentProductKind,
) {
  const rows = await readCurrentDefinitionRows(owner.domainId, kind);
  const { decisions } = await currentDefinitionAccess(kind, rows, owner.domainId, credentials, false);
  return rows.filter((_, index) => decisions[index].allowed);
}

export async function readCurrentPanelLabel(owner: ProductOwner, credentials: AssistantCredentials, id: string) {
  const { row, editable } = await readCurrentRecord(owner, credentials, "panel", id, true);
  const record = currentProductRecord(row, editable);
  const parsed = productPanelInputSchema.pick({ name: true }).strip().safeParse(record);
  return parsed.success ? parsed.data.name : id;
}
export const readCurrentProjectionRecord = readCurrentProjection;
export const readCurrentPanelRecord = readCurrentPanel;

export async function requireDirectPanelMember(owner: ProductOwner, credentials: AssistantCredentials, panel: Pick<ProductPanel, "manifest">, key: string) {
  if (!Object.hasOwn(panel.manifest.members, key))
    throw new HttpError(403, `Panel does not declare member '${key}'`, "FORBIDDEN");
  const member = panel.manifest.members[key];
  if (!("projectionId" in member.target))
    throw new HttpError(422, "The member does not reference a fixed projection", "PANEL_MEMBER_TARGET_UNSUPPORTED");
  const row = await requireCurrentProduct(owner, credentials, "projection", member.target.projectionId, "use");
  const projection = productProjectionSchema.parse(currentProductRecord(row, false));
  await requireProjectionComponentUse(owner, credentials, projection);
  return { member, projection };
}

async function currentForSave(owner: ProductOwner, credentials: AssistantCredentials, kind: CurrentProductKind, id: string, revision: number) {
  domainProductIdSchema.parse(id);
  const existing = await findCurrentProduct(owner.domainId, kind, id);
  if (existing) await requireObject({ ...currentDefinition(kind, existing, owner.domainId), verb: "EDIT" }, credentials);
  await requireObject({ save: toGovernedKind(kind) }, credentials);
  if ((existing?.revision ?? 0) !== revision) throw new HttpError(409, "Definition changed; reload before saving", "PRODUCT_CONFLICT");
  return existing;
}

export async function validateProjectionForSave(
  client: PoolClient,
  owner: ProductOwner,
  credentials: AssistantCredentials,
  id: string,
  input: ProductProjectionInput,
) {
  await validateProjectionComponent(id, input, undefined, { domainId: owner.domainId, credentials, client });
  for (const { target, field } of declaredProjectionAgents(input)) {
    if (target.kind === "id" && !await assistantStore.findAgent(target.id, owner.domainId)) {
      const params = { projectionId: id, field, agentId: target.id };
      throw new HttpError(
        400,
        tForLocale(credentials.locale, "panels.productCatalog.validation.projectionAgentNotFound", params),
        "INVALID_PANEL_REFERENCE",
        params,
        { localized: true, params },
      );
    }
  }
}

export async function insertCurrentProduct(
  client: PoolClient,
  owner: ProductOwner,
  credentials: AssistantCredentials,
  kind: CurrentProductKind,
  id: string,
  input: CurrentDefinition,
  publicationAccess?: FirstPublicationAccess,
): Promise<CurrentProductRow> {
  domainProductIdSchema.parse(id);
  if ("componentId" in input) await validateProjectionForSave(client, owner, credentials, id, input);
  let row: CurrentProductRow;
  try {
    const response = await upsertStoredProduct({
      domainId: owner.domainId,
      kind: toGovernedKind(kind),
      id,
      ownerId: owner.userId,
      name: input.name ?? "",
      status: "ACTIVE",
      expectedRevision: 0,
      definition: input as unknown as Record<string, unknown>,
      references: extractCurrentProductReferences(kind, input),
      firstPublication: toStorageFirstPublication(publicationAccess),
      enforceUserAuthorization: true,
    }, credentials);
    row = storedRecordToCurrentProductRow(response.record);
  } catch (error) {
    translateStorageWriteConflict(error, kind, id);
  }
  return row;
}

async function save(owner: ProductOwner, credentials: AssistantCredentials, kind: CurrentProductKind, id: string,
  input: CurrentDefinition, revision: number, solePanelId?: string, publicationAccess?: FirstPublicationAccess, client?: PoolClient) {
  const write = async (client: PoolClient) => {
    if (revision !== 0 && "componentId" in input) await validateProjectionForSave(client, owner, credentials, id, input);
    if (solePanelId !== undefined) {
      const users = await findPanelUsers(owner.domainId, "projection", id, client);
      if (users.length !== 1 || users[0]!.id !== solePanelId)
        throw new HttpError(409, "The projection's referencing panels changed. Register again to check its current uses.", "PROJECTION_REUSE_CONFLICT");
    }
    await validateCurrentProductReferences(owner, credentials, kind, id, input, client);
    if (revision === 0) return insertCurrentProduct(client, owner, credentials, kind, id, input, publicationAccess);
    let row: CurrentProductRow;
    try {
      const response = await upsertStoredProduct({
        domainId: owner.domainId,
        kind: toGovernedKind(kind),
        id,
        ownerId: owner.userId,
        name: input.name ?? "",
        status: "ACTIVE",
        expectedRevision: revision,
        definition: input as unknown as Record<string, unknown>,
        references: extractCurrentProductReferences(kind, input),
        enforceUserAuthorization: true,
      }, credentials);
      row = storedRecordToCurrentProductRow(response.record);
    } catch (error) {
      translateStorageWriteConflict(error, kind, id);
    }
    return row;
  };
  if (client) return currentProductRecord(await write(client), true);
  const row = await transaction(async client => {
    await lockProducts(client, owner);
    return write(client);
  });
  await publishCurrentProductChanges(owner.domainId, [{ kind, id }]);
  return currentProductRecord(row, true);
}

export async function publishCurrentProductChanges(domainId: string, changes: readonly { kind: CurrentProductKind; id: string }[]) {
  if (!changes.length) return;
  for (const target of changes) {
    await notifyProductDefinitionChanged({ kind: "definition-changed", domainId, target });
  }
}

/** With a caller-owned transaction, the caller holds the product lock and publishes changes after commit. */
export async function saveCurrentProjection(
  owner: ProductOwner, credentials: AssistantCredentials, id: string, request: RegisterProductProjectionRequest, solePanelId?: string, client?: PoolClient,
) {
  const existing = await currentForSave(owner, credentials, "projection", id, request.revision);
  if (!("data" in request)) {
    if (existing?.definition.componentId !== METRIC_CHART_COMPONENT)
      throw new HttpError(400, "Register a chart through its source card", "CHART_SOURCE_REGISTRATION_REQUIRED");
    const { name, description, visibility, revision } = request;
    const current = chartProjectionSchema.parse(currentProductRecord(existing, true));
    const { id: _id, domainId: _domainId, ownerId: _ownerId, revision: _revision, editable: _editable,
      createdAt: _createdAt, updatedAt: _updatedAt, ...definition } = current;
    return productProjectionSchema.parse(await save(owner, credentials, "projection", id,
      { ...definition, name, description, visibility }, revision, solePanelId, undefined, client));
  }
  if (existing?.definition.componentId === METRIC_CHART_COMPONENT)
    throw new HttpError(400, "A registered chart cannot change its component, metric or source", "CHART_SOURCE_IMMUTABLE");
  const { revision, publicationAccess, ...input } = request;
  requireOrdinaryProjection(input);
  return productProjectionSchema.parse(await save(owner, credentials, "projection", id, input, revision, solePanelId, publicationAccess, client));
}

/** With a caller-owned transaction, the caller holds the product lock and publishes changes after commit. */
export async function saveCurrentPanel(owner: ProductOwner, credentials: AssistantCredentials, id: string, input: ProductPanelInput, revision: number, publicationAccess?: FirstPublicationAccess, client?: PoolClient) {
  await currentForSave(owner, credentials, "panel", id, revision);
  return productPanelSchema.parse(await save(owner, credentials, "panel", id, input, revision, undefined, publicationAccess, client));
}

type ApplicationReferences = (ApplicationPanelReferencesRequest & { registrant: AssistantCredentials })
  | (Omit<ApplicationPanelReferencesRequest, "domainId"> & { domainId: null });

/** Validate a domain declaration for its registrant, or a built-in declaration at startup. */
export async function validateApplicationPanelReferences(request: ApplicationReferences, locale?: string, client?: PoolClient,
  proposed?: { panels: ReadonlyMap<string, ProductPanelInput>; projections: ReadonlyMap<string, ProductProjectionInput> }) {
  const { domainId, framePanelId, uses, delivery, theme, frameConversationEntryIds } = request;
  const effectiveLocale = locale ?? ("registrant" in request ? request.registrant.locale : undefined);
  if (theme) {
    const [issue] = themeOverrideProblems(theme);
    if (issue) {
      const params = { mode: issue.mode, name: issue.name };
      throw new HttpError(
        400,
        tForLocale(effectiveLocale, "panels.productCatalog.validation.invalidApplicationTheme", {
          ...params,
          reason: issue.message,
        }),
        "INVALID_PANEL_THEME",
        params,
        { localized: true, params },
      );
    }
  }
  if (framePanelId === undefined && !uses.length && !delivery.panels.length && !delivery.projections.length
    && !frameConversationEntryIds?.length) return;
  if (client) return validateApplicationReferences(client, request, effectiveLocale, proposed);
  await transaction(async client => {
    if (domainId !== null) await lockProducts(client, { domainId });
    await validateApplicationReferences(client, request, effectiveLocale, proposed);
  });
}

async function validateApplicationReferences(client: PoolClient,
  request: ApplicationReferences, locale?: string,
  proposed?: { panels: ReadonlyMap<string, ProductPanelInput>; projections: ReadonlyMap<string, ProductProjectionInput> }) {
  const { domainId, framePanelId, uses, delivery } = request;
  const panels = new Map<string, Pick<ProductPanel, "manifest" | "content">>();
  const projections = new Set<string>();
  const frameConversationEntryIds = request.frameConversationEntryIds ?? [];
  const pending = new Set(uses.map(use => use.panelId));
  if (framePanelId !== undefined) pending.add(framePanelId);
  if (frameConversationEntryIds.length) pending.add(PLATFORM_CONVERSATION_PANEL_ID);
  const storedRoots = [...pending].filter(id => !proposed?.panels.has(id));
  const roots = await findCurrentProducts(domainId, "panel", storedRoots);
  const rootRows = storedRoots.map(panelId => {
    const row = roots.get(panelId);
    if (!row) throw missingApplicationPanel(panelId, locale);
    return row;
  });
  if (request.domainId !== null && rootRows.length) {
    const { decisions } = await currentDefinitionAccess("panel", rootRows, request.domainId, request.registrant, false);
    for (const [index, decision] of decisions.entries()) {
      if (!decision.allowed) {
        const panelId = rootRows[index].id;
        throw new HttpError(
          403,
          tForLocale(locale, "panels.productCatalog.validation.panelUseForbidden", { panelId }),
          decision.code,
          { panelId },
          { localized: true, params: { panelId } },
        );
      }
    }
  }
  for (const panelId of pending) {
    let panel: Pick<ProductPanel, "manifest" | "content" | "name"> | undefined = proposed?.panels.get(panelId);
    if (!panel) {
      const row = roots.get(panelId) ?? await findCurrentProduct(domainId, "panel", panelId);
      if (!row) throw missingApplicationPanel(panelId, locale);
      const definition = storedPanelAuthoringDefinition(row.definition);
      panel = (row.domainId === null ? builtinProductPanelInputSchema : productPanelInputSchema).parse(definition);
    }
    panels.set(panelId, panel);
    for (const { target } of collectReferences(panel, new Map())) {
      (target.kind === "panel" ? pending : projections).add(target.id);
    }
  }

  const projectionRows = await findCurrentProducts(domainId, "projection", [...projections].filter(id => !proposed?.projections.has(id)));
  const chatProjectionIds = new Set(
    [...projectionRows.values()]
      .filter(row => {
        const def = row.definition;
        return def && typeof def === "object" && !Array.isArray(def) && "componentId" in def
          && (def as { componentId?: unknown }).componentId === AGENT_CHAT_COMPONENT;
      })
      .map(row => row.id),
  );
  for (const [id, definition] of proposed?.projections ?? []) {
    if (definition.componentId === AGENT_CHAT_COMPONENT) chatProjectionIds.add(id);
  }
  function panelContainsAgentChat(panelId: string, seen = new Set<string>()): boolean {
    if (seen.has(panelId)) return false;
    seen.add(panelId);
    const panel = panels.get(panelId);
    if (!panel) return false;
    return collectReferences(panel, new Map()).some(({ target }) => target.kind === "projection"
      ? chatProjectionIds.has(target.id)
      : panelContainsAgentChat(target.id, seen));
  }

  const frameHasAgentChat = framePanelId !== undefined && chatProjectionIds.size > 0 && panelContainsAgentChat(framePanelId);
  if (frameConversationEntryIds.length && !panelContainsAgentChat(PLATFORM_CONVERSATION_PANEL_ID)) {
    throw new HttpError(
      400,
      tForLocale(locale, "panels.productCatalog.validation.frameConversationPanelRequired"),
      "INVALID_FRAME_CONVERSATION_ENTRY",
      undefined,
      { localized: true },
    );
  }
  const frame = framePanelId === undefined ? undefined : panels.get(framePanelId)!;
  let definitions: Awaited<ReturnType<typeof assistantStore.agents>> | undefined;
  for (const use of uses) {
    const entryHasAgentChat = chatProjectionIds.size > 0 && panelContainsAgentChat(use.panelId);
    if (frameHasAgentChat && entryHasAgentChat) {
      const params = { entryId: use.id };
      throw new HttpError(
        400,
        tForLocale(locale, "panels.productCatalog.validation.entryDualAgentChat", params),
        "INVALID_PANEL_ENTRY_DUAL_AGENT_CHAT",
        params,
        { localized: true, params },
      );
    }
    if (entryHasAgentChat && use.pageComposer !== "none") {
      const params = { entryId: use.id };
      throw new HttpError(
        400,
        tForLocale(locale, "panels.productCatalog.validation.entryPageComposerRequired", params),
        "INVALID_PANEL_ENTRY_PAGE_COMPOSER",
        params,
        { localized: true, params },
      );
    }
    const { state } = panels.get(use.panelId)!.manifest;
    for (const [name, ref] of Object.entries(use.inputs ?? {})) {
      if ("frameState" in ref && frame === undefined) {
        const params = { entryId: use.id, inputName: name, frameState: ref.frameState };
        throw new HttpError(
          400,
          tForLocale(locale, "panels.productCatalog.validation.entryInputRequiresFrame", params),
          "INVALID_PANEL_ENTRY_INPUT",
          params,
          { localized: true, params },
        );
      }
      const field = state[name];
      const source = "frameState" in ref ? frame?.manifest.state[ref.frameState] : undefined;
      if (!field?.external || !("literal" in ref
        ? matchesDirectPanelValue(field.type, ref.literal)
        : source?.external && panelPortAccepts(field.type, source.type))) {
        const params = { entryId: use.id, inputName: name };
        throw new HttpError(
          400,
          tForLocale(locale, "panels.productCatalog.validation.entryInputIncompatible", params),
          "INVALID_PANEL_ENTRY_INPUT",
          params,
          { localized: true, params },
        );
      }
    }
    if (!proposed && domainId !== null && use.inputs && Object.keys(use.inputs).length) {
      await readCandidateEntryDependencies(domainId, [{
        entryId: use.id,
        roots: {
          panelIds: [use.panelId],
          agentIds: [],
          boundPanelRoot: { panelId: use.panelId, inputs: use.inputs, alsoUnbound: false },
        },
      }]);
    }

    const { defaultAgent } = use;
    if (!defaultAgent || domainId === null) continue;
    if (!definitions) {
      definitions = await assistantStore.channelAgents(domainId);
    }
    const unavailable = (reason: "missing" | "disabled" | "missingSkill" | "wrongApplication") => new HttpError(
      409,
      tForLocale(locale, `panels.productCatalog.defaultAgent.${reason}`),
      "PAGE_DEFAULT_AGENT_UNAVAILABLE",
      { useId: use.id },
      { localized: true, params: { useId: use.id } },
    );
    const choice = resolveDefaultAgent(definitions, defaultAgent);
    if ("reason" in choice) throw unavailable(choice.reason);
    if (choice.agent.application_id !== "agents") throw unavailable("wrongApplication");

    if (!(await skillsDeclareCallback(domainId, configuredAssistantSkills(choice.agent), "page-control", locale)))
      throw unavailable("missingSkill");
  }
  for (const id of delivery.panels) {
    if (!panels.has(id)) {
      const params = { panelId: id };
      throw new HttpError(
        400,
        tForLocale(locale, "panels.productCatalog.validation.deliveryPanelUnreachable", params),
        "INVALID_PANEL_DELIVERY",
        params,
        { localized: true, params },
      );
    }
  }
  for (const id of delivery.projections) {
    if (!projections.has(id)) {
      const params = { projectionId: id };
      throw new HttpError(
        400,
        tForLocale(locale, "panels.productCatalog.validation.deliveryProjectionUnreachable", params),
        "INVALID_PANEL_DELIVERY",
        params,
        { localized: true, params },
      );
    }
  }

  const assetTargets: PanelAssetCheckTarget[] = [];
  let hasAssetRefs = false;
  for (const [panelId, panel] of panels) {
    const scanned = scanPanelContentAssetReferences(
      { html: panel.content.html, ...(panel.content.style !== undefined && { style: panel.content.style }) },
      { html: `panel '${panelId}' (panel.html)`, style: `panel '${panelId}' (panel.css)` },
    );
    if (scanned.all.length > 0) hasAssetRefs = true;
    assetTargets.push({
      fileLabelHtml: `panel '${panelId}' (panel.html)`,
      fileLabelStyle: `panel '${panelId}' (panel.css)`,
      html: panel.content.html,
      ...(panel.content.style !== undefined && { style: panel.content.style }),
    });
  }
  if (hasAssetRefs) {
    const manifest = domainId !== null && "applicationId" in request && request.applicationId
      ? await applicationAssetsStore.listManifest(domainId, request.applicationId, client)
      : {};
    assertPanelAssetReferencesExist(assetTargets, new Set(Object.keys(manifest)), locale);
  }

}

function missingApplicationPanel(panelId: string, locale?: string) {
  const params = { panelId };
  return new HttpError(
    400,
    tForLocale(locale, "panels.productCatalog.validation.panelNotFound", params),
    "INVALID_PANEL_REFERENCE",
    params,
    { localized: true, params },
  );
}

import { z } from "zod";
import {
  dashboardCardPrimaryKey,
  dashboardReplaceLayoutSchema,
  type DashboardDetail,
  type DashboardGroup,
  parseDashboardCardPrimaryKey,
} from "@ontomato/contracts/dashboard";
import { formFieldKey, formFieldPointer, type FormFieldError } from "@ontomato/contracts/form-fields";
import { panelFormSaveInputSchema, type PanelFormSaveInput } from "@ontomato/contracts/panel-projection";
import {
  CREATE_DASHBOARD,
  CREATE_DASHBOARD_GROUP,
  DASHBOARD,
  DASHBOARD_CARD,
  DELETE_DASHBOARD,
  DELETE_DASHBOARD_CARD,
  DELETE_DASHBOARD_GROUP,
  RENAME_DASHBOARD,
  RENAME_DASHBOARD_CARD,
  RENAME_DASHBOARD_GROUP,
  SAVE_DASHBOARD_LAYOUT,
} from "@ontomato/contracts/platform-object-types";
import { CHART_SOURCE_IN_USE } from "@ontomato/contracts/product-panels";
import type { HttpError } from "../../utils/errors";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import type { DeclaredOperation, OperationOwner, OwnerOperationCalls } from "../product-panels/owner-operation";
import type {
  PanelImpactInspector,
  PanelOperationHost,
  PanelRecordTarget,
  SinglePanelOperationOutcome,
} from "../product-panels/server-operations";
import { findGroup, getOwnedDashboard } from "./access";
import { dashboardOperationText } from "./panel-operation-locales";
import { DashboardMetricClient } from "./metric-client";
import { metricCardParameterForm, saveMetricCardParameters } from "./metric-data";
import {
  applyDashboardDraftPatch,
  createDashboardDimension,
  createEmptyDashboard,
  deleteDashboardById,
  deleteDashboardCard,
  deleteDashboardDimension,
  renameDashboard,
  renameDashboardCard,
  renameDashboardDimension,
  replaceDashboardLayout,
} from "./mutations";

const nameInputSchema = z.object({
  name: z.string().trim().min(1).max(200),
}).strict();

const createGroupInputSchema = z.object({
  title: z.string().trim().min(1).max(200),
  insertIndex: z.number().int().min(0).optional(),
}).strict();

const renameGroupInputSchema = z.object({
  groupId: z.string().min(1),
  title: z.string().trim(),
}).strict();

const deleteGroupInputSchema = z.object({
  groupId: z.string().min(1),
}).strict();

const draftItemOverrideSchema = z.object({
  title: z.string().trim().min(1).max(200).optional(),
  fileOverride: z.unknown().optional(),
}).passthrough();

const saveLayoutInputSchema = z.object({
  name: z.string().trim().min(1).max(200).optional(),
  groups: dashboardReplaceLayoutSchema.shape.groups.optional(),
  groupRenames: z.record(z.string(), z.string()).optional(),
  itemRenames: z.record(z.string(), z.string()).optional(),
  itemOverrides: z.record(z.string(), draftItemOverrideSchema).optional(),
}).strict().refine(
  (data) => Boolean(data.groups || data.name || data.groupRenames || data.itemRenames || data.itemOverrides),
  { message: "Layout update requires groups or draft patch fields" },
);

const emptyInputSchema = z.object({}).strict();
const idResultSchema = z.object({ id: z.string() }).strict();
const namedIdResultSchema = z.object({ id: z.string(), name: z.string() }).strict();
const groupResultSchema = z.object({ id: z.string(), title: z.string() }).strict();
const groupIdResultSchema = z.object({ groupId: z.string() }).strict();
const renamedGroupResultSchema = z.object({ groupId: z.string(), title: z.string() }).strict();
const cardResultSchema = z.object({ dashboardId: z.string(), cardId: z.string() }).strict();
const renamedCardResultSchema = z.object({ dashboardId: z.string(), cardId: z.string(), name: z.string() }).strict();
const savedCardParametersResultSchema = z.object({
  dashboardId: z.string(),
  cardId: z.string(),
  revision: z.string(),
}).strict();

function dashboardRefusal(error: HttpError, host: PanelOperationHost): Extract<SinglePanelOperationOutcome, { kind: "refusal" }> {
  if (error.code === CHART_SOURCE_IN_USE) {
    const { projectionIds } = error.details as { projectionIds: string[] };
    const locale = host.locale ?? host.executor.credentials.locale;
    return {
      kind: "refusal",
      code: error.code,
      message: dashboardOperationText(locale, "panels.dashboard.errors.chartSourceInUse", { count: projectionIds.length }),
      details: { projectionIds },
    };
  }
  return { kind: "refusal", code: error.code || "INVALID_REQUEST", message: error.message };
}

function parameterRefusal(error: HttpError, host: PanelOperationHost): Extract<SinglePanelOperationOutcome, { kind: "refusal" }> {
  const locale = host.locale ?? host.executor.credentials.locale;
  if (error.code === "METRIC_PARAMETERS_INVALID") {
    const errors = (error.details as { errors?: FormFieldError[] } | undefined)?.errors;
    return {
      kind: "refusal",
      code: error.code,
      message: dashboardOperationText(locale, "panels.dashboard.errors.invalidParameters"),
      ...(Array.isArray(errors) && errors.length > 0 && { errors: mapParameterErrors(errors) }),
    };
  }
  if (error.code === "METRIC_SPEC_CHANGED") return {
    kind: "refusal", code: error.code,
    message: dashboardOperationText(locale, "panels.dashboard.errors.metricSpecChanged"),
  };
  return dashboardRefusal(error, host);
}

async function dashboardLabel(host: PanelOperationHost, target: PanelRecordTarget): Promise<string> {
  const { userId, domainId } = host.initiator.owner;
  const detail = await getOwnedDashboard(userId, domainId, target.primaryKey);
  return detail.name;
}

async function cardLabel(host: PanelOperationHost, target: PanelRecordTarget): Promise<string> {
  const { userId, domainId } = host.initiator.owner;
  const { dashboardId, cardId } = parseDashboardCardPrimaryKey(target.primaryKey);
  const detail = await getOwnedDashboard(userId, domainId, dashboardId);
  const card = detail.groups.flatMap(group => [...group.charts, ...group.metrics, ...(group.tables ?? [])]).find(item => item.id === cardId);
  return card?.name ?? cardId;
}

function dashboardCards(group: DashboardGroup) {
  return [...group.metrics, ...group.charts, ...(group.tables ?? [])];
}

function dashboardImpact(detail: DashboardDetail, cards: ReturnType<typeof dashboardCards>, summary: string) {
  return {
    summary,
    total: Math.max(1, cards.length),
    objects: cards.length > 0
      ? cards.map(card => ({
          target: { objectType: DASHBOARD_CARD, primaryKey: dashboardCardPrimaryKey({ dashboardId: detail.id, cardId: card.id }) },
          label: card.name,
        }))
      : [{ target: { objectType: DASHBOARD, primaryKey: detail.id }, label: detail.name }],
  };
}

const deleteDashboardImpact: PanelImpactInspector["inspect"] = async (host, [call]) => {
  const { primaryKey } = call.target as PanelRecordTarget;
  const { userId, domainId } = host.initiator.owner;
  const detail = await getOwnedDashboard(userId, domainId, primaryKey);
  const cards = detail.groups.flatMap(dashboardCards);
  return dashboardImpact(detail, cards, dashboardOperationText(host.locale, "panels.dashboard.confirmation.deleteDashboardImpact", {
    name: detail.name,
    count: cards.length,
  }));
};

const deleteGroupImpact: PanelImpactInspector["inspect"] = async (host, [call]) => {
  const { primaryKey } = call.target as PanelRecordTarget;
  const { groupId } = call.input as z.infer<typeof deleteGroupInputSchema>;
  const { userId, domainId } = host.initiator.owner;
  const detail = await getOwnedDashboard(userId, domainId, primaryKey);
  const group = findGroup(detail, groupId);
  const cards = dashboardCards(group);
  const title = group.title || dashboardOperationText(host.locale, "panels.dashboard.untitledGroup");
  return dashboardImpact(detail, cards, dashboardOperationText(host.locale, "panels.dashboard.confirmation.deleteGroupImpact", {
    title,
    count: cards.length,
  }));
};

const deleteCardImpact: PanelImpactInspector["inspect"] = async (host, [call]) => {
  const target = call.target as PanelRecordTarget;
  const name = await cardLabel(host, target);
  return {
    summary: dashboardOperationText(host.locale, "panels.dashboard.confirmation.deleteCardImpact", { name }),
    total: 1,
    objects: [{ target: { objectType: DASHBOARD_CARD, primaryKey: target.primaryKey }, label: name }],
  };
};

function mapParameterErrors(errors: readonly FormFieldError[]): FormFieldError[] {
  return errors.map(error => {
    const key = formFieldKey(error.field, "/values/");
    return key !== null ? { ...error, field: formFieldPointer("/", key) } : error;
  });
}

async function saveCardParameters(host: PanelOperationHost, target: PanelRecordTarget, input: PanelFormSaveInput) {
  const { dashboardId, cardId } = parseDashboardCardPrimaryKey(target.primaryKey);
  const { values, revision, submittedFields } = input;
  const { owner, credentials } = host.executor;
  const client = new DashboardMetricClient(owner.domainId, credentials);
  const currentForm = await metricCardParameterForm(owner, { dashboardId, cardId }, client);
  const readOnlySet = new Set(currentForm.readOnly);
  const submittedSet = submittedFields !== undefined ? new Set(submittedFields) : null;
  const stringValues: Record<string, string> = {};
  for (const [key, rawValue] of Object.entries(values)) {
    if (readOnlySet.has(key)) continue;
    if (submittedSet !== null && !submittedSet.has(formFieldPointer("/", key))) continue;
    if (typeof rawValue === "string") stringValues[key] = rawValue;
    else if (rawValue !== null && rawValue !== undefined) stringValues[key] = String(rawValue);
  }
  const effectiveRevision = revision !== undefined ? String(revision) : currentForm.revision;
  const saved = await saveMetricCardParameters(
    owner, { dashboardId, cardId, revision: effectiveRevision, values: stringValues }, client,
  );
  return { dashboardId, cardId, revision: saved.revision };
}

const dashboardAction = {
  kind: "action",
  objectType: DASHBOARD,
  target: { source: "input", input: "dashboard" },
  targetLabelCall: "dashboard",
} as const;
const cardAction = {
  kind: "action",
  objectType: DASHBOARD_CARD,
  target: { source: "input", input: "card" },
  targetLabelCall: "card",
} as const;
const targetObject = { from: "target" };
const createdDashboard = { from: "data.id", objectType: DASHBOARD };
const parentDashboard = { from: "data.dashboardId", objectType: DASHBOARD };
const dashboardResult = { objects: [targetObject], objectTypes: [DASHBOARD] };
const dashboardAndCards = [DASHBOARD, DASHBOARD_CARD];
const dashboardWithCardsResult = { ...dashboardResult, objectTypes: dashboardAndCards };
const cardResult = { objects: [parentDashboard, targetObject], objectTypes: dashboardAndCards };
const dashboardName = { name: { titleKey: "panels.dashboard.fields.name" } };

type WriteCall = OwnerOperationCalls["writes"][string];
type DashboardWriteTarget<Target extends DeclaredOperation["target"]> =
  Target extends { source: "none" } ? null : PanelRecordTarget;

function dashboardWrite<Target extends DeclaredOperation["target"], Input extends Record<string, unknown>>(
  operation: Omit<DeclaredOperation, "effect" | "batch" | "permission" | "inputSchema" | "resultSchema" | "call" | "target">
    & { target: Target },
  inputSchema: z.ZodType<Input>,
  resultSchema: z.ZodTypeAny,
  write: (host: PanelOperationHost, target: NoInfer<DashboardWriteTarget<Target>>, input: Input) => ReturnType<WriteCall>,
) {
  const schema = (value: z.ZodTypeAny) => cachedZodToRuntimeJsonSchema(value, { effectStrategy: "input" });
  const declaration: DeclaredOperation = {
    ...operation, effect: "write", batch: false, permission: [],
    inputSchema: schema(inputSchema), resultSchema: schema(resultSchema),
    call: { name: operation.id, refusal: operation.kind === "form.save" ? "parameters" : "dashboard" },
  };
  const execute = (host: PanelOperationHost, target: DashboardWriteTarget<Target>, input: Record<string, unknown>) =>
    write(host, target, input as Input);
  return { declaration, inputSchema, execute };
}

const writes = [
  dashboardWrite({
    id: CREATE_DASHBOARD, kind: "action", objectType: DASHBOARD, target: { source: "none" },
    labelKey: "panels.dashboard.operations.create", fields: dashboardName,
    result: {
      objects: [createdDashboard], objectTypes: [DASHBOARD], created: createdDashboard,
      message: { key: "panels.dashboard.messages.created", params: { name: { from: "data.name" } } },
    },
  }, nameInputSchema, namedIdResultSchema, ({ executor: { owner } }, _target, { name }) =>
    createEmptyDashboard(owner.userId, owner.domainId, { name })),
  dashboardWrite({
    ...dashboardAction, id: RENAME_DASHBOARD, labelKey: "panels.dashboard.operations.rename", fields: dashboardName,
    doneKey: "panels.dashboard.messages.renamed",
    result: {
      ...dashboardResult, message: { key: "panels.dashboard.messages.renamed", params: { name: { from: "data.name" } } },
    },
  }, nameInputSchema, namedIdResultSchema, async ({ executor: { owner } }, { primaryKey: id }, { name }) => {
    await renameDashboard(owner.userId, owner.domainId, { id, name });
    return { id, name };
  }),
  dashboardWrite({
    ...dashboardAction, id: DELETE_DASHBOARD, labelKey: "panels.dashboard.operations.delete",
    doneKey: "panels.dashboard.messages.deleted", impact: { call: "deleteDashboard" }, result: dashboardWithCardsResult,
  }, emptyInputSchema, idResultSchema, async ({ executor: { owner } }, { primaryKey: id }) => {
    await deleteDashboardById(owner.userId, owner.domainId, { id });
    return { id };
  }),
  dashboardWrite({
    ...dashboardAction, id: SAVE_DASHBOARD_LAYOUT, labelKey: "panels.dashboard.operations.saveLayout",
    doneKey: "panels.dashboard.messages.layoutSaved", result: dashboardWithCardsResult,
  }, saveLayoutInputSchema, idResultSchema, async ({ executor: { owner, credentials } }, { primaryKey: id }, patch) => {
    if (patch.groups) {
      await replaceDashboardLayout(owner.userId, owner.domainId, { id, groups: patch.groups }, credentials, patch.name);
    } else {
      await applyDashboardDraftPatch(owner.userId, owner.domainId, id, patch, credentials);
    }
    return { id };
  }),
  dashboardWrite({
    ...dashboardAction, id: CREATE_DASHBOARD_GROUP, labelKey: "panels.dashboard.operations.createGroup",
    fields: {
      title: { titleKey: "panels.dashboard.fields.groupTitle" }, insertIndex: { titleKey: "panels.dashboard.fields.insertIndex" },
    },
    result: {
      ...dashboardResult, message: { key: "panels.dashboard.messages.groupCreated", params: { title: { from: "data.title" } } },
    },
  }, createGroupInputSchema, groupResultSchema, ({ executor: { owner } }, { primaryKey: id }, { title, insertIndex }) =>
    createDashboardDimension(owner.userId, owner.domainId, { id, dimensionName: title, insertIndex })),
  dashboardWrite({
    ...dashboardAction, id: RENAME_DASHBOARD_GROUP, labelKey: "panels.dashboard.operations.renameGroup",
    fields: { title: { titleKey: "panels.dashboard.fields.groupTitle" } },
    result: {
      ...dashboardWithCardsResult,
      message: {
        key: "panels.dashboard.messages.groupRenamed",
        params: { title: { from: "data.title", emptyKey: "panels.dashboard.untitledGroup" } },
      },
    },
  }, renameGroupInputSchema, renamedGroupResultSchema, async ({ executor: { owner } }, { primaryKey: id }, { groupId, title }) => {
    await renameDashboardDimension(owner.userId, owner.domainId, { id, groupId, dimensionName: title });
    return { groupId, title };
  }),
  dashboardWrite({
    ...dashboardAction, id: DELETE_DASHBOARD_GROUP, labelKey: "panels.dashboard.operations.deleteGroup",
    impact: { call: "deleteGroup" },
    result: { ...dashboardWithCardsResult, message: { key: "panels.dashboard.messages.groupDeleted" } },
  }, deleteGroupInputSchema, groupIdResultSchema, async ({ executor: { owner } }, { primaryKey: id }, { groupId }) => {
    await deleteDashboardDimension(owner.userId, owner.domainId, { id, groupId });
    return { groupId };
  }),
  dashboardWrite({
    ...cardAction, id: RENAME_DASHBOARD_CARD, labelKey: "panels.dashboard.operations.renameCard",
    fields: { name: { titleKey: "panels.dashboard.fields.cardName" } },
    doneKey: "panels.dashboard.messages.cardRenamed",
    result: { ...cardResult, message: { key: "panels.dashboard.messages.cardRenamed", params: { name: { from: "data.name" } } } },
  }, nameInputSchema, renamedCardResultSchema, async ({ executor: { owner } }, { primaryKey }, { name }) => {
    const card = parseDashboardCardPrimaryKey(primaryKey);
    await renameDashboardCard(owner.userId, owner.domainId, { ...card, name });
    return { ...card, name };
  }),
  dashboardWrite({
    ...cardAction, id: DELETE_DASHBOARD_CARD, labelKey: "panels.dashboard.operations.deleteCard",
    doneKey: "panels.dashboard.messages.cardDeleted", impact: { call: "deleteCard" }, result: cardResult,
  }, emptyInputSchema, cardResultSchema, async ({ executor: { owner } }, { primaryKey }) => {
    const card = parseDashboardCardPrimaryKey(primaryKey);
    await deleteDashboardCard(owner.userId, owner.domainId, card);
    return card;
  }),
  dashboardWrite({
    id: `${DASHBOARD_CARD}.save`, kind: "form.save", objectType: DASHBOARD_CARD, target: { source: "draft" },
    labelKey: "panels.dashboard.operations.saveCardParameters", create: false,
    result: {
      objects: [targetObject, parentDashboard], objectTypes: [DASHBOARD_CARD],
      message: { key: "panels.dashboard.messages.parametersSaved" },
    },
  }, panelFormSaveInputSchema, savedCardParametersResultSchema, saveCardParameters),
];

export const dashboardOperationOwner: OperationOwner = {
  operations: writes.map(({ declaration }) => declaration),
  text: dashboardOperationText,
  inputSchemas: Object.fromEntries(writes.map(({ declaration, inputSchema }) => [declaration.id, inputSchema])),
  calls: {
    writes: Object.fromEntries(writes.map(({ declaration, execute }) => [declaration.id, execute])),
    labels: { dashboard: dashboardLabel, card: cardLabel },
    refusals: { dashboard: dashboardRefusal, parameters: parameterRefusal },
    impacts: { deleteDashboard: deleteDashboardImpact, deleteGroup: deleteGroupImpact, deleteCard: deleteCardImpact },
  },
};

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
import { tForLocale as dashboardOperationText } from "../../i18n";
import {
  defaultDraftInput,
  describeSchemaFields,
  doneMessage,
  inspectImpact,
  runWithHttpRefusal,
  selectedTargetSchema,
  targetIdentity,
  type LocalSchemaFieldCopy,
} from "../product-panels/local-operations";
import type {
  PanelImpactInspector,
  PanelOperationHost,
  PanelRecordTarget,
  PanelWriteServerOperation,
  SinglePanelOperationOutcome,
} from "../product-panels/server-operations";
import { findGroup, getOwnedDashboard } from "./access";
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

const dashboardTargetSchema = selectedTargetSchema(DASHBOARD);
const cardTargetSchema = selectedTargetSchema(DASHBOARD_CARD);
const dashboardAndCards = [DASHBOARD, DASHBOARD_CARD];
const dashboardNameFields: LocalSchemaFieldCopy = { name: { titleKey: "panels.dashboard.fields.name" } };

function hostLocale(host: PanelOperationHost) {
  return host.locale ?? host.executor.credentials.locale;
}

function dashboardActionOperation<Input extends Record<string, unknown>, Data extends Record<string, unknown>>(config: {
  id: string;
  objectType: string;
  targetInput: string;
  targetSchema: z.ZodType<PanelRecordTarget>;
  targetLabel: (host: PanelOperationHost, target: PanelRecordTarget) => Promise<string>;
  labelKey: string;
  doneKey?: string;
  fields?: LocalSchemaFieldCopy;
  impact?: PanelImpactInspector["inspect"];
  inputSchema: z.ZodType<Input>;
  resultSchema: z.ZodType<Data>;
  execute: (host: PanelOperationHost, target: PanelRecordTarget, input: Input) => Promise<SinglePanelOperationOutcome>;
}): PanelWriteServerOperation {
  return {
    handlerRef: config.id,
    binding: { kind: "PlatformOperation", id: config.id },
    labelKey: config.labelKey,
    kind: "action",
    effect: "write",
    batch: false,
    targetType: config.objectType,
    targetInput: config.targetInput,
    targetSchema: config.targetSchema,
    targetLabel: config.targetLabel,
    ...(config.doneKey && { done: doneMessage(config.doneKey) }),
    ...(config.impact && { inspectImpact: inspectImpact(config.id, config.impact) }),
    ...(config.fields && {
      describeLocalInputSchema: (locale?: string) => describeSchemaFields(config.inputSchema, config.fields!, locale),
    }),
    inputSchema: config.inputSchema,
    resultSchema: config.resultSchema,
    execute(host, target, input) {
      return runWithHttpRefusal(async () => {
        const parsed = config.inputSchema.parse(input);
        const outcome = await config.execute(host, target as PanelRecordTarget, parsed);
        if (outcome.kind === "success") config.resultSchema.parse(outcome.data);
        return outcome;
      }, error => dashboardRefusal(error, host));
    },
  };
}

export const dashboardOperations: readonly PanelWriteServerOperation[] = [
  {
    handlerRef: CREATE_DASHBOARD,
    binding: { kind: "PlatformOperation", id: CREATE_DASHBOARD },
    labelKey: "panels.dashboard.operations.create",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: DASHBOARD,
    targetSchema: z.null(),
    describeLocalInputSchema: (locale?: string) => describeSchemaFields(nameInputSchema, dashboardNameFields, locale),
    inputSchema: nameInputSchema,
    resultSchema: namedIdResultSchema,
    execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const { name } = nameInputSchema.parse(input);
        const data = namedIdResultSchema.parse(await createEmptyDashboard(host.executor.owner.userId, host.executor.owner.domainId, { name }));
        const created = { objectType: DASHBOARD, primaryKey: data.id };
        return {
          kind: "success",
          data,
          created,
          message: dashboardOperationText(hostLocale(host), "panels.dashboard.messages.created", { name: data.name }),
          affected: { objects: [created], objectTypes: [DASHBOARD] },
        };
      }, error => dashboardRefusal(error, host));
    },
  },
  dashboardActionOperation({
    id: RENAME_DASHBOARD,
    objectType: DASHBOARD,
    targetInput: "dashboard",
    targetSchema: dashboardTargetSchema,
    targetLabel: dashboardLabel,
    labelKey: "panels.dashboard.operations.rename",
    doneKey: "panels.dashboard.messages.renamed",
    fields: dashboardNameFields,
    inputSchema: nameInputSchema,
    resultSchema: namedIdResultSchema,
    async execute(host, target, { name }) {
      const id = target.primaryKey;
      await renameDashboard(host.executor.owner.userId, host.executor.owner.domainId, { id, name });
      return {
        kind: "success",
        data: { id, name },
        message: dashboardOperationText(hostLocale(host), "panels.dashboard.messages.renamed", { name }),
        affected: { objects: [targetIdentity(target)], objectTypes: [DASHBOARD] },
      };
    },
  }),
  dashboardActionOperation({
    id: DELETE_DASHBOARD,
    objectType: DASHBOARD,
    targetInput: "dashboard",
    targetSchema: dashboardTargetSchema,
    targetLabel: dashboardLabel,
    labelKey: "panels.dashboard.operations.delete",
    doneKey: "panels.dashboard.messages.deleted",
    impact: deleteDashboardImpact,
    inputSchema: emptyInputSchema,
    resultSchema: idResultSchema,
    async execute(host, target) {
      const id = target.primaryKey;
      await deleteDashboardById(host.executor.owner.userId, host.executor.owner.domainId, { id });
      return {
        kind: "success",
        data: { id },
        affected: { objects: [targetIdentity(target)], objectTypes: dashboardAndCards },
      };
    },
  }),
  dashboardActionOperation({
    id: SAVE_DASHBOARD_LAYOUT,
    objectType: DASHBOARD,
    targetInput: "dashboard",
    targetSchema: dashboardTargetSchema,
    targetLabel: dashboardLabel,
    labelKey: "panels.dashboard.operations.saveLayout",
    doneKey: "panels.dashboard.messages.layoutSaved",
    inputSchema: saveLayoutInputSchema,
    resultSchema: idResultSchema,
    async execute(host, target, patch) {
      const id = target.primaryKey;
      const { owner, credentials } = host.executor;
      if (patch.groups) {
        await replaceDashboardLayout(owner.userId, owner.domainId, { id, groups: patch.groups }, credentials, patch.name);
      } else {
        await applyDashboardDraftPatch(owner.userId, owner.domainId, id, patch, credentials);
      }
      return {
        kind: "success",
        data: { id },
        affected: { objects: [targetIdentity(target)], objectTypes: dashboardAndCards },
      };
    },
  }),
  dashboardActionOperation({
    id: CREATE_DASHBOARD_GROUP,
    objectType: DASHBOARD,
    targetInput: "dashboard",
    targetSchema: dashboardTargetSchema,
    targetLabel: dashboardLabel,
    labelKey: "panels.dashboard.operations.createGroup",
    fields: {
      title: { titleKey: "panels.dashboard.fields.groupTitle" },
      insertIndex: { titleKey: "panels.dashboard.fields.insertIndex" },
    },
    inputSchema: createGroupInputSchema,
    resultSchema: groupResultSchema,
    async execute(host, target, { title, insertIndex }) {
      const data = await createDashboardDimension(host.executor.owner.userId, host.executor.owner.domainId, {
        id: target.primaryKey,
        dimensionName: title,
        insertIndex,
      });
      return {
        kind: "success",
        data,
        message: dashboardOperationText(hostLocale(host), "panels.dashboard.messages.groupCreated", { title: data.title }),
        affected: { objects: [targetIdentity(target)], objectTypes: [DASHBOARD] },
      };
    },
  }),
  dashboardActionOperation({
    id: RENAME_DASHBOARD_GROUP,
    objectType: DASHBOARD,
    targetInput: "dashboard",
    targetSchema: dashboardTargetSchema,
    targetLabel: dashboardLabel,
    labelKey: "panels.dashboard.operations.renameGroup",
    fields: { title: { titleKey: "panels.dashboard.fields.groupTitle" } },
    inputSchema: renameGroupInputSchema,
    resultSchema: renamedGroupResultSchema,
    async execute(host, target, { groupId, title }) {
      await renameDashboardDimension(host.executor.owner.userId, host.executor.owner.domainId, {
        id: target.primaryKey,
        groupId,
        dimensionName: title,
      });
      const locale = hostLocale(host);
      const displayTitle = title === "" ? dashboardOperationText(locale, "panels.dashboard.untitledGroup") : title;
      return {
        kind: "success",
        data: { groupId, title },
        message: dashboardOperationText(locale, "panels.dashboard.messages.groupRenamed", { title: displayTitle }),
        affected: { objects: [targetIdentity(target)], objectTypes: dashboardAndCards },
      };
    },
  }),
  dashboardActionOperation({
    id: DELETE_DASHBOARD_GROUP,
    objectType: DASHBOARD,
    targetInput: "dashboard",
    targetSchema: dashboardTargetSchema,
    targetLabel: dashboardLabel,
    labelKey: "panels.dashboard.operations.deleteGroup",
    impact: deleteGroupImpact,
    inputSchema: deleteGroupInputSchema,
    resultSchema: groupIdResultSchema,
    async execute(host, target, { groupId }) {
      await deleteDashboardDimension(host.executor.owner.userId, host.executor.owner.domainId, {
        id: target.primaryKey,
        groupId,
      });
      return {
        kind: "success",
        data: { groupId },
        message: dashboardOperationText(hostLocale(host), "panels.dashboard.messages.groupDeleted"),
        affected: { objects: [targetIdentity(target)], objectTypes: dashboardAndCards },
      };
    },
  }),
  dashboardActionOperation({
    id: RENAME_DASHBOARD_CARD,
    objectType: DASHBOARD_CARD,
    targetInput: "card",
    targetSchema: cardTargetSchema,
    targetLabel: cardLabel,
    labelKey: "panels.dashboard.operations.renameCard",
    doneKey: "panels.dashboard.messages.cardRenamed",
    fields: { name: { titleKey: "panels.dashboard.fields.cardName" } },
    inputSchema: nameInputSchema,
    resultSchema: renamedCardResultSchema,
    async execute(host, target, { name }) {
      const card = parseDashboardCardPrimaryKey(target.primaryKey);
      await renameDashboardCard(host.executor.owner.userId, host.executor.owner.domainId, { ...card, name });
      const data = { ...card, name };
      return {
        kind: "success",
        data,
        message: dashboardOperationText(hostLocale(host), "panels.dashboard.messages.cardRenamed", { name }),
        affected: {
          objects: [{ objectType: DASHBOARD, primaryKey: data.dashboardId }, targetIdentity(target)],
          objectTypes: dashboardAndCards,
        },
      };
    },
  }),
  dashboardActionOperation({
    id: DELETE_DASHBOARD_CARD,
    objectType: DASHBOARD_CARD,
    targetInput: "card",
    targetSchema: cardTargetSchema,
    targetLabel: cardLabel,
    labelKey: "panels.dashboard.operations.deleteCard",
    doneKey: "panels.dashboard.messages.cardDeleted",
    impact: deleteCardImpact,
    inputSchema: emptyInputSchema,
    resultSchema: cardResultSchema,
    async execute(host, target) {
      const card = parseDashboardCardPrimaryKey(target.primaryKey);
      await deleteDashboardCard(host.executor.owner.userId, host.executor.owner.domainId, card);
      return {
        kind: "success",
        data: card,
        affected: {
          objects: [{ objectType: DASHBOARD, primaryKey: card.dashboardId }, targetIdentity(target)],
          objectTypes: dashboardAndCards,
        },
      };
    },
  }),
  {
    handlerRef: `${DASHBOARD_CARD}.save`,
    binding: { kind: "PlatformObjectType", id: DASHBOARD_CARD },
    labelKey: "panels.dashboard.operations.saveCardParameters",
    kind: "form.save",
    effect: "write",
    batch: false,
    create: false,
    targetType: DASHBOARD_CARD,
    targetSchema: cardTargetSchema,
    inputSchema: panelFormSaveInputSchema,
    resultSchema: savedCardParametersResultSchema,
    draftInput: defaultDraftInput,
    execute(host, target, input) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        const data = savedCardParametersResultSchema.parse(
          await saveCardParameters(host, recordTarget, panelFormSaveInputSchema.parse(input)),
        );
        return {
          kind: "success",
          data,
          message: dashboardOperationText(hostLocale(host), "panels.dashboard.messages.parametersSaved"),
          affected: {
            objects: [targetIdentity(recordTarget), { objectType: DASHBOARD, primaryKey: data.dashboardId }],
            objectTypes: [DASHBOARD_CARD],
          },
        };
      }, error => parameterRefusal(error, host));
    },
  },
];

import { zodToJsonSchema } from "zod-to-json-schema";
import { runtimeJsonObjectSchema, type RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { formFieldPointer, type FormFieldError, type FormValues } from "@ontomato/contracts/form-fields";
import {
  platformSchedulesPath, platformTaskEnabledSchema, platformTaskInputSchema, platformTaskUpdateSchema,
  type PlatformScheduleForm, type PlatformTask,
} from "@ontomato/contracts/platform-schedules";
import { panelFormSaveInputSchema, type PanelFormDescription, type PanelFormValues } from "@ontomato/contracts/panel-projection";
import { createSchedulesApi, ScheduleRequestError } from "./api";
import type { PlatformSchedulesHost } from "./host";
import { mergeTaskSettings, parseScheduledTaskPanelDraft, scheduledTaskPanelSettings, scheduledTaskPanelSubmission } from "./panel-task-values";
import { scheduledDraftField, scheduleZodFieldErrors } from "./panel-zod-errors";
import { scheduledTaskPanelMessages, scheduledTaskPanelText, scheduledTaskPanelTextEn } from "./panel-text";

export const scheduledTaskPanelSaveSchema = panelFormSaveInputSchema.extend({ revision: platformTaskEnabledSchema.shape.revision }).strict();

const taskCreateBody = runtimeJsonObjectSchema.parse(zodToJsonSchema(platformTaskInputSchema));
const taskUpdateBody = runtimeJsonObjectSchema.parse(zodToJsonSchema(platformTaskUpdateSchema));
type FrequencyVariant = { properties: Record<string, RuntimeJsonObject> };

function withFrequencyMetadata(body: RuntimeJsonObject, valueSchema: RuntimeJsonObject): RuntimeJsonObject {
  const result = structuredClone(body);
  const properties = result.properties as { frequency: { anyOf: FrequencyVariant[] } };
  const variants = properties.frequency.anyOf;
  for (const { properties: ownerFields } of valueSchema.anyOf as FrequencyVariant[]) {
    const variant = variants.find(({ properties: variantProperties }) => variantProperties.kind!.const === ownerFields.kind!.const)!;
    for (const [key, { minimum, maximum }] of Object.entries(ownerFields)) {
      if (minimum !== undefined) variant.properties[key]!.minimum = minimum;
      if (maximum !== undefined) variant.properties[key]!.maximum = maximum;
    }
  }
  return result;
}

export function scheduledTaskSaveDescription(id: string, frequencyValueSchema: RuntimeJsonObject): PanelFormDescription["save"] {
  return {
    method: "PUT",
    path: `${platformSchedulesPath}/${encodeURIComponent(id)}`,
    bodySchema: withFrequencyMetadata(taskUpdateBody, frequencyValueSchema),
  };
}

export function scheduledTaskCreateDescription(enabled: boolean, frequencyValueSchema: RuntimeJsonObject): PanelFormDescription["save"] {
  return {
    method: "POST",
    path: `${platformSchedulesPath}?enabled=${enabled}`,
    bodySchema: withFrequencyMetadata(taskCreateBody, frequencyValueSchema),
  };
}

export function taskInput(
  settings: ReturnType<typeof scheduledTaskPanelSettings>, application?: { values: FormValues; formRevision: string },
) {
  const { title, description, targetKind, appId, targetId, frequency, timeZone, notifyEmail, executorId, coauthorIds, capabilityContent } = settings;
  const common = { title, description, frequency, timeZone, notifyEmail: notifyEmail?.trim() || null, executorId, coauthorIds };
  const activation = targetKind === "application"
    ? { kind: "application" as const, id: appId, formRevision: application?.formRevision, values: application?.values }
    : targetKind === "action"
      ? { kind: "action" as const, id: targetId, ...capabilityContent }
      : { kind: "workflow" as const, id: targetId, ...capabilityContent };
  return { ...common, content: { source: { kind: "schedule" as const }, activation } };
}

export function taskInputField(path: readonly (string | number)[], kind: PlatformTask["targetKind"]): string {
  const [first, second, third, ...tail] = path;
  const join = (prefix: string, tokens: readonly (string | number)[]) =>
    tokens.reduce<string>((acc, token) => formFieldPointer(`${acc}/`, String(token)), prefix);
  if (first === "content" && second === "activation") {
    if (third === "id") return kind === "application" ? "/task/appId" : "/task/targetId";
    if (kind === "application" && third === "values") return join("", tail);
    if (kind === "application" && third === "formRevision") return "/task/formRevision";
    return join("/task/capabilityContent", third === undefined ? [] : [third, ...tail]);
  }
  if (first === "content") return kind === "application" ? join("", path.slice(1)) : join("/task/capabilityContent", path.slice(1));
  return first === undefined ? "/task" : `${formFieldPointer("/task/", String(first))}${join("", path.slice(1))}`;
}

export function applicationFormErrors(form: PlatformScheduleForm): FormFieldError[] {
  return form.errors.map(error => ({ ...error, field: error.field.replace(/^\/values\//, "/") }));
}

export function applicationDraftErrors(form: PlatformScheduleForm, parameters: FormValues, translate: (key: string, params?: Record<string, string | number>) => string): FormFieldError[] {
  const errors: FormFieldError[] = [];
  for (const key of Object.keys(parameters)) if (!Object.hasOwn(form.values, key))
    errors.push({ field: formFieldPointer("/", key), code: "invalid_object", message: translate("platformSchedules.form.invalidOption") });
  for (const { key, required } of form.fields) if (required && !form.values[key].trim())
    errors.push({ field: formFieldPointer("/", key), code: "required", message: translate("platformSchedules.form.required") });
  return errors;
}

function presentFrequencyRefusal(error: unknown): never {
  if (!(error instanceof ScheduleRequestError) || error.code !== "INVALID_REQUEST") throw error;
  const fields = error.refusal?.fields;
  if (!fields?.length || !fields.every(field => field.code === "invalid_number" && field.field.startsWith("/frequency/"))) throw error;
  const panelFields = fields.map(field => ({ ...field, field: `/task${field.field}`, code: "invalid_format" as const }));
  throw new ScheduleRequestError(422, { code: "FIELD_VALIDATION_FAILED", message: panelFields[0]!.message, fields: panelFields });
}

/** The same panel submission is executed for a human or an agent. */

function panelTranslate(locale: string | undefined, key: string, params: Record<string, string | number> = {}): string {
  const text = scheduledTaskPanelText[locale as keyof typeof scheduledTaskPanelText] ?? scheduledTaskPanelTextEn;
  let message = scheduledTaskPanelMessages(text)[key] ?? key;
  for (const [name, value] of Object.entries(params)) message = message.replaceAll(`{${name}}`, String(value));
  return message;
}

export function scheduledTaskPanelOperations(host: Pick<PlatformSchedulesHost, "request"> & { locale?: string }) {
  const translate = (key: string, params?: Record<string, string | number>) => panelTranslate(host.locale, key, params);
  const api = createSchedulesApi(host);
  async function submission(values: Readonly<PanelFormValues>, task?: PlatformTask, patch = false) {
    const draft = parseScheduledTaskPanelDraft(values);
    if (!draft.success) {
      const fields = scheduleZodFieldErrors(draft.error.issues, translate, scheduledDraftField);
      throw new ScheduleRequestError(422, { code: "FIELD_VALIDATION_FAILED", message: fields[0]?.message ?? translate("platformSchedules.form.invalidFormat"), fields });
    }
    const { task: supplied, parameters } = draft.data;
    const timeZone = supplied.timeZone ?? task?.timeZone ?? (await api.list()).timeZone;
    const settings = mergeTaskSettings(scheduledTaskPanelSettings(task, timeZone), supplied);
    let application;
    if (settings.targetKind === "application" && settings.appId) {
      const sameApp = task?.targetKind === "application" && task.appId === settings.appId;
      const stored = patch && sameApp ? task.content : {};
      const form = await api.form(settings.appId, {
        values: { ...stored, ...parameters }, changedField: null, taskId: sameApp ? task.id : null, timeZone,
      });
      const fields = [...applicationDraftErrors(form, parameters, translate), ...applicationFormErrors(form)];
      if (fields.length) throw new ScheduleRequestError(422, { code: "FIELD_VALIDATION_FAILED", message: fields[0].message, fields });
      // The owner's replacement form has removed fields that no longer belong to the selected target.
      application = form;
    }
    const parsed = platformTaskInputSchema.safeParse(taskInput(settings, application));
    if (!parsed.success) {
      const fields = scheduleZodFieldErrors(parsed.error.issues, translate, path => taskInputField(path, settings.targetKind));
      throw new ScheduleRequestError(422, { code: "FIELD_VALIDATION_FAILED", message: fields[0]!.message, fields });
    }
    return { input: parsed.data, enabled: settings.enabled ?? true };
  }

  return {
    async create(values: Readonly<PanelFormValues>, intentId: string) {
      const { input, enabled } = await submission(values);
      return api.create(input, intentId, enabled).catch(presentFrequencyRefusal);
    },
    async save(id: string, values: Readonly<PanelFormValues>, revision: number, submittedFields?: readonly string[]) {
      const task = await api.task(id);
      const selection = scheduledTaskPanelSubmission(values, submittedFields);
      const { input } = await submission(selection, task, submittedFields !== undefined);
      // Echo the observed revision, not the one returned by the preparatory read.
      return api.update(id, { ...input, revision }).catch(presentFrequencyRefusal);
    },
    setEnabled: api.setEnabled,
    setStatus: api.setStatus,
    remove: api.remove,
    runNow: api.runNow,
  };
}

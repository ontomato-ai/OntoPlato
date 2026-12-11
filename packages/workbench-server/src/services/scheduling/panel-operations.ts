import { zodToJsonSchema } from "zod-to-json-schema";
import { runtimeJsonObjectSchema, type RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { formFieldPointer, type FormFieldError, type FormValues } from "@ontomato/contracts/form-fields";
import {
  platformSchedulesPath, platformTaskInputSchema, platformTaskUpdateSchema,
  type PlatformScheduleForm, type PlatformTask,
} from "@ontomato/contracts/platform-schedules";
import type { PanelFormDescription } from "@ontomato/contracts/panel-projection";
import { scheduledTaskPanelSettings } from "./panel-task-values";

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

export type ScheduleTranslate = (key: string, params?: Record<string, string | number>) => string;

export function applicationDraftErrors(form: PlatformScheduleForm, parameters: FormValues, translate: ScheduleTranslate): FormFieldError[] {
  const errors: FormFieldError[] = [];
  for (const key of Object.keys(parameters)) if (!Object.hasOwn(form.values, key))
    errors.push({ field: formFieldPointer("/", key), code: "invalid_object", message: translate("platformSchedules.validation.invalidOption") });
  for (const { key, required } of form.fields) if (required && !form.values[key].trim())
    errors.push({ field: formFieldPointer("/", key), code: "required", message: translate("platformSchedules.validation.required") });
  return errors;
}

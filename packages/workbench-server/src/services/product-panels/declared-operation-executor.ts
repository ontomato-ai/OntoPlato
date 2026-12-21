import Ajv from "ajv";
import { panelSecretDeliverySchema, type PanelOperationOutcome, type PanelOperationReceiptTone } from "@ontomato/contracts/panel-agent";
import { z } from "zod";
import { runtimeIdSchema, runtimeJsonObjectSchema, runtimeTimestampSchema, type RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { panelFormTargetSchema, panelObjectIdentitySchema } from "@ontomato/contracts/panel-manifest";
import { DATA_QUERY_GATEWAY } from "@ontomato/contracts/panel-client-requests";
import {
  panelOperationImpactSchema, panelOwnerOperationDescriptorSchema, type panelReadOperationJsonResultSchema, type PanelOperationImpact,
} from "@ontomato/contracts/panel-operations";
import { readPanelUploadInput, writePanelUploadInput, type PanelFileInput } from "@ontomato/contracts/panel-upload";
import { operationAcceptsTargetType, panelFormDescriptionSchema } from "@ontomato/contracts/panel-projection";
import { BackendResponseError } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import { pollReExplainJob, reExplainResultSchema } from "../metric-function/re-explain-job";
import {
  ownerCodeRead, ownerEnvelopeSchema, ownerPost, ownerReadPost, ownerWriteFailure, readOwnerReceipt,
  requestOwnerPost, valuesForTarget,
} from "./data-query-operations";
import { COMMON_PANEL_ERROR_KEYS, type AffectedIdentity, type BoundOperation, type DeclaredOperation, type OperationOwner, type OwnerReadRequest } from "./owner-operation";
import { httpRefusal } from "./local-operations";
import { readyPayload } from "./registered-data-read";
import { panelUploadedBlob, type PanelUploadedFile } from "./upload-store";
import type {
  PanelBatchCalls, PanelImpactInspector, PanelOperationAvailability, PanelOperationHost, PanelOperationInputForm, PanelOperationTarget,
  PanelReadServerOperation, PanelRecordTarget, PanelServerOperation, SinglePanelOperationOutcome,
} from "./server-operations";

const validator = new Ajv({
  allowUnionTypes: true,
  formats: {
    "date-time": value => runtimeTimestampSchema.safeParse(value).success,
    uuid: value => runtimeIdSchema.safeParse(value).success,
    email: value => z.string().email().safeParse(value).success,
  },
});
const identity = panelObjectIdentitySchema.shape.primaryKey;

/** The published JSON schema is also the validator at the call boundary. */
function objectValidator<T = RuntimeJsonObject>(schema: RuntimeJsonObject) {
  const validate = validator.compile(schema);
  return z.custom<T>((input: unknown) => validate(input), () => ({
    message: validator.errorsText(validate.errors),
  }));
}

function normalizeInput(input: RuntimeJsonObject, fields: readonly string[]) {
  let values = { ...input };
  for (const field of fields) {
    const pointer = field.startsWith("/");
    const value = pointer ? readPanelUploadInput(values, field) : values[field];
    if (typeof value !== "string") continue;
    if (pointer) values = writePanelUploadInput(values, field, value.trim()) as RuntimeJsonObject;
    else values[field] = value.trim();
  }
  return values;
}


function declaredAvailability(operation: BoundOperation): PanelOperationAvailability | undefined {
  const { availability, objectType: type, id } = operation;
  if (!availability) return;
  const name = availability.read;
  const plan: PanelOperationAvailability<undefined, string | null> = {
    read: targets => {
      if (targets.length === 0) return { reads: [], facts: () => [] };
      const primaryKeys = targets.length === 1 && targets[0] === null ? null : targets.map(target => target!.primaryKey);
      return {
        reads: [{ call: { type, name, parameters: { operation: id, primaryKeys } } }],
        facts: ([result]) => z.array(z.string().nullable()).length(targets.length).parse(readyPayload(result).payload),
      };
    },
    refuse: ({ facts }) => facts === null ? undefined : { reason: facts },
  };
  return plan;
}

function bodyFor(operation: BoundOperation, locale: string | undefined, target: PanelOperationTarget | null, input: Record<string, unknown>): Record<string, unknown> {
  const body = operation.request?.body;
  if (body === "call") return { target, input };
  if (body === "input") return { ...input };
  if (operation.kind === "form.save") {
    const { values, submittedFields } = input;
    const selectedValues = valuesForTarget(target!, values as RuntimeJsonObject, {
      draft: operation.text(locale, COMMON_PANEL_ERROR_KEYS.draftIdPresent),
      existing: operation.text(locale, COMMON_PANEL_ERROR_KEYS.targetIdMismatch),
    });
    return { ...selectedValues, ...(submittedFields ? { submittedFields } : {}) };
  }
  const { defaults, targetField, targetArrayField } = operation.request!;
  return { ...defaults, ...input,
    ...(targetField && { [targetField]: (target as PanelRecordTarget).primaryKey }),
    ...(targetArrayField && { [targetArrayField]: [(target as PanelRecordTarget).primaryKey] }),
  };
}

function readDeclaredOwner(operation: BoundOperation, host: PanelOperationHost, request: OwnerReadRequest, body: unknown) {
  if (request.httpErrors === "ownerCode") return ownerCodeRead(host, request.path, body, request.authErrors);
  return ownerReadPost(host, request.path, body, {
    httpErrors: request.httpErrors, authErrors: request.authErrors, code: request.failureCode,
    unavailable: operation.text(host.locale, request.failureKey),
  });
}

async function targetLabel(operation: BoundOperation, host: PanelOperationHost, target: PanelRecordTarget) {
  if (operation.targetLabelKey) return operation.text(host.locale, operation.targetLabelKey);
  const record = operation.record!;
  const data = await readDeclaredOwner(operation, host, record, { id: target.primaryKey });
  if (data == null) {
    throw new HttpError(
      404,
      record.failureKey ? operation.text(host.locale, record.failureKey) : `Owner target not found: ${target.primaryKey}`,
      record.failureCode ?? "OWNER_TARGET_NOT_FOUND",
    );
  }
  const field = record.labelField ?? "label";
  const labelSchema = record.allowEmptyLabel ? z.string() : z.string().min(1);
  return z.object({ [field]: labelSchema }).parse(data)[field];
}

function declaredImpact(operation: BoundOperation): PanelImpactInspector | undefined {
  const impact = operation.impact;
  if (!impact) return;
  const readImpact = async (host: PanelOperationHost, path: string, body: unknown) => {
    const response = await ownerPost(host, path, body, ownerEnvelopeSchema, impact.authErrors);
    if (!response.success) {
      const message = response.message ?? operation.text(host.locale, impact.failureKey!);
      const code = impact.ownerRefusalCode ? ownerWriteFailure(response, impact.failureCode!, message).code : impact.failureCode;
      throw new HttpError(impact.failureStatus ?? 422, message, code);
    }
    return response.data;
  };
  if (impact.fromOwner) return {
    handlerRef: `${operation.id}.inspect-impact`,
    async inspect(host, calls) {
      const condition = impact.whenInput;
      const included = condition ? calls.filter(call => call.input[condition.field] === condition.equals) : calls;
      if (included.length === 0) return null;
      const body = { calls: included };
      const data = impact.httpErrors === "ownerRecord"
        ? await ownerReadPost(host, impact.path, body, {
            code: impact.failureCode, unavailable: operation.text(host.locale, impact.failureKey),
          })
        : impact.httpErrors
          ? await readDeclaredOwner(operation, host, impact, body)
          : await readImpact(host, impact.path, body);
      const schema = impact.nullable ? panelOperationImpactSchema.nullable() : panelOperationImpactSchema;
      return schema.parse(data);
    },
  };
  const facts = impact.dataSchema && objectValidator(impact.dataSchema);
  return {
    handlerRef: `${operation.id}.inspect-impact`,
    async inspect(host, calls) {
      const objects = await Promise.all(calls.flatMap(call => {
        if (call.target?.kind !== "object") return [];
        const { objectType, primaryKey } = call.target;
        return [targetLabel(operation, host, call.target).then(label => ({ target: { objectType, primaryKey }, label }))];
      }));
      let summaryKey = impact.summaryKey;
      let params: Record<string, unknown> = {};
      if (impact.path) {
        const call = calls[0];
        const body = bodyFor(operation, host.locale, call.target ?? null, call.input);
        const raw = await readImpact(host, impact.path, body);
        const data = facts ? facts.parse(raw) : raw as RuntimeJsonObject;
        params = { ...impact.defaults, ...data };
        if (impact.list) {
          const field = impact.list.field;
          const values = z.array(z.string()).parse(params[field] ?? []).map(value => value.trim()).filter(Boolean);
          if (!values.length) summaryKey = impact.list.emptyKey;
          params[field] = values.join(operation.text(host.locale, impact.list.separatorKey));
        }
      }
      const result: PanelOperationImpact = {
        summary: operation.text(host.locale, summaryKey, params), objects,
        total: impact.totalField ? z.number().int().nonnegative().parse(params[impact.totalField]) : objects.length,
      };
      return result;
    },
  };
}

type ResultContext = { target: PanelOperationTarget | null; input: Record<string, unknown>; data: RuntimeJsonObject };

function selected(context: ResultContext, path: string) {
  if (path === "target") {
    if (context.target?.kind !== "object") return undefined;
    const { objectType, primaryKey } = context.target;
    return { objectType, primaryKey };
  }
  const [source, field] = path.split(".") as [keyof ResultContext, string];
  return (context[source] as Record<string, unknown>)[field];
}

function selectedIdentities(items: AffectedIdentity[], context: ResultContext) {
  return items.flatMap(item => {
    const value = selected(context, item.from);
    if (value === undefined && item.optional) return [];
    const values = Array.isArray(value) ? value : [value];
    if (!item.objectType) return values.map(id => panelObjectIdentitySchema.parse(id));
    return values.map(id => ({ objectType: item.objectType!, primaryKey: identity.parse(id) }));
  });
}

function affectedObjects(operation: BoundOperation, context: ResultContext) {
  const result = operation.result!;
  if (!result.objects) return;
  const objects = selectedIdentities(result.objects, context);
  const objectTypes = [...result.objectTypes];
  const include = result.includeType;
  if (include && selectedIdentities([{ from: include.from, optional: include.optional }], context)
    .some(object => object.objectType === include.objectType)) {
    objectTypes.push(include.addType ?? include.objectType);
  }
  const removed = result.removed ? selectedIdentities(result.removed, context) : undefined;
  return { objects, objectTypes, ...(removed?.length && { removed }) };
}

function success(operation: BoundOperation, host: PanelOperationHost, context: ResultContext): Extract<SinglePanelOperationOutcome, { kind: "success" }> {
  const result = operation.result!;
  const data = result.valueField ? runtimeJsonObjectSchema.parse(context.data[result.valueField])
    : result.fields ? Object.fromEntries(result.fields.map(name => [name, context.data[name]])) : context.data;
  const affected = affectedObjects(operation, context);
  const download = result.download;
  const created = result.created ? selectedIdentities([result.created], context)[0]
    : operation.kind === "form.save" && context.target?.kind === "draft"
      ? { objectType: operation.objectType, primaryKey: identity.parse(data.id) }
      : undefined;
  return {
    kind: "success", data,
    ...(created && { created }),
    ...(affected && { affected }),
    ...(download && { secret: panelSecretDeliverySchema.parse({
      title: operation.text(host.locale, download.titleKey), summary: operation.text(host.locale, download.summaryKey, data),
      download: { ...runtimeJsonObjectSchema.parse(selected(context, download.from)), encoding: "utf8" },
    }) }),
  };
}

export type DeclaredWriteOutcome = Extract<SinglePanelOperationOutcome, { kind: "success" | "refusal" | "failure" }>;

async function multipartBody(
  body: Record<string, unknown>,
  declaration: NonNullable<NonNullable<BoundOperation["request"]>["multipart"]>,
  locale?: string,
) {
  const { [declaration.field]: files, ...values } = body;
  for (const field of declaration.jsonFields) {
    const raw = values[field];
    if (typeof raw === "string") {
      try {
        values[field] = JSON.parse(raw);
      } catch (error) {
        if (!(error instanceof SyntaxError)) throw error;
        return undefined;
      }
    }
    if (!runtimeJsonObjectSchema.safeParse(values[field]).success) return undefined;
  }
  const staged = Object.entries((files ?? {}) as Record<string, PanelUploadedFile | PanelFileInput | null>)
    .filter((entry): entry is [string, PanelUploadedFile] =>
      entry[1] !== null && ("path" in entry[1] || "bytes" in entry[1]),
    );
  if (staged.length === 0) return values;
  const form = new FormData();
  for (const [key, value] of Object.entries(values)) {
    form.set(key, typeof value === "string" ? value : JSON.stringify(value));
  }
  const fileMap: Record<string, number> = {};
  for (let index = 0; index < staged.length; index++) {
    const [name, file] = staged[index]!;
    form.append(declaration.part, await panelUploadedBlob(file, locale), file.name);
    fileMap[name] = index;
  }
  form.set(declaration.map, JSON.stringify(fileMap));
  return form;
}

async function postDeclaredEnvelope(
  operation: BoundOperation, host: PanelOperationHost, body: Record<string, unknown> | FormData, intentId?: string,
): Promise<{ envelope: z.infer<typeof ownerEnvelopeSchema>; httpError?: BackendResponseError }> {
  const request = operation.request!;
  const headers = intentId ? { "Idempotency-Key": intentId } : undefined;
  if (!(body instanceof FormData)) {
    return { envelope: await ownerPost(host, request.path, body, ownerEnvelopeSchema, request.authErrors, headers) };
  }
  const response = await host.request(`${DATA_QUERY_GATEWAY}${request.path}`, { method: "POST", headers, body });
  if (!response.ok && response.status !== 403 && response.status !== 422) {
    throw new HttpError(response.status, `Owner request failed: ${request.path}`, "OWNER_UNAVAILABLE");
  }
  if (response.status === 403) {
    const raw = await response.text();
    const httpError = new BackendResponseError(response.status, raw, response.headers);
    if (!httpError.problem) throw httpError;
    const parsed = ownerEnvelopeSchema.safeParse(JSON.parse(raw));
    if (!parsed.success || parsed.data.success) throw httpError;
    return { envelope: { ...parsed.data, code: parsed.data.code ?? httpError.explicitCode }, httpError };
  }
  return { envelope: ownerEnvelopeSchema.parse(await response.json()) };
}

function declaredGroupedWrite(operation: BoundOperation, resultSchema: z.ZodTypeAny) {
  const request = operation.request!;
  const { groupBy, idsField } = request.batch!;
  const groupKey = (input: Record<string, unknown>) =>
    typeof groupBy === "string" ? input[groupBy]
      : JSON.stringify(input, (_key, value: unknown) => {
        if (value === null || typeof value !== "object" || Array.isArray(value)) return value;
        const object = value as Record<string, unknown>;
        return Object.fromEntries(Object.keys(object).sort().map(key => [key, object[key]]));
      });
  const itemSchema = z.discriminatedUnion("outcome", [
    z.object({ id: identity, outcome: z.literal("success"), data: runtimeJsonObjectSchema.and(resultSchema) }).strict(),
    z.object({ id: identity, outcome: z.literal("refusal"), code: z.string().min(1),
      error: z.object({ message: z.string() }).strict() }).strict(),
    z.object({ id: identity, outcome: z.literal("failure"), error: z.object({ message: z.string() }).strict() }).strict(),
  ]);
  const answer = z.object({ items: z.array(itemSchema).nonempty() }).strict();
  type GroupAnswer = { items: Map<string, z.infer<typeof itemSchema>> }
    | { whole: Exclude<SinglePanelOperationOutcome, { kind: "success" }> };
  async function send(host: PanelOperationHost, input: Record<string, unknown>, ids: string[]): Promise<GroupAnswer> {
    const values = typeof groupBy === "string" ? { [groupBy]: input[groupBy] } : input;
    const { envelope } = await postDeclaredEnvelope(operation, host, { ...values, [idsField]: ids });
    if (!envelope.success) return {
      whole: ownerWriteFailure(envelope, request.failureCode!, operation.text(host.locale, request.failureKey!)),
    };
    const items = new Map(answer.parse(envelope.data).items.map(item => [item.id, item]));
    if (ids.some(id => !items.has(id))) throw new HttpError(502, "The owner did not answer for each requested target", "OWNER_RESPONSE_INVALID");
    return { items };
  }
  function outcome(host: PanelOperationHost, group: GroupAnswer, target: PanelRecordTarget, input: RuntimeJsonObject): SinglePanelOperationOutcome {
    if ("whole" in group) return group.whole;
    const item = group.items.get(target.primaryKey)!;
    if (item.outcome === "success") return success(operation, host, { target, input, data: item.data });
    if (item.outcome === "refusal") return { kind: "refusal", code: item.code, message: item.error.message };
    return { kind: "failure", code: request.failureCode!, message: item.error.message };
  }
  return {
    async execute(host: PanelOperationHost, target: PanelRecordTarget, input: Record<string, unknown>) {
      return outcome(host, await send(host, input, [target.primaryKey]), target, input as RuntimeJsonObject);
    },
    async executeBatch(host: PanelOperationHost, calls: readonly PanelBatchCalls[number][]): Promise<PanelOperationOutcome> {
      const groups = new Map<unknown, { input: Record<string, unknown>; ids: string[] }>();
      for (const { target, input } of calls) {
        const key = groupKey(input);
        const group = groups.get(key);
        if (group) group.ids.push(target.primaryKey);
        else groups.set(key, { input, ids: [target.primaryKey] });
      }
      const answers = new Map<unknown, GroupAnswer>();
      let lastUnknown: Extract<SinglePanelOperationOutcome, { kind: "unknown" }> | undefined;
      for (const [key, { input, ids }] of groups) {
        try {
          answers.set(key, await send(host, input, ids));
        } catch (error) {
          lastUnknown = { kind: "unknown", message: error instanceof Error ? error.message : String(error) };
          answers.set(key, { whole: lastUnknown });
        }
      }
      if (lastUnknown && [...answers.values()].every(group => "whole" in group && group.whole.kind === "unknown")) return lastUnknown;
      const [first, ...rest] = calls.map(({ target, input }) => {
        const { objectType, primaryKey } = target;
        return { target: { objectType, primaryKey }, outcome: outcome(host, answers.get(groupKey(input))!, target, input as RuntimeJsonObject) };
      });
      return { kind: "batch", items: [first!, ...rest] };
    },
  };
}

/** The direct settings route also projects the owner's transport status onto its public HTTP response. */
export async function executeDeclaredWrite(operation: BoundOperation, host: PanelOperationHost, target: PanelOperationTarget | null,
  input: Record<string, unknown>, resultSchema: z.ZodTypeAny, intentId?: string): Promise<{ outcome: DeclaredWriteOutcome; ownerStatus?: unknown }> {
  let data: RuntimeJsonObject;
  let message: string | undefined;
  let tone: PanelOperationReceiptTone | undefined;
  try {
    const request = operation.request!;
    const body = bodyFor(operation, host.locale, target, { ...request.inputDefaults, ...input });
    if (request.response === "ownerReceipt") {
      const response = await requestOwnerPost(host, request.path, body, {
        authErrors: request.authErrors,
        headers: intentId ? { "Idempotency-Key": intentId } : undefined,
      });
      const receipt = await readOwnerReceipt(response, request.path);
      if (receipt.kind !== "success") {
        const acknowledgement = receipt.savedFields && Object.keys(receipt.savedFields).length > 0;
        const objectTypes = operation.result?.objectTypes;
        if (acknowledgement && target?.kind === "object" && objectTypes !== undefined) {
          const affected = {
            objects: [{ objectType: target.objectType, primaryKey: target.primaryKey }],
            objectTypes,
          };
          return { outcome: { ...receipt, affected }, ownerStatus: response.status };
        }
        return { outcome: receipt, ownerStatus: response.status };
      }
      if (!response.ok) throw new HttpError(response.status, "An unsuccessful owner response carried a success receipt", "OWNER_UNAVAILABLE");
      ({ data, message, tone } = receipt);
    } else {
      const transport = request.multipart ? await multipartBody(body, request.multipart, host.locale) : body;
      if (transport === undefined) {
        const { code, messageKey } = request.multipart!.invalidJson;
        return { outcome: { kind: "refusal", code, message: operation.text(host.locale, messageKey) } };
      }
      const { envelope, httpError } = await postDeclaredEnvelope(operation, host, transport, intentId);
      if (!envelope.success) return {
        outcome: ownerWriteFailure(envelope, request.failureCode!, operation.text(host.locale, request.failureKey!), httpError),
        ownerStatus: envelope.status,
      };
      message = envelope.message || undefined;
      data = operation.result!.value ?? runtimeJsonObjectSchema.parse(operation.kind === "form.save" ? envelope.data : envelope.data ?? {});
      if (request.job === "reExplain") {
        const { timeout, failed, interrupted, preferTargetFailure } = request.jobErrors!;
        const job = await pollReExplainJob(host, reExplainResultSchema.parse(data), {
          ...(preferTargetFailure && { targetPrimaryKey: (target as PanelRecordTarget).primaryKey }),
          timeoutCode: timeout.code, timeoutMessage: operation.text(host.locale, timeout.messageKey),
          failedCode: failed.code, failedMessage: operation.text(host.locale, failed.messageKey),
          interruptedCode: interrupted.code, interruptedMessage: operation.text(host.locale, interrupted.messageKey),
        });
        if (job.kind === "failure") return { outcome: job };
        data = job.data;
      }
    }
  } catch (error) {
    if (!(error instanceof HttpError) || error.status < 400 || error.status >= 500) throw error;
    if (error.status === 403) {
      const code = error.code === "MANAGEMENT_FORBIDDEN" ? error.code
        : operation.request!.multipart && error instanceof BackendResponseError ? error.explicitCode : undefined;
      if (code) return { outcome: httpRefusal(error, code) };
    }
    throw error;
  }
  const outcome = success(operation, host, { target, input, data });
  resultSchema.parse(outcome.data);
  return {
    outcome: {
      ...outcome,
      ...(message !== undefined ? { message } : {}),
      ...(tone !== undefined ? { tone } : {}),
    },
  };
}

const ownerInputFormSchema = panelOwnerOperationDescriptorSchema.pick({
  inputSchema: true, uploads: true, uploadMaxTotalBytes: true,
}).strict();

function declaredInputForm(operation: BoundOperation): PanelOperationInputForm {
  const { scope, read: name } = operation.inputForm!;
  const type = operation.objectType;
  const projection = (results: Parameters<PanelOperationInputForm["schema"]>[0]) =>
    ownerInputFormSchema.parse(readyPayload(results[0]!).payload);
  return {
    reads: scope === "shared" ? [{ call: { type, name, parameters: {} } }] : [],
    ...(scope === "target" && {
      readsForTarget: (target: PanelRecordTarget) => [{ call: { type, name, parameters: { primaryKey: target.primaryKey } } }],
    }),
    schema: results => projection(results).inputSchema,
    uploads: results => projection(results).uploads,
    uploadMaxTotalBytes: results => projection(results).uploadMaxTotalBytes,
  };
}

function fixedInputForm(operation: BoundOperation): PanelOperationInputForm {
  const { primaryKey, read } = operation.fixedForm!;
  return {
    reads: [{ call: { type: operation.objectType, name: read, parameters: { primaryKey } } }],
    schema([result]) {
      const { save } = panelFormDescriptionSchema.parse(readyPayload(result).payload);
      return { ...operation.inputSchema, properties: { ...(operation.inputSchema.properties as RuntimeJsonObject), values: save.bodySchema } };
    },
  };
}

function fieldDescription(operation: BoundOperation, locale?: string): RuntimeJsonObject {
  const { $schema: _dialect, properties, ...shape } = operation.localInputSchema ?? operation.inputSchema;
  const fields = Object.entries(properties as Record<string, RuntimeJsonObject>).map(([name, property]) => {
    const text = operation.fields![name];
    return [name, text ? {
      ...property, title: operation.text(locale, text.titleKey),
      ...(text.descriptionKey && { description: operation.text(locale, text.descriptionKey) }),
      ...(text.format && { format: text.format }),
      ...(operation.secretFields?.includes("/" + name) && { "x-secret": true }),
    } : property];
  });
  return { ...shape, properties: Object.fromEntries(fields) };
}

export function declaredServerOperation(declaration: DeclaredOperation, owner: OperationOwner): PanelServerOperation {
  const operation: BoundOperation = { ...declaration, text: owner.text };
  const declaredInputSchema = () => {
    const validator = objectValidator(operation.inputSchema);
    const normalized = operation.trimInput
      ? runtimeJsonObjectSchema.transform(input => normalizeInput(input, operation.trimInput!)).pipe(validator)
      : validator;
    const defaults = operation.request?.inputDefaults;
    return defaults ? normalized.transform(input => ({ ...defaults, ...input })) : normalized;
  };
  const { fixedForm, targetKey } = operation;
  const primaryKey = fixedForm ? z.literal(fixedForm.primaryKey)
    : targetKey ? z.literal(targetKey.const) : identity;
  const selectedTarget = z.object({
    kind: z.literal("object"), objectType: z.literal(operation.objectType), primaryKey,
  }).strict();
  const base = {
    handlerRef: operation.id, labelKey: operation.labelKey, declared: operation,
    targetType: operation.objectType, secretFields: operation.secretFields,
    binding: operation.kind === "form.save" && operation.formBinding !== "operation"
      ? { kind: "PlatformObjectType" as const, id: operation.objectType }
      : { kind: "PlatformOperation" as const, id: operation.id },
    managementPermissions: operation.requiredManagement,
    availability: declaredAvailability(operation),
    inputForm: operation.inputForm ? declaredInputForm(operation) : undefined,
    ...(operation.fields && { describeLocalInputSchema: (locale?: string) => fieldDescription(operation, locale) }),
  };
  if (operation.effect === "read") {
    const { readTarget, targetTypes } = operation;
    const formObjectTarget = targetTypes
      ? selectedTarget.extend({ objectType: panelFormTargetSchema.options[0].shape.objectType })
      : selectedTarget;
    const targetSchema = readTarget === "none" ? z.undefined()
      : readTarget === "optionalFormTarget"
        ? z.discriminatedUnion("kind", [formObjectTarget, panelFormTargetSchema.options[1]])
          .refine(target => target.kind === "draft" || !targetTypes || operationAcceptsTargetType(target.objectType, undefined, targetTypes))
          .optional()
        : readTarget === "optionalObject" ? selectedTarget.optional()
          : operation.target.source === "none" ? panelFormTargetSchema.optional() : selectedTarget;
    const sections = operation.resultSections;
    const read = {
      ...base, kind: "action" as const, effect: "read" as const, batch: false as const, target: operation.target,
      inputSchema: declaredInputSchema(),
      targetType: readTarget ? undefined : base.targetType, targetSchema,
      ...(sections && { describeResultSections: (locale?: string) =>
        sections.map(({ labelKey, ...section }) => ({ ...section, label: operation.text(locale, labelKey) })) }),
    };
    const resultSchema = objectValidator<z.infer<typeof panelReadOperationJsonResultSchema>>(operation.resultSchema);
    return {
      ...read, resultSchema,
      async execute(host, call) {
        const request = operation.request!;
        const body = bodyFor(operation, host.locale, call.target ?? null, call.input);
        const response = await requestOwnerPost(host, request.path, body, { authErrors: request.authErrors });
        if (response.status === 403) throw new BackendResponseError(response.status, await response.text(), response.headers);
        const receipt = await readOwnerReceipt(response, request.path);
        if (receipt.kind !== "success") {
          throw new HttpError(response.ok ? 422 : response.status, receipt.message, receipt.code);
        }
        if (!response.ok) throw new HttpError(response.status, "An unsuccessful owner response carried a success receipt", "OWNER_UNAVAILABLE");
        return resultSchema.parse(receipt.data);
      },
    } satisfies PanelReadServerOperation;
  }
  const inputSchema = declaredInputSchema();
  const uploads = operation.kind === "action" && !operation.batch ? operation.uploads : undefined;
  const resultSchema = objectValidator(operation.resultSchema);
  const runWrite = async (host: PanelOperationHost, target: PanelOperationTarget | null, input: Record<string, unknown>,
    intentId: string) => {
    const normalized = operation.trimInput ? normalizeInput(input as RuntimeJsonObject, operation.trimInput) : input;
    return (await executeDeclaredWrite(operation, host, target, normalized, resultSchema, intentId)).outcome;
  };
  const execute = (host: PanelOperationHost, target: PanelOperationTarget | null, input: Record<string, unknown>,
    intentId: string) => runWrite(host, target, input, intentId);
  const write = {
    ...base, inputSchema, resultSchema, effect: "write" as const,
    inspectImpact: declaredImpact(operation),
    execute,
  };
  if (operation.kind === "form.save") {
    return {
      ...write, kind: "form.save", batch: false, create: operation.create,
      ...(operation.fixedForm && { inputForm: fixedInputForm(operation) }),
      targetSchema: operation.formTarget === "draft" ? panelFormTargetSchema.options[1]
        : operation.create ? z.discriminatedUnion("kind", [selectedTarget, panelFormTargetSchema.options[1]]) : selectedTarget,
      draftInput: input => input.values as RuntimeJsonObject,
    };
  }
  if (operation.target.source !== "input") return { ...write, kind: "action", batch: false, uploads, targetSchema: z.null() };
  const action = {
    ...write, kind: "action" as const, targetInput: operation.target.input,
    ...(operation.targetTypes ? {
      targetTypes: operation.targetTypes, targetType: undefined,
      targetSchema: panelFormTargetSchema.options[0].extend({ primaryKey }).refine(
        target => operationAcceptsTargetType(target.objectType, undefined, operation.targetTypes),
      ),
    } : { targetType: operation.objectType, targetSchema: selectedTarget }),
    targetLabel: (host: PanelOperationHost, target: PanelRecordTarget) => targetLabel(operation, host, target),
    ...(operation.doneKey && { done: (host: PanelOperationHost, name: string) => operation.text(host.locale, operation.doneKey!, { name }) }),
  };
  if (!operation.batch) return { ...action, batch: false, uploads };
  if (operation.request?.batch) return { ...action, batch: true, ...declaredGroupedWrite(operation, resultSchema) };
  return {
    ...action, batch: true,
    async executeBatch(host, calls, intentId) {
      const [first, ...rest] = await Promise.all(calls.map(async ({ target, input }) => ({
        target: { objectType: target.objectType, primaryKey: target.primaryKey },
        outcome: await runWrite(host, target, input, intentId).catch((error: unknown) => ({
          kind: "unknown" as const, message: error instanceof Error ? error.message : String(error),
        })),
      })));
      return { kind: "batch", items: [first, ...rest] };
    },
  };
}

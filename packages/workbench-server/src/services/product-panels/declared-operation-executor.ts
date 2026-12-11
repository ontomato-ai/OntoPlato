import Ajv from "ajv";
import { panelOwnerReceiptSchema, panelSecretDeliverySchema, type PanelOperationOutcome } from "@ontomato/contracts/panel-agent";
import { z } from "zod";
import { runtimeIdSchema, runtimeJsonObjectSchema, runtimeTimestampSchema, type RuntimeJsonObject, type RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { panelFormTargetSchema, panelObjectIdentitySchema, panelOperationUnavailableSchema, type PanelOperationCall } from "@ontomato/contracts/panel-manifest";
import { DATA_QUERY_GATEWAY } from "@ontomato/contracts/panel-client-requests";
import {
  panelOperationImpactSchema, panelOwnerOperationDescriptorSchema, type panelReadOperationJsonResultSchema, type PanelOperationImpact, type PanelReadOperationResult,
} from "@ontomato/contracts/panel-operations";
import { readPanelUploadInput, writePanelUploadInput, type PanelFileInput } from "@ontomato/contracts/panel-upload";
import { operationAcceptsTargetType, panelFormDescriptionSchema } from "@ontomato/contracts/panel-projection";
import { BackendResponseError, backendPost } from "../../utils/backend-client";
import { normalizeErrorBody } from "../../utils/error-normalizer";
import { config } from "../../config/application";
import { HttpError } from "../../utils/errors";
import { zodIssuesToFieldErrors } from "../../utils/zod-field-errors";
import { objectDecisionSchema } from "../product-governance/authorization";
import { productDefinitionOwnerHeaders } from "../product-governance/service-authentication";
import { pollReExplainJob, reExplainResultSchema } from "../metric-function/re-explain-job";
import { ownerCodeRead, ownerEnvelopeSchema, ownerPost, ownerReadPost, ownerWriteFailure, refusalRead, requestOwnerPost, valuesForTarget } from "./data-query-operations";
import type { AffectedIdentity, BoundOperation, DeclaredOperation, OperationOwner, OwnerReadRequest, PanelOwnerReceipt } from "./owner-operation";
import { readyPayload } from "./registered-data-read";
import type { PanelUploadedFile } from "./upload-store";
import type {
  PanelBatchCalls, PanelImpactInspector, PanelOperationAvailability, PanelOperationHost, PanelOperationInputForm, PanelOperationTarget, PanelOwnerImpact,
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
const readResultEnvelopeSchema = ownerEnvelopeSchema.extend({ code: z.string().nullish() });
const preparedWriteSchema = z.union([
  z.object({ body: runtimeJsonObjectSchema }).strict(),
  z.object({ refusal: z.object({ code: z.string().min(1), message: z.string() }).strict() }).strict(),
]);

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

function managementPermissions(permission: DeclaredOperation["permission"]) {
  const required = typeof permission === "string" ? [permission] : permission;
  // Management IDs use the dotted vocabulary; object verbs and domain creation are checked by their own owners.
  return required.filter(id => /^[a-z][a-z0-9-]*(?:\.[a-z0-9-]+)+$/u.test(id));
}

function declaredAvailability(operation: BoundOperation): PanelOperationAvailability | undefined {
  const { availability, objectType: type, id } = operation;
  if (!availability) return;
  if (availability.kind === "owner") return operation.calls!.availability![availability.plan];
  const name = availability.read;
  if (availability.kind === "conclusions") {
    const conclusion = z.discriminatedUnion("available", [
      z.object({ available: z.literal(true) }),
      z.object({ available: z.literal(false), unavailable: panelOperationUnavailableSchema }),
    ]);
    const record = z.object({ id: z.string(), operations: z.object({ [id]: conclusion }) });
    const plan: PanelOperationAvailability<undefined, z.infer<typeof conclusion> | null> = {
      read: targets => ({
        reads: targets.map(target => ({ call: { type, name, parameters: { primaryKey: target!.primaryKey } } })),
        facts(results) {
          const decisions = results.map((result, index) => {
            if (result.status === "error" && result.code === availability.missing.code) return null;
            const state = record.parse(readyPayload(result).payload);
            if (state.id !== targets[index]!.primaryKey)
              throw new HttpError(502, "The owner returned availability for a different target", "PANEL_READ_OWNER_RESPONSE_INVALID");
            return state.operations[id];
          });
          return decisions.includes(null) ? decisions.map(() => null) : decisions;
        },
      }),
      refuse: ({ facts, locale }) => facts === null ? { reason: operation.text(locale, availability.missing.reasonKey) }
        : facts.available ? undefined : facts.unavailable,
    };
    return plan;
  }
  if (availability.kind === "refusal") return refusalRead(type, name);
  if (availability.kind === "decision") {
    const gate: PanelOperationAvailability<z.infer<typeof objectDecisionSchema>> = {
      shared: {
        reads: [{ call: { type, name, parameters: {} } }],
        facts: ([result]) => objectDecisionSchema.parse(readyPayload(result).payload),
      },
      refuse: ({ shared }) => shared.allowed ? undefined : { reason: shared.reason },
    };
    return gate;
  }
  if (availability.kind === "refusals" && availability.parameters === "primaryKeys") {
    const keyParts = availability.primaryKeyParts && z.array(z.string().min(1)).length(availability.primaryKeyParts);
    const plan: PanelOperationAvailability<undefined, string | null> = {
      read: targets => {
        const primaryKeys = targets.map(target => {
          const key = target!.primaryKey;
          if (keyParts) keyParts.parse(JSON.parse(key));
          return key;
        });
        return {
          reads: [{ call: { type, name, parameters: { operation: id, primaryKeys } } }],
          facts: ([result]) => z.array(z.string().nullable()).length(targets.length).parse(readyPayload(result).payload),
        };
      },
      refuse: ({ facts }) => facts === null ? undefined : { reason: facts },
    };
    return plan;
  }
  const perTarget: PanelOperationAvailability<undefined, string | null> = {
    read: targets => ({
      reads: [{ call: { type, name, parameters: { inspections: [{
        name: id, operation: id, ids: targets[0] === null ? null : targets.map(target => target!.primaryKey),
      }] } } }],
      facts: ([result]) => z.record(z.array(z.string().min(1).max(500).nullable()).length(targets.length))
        .parse(readyPayload(result).payload)[id],
    }),
    refuse: ({ facts }) => facts === null ? undefined : { reason: facts },
  };
  return perTarget;
}

function bodyFor(operation: BoundOperation, locale: string | undefined, target: PanelOperationTarget | null, input: Record<string, unknown>): Record<string, unknown> {
  const body = operation.request?.body;
  if (body === "call" && (operation.kind !== "form.save" || !operation.formErrorKeys)) return { target, input };
  if (body === "input") return { ...input };
  if (operation.kind === "form.save") {
    const { values, submittedFields } = input;
    const keys = operation.formErrorKeys!;
    const selectedValues = valuesForTarget(target!, values as RuntimeJsonObject, {
      draft: operation.text(locale, keys.draft), existing: operation.text(locale, keys.existing),
    });
    if (body === "call") return { target, input };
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

async function targetLabel(operation: BoundOperation, host: PanelOperationHost, target: PanelRecordTarget, input?: Record<string, unknown>) {
  if (operation.targetLabelCall) return operation.calls!.labels[operation.targetLabelCall](host, target);
  if (operation.targetLabelKey) return operation.text(host.locale, operation.targetLabelKey);
  const record = operation.record!;
  if (record.method === "GET") {
    const path = record.path.replace("{id}", encodeURIComponent(target.primaryKey));
    const response = await host.request(DATA_QUERY_GATEWAY + path, { method: "GET" });
    const body: unknown = await response.json();
    if (!response.ok) {
      const refusal = objectValidator<{ error: { code: string; message: string } }>(record.errorSchema).safeParse(body);
      if (refusal.success) throw new HttpError(response.status, refusal.data.error.message, refusal.data.error.code);
      throw new HttpError(response.status, `HTTP ${response.status}`, undefined, refusal.error.issues);
    }
    return z.object({ [record.labelField]: identity }).parse(body)[record.labelField];
  }
  const data = record.body === "call"
    ? await readDeclaredOwner(operation, {
        ...host,
        request: (path, init) => {
          const headers = new Headers(init.headers);
          headers.set("Accept-Language", host.locale ?? "en");
          return host.request(path, { ...init, headers }, "initiator");
        },
      }, record, { target, input: input ?? {} })
    : await readDeclaredOwner(operation, host, record, { id: target.primaryKey });
  if (data == null && record.missing) throw new HttpError(404, operation.text(host.locale, record.missing.reasonKey), record.missing.code);
  const field = record.labelField ?? "label";
  const labelSchema = record.allowEmptyLabel ? z.string() : z.string().min(1);
  return z.object({ [field]: labelSchema }).parse(data)[field];
}

function declaredImpact(operation: BoundOperation): PanelImpactInspector | undefined {
  const impact = operation.impact;
  if (!impact) return;
  if ("call" in impact) return {
    handlerRef: `${operation.id}.inspect-impact`,
    inspect: operation.calls!.impacts![impact.call],
  };
  const readImpact = async (host: PanelOperationHost, path: string, body: unknown) => {
    const response = await ownerPost(host, path, body, ownerEnvelopeSchema,
      operation.requestErrorKey && operation.text(host.locale, operation.requestErrorKey, { path }), undefined, impact.authErrors);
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
        return [targetLabel(operation, host, call.target, call.input).then(label => ({ target: { objectType, primaryKey }, label }))];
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
        ...(impact.option && { option: { label: operation.text(host.locale, impact.option.labelKey), checked: impact.option.checked } }),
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

function successMessage(operation: BoundOperation, host: PanelOperationHost, context: ResultContext) {
  const message = operation.result!.message!;
  const locale = host.locale ?? host.executor.credentials.locale;
  const params = message.params && Object.fromEntries(Object.entries(message.params).map(([name, { from, emptyKey }]) => {
    const value = selected(context, from);
    return [name, value === "" && emptyKey ? operation.text(locale, emptyKey) : value];
  }));
  return operation.text(locale, message.key, params);
}

function affectedObjects(operation: BoundOperation, context: ResultContext) {
  const result = operation.result!;
  if (!result.objects || (result.affectedWhen && selected(context, result.affectedWhen) !== true)) return;
  const objects = selectedIdentities(result.objects, context);
  const objectTypes = result.objectTypes === "affected"
    ? [...new Set(objects.map(object => object.objectType))]
    : [...result.objectTypes];
  if (result.includeTargetType) objectTypes.push((context.target as PanelRecordTarget).objectType);
  const include = result.includeType;
  if (include) {
    if ("when" in include) {
      if (selected(context, include.from) === include.when) objectTypes.push(include.objectType);
    } else if (selectedIdentities([{ from: include.from, optional: include.optional }], context)
      .some(object => object.objectType === include.objectType)) {
      objectTypes.push(include.addType ?? include.objectType);
    }
  }
  const removed = result.removed && (!result.removeWhen || selected(context, result.removeWhen) === true)
    ? selectedIdentities(result.removed, context) : undefined;
  return { objects, objectTypes, ...(removed && { removed }) };
}

function success(operation: BoundOperation, host: PanelOperationHost, context: ResultContext): Extract<SinglePanelOperationOutcome, { kind: "success" }> {
  const result = operation.result!;
  const data = result.valueField ? runtimeJsonObjectSchema.parse(context.data[result.valueField])
    : result.fields ? Object.fromEntries(result.fields.map(name => [name, context.data[name]])) : context.data;
  const affected = affectedObjects(operation, context);
  const download = result.download;
  const note = result.messageFromList;
  const lines = note && z.array(z.string()).nullish().parse(context.data[note.field]);
  const created = result.created === false ? undefined
    : result.created ? selectedIdentities([result.created], context)[0]
    : operation.kind === "form.save" && context.target?.kind === "draft"
      ? { objectType: operation.objectType, primaryKey: identity.parse(data.id) }
      : undefined;
  return {
    kind: "success", data,
    ...(created && { created }),
    ...(result.message && { message: successMessage(operation, host, context) }),
    ...(note && lines?.length && {
      message: operation.text(host.locale, note.key, { [note.parameter]: lines.join(note.separator) }),
    }),
    ...(affected && { affected }),
    ...(download && { secret: panelSecretDeliverySchema.parse({
      title: operation.text(host.locale, download.titleKey), summary: operation.text(host.locale, download.summaryKey, data),
      download: { ...runtimeJsonObjectSchema.parse(selected(context, download.from)), encoding: "utf8" },
    }) }),
  };
}

export type DeclaredWriteOutcome = Extract<SinglePanelOperationOutcome, { kind: "success" | "refusal" | "failure" }>;

export function ownerReceiptOutcome(
  operation: BoundOperation,
  host: PanelOperationHost,
  target: PanelOperationTarget | null,
  input: Record<string, unknown>,
  receipt: PanelOwnerReceipt,
): DeclaredWriteOutcome {
  if (receipt.kind !== "success") {
    const acknowledgement = receipt.savedFields && Object.keys(receipt.savedFields).length > 0;
    const objectTypes = operation.result?.objectTypes;
    if (acknowledgement && target?.kind === "object" && objectTypes !== undefined) {
      const affected = {
        objects: [{ objectType: target.objectType, primaryKey: target.primaryKey }],
        objectTypes: objectTypes === "affected" ? [target.objectType] : objectTypes,
      };
      return { ...receipt, affected };
    }
    return receipt;
  }
  const outcome = success(operation, host, { target, input, data: receipt.data });
  return receipt.message === undefined ? outcome : { ...outcome, message: receipt.message };
}

async function readOwnerReceipt(response: Response, operation: BoundOperation, locale?: string) {
  const unreadable = operation.request!.unreadableRefusal;
  if (!unreadable || response.ok) {
    const body: unknown = await response.json();
    if (!response.ok && response.status === 403) {
      const parsed = panelOwnerReceiptSchema.safeParse(body);
      if (parsed.success) return parsed.data;
      const correlationId = response.headers.get("x-correlation-id") ?? response.headers.get("x-request-id") ?? undefined;
      const problem = normalizeErrorBody(body, { status: response.status, source: "java", correlationId });
      if (problem.code === "MANAGEMENT_FORBIDDEN" && problem.message) {
        return { kind: "refusal" as const, code: problem.code, message: problem.message };
      }
    }
    return panelOwnerReceiptSchema.parse(body);
  }

  // A read error leaves the write uncertain. Only a complete 4xx can be an unreadable refusal.
  const detail = await response.text();
  if (response.status < 400 || response.status >= 500)
    throw new BackendResponseError(response.status, detail, response.headers);

  let body: unknown;
  try {
    body = JSON.parse(detail);
  } catch (error) {
    if (!(error instanceof SyntaxError)) throw error;
  }
  const receipt = panelOwnerReceiptSchema.safeParse(body);
  if (receipt.success && receipt.data.kind === "refusal") return receipt.data;
  if (response.status === 403 && body !== undefined) {
    const correlationId = response.headers.get("x-correlation-id") ?? response.headers.get("x-request-id") ?? undefined;
    const problem = normalizeErrorBody(body, { status: response.status, source: "java", correlationId });
    if (problem.code === "MANAGEMENT_FORBIDDEN" && problem.message) {
      return { kind: "refusal" as const, code: problem.code, message: problem.message };
    }
  }
  return { kind: "refusal" as const, code: unreadable.code, message: operation.text(locale, unreadable.messageKey) };
}

function multipartBody(body: Record<string, unknown>, declaration: NonNullable<NonNullable<BoundOperation["request"]>["multipart"]>) {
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
    .filter((entry): entry is [string, PanelUploadedFile] => entry[1] !== null && "bytes" in entry[1]);
  if (staged.length === 0) return values;
  const form = new FormData();
  for (const [key, value] of Object.entries(values)) {
    form.set(key, typeof value === "string" ? value : JSON.stringify(value));
  }
  const fileMap = Object.fromEntries(staged.map(([name, file], index) => {
    form.append(declaration.part, new Blob([new Uint8Array(file.bytes)], { type: file.mime }), file.name);
    return [name, index];
  }));
  form.set(declaration.map, JSON.stringify(fileMap));
  return form;
}

async function postDeclaredEnvelope(operation: BoundOperation, host: PanelOperationHost, body: Record<string, unknown> | FormData) {
  const request = operation.request!;
  const errorMessage = operation.requestErrorKey && operation.text(host.locale, operation.requestErrorKey, { path: request.path });
  if (!(body instanceof FormData)) return ownerPost(host, request.path, body, ownerEnvelopeSchema,
    errorMessage, request.validationErrorStatus, request.authErrors);
  const response = await host.request(`${DATA_QUERY_GATEWAY}${request.path}`, { method: "POST", body });
  if (!response.ok && response.status !== 403 && response.status !== 422) {
    throw new HttpError(response.status, errorMessage ?? `Owner request failed: ${request.path}`, "OWNER_UNAVAILABLE");
  }
  return ownerEnvelopeSchema.parse(await response.json());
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
    const envelope = await postDeclaredEnvelope(operation, host, { ...values, [idsField]: ids });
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

async function prepareWrites(operation: BoundOperation, host: PanelOperationHost,
  calls: readonly { target: PanelOperationTarget | null; input: Record<string, unknown> }[],
) {
  const prepare = operation.request?.prepare;
  if (!prepare) return;
  const data = await readDeclaredOwner(operation, host, prepare, { calls });
  return z.array(preparedWriteSchema).length(calls.length).parse(data);
}

/** The direct settings route also projects the owner's transport status onto its public HTTP response. */
export async function executeDeclaredWrite(operation: BoundOperation, host: PanelOperationHost, target: PanelOperationTarget | null,
  input: Record<string, unknown>, resultSchema: z.ZodTypeAny, option?: boolean, intentId?: string,
  prepared?: z.infer<typeof preparedWriteSchema>, basis?: RuntimeJsonValue): Promise<{ outcome: DeclaredWriteOutcome; ownerStatus?: unknown }> {
  if (prepared && "refusal" in prepared) return { outcome: { kind: "refusal", ...prepared.refusal } };
  let data: RuntimeJsonObject;
  let message: string | undefined;
  const refusalCode = operation.call?.refusalCode ?? (operation.request?.transport === "productOwner" ? operation.request.failureCode : undefined);
  const refusal = operation.call?.refusal;
  try {
    if (operation.call) {
      const receipt = await operation.calls!.writes[operation.call.name](host, target as PanelRecordTarget | null, input, intentId!,
        basis !== undefined || option !== undefined ? { basis, option } : undefined);
      if (operation.call.response === "ownerReceipt") {
        const response = receipt as PanelOwnerReceipt;
        if (response.kind !== "success") return { outcome: response };
        ({ data, message } = response);
      } else {
        data = operation.result!.value ?? (receipt as RuntimeJsonObject);
      }
    } else {
      const request = operation.request!;
      const body = prepared?.body ?? bodyFor(operation, host.locale, target, { ...request.inputDefaults, ...input });
      if (request.optionField && option !== undefined) body[request.optionField] = option;
      if (request.response === "ownerReceipt") {
        const response = await requestOwnerPost(host, request.path, body, {
          authErrors: request.authErrors,
          headers: request.intentHeader && { [request.intentHeader]: intentId! },
        });
        const receipt = await readOwnerReceipt(response, operation, host.locale);
        if (receipt.kind !== "success") {
          const acknowledgement = receipt.savedFields && Object.keys(receipt.savedFields).length > 0;
          const objectTypes = operation.result?.objectTypes;
          if (acknowledgement && target?.kind === "object" && objectTypes !== undefined) {
            const affected = {
              objects: [{ objectType: target.objectType, primaryKey: target.primaryKey }],
              objectTypes: objectTypes === "affected" ? [target.objectType] : objectTypes,
            };
            return { outcome: { ...receipt, affected }, ownerStatus: response.status };
          }
          return { outcome: receipt, ownerStatus: response.status };
        }
        if (!response.ok) throw new HttpError(response.status, "An unsuccessful owner response carried a success receipt", "OWNER_UNAVAILABLE");
        ({ data, message } = receipt);
      } else if (request.transport === "productOwner") {
        const response = await backendPost(operation.id, config.dataQuery.baseUrl + request.path, body,
          { headers: productDefinitionOwnerHeaders(host.executor.credentials), retries: 1 });
        data = runtimeJsonObjectSchema.parse(JSON.parse(response.text));
      } else {
        const transport = request.multipart ? multipartBody(body, request.multipart) : body;
        if (transport === undefined) {
          const { code, messageKey } = request.multipart!.invalidJson;
          return { outcome: { kind: "refusal", code, message: operation.text(host.locale, messageKey) } };
        }
        const envelope = await postDeclaredEnvelope(operation, host, transport);
        if (!envelope.success) return {
          outcome: request.refusalCode
            ? { kind: "refusal", code: request.refusalCode, message: envelope.message ?? operation.text(host.locale, request.failureKey!) }
            : ownerWriteFailure(envelope, request.failureCode!, operation.text(host.locale, request.failureKey!)),
          ownerStatus: envelope.status,
        };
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
    }
  } catch (error) {
    if (!(error instanceof HttpError) || error.status < 400 || error.status >= 500) throw error;
    if (error.status === 403 && error.code === "MANAGEMENT_FORBIDDEN") return {
      outcome: { kind: "refusal", code: error.code, message: error.message },
    };
    const httpRefusal = operation.request?.httpRefusal;
    if (httpRefusal && error.status === httpRefusal.status) return {
      outcome: { kind: "refusal", code: httpRefusal.code, message: operation.text(host.locale, httpRefusal.messageKey) },
    };
    if (refusal) return { outcome: operation.calls!.refusals![refusal](error, host) };
    if (refusalCode) return { outcome: { kind: "refusal", code: error.code ?? refusalCode, message: error.message } };
    throw error;
  }
  const outcome = success(operation, host, { target, input, data });
  resultSchema.parse(outcome.data);
  return { outcome: message === undefined ? outcome : { ...outcome, message } };
}

const ownerInputFormSchema = panelOwnerOperationDescriptorSchema.pick({ inputSchema: true, uploads: true }).strict();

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

export type SpecialWrite =
  | {
      availability: PanelOperationAvailability;
      inspect(host: PanelOperationHost, calls: readonly PanelOperationCall[]): Promise<PanelOwnerImpact>;
      execute(host: PanelOperationHost, target: PanelRecordTarget, basis?: RuntimeJsonValue, option?: boolean): Promise<DeclaredWriteOutcome>;
    }
  | {
      availability?: PanelOperationAvailability;
      inspect?(host: PanelOperationHost, calls: readonly PanelOperationCall[]): Promise<PanelOwnerImpact>;
      executeOperation(
        operation: BoundOperation,
        host: PanelOperationHost,
        target: PanelOperationTarget | null,
        input: Record<string, unknown>,
        intentId: string,
        basis?: RuntimeJsonValue,
        option?: boolean,
      ): Promise<DeclaredWriteOutcome>;
    };

export type SpecialRead = (host: PanelOperationHost, id: string, input: RuntimeJsonObject) => Promise<RuntimeJsonObject>;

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

export function declaredServerOperation(declaration: DeclaredOperation, owner: OperationOwner, specialReads: Record<string, SpecialRead>, specialWrites: ReadonlyMap<string, SpecialWrite> = new Map()): PanelServerOperation {
  const operation: BoundOperation = { ...declaration, text: owner.text, calls: owner.calls };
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
    : targetKey === undefined ? identity
      : "const" in targetKey ? z.literal(targetKey.const)
        : "maxLength" in targetKey ? z.string().min(1).max(targetKey.maxLength) : runtimeIdSchema;
  const selectedTarget = z.object({
    kind: z.literal("object"), objectType: z.literal(operation.objectType), primaryKey,
  }).strict();
  const special = operation.effect === "write" && operation.special
    ? specialWrites.get(operation.special.implementation) : undefined;
  if (operation.effect === "write" && operation.special && !special)
    throw new Error(`Unknown special write implementation: ${operation.special.implementation}`);
  const base = {
    handlerRef: operation.id, labelKey: operation.labelKey, declared: operation,
    targetType: operation.objectType, secretFields: operation.secretFields,
    binding: operation.kind === "form.save" && operation.formBinding !== "operation"
      ? { kind: "PlatformObjectType" as const, id: operation.objectType }
      : { kind: "PlatformOperation" as const, id: operation.id },
    managementPermissions: managementPermissions(operation.permission),
    availability: special?.availability ?? declaredAvailability(operation),
    inputForm: operation.inputForm ? declaredInputForm(operation) : owner.inputForms?.[operation.id],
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
    if (operation.call) {
      const targetless = operation.target.source === "none";
      return {
        ...read, targetType: targetless ? undefined : read.targetType,
        targetSchema: targetless ? z.undefined()
          : operation.target.source === "draft" ? panelFormTargetSchema.optional() : selectedTarget,
        describeResultSections: owner.resultSections?.[operation.id] ?? read.describeResultSections,
        resultSchema: owner.resultSchemas?.[operation.id] ?? objectValidator<PanelReadOperationResult>(operation.resultSchema),
        execute: operation.calls!.reads![operation.call.name],
      };
    }
    const { request } = operation;
    if (request?.response === "readResult") {
      const resultSchema = objectValidator<z.infer<typeof panelReadOperationJsonResultSchema>>(operation.resultSchema);
      return {
        ...read, resultSchema,
        async execute(host, call) {
          const body = bodyFor(operation, host.locale, call.target ?? null, call.input);
          let data: unknown;
          if (request.httpErrors === "ownerCode") {
            const unavailable = request.unavailableOn5xx;
            data = await ownerCodeRead(host, request.path, body, request.authErrors, unavailable && {
              code: unavailable.code, message: operation.text(host.locale, unavailable.messageKey),
            });
          } else {
            const response = await ownerPost(host, request.path, body, readResultEnvelopeSchema, undefined, undefined, request.authErrors);
            if (!response.success)
              throw new HttpError(422, response.message ?? operation.text(host.locale, request.failureKey!), response.code ?? request.failureCode);
            data = response.data;
          }
          return resultSchema.parse(data);
        },
      } satisfies PanelReadServerOperation;
    }
    const ownerData = operation.request?.dataSchema ? objectValidator(operation.request.dataSchema) : runtimeJsonObjectSchema;
    const readResult = objectValidator<{ kind: "json"; value: RuntimeJsonObject }>(operation.resultSchema);
    return {
      ...read, resultSchema: readResult,
      async execute(host, call) {
        let value: RuntimeJsonObject;
        if (operation.special) value = await specialReads[operation.special.implementation](host, (call.target as PanelRecordTarget).primaryKey, call.input);
        else {
          const request = operation.request!;
          const response = await ownerPost(host, request.path, bodyFor(operation, host.locale, call.target ?? null, call.input),
            ownerEnvelopeSchema, operation.requestErrorKey && operation.text(host.locale, operation.requestErrorKey, { path: request.path }),
            undefined, request.authErrors);
          if (!response.success) throw new HttpError(422, response.message ?? operation.text(host.locale, request.failureKey!), request.failureCode);
          value = ownerData.parse(response.data);
        }
        return readResult.parse({ kind: "json", value });
      },
    } satisfies PanelReadServerOperation;
  }
  const nativeInput = operation.call && owner.inputSchemas?.[operation.id];
  const inputSchema = nativeInput ?? declaredInputSchema();
  const uploads = operation.kind === "action" && !operation.batch ? operation.uploads : undefined;
  const resultSchema = (operation.call && owner.resultSchemas?.[operation.id]) || objectValidator(operation.resultSchema);
  const execute = async (host: PanelOperationHost, target: PanelOperationTarget | null, input: Record<string, unknown>,
    intentId: string, basis?: RuntimeJsonValue, option?: boolean) => {
    if (special) {
      const outcome = "executeOperation" in special
        ? await special.executeOperation(operation, host, target, input, intentId, basis, option)
        : await special.execute(host, target as PanelRecordTarget, basis, option);
      if (outcome.kind === "success") resultSchema.parse(outcome.data);
      return outcome;
    }
    const prepared = await prepareWrites(operation, host, [{ target, input }]);
    return runWrite(host, target, input, intentId, option, prepared?.[0], basis);
  };
  const runWrite = async (host: PanelOperationHost, target: PanelOperationTarget | null, input: Record<string, unknown>,
    intentId: string, option?: boolean, prepared?: z.infer<typeof preparedWriteSchema>, basis?: RuntimeJsonValue) => {
    // Uploaded inputs have already been validated as references and resolved against the staging store.
    let normalized = input;
    if (!(operation.call && uploads?.length)) {
      if (nativeInput) {
        const parsed = inputSchema.safeParse(input);
        if (!parsed.success) {
          const isFieldConstraintOnly = parsed.error.issues.length > 0 && parsed.error.issues.every((issue) =>
            issue.path.length > 0
            && (issue.code === z.ZodIssueCode.too_small
              || issue.code === z.ZodIssueCode.too_big
              || issue.code === z.ZodIssueCode.invalid_string),
          );
          if (isFieldConstraintOnly) {
            const errors = zodIssuesToFieldErrors(parsed.error.issues, { locale: host.locale, input });
            if (errors.length > 0) {
              return { kind: "refusal" as const, code: "FIELD_VALIDATION_FAILED", message: errors[0]!.message, errors };
            }
          }
          throw parsed.error;
        }
        normalized = parsed.data;
      } else if (operation.trimInput) {
        normalized = normalizeInput(input as RuntimeJsonObject, operation.trimInput);
      }
    }
    return (await executeDeclaredWrite(operation, host, target, normalized, resultSchema, option, intentId, prepared, basis)).outcome;
  };
  const write = {
    ...base, inputSchema, resultSchema, effect: "write" as const,
    candidatePreview: operation.candidatePreview,
    inspectImpact: special?.inspect ? { handlerRef: `${operation.id}.inspect-impact`, inspect: special.inspect } : declaredImpact(operation),
    execute,
  };
  if (operation.kind === "form.save") {
    const checkDraft = operation.formDraftCheck && objectValidator(operation.formDraftCheck);
    const hooks = owner.formHooks?.[operation.id];
    return {
      ...write, kind: "form.save", batch: false, create: operation.create,
      ...(operation.fixedForm && { inputForm: fixedInputForm(operation) }),
      targetSchema: operation.formTarget === "draft" ? panelFormTargetSchema.options[1]
        : operation.create ? z.discriminatedUnion("kind", [selectedTarget, panelFormTargetSchema.options[1]]) : selectedTarget,
      ...hooks,
      draftInput: hooks?.draftInput ?? (input => {
        checkDraft?.parse(input);
        return input.values as RuntimeJsonObject;
      }),
    };
  }
  if (operation.target.source !== "input") return { ...write, kind: "action", batch: false, uploads, targetSchema: z.null() };
  const action = {
    ...write, kind: "action" as const, targetInput: operation.target.input,
    ...(operation.targetTypes ? {
      targetTypes: operation.targetTypes, targetType: undefined,
      targetSchema: panelFormTargetSchema.options[0].extend({ primaryKey }).refine(
        target => operationAcceptsTargetType(target.objectType, undefined, operation.targetTypes),
        () => ({ message: operation.text(undefined, operation.targetErrorKey!) }),
      ),
    } : { targetType: operation.objectType, targetSchema: selectedTarget }),
    targetLabel: (host: PanelOperationHost, target: PanelRecordTarget, input?: Record<string, unknown>) => targetLabel(operation, host, target, input),
    ...(operation.doneKey && { done: (host: PanelOperationHost, name: string) => operation.text(host.locale, operation.doneKey!, { name }) }),
  };
  if (!operation.batch) return { ...action, batch: false, uploads };
  if (operation.request?.batch) return { ...action, batch: true, ...declaredGroupedWrite(operation, resultSchema) };
  return {
    ...action, batch: true,
    async executeBatch(host, calls, intentId) {
      const prepared = await prepareWrites(operation, host, calls);
      const [first, ...rest] = await Promise.all(calls.map(async ({ target, input }, index) => ({
        target: { objectType: target.objectType, primaryKey: target.primaryKey },
        outcome: await runWrite(host, target, input, intentId, undefined, prepared?.[index]).catch((error: unknown) => ({
          kind: "unknown" as const, message: error instanceof Error ? error.message : String(error),
        })),
      })));
      return { kind: "batch", items: [first, ...rest] };
    },
  };
}

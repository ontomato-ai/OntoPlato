import Ajv from "ajv";
import { z } from "zod";
import { runtimeIdSchema, runtimeJsonObjectSchema, runtimeTimestampSchema, type RuntimeJsonObject, type RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { panelFormTargetSchema, panelObjectIdentitySchema, panelOperationUnavailableSchema, type PanelOperationCall } from "@ontomato/contracts/panel-manifest";
import { DATA_QUERY_GATEWAY } from "@ontomato/contracts/panel-client-requests";
import { panelOperationImpactSchema, type PanelOperationImpact, type PanelReadOperationResult } from "@ontomato/contracts/panel-operations";
import { panelOwnerReceiptSchema, panelSecretDeliverySchema } from "@ontomato/contracts/panel-agent";
import { operationAcceptsTargetType, panelFormDescriptionSchema } from "@ontomato/contracts/panel-projection";
import { BackendResponseError, backendPost } from "../../utils/backend-client";
import { config } from "../../config/application";
import { HttpError } from "../../utils/errors";
import { objectDecisionSchema } from "../product-governance/authorization";
import { productDefinitionOwnerHeaders } from "../product-governance/service-authentication";
import { ownerEnvelopeSchema, ownerPost, ownerReadPost, ownerRecord, ownerWriteFailure, refusalRead, valuesForTarget } from "./data-query-operations";
import type { AffectedIdentity, BoundOperation, DeclaredOperation, OperationOwner } from "./owner-operation";
import { readyPayload } from "./registered-data-read";
import type {
  PanelImpactInspector, PanelOperationAvailability, PanelOperationHost, PanelOperationInputForm, PanelOperationTarget, PanelOwnerImpact,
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
  const values = { ...input };
  for (const field of fields) {
    const value = values[field];
    if (typeof value === "string") values[field] = value.trim();
  }
  return values;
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
  if (operation.request?.body === "call") return { target, input };
  if (operation.request?.body === "input") return { ...input };
  if (operation.kind === "form.save") {
    const { values, submittedFields } = input;
    const keys = operation.formErrorKeys!;
    return { ...valuesForTarget(target!, values as RuntimeJsonObject, {
      draft: operation.text(locale, keys.draft), existing: operation.text(locale, keys.existing),
    }), ...(submittedFields ? { submittedFields } : {}) };
  }
  const { defaults, targetField } = operation.request!;
  return { ...defaults, ...input, ...(targetField && { [targetField]: (target as PanelRecordTarget).primaryKey }) };
}

async function targetLabel(operation: BoundOperation, host: PanelOperationHost, target: PanelRecordTarget, input?: Record<string, unknown>) {
  if (operation.targetLabelCall) return operation.calls!.labels[operation.targetLabelCall](host, target);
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
  const unavailable = operation.text(host.locale, record.failureKey);
  const data = record.body === "call"
    ? await ownerReadPost({ request: (path, init) => {
        const headers = new Headers(init.headers);
        headers.set("Accept-Language", host.locale ?? "en");
        return host.request(path, { ...init, headers }, "initiator");
      } }, record.path, { target, input: input ?? {} }, record.failureCode, unavailable, record.httpErrors)
    : await ownerRecord(host, target, record.path, record.failureCode, unavailable, record.httpErrors);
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
    async inspect(host, calls) {
      const result = await operation.calls!.impacts![impact.call](host, calls);
      return result === null ? null : panelOperationImpactSchema.parse(result);
    },
  };
  const readImpact = async (host: PanelOperationHost, path: string, body: unknown) => {
    const response = await ownerPost(host, path, body, ownerEnvelopeSchema,
      operation.requestErrorKey && operation.text(host.locale, operation.requestErrorKey, { path }));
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
      const data = impact.httpErrors === "ownerRead"
        ? await ownerReadPost(host, impact.path, { calls }, impact.failureCode,
          operation.text(host.locale, impact.failureKey), impact.httpErrors)
        : await readImpact(host, impact.path, { calls });
      return panelOperationImpactSchema.parse(data);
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
    if (!item.objectType) return [panelObjectIdentitySchema.parse(value)];
    return (Array.isArray(value) ? value : [value]).map(id => ({ objectType: item.objectType!, primaryKey: identity.parse(id) }));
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

function success(operation: BoundOperation, host: PanelOperationHost, context: ResultContext): Extract<SinglePanelOperationOutcome, { kind: "success" }> {
  const result = operation.result!;
  const data = result.fields ? Object.fromEntries(result.fields.map(name => [name, context.data[name]])) : context.data;
  const objects = selectedIdentities(result.objects, context);
  const objectTypes = result.objectTypes === "affected"
    ? [...new Set(objects.map(object => object.objectType))]
    : [...result.objectTypes];
  if (result.includeTargetType) objectTypes.push((context.target as PanelRecordTarget).objectType);
  if (result.includeType && panelObjectIdentitySchema.parse(selected(context, result.includeType.from)).objectType === result.includeType.objectType)
    objectTypes.push(result.includeType.addType ?? result.includeType.objectType);
  const removed = result.removed && (!result.removeWhen || selected(context, result.removeWhen) === true)
    ? selectedIdentities(result.removed, context) : undefined;
  const download = result.download;
  const note = result.messageFromList;
  const lines = note && z.array(z.string()).nullish().parse(context.data[note.field]);
  const created = result.created ? selectedIdentities([result.created], context)[0]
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
    affected: { objects, objectTypes, ...(removed && { removed }) },
    ...(download && { secret: panelSecretDeliverySchema.parse({
      title: operation.text(host.locale, download.titleKey), summary: operation.text(host.locale, download.summaryKey, data),
      download: { ...runtimeJsonObjectSchema.parse(selected(context, download.from)), encoding: "utf8" },
    }) }),
  };
}

type DeclaredWriteOutcome = Extract<SinglePanelOperationOutcome, { kind: "success" | "refusal" | "failure" }>;

async function readOwnerReceipt(response: Response, operation: BoundOperation, locale?: string) {
  const unreadable = operation.request!.unreadableRefusal;
  if (!unreadable || response.ok) return panelOwnerReceiptSchema.parse(await response.json());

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
  return { kind: "refusal" as const, code: unreadable.code, message: operation.text(locale, unreadable.messageKey) };
}

async function prepareWrites(operation: BoundOperation, host: PanelOperationHost,
  calls: readonly { target: PanelOperationTarget | null; input: Record<string, unknown> }[],
) {
  const prepare = operation.request?.prepare;
  if (!prepare) return;
  const data = await ownerReadPost(host, prepare.path, { calls }, prepare.failureCode,
    operation.text(host.locale, prepare.failureKey), prepare.httpErrors);
  return z.array(preparedWriteSchema).length(calls.length).parse(data);
}

/** The direct settings route also projects the owner's transport status onto its public HTTP response. */
export async function executeDeclaredWrite(operation: BoundOperation, host: PanelOperationHost, target: PanelOperationTarget | null,
  input: Record<string, unknown>, resultSchema: z.ZodTypeAny, option?: boolean, intentId?: string,
  prepared?: z.infer<typeof preparedWriteSchema>): Promise<{ outcome: DeclaredWriteOutcome; ownerStatus?: unknown }> {
  if (prepared && "refusal" in prepared) return { outcome: { kind: "refusal", ...prepared.refusal } };
  let data: RuntimeJsonObject;
  let message: string | undefined;
  const refusalCode = operation.call?.refusalCode ?? (operation.request?.transport === "productOwner" ? operation.request.failureCode : undefined);
  const refusal = operation.call?.refusal;
  try {
    if (operation.call) {
      const receipt = await operation.calls!.writes[operation.call.name](host, target as PanelRecordTarget | null, input);
      data = operation.result!.value ?? (receipt as RuntimeJsonObject);
    } else {
      const request = operation.request!;
      const body = prepared?.body ?? bodyFor(operation, host.locale, target, input);
      if (request.optionField && option !== undefined) body[request.optionField] = option;
      if (request.response === "ownerReceipt") {
        const response = await host.request(DATA_QUERY_GATEWAY + request.path, {
          method: "POST",
          headers: { "Content-Type": "application/json", ...(request.intentHeader && { [request.intentHeader]: intentId! }) },
          body: JSON.stringify(body),
        });
        const receipt = await readOwnerReceipt(response, operation, host.locale);
        if (receipt.kind !== "success") return { outcome: receipt, ownerStatus: response.status };
        if (!response.ok) throw new HttpError(response.status, "An unsuccessful owner response carried a success receipt", "OWNER_UNAVAILABLE");
        ({ data, message } = receipt);
      } else if (request.transport === "productOwner") {
        const response = await backendPost(operation.id, config.dataQuery.baseUrl + request.path, body,
          { headers: productDefinitionOwnerHeaders(host.executor.credentials), retries: 1 });
        data = runtimeJsonObjectSchema.parse(JSON.parse(response.text));
      } else {
        const envelope = await ownerPost(host, request.path, body, ownerEnvelopeSchema,
          operation.requestErrorKey && operation.text(host.locale, operation.requestErrorKey, { path: request.path }), request.validationErrorStatus);
        if (!envelope.success) return {
          outcome: request.refusalCode
            ? { kind: "refusal", code: request.refusalCode, message: envelope.message ?? operation.text(host.locale, request.failureKey!) }
            : ownerWriteFailure(envelope, request.failureCode!, operation.text(host.locale, request.failureKey!)),
          ownerStatus: envelope.status,
        };
        data = operation.result!.value ?? runtimeJsonObjectSchema.parse(operation.kind === "form.save" ? envelope.data : envelope.data ?? {});
      }
    }
  } catch (error) {
    if (!(error instanceof HttpError) || error.status < 400 || error.status >= 500) throw error;
    if (refusal) return { outcome: operation.calls!.refusals![refusal](error, host) };
    if (refusalCode) return { outcome: { kind: "refusal", code: error.code ?? refusalCode, message: error.message } };
    throw error;
  }
  const outcome = success(operation, host, { target, input, data });
  resultSchema.parse(outcome.data);
  return { outcome: message === undefined ? outcome : { ...outcome, message } };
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

export interface SpecialWrite {
  availability: PanelOperationAvailability;
  inspect(host: PanelOperationHost, calls: readonly PanelOperationCall[]): Promise<PanelOwnerImpact>;
  execute(host: PanelOperationHost, target: PanelRecordTarget, basis?: RuntimeJsonValue, option?: boolean): Promise<DeclaredWriteOutcome>;
}

export type SpecialRead = (host: PanelOperationHost, id: string, input: RuntimeJsonObject) => Promise<RuntimeJsonObject>;

function fieldDescription(operation: BoundOperation, locale?: string): RuntimeJsonObject {
  const { $schema: _dialect, properties, ...shape } = operation.inputSchema;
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
    return operation.trimInput
      ? runtimeJsonObjectSchema.transform(input => normalizeInput(input, operation.trimInput!)).pipe(validator)
      : validator;
  };
  const { fixedForm, targetKey } = operation;
  const primaryKey = fixedForm ? z.literal(fixedForm.primaryKey)
    : targetKey === undefined ? identity
      : "const" in targetKey ? z.literal(targetKey.const) : runtimeIdSchema;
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
    availability: special?.availability ?? declaredAvailability(operation),
    ...(operation.fields && { describeLocalInputSchema: (locale?: string) => fieldDescription(operation, locale) }),
  };
  if (operation.effect === "read") {
    const read = {
      ...base, kind: "action" as const, effect: "read" as const, batch: false as const, target: operation.target,
      inputSchema: declaredInputSchema(),
    };
    if (operation.call) {
      const targetless = operation.target.source === "none";
      return {
        ...read, targetType: targetless ? undefined : read.targetType,
        targetSchema: targetless ? z.undefined() : selectedTarget,
        resultSchema: objectValidator<PanelReadOperationResult>(operation.resultSchema),
        execute: operation.calls!.reads![operation.call.name],
      };
    }
    const ownerData = operation.request?.dataSchema ? objectValidator(operation.request.dataSchema) : runtimeJsonObjectSchema;
    const readResult = objectValidator<{ kind: "json"; value: RuntimeJsonObject }>(operation.resultSchema);
    return {
      ...read, resultSchema: readResult,
      targetSchema: operation.target.source === "none" ? panelFormTargetSchema.optional() : selectedTarget,
      async execute(host, call) {
        let value: RuntimeJsonObject;
        if (operation.special) value = await specialReads[operation.special.implementation](host, (call.target as PanelRecordTarget).primaryKey, call.input);
        else {
          const request = operation.request!;
          const response = await ownerPost(host, request.path, bodyFor(operation, host.locale, call.target ?? null, call.input),
            ownerEnvelopeSchema, operation.requestErrorKey && operation.text(host.locale, operation.requestErrorKey, { path: request.path }));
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
  const resultSchema = objectValidator(operation.resultSchema);
  const execute = async (host: PanelOperationHost, target: PanelOperationTarget | null, input: Record<string, unknown>,
    intentId: string, basis?: RuntimeJsonValue, option?: boolean) => {
    if (special) {
      const outcome = await special.execute(host, target as PanelRecordTarget, basis, option);
      if (outcome.kind === "success") resultSchema.parse(outcome.data);
      return outcome;
    }
    const prepared = await prepareWrites(operation, host, [{ target, input }]);
    return runWrite(host, target, input, intentId, option, prepared?.[0]);
  };
  const runWrite = async (host: PanelOperationHost, target: PanelOperationTarget | null, input: Record<string, unknown>,
    intentId: string, option?: boolean, prepared?: z.infer<typeof preparedWriteSchema>) => {
    // Uploaded inputs have already been validated as references and resolved against the staging store.
    const normalized = operation.call && uploads?.length ? input : nativeInput ? inputSchema.parse(input)
      : operation.trimInput ? normalizeInput(input as RuntimeJsonObject, operation.trimInput) : input;
    return (await executeDeclaredWrite(operation, host, target, normalized, resultSchema, option, intentId, prepared)).outcome;
  };
  const write = {
    ...base, inputSchema, resultSchema, effect: "write" as const,
    inspectImpact: special ? { handlerRef: `${operation.id}.inspect-impact`, inspect: special.inspect } : declaredImpact(operation),
    execute,
  };
  if (operation.kind === "form.save") {
    const checkDraft = operation.formDraftCheck && objectValidator(operation.formDraftCheck);
    return {
      ...write, kind: "form.save", batch: false, create: operation.create,
      ...(operation.fixedForm && { inputForm: fixedInputForm(operation) }),
      targetSchema: operation.formTarget === "draft" ? panelFormTargetSchema.options[1]
        : operation.create ? z.discriminatedUnion("kind", [selectedTarget, panelFormTargetSchema.options[1]]) : selectedTarget,
      draftInput(input) {
        checkDraft?.parse(input);
        return input.values as RuntimeJsonObject;
      },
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

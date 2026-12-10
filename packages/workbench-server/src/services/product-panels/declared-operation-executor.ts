import Ajv from "ajv";
import { z } from "zod";
import { runtimeJsonObjectSchema, type RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { panelFormTargetSchema, panelObjectIdentitySchema } from "@ontomato/contracts/panel-manifest";
import type { PanelOperationImpact } from "@ontomato/contracts/panel-operations";
import { panelSecretDeliverySchema } from "@ontomato/contracts/panel-agent";
import { getLocale, resolveLocale } from "../../i18n";
import { backendPost } from "../../utils/backend-client";
import { config } from "../../config/application";
import { HttpError } from "../../utils/errors";
import { objectDecisionSchema } from "../product-governance/authorization";
import { productDefinitionOwnerHeaders } from "../product-governance/service-authentication";
import { ownerEnvelopeSchema, ownerPost, ownerRecord, ownerWriteFailure, refusalRead, valuesForTarget } from "./data-query-operations";
import type { AffectedIdentity, DeclaredOperation } from "./owner-operation";
import { ownerOperationCatalog } from "./owner-operation-catalog";
import { readyPayload } from "./registered-data-read";
import type {
  PanelImpactInspector, PanelOperationAvailability, PanelOperationHost, PanelOperationTarget, PanelRecordTarget,
  PanelServerOperation, SinglePanelOperationOutcome,
} from "./server-operations";

const validator = new Ajv();
const identity = panelObjectIdentitySchema.shape.primaryKey;
const recordLabel = z.object({ label: z.string().min(1) });

/** The published JSON schema is also the validator at the call boundary. */
function objectValidator<T = RuntimeJsonObject>(schema: RuntimeJsonObject) {
  const validate = validator.compile(schema);
  return z.custom<T>((input: unknown) => validate(input), () => ({
    message: validator.errorsText(validate.errors),
  }));
}

export function operationText(locale: string | undefined, key: string, params?: Record<string, unknown>): string {
  const text = ownerOperationCatalog.locales[locale ? resolveLocale(locale) : getLocale()][key];
  return params ? text.replace(/\{(\w+)\}/g, (_: string, name: string) => String(params[name])) : text;
}

function declaredAvailability(operation: DeclaredOperation): PanelOperationAvailability | undefined {
  const { availability, objectType: type, id } = operation;
  if (!availability) return;
  const name = availability.read;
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

function bodyFor(operation: DeclaredOperation, locale: string | undefined, target: PanelOperationTarget | null, input: Record<string, unknown>): Record<string, unknown> {
  if (operation.kind === "form.save") {
    const { values, submittedFields } = input;
    const keys = operation.formErrorKeys!;
    return { ...valuesForTarget(target!, values as RuntimeJsonObject, {
      draft: operationText(locale, keys.draft), existing: operationText(locale, keys.existing),
    }), ...(submittedFields ? { submittedFields } : {}) };
  }
  const { defaults, targetField } = operation.request!;
  return { ...defaults, ...input, ...(targetField && { [targetField]: (target as PanelRecordTarget).primaryKey }) };
}

async function targetLabel(operation: DeclaredOperation, host: PanelOperationHost, target: PanelRecordTarget) {
  const record = operation.record!;
  return recordLabel.parse(await ownerRecord(host, target, record.path, record.failureCode,
    operationText(host.locale, record.failureKey))).label;
}

function declaredImpact(operation: DeclaredOperation): PanelImpactInspector | undefined {
  const impact = operation.impact;
  if (!impact) return;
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
        const response = await ownerPost(host, impact.path, body, ownerEnvelopeSchema,
          operationText(host.locale, operation.requestErrorKey, { path: impact.path }));
        if (!response.success && !impact.defaults && !impact.list) {
          const message = response.message ?? operationText(host.locale, impact.failureKey!);
          const code = impact.ownerRefusalCode ? ownerWriteFailure(response, impact.failureCode!, message).code : impact.failureCode;
          throw new HttpError(impact.failureStatus ?? 422, message, code);
        }
        const data = response.success ? (facts ? facts.parse(response.data) : response.data as RuntimeJsonObject) : {};
        params = { ...impact.defaults, ...data };
        if (impact.list) {
          const field = impact.list.field;
          const values = z.array(z.string()).parse(params[field] ?? []).map(value => value.trim()).filter(Boolean);
          if (!values.length) summaryKey = impact.list.emptyKey;
          params[field] = values.join(operationText(host.locale, impact.list.separatorKey));
        }
      }
      const result: PanelOperationImpact = {
        summary: operationText(host.locale, summaryKey, params), objects,
        total: impact.totalField ? z.number().int().nonnegative().parse(params[impact.totalField]) : objects.length,
        ...(impact.option && { option: { label: operationText(host.locale, impact.option.labelKey), checked: impact.option.checked } }),
      };
      return result;
    },
  };
}

type ResultContext = { target: PanelOperationTarget | null; input: RuntimeJsonObject; data: RuntimeJsonObject };

function selected(context: ResultContext, path: string) {
  const [source, field] = path.split(".") as [keyof ResultContext, string];
  return (context[source] as RuntimeJsonObject)[field];
}

function selectedIdentities(items: AffectedIdentity[], context: ResultContext) {
  return items.flatMap(item => {
    const value = selected(context, item.from);
    if (value === undefined && item.optional) return [];
    if (!item.objectType) return [panelObjectIdentitySchema.parse(value)];
    return (Array.isArray(value) ? value : [value]).map(id => ({ objectType: item.objectType!, primaryKey: identity.parse(id) }));
  });
}

function success(operation: DeclaredOperation, host: PanelOperationHost, context: ResultContext): Extract<SinglePanelOperationOutcome, { kind: "success" }> {
  const result = operation.result!;
  const data = result.fields ? Object.fromEntries(result.fields.map(name => [name, context.data[name]])) : context.data;
  const objectTypes = [...result.objectTypes];
  if (result.includeType && panelObjectIdentitySchema.parse(selected(context, result.includeType.from)).objectType === result.includeType.objectType)
    objectTypes.push(result.includeType.objectType);
  const removed = result.removed && (!result.removeWhen || selected(context, result.removeWhen) === true)
    ? selectedIdentities(result.removed, context) : undefined;
  const download = result.download;
  return {
    kind: "success", data,
    ...(operation.kind === "form.save" && context.target?.kind === "draft" && {
      created: { objectType: operation.objectType, primaryKey: identity.parse(data.id) },
    }),
    affected: { objects: selectedIdentities(result.objects, context), objectTypes, ...(removed && { removed }) },
    ...(download && { secret: panelSecretDeliverySchema.parse({
      title: operationText(host.locale, download.titleKey), summary: operationText(host.locale, download.summaryKey, data),
      download: { ...runtimeJsonObjectSchema.parse(selected(context, download.from)), encoding: "utf8" },
    }) }),
  };
}

async function executeWrite(operation: DeclaredOperation, host: PanelOperationHost, target: PanelOperationTarget | null,
  input: RuntimeJsonObject, parseResult: (value: unknown) => unknown, option?: boolean): Promise<SinglePanelOperationOutcome> {
  const request = operation.request!;
  const body = bodyFor(operation, host.locale, target, input);
  if (request.optionField && option !== undefined) body[request.optionField] = option;
  let data: RuntimeJsonObject;
  if (request.transport === "productOwner") {
    try {
      const response = await backendPost(operation.id, config.dataQuery.baseUrl + request.path, body,
        { headers: productDefinitionOwnerHeaders(host.executor.credentials), retries: 1 });
      data = runtimeJsonObjectSchema.parse(JSON.parse(response.text));
    } catch (error) {
      if (!(error instanceof HttpError) || error.status < 400 || error.status >= 500) throw error;
      return { kind: "refusal", code: error.code ?? request.failureCode, message: error.message };
    }
  } else {
    const envelope = await ownerPost(host, request.path, body, ownerEnvelopeSchema,
      operationText(host.locale, operation.requestErrorKey, { path: request.path }));
    if (!envelope.success) return ownerWriteFailure(envelope, request.failureCode, operationText(host.locale, request.failureKey));
    data = runtimeJsonObjectSchema.parse(envelope.data ?? {});
  }
  const outcome = success(operation, host, { target, input, data });
  parseResult(outcome.data);
  return outcome;
}

export type SpecialRead = (host: PanelOperationHost, id: string, input: RuntimeJsonObject) => Promise<RuntimeJsonObject>;

function fieldDescription(operation: DeclaredOperation, locale?: string): RuntimeJsonObject {
  const { $schema: _dialect, properties, ...shape } = operation.inputSchema;
  const fields = Object.entries(properties as Record<string, RuntimeJsonObject>).map(([name, property]) => {
    const text = operation.fields![name];
    return [name, text ? {
      ...property, title: operationText(locale, text.titleKey),
      ...(text.descriptionKey && { description: operationText(locale, text.descriptionKey) }),
      ...(text.format && { format: text.format }),
      ...(operation.secretFields?.includes("/" + name) && { "x-secret": true }),
    } : property];
  });
  return { ...shape, properties: Object.fromEntries(fields) };
}

export function declaredServerOperation(operation: DeclaredOperation, specialReads: Record<string, SpecialRead>): PanelServerOperation {
  const inputSchema = objectValidator(operation.inputSchema);
  const selectedTarget = z.object({
    kind: z.literal("object"), objectType: z.literal(operation.objectType), primaryKey: z.string().min(1),
  }).strict();
  const base = {
    handlerRef: operation.id, labelKey: operation.labelKey, declared: operation,
    targetType: operation.objectType, secretFields: operation.secretFields, inputSchema,
    binding: operation.kind === "form.save"
      ? { kind: "PlatformObjectType" as const, id: operation.objectType }
      : { kind: "PlatformOperation" as const, id: operation.id },
    availability: declaredAvailability(operation),
    ...(operation.fields && { describeLocalInputSchema: (locale?: string) => fieldDescription(operation, locale) }),
  };
  if (operation.effect === "read") {
    const ownerData = operation.request?.dataSchema ? objectValidator(operation.request.dataSchema) : runtimeJsonObjectSchema;
    const readResult = objectValidator<{ kind: "json"; value: RuntimeJsonObject }>(operation.resultSchema);
    return {
      ...base, kind: "action", effect: "read", batch: false, target: operation.target, resultSchema: readResult,
      targetSchema: operation.target.source === "none" ? panelFormTargetSchema.optional() : selectedTarget,
      async execute(host, call) {
        let value: RuntimeJsonObject;
        if (operation.special) value = await specialReads[operation.special.implementation](host, (call.target as PanelRecordTarget).primaryKey, call.input);
        else {
          const request = operation.request!;
          const response = await ownerPost(host, request.path, bodyFor(operation, host.locale, call.target ?? null, call.input),
            ownerEnvelopeSchema, operationText(host.locale, operation.requestErrorKey, { path: request.path }));
          if (!response.success) throw new HttpError(422, response.message ?? operationText(host.locale, request.failureKey), request.failureCode);
          value = ownerData.parse(response.data);
        }
        return readResult.parse({ kind: "json", value });
      },
    };
  }
  const resultSchema = objectValidator(operation.resultSchema);
  const execute = (host: PanelOperationHost, target: PanelOperationTarget | null, input: Record<string, unknown>,
    _intentId: string, _basis?: unknown, option?: boolean) =>
    executeWrite(operation, host, target, input as RuntimeJsonObject, value => resultSchema.parse(value), option);
  const write = { ...base, resultSchema, effect: "write" as const, inspectImpact: declaredImpact(operation), execute };
  if (operation.kind === "form.save") return {
    ...write, kind: "form.save", batch: false, create: operation.create,
    targetSchema: operation.create ? z.discriminatedUnion("kind", [selectedTarget, panelFormTargetSchema.options[1]]) : selectedTarget,
    draftInput: input => input.values as RuntimeJsonObject,
  };
  if (operation.target.source !== "input") return { ...write, kind: "action", batch: false, targetSchema: z.null() };
  const action = {
    ...write, kind: "action" as const, targetInput: operation.target.input, targetSchema: selectedTarget,
    targetLabel: (host: PanelOperationHost, target: PanelRecordTarget) => targetLabel(operation, host, target),
    ...(operation.doneKey && { done: (host: PanelOperationHost, name: string) => operationText(host.locale, operation.doneKey!, { name }) }),
  };
  if (!operation.batch) return { ...action, batch: false };
  return {
    ...action, batch: true,
    async executeBatch(host, calls, intentId) {
      const [first, ...rest] = await Promise.all(calls.map(async ({ target, input }) => ({
        target: { objectType: target.objectType, primaryKey: target.primaryKey },
        outcome: await execute(host, target, input, intentId).catch((error: unknown) => ({
          kind: "unknown" as const, message: error instanceof Error ? error.message : String(error),
        })),
      })));
      return { kind: "batch", items: [first, ...rest] };
    },
  };
}

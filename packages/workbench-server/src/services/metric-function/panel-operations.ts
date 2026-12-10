import { z } from "zod";
import { objectPublicationAccessSchema } from "@ontomato/contracts/object-publication";
import { runtimeJsonObjectSchema, runtimeJsonValueSchema } from "@ontomato/contracts/agent-runtime-values";
import {
  DELETE_FUNCTION, EXPLAIN_FUNCTION_DRAFT, FUNCTION, METRIC_VIEW, RE_EXPLAIN_FUNCTION,
} from "@ontomato/contracts/panel-client-requests";
import { panelReadOperationCallSchema, panelReadOperationInputSchema, panelReadOperationJsonResultSchema } from "@ontomato/contracts/panel-operations";
import { panelFormTargetSchema } from "@ontomato/contracts/panel-manifest";
import { panelFormSaveInputSchema } from "@ontomato/contracts/panel-projection";
import { tForLocale } from "../../i18n";
import { pollReExplainJob, reExplainInputSchema, reExplainResultSchema } from "./re-explain-job";
import { HttpError } from "../../utils/errors";
import type {
  PanelImpactInspector, PanelOperationTarget, PanelRecordTarget, PanelServerOperation,
  SinglePanelOperationOutcome,
} from "../product-panels/server-operations";
import {
  affected, ownerEnvelopeSchema, ownerPost, ownerWriteFailure, refusalRead, remove, save, savedIdSchema, targetLabel,
  valuesForTarget, type DataQueryOperationHost as Host,
} from "../product-panels/data-query-operations";

const deletedSchema = z.object({}).strict();
const metricObjectTarget = z.object({
  kind: z.literal("object"), objectType: z.literal(METRIC_VIEW), primaryKey: z.string().min(1),
}).strict();
const functionObjectTarget = z.object({
  kind: z.literal("object"), objectType: z.literal(FUNCTION), primaryKey: z.string().min(1),
}).strict();
const metricSaveTarget = z.discriminatedUnion("kind", [metricObjectTarget, panelFormTargetSchema.options[1]]);
const functionSaveTarget = z.discriminatedUnion("kind", [functionObjectTarget, panelFormTargetSchema.options[1]]);
const saveInputSchema = panelFormSaveInputSchema.omit({ revision: true })
  .extend({
    publicationAccess: objectPublicationAccessSchema.optional(),
    explanationRef: z.string().min(1).optional(),
  }).strict();
const deleteInputSchema = z.object({}).strict();
const deleteFunctionImpact: PanelImpactInspector = {
  handlerRef: `${DELETE_FUNCTION}.inspect-impact`,
  async inspect(host, calls) {
    const targets = calls.map(call => call.target as PanelRecordTarget);
    return {
      summary: tForLocale(host.locale, "panels.confirmation.deleteFunctionImpact"),
      objects: await Promise.all(targets.map(async target => ({
        target: { objectType: target.objectType, primaryKey: target.primaryKey },
        label: await targetLabel(host, target, "/function/queryById", "FUNCTION_UNAVAILABLE"),
      }))),
      total: targets.length,
    };
  },
};

const functionExplainTarget = z.union([functionSaveTarget, metricSaveTarget]).optional();
const jsonResultSchema = panelReadOperationJsonResultSchema.options[1];
const trialEnvelopeSchema = ownerEnvelopeSchema.extend({
  code: z.string().nullish(),
});

const explainDraftFileSchema = z.object({ path: z.string().min(1), content: z.string() }).strict();

function explainDraftBody(call: z.infer<typeof panelReadOperationCallSchema>) {
  const { draft } = trialInput(call);
  const target = functionExplainTarget.parse(call.target);
  const embedded = draft && typeof draft.function === "object" && draft.function !== null && !Array.isArray(draft.function)
    ? draft.function as Record<string, unknown>
    : draft;
  const operation = typeof embedded?.operation === "string" && embedded.operation.trim().length > 0
    ? embedded.operation
    : "OPERATION_READ";
  const validatedFiles = z.array(explainDraftFileSchema).min(1).safeParse(embedded?.files);
  if (!validatedFiles.success) {
    throw new HttpError(400, "Function files are required to explain a draft", "FUNCTION_FILES_REQUIRED");
  }
  const parameters = Array.isArray(embedded?.parameters) ? embedded.parameters : [];
  const returnDef = embedded?.returnDef && typeof embedded.returnDef === "object" && !Array.isArray(embedded.returnDef)
    ? embedded.returnDef as Record<string, unknown>
    : null;
  const columnLabels = returnDef?.columnLabels && typeof returnDef.columnLabels === "object" && !Array.isArray(returnDef.columnLabels)
    ? returnDef.columnLabels
    : undefined;
  const metric = target?.kind === "object" ? target.objectType === METRIC_VIEW : embedded !== draft;
  const id = target?.kind === "object" ? target.primaryKey
    : (typeof draft?.id === "string" && draft.id.length > 0 ? draft.id : undefined);
  return {
    target: { kind: metric ? "metric" : "function", id },
    operation,
    files: validatedFiles.data,
    parameters,
    ...(columnLabels !== undefined ? { columnLabels } : {}),
  };
}

/** A read call carries its input as a JSON object; a metric trial reads its draft, parameter values and binding from it. */
function trialInput(call: z.infer<typeof panelReadOperationCallSchema>) {
  return panelReadOperationInputSchema.parse(call.input);
}

/** The owner's answer to a trial; a refusal keeps the owner's reason and code. */
async function trial(host: Host, path: string, body: unknown, refusalCode: string) {
  const envelope = await ownerPost(host, path, body, trialEnvelopeSchema);
  if (!envelope.success) throw new HttpError(422, envelope.message ?? "The owner refused the trial", envelope.code ?? refusalCode);
  return envelope;
}

/**
 * The owner's save body for the chosen target. Submitted fields go with it, so the owner changes only those and keeps
 * every other saved value; without them the values are the whole definition.
 */
function ownerSaveBody(target: PanelOperationTarget, input: Record<string, unknown>) {
  const { values, submittedFields, publicationAccess, explanationRef } = saveInputSchema.parse(input);
  const body: Record<string, unknown> = {
    ...valuesForTarget(target, values),
    ...(submittedFields && { submittedFields }),
    ...(publicationAccess !== undefined && { publicationAccess }),
    ...(explanationRef !== undefined && { explanationRef }),
  };
  if (body.explanationRef === null || body.explanationRef === "") {
    delete body.explanationRef;
  }
  return body;
}


export const m5ServerOperations = [
  {
    handlerRef: `${FUNCTION}.save`,
    labelKey: "panels.function.operations.save",
    kind: "form.save",
    binding: { kind: "PlatformObjectType", id: FUNCTION },
    effect: "write",
    batch: false,
    targetType: FUNCTION,
    targetSchema: functionSaveTarget,
    inputSchema: saveInputSchema,
    resultSchema: savedIdSchema,
    draftInput: (input: Record<string, unknown>) => saveInputSchema.parse(input).values,

    create: true,
    async execute(host: Host, target: PanelOperationTarget, input: Record<string, unknown>): Promise<SinglePanelOperationOutcome> {
      return save(host, "/function/save", target, ownerSaveBody(target, input), "FUNCTION_SAVE_FAILED", FUNCTION, [FUNCTION]);
    },
  },
  {
    handlerRef: DELETE_FUNCTION,
    labelKey: "panels.function.operations.delete",
    kind: "action",
    binding: { kind: "PlatformOperation", id: DELETE_FUNCTION },
    effect: "write",
    batch: false,
    targetType: FUNCTION,
    targetSchema: functionObjectTarget,
    inputSchema: deleteInputSchema,
    resultSchema: deletedSchema,
    targetInput: "function",
    targetLabel: (host: Host, target: PanelRecordTarget) => targetLabel(host, target, "/function/queryById", "FUNCTION_UNAVAILABLE"),
    done: (host, name) => tForLocale(host.locale, "panels.function.deleted", { name }),
    inspectImpact: deleteFunctionImpact,
    availability: refusalRead(FUNCTION, "deleteRefusal"),
    async execute(host: Host, target: PanelOperationTarget): Promise<SinglePanelOperationOutcome> {
      if (target.kind !== "object") throw new Error("Delete acts on a selected function");
      return remove(host, "/function/delete", target, "FUNCTION_DELETE_FAILED");
    },
  },
  {
    handlerRef: RE_EXPLAIN_FUNCTION,
    labelKey: "panels.function.operations.reExplain",
    kind: "action",
    binding: { kind: "PlatformOperation", id: RE_EXPLAIN_FUNCTION },
    effect: "write",
    batch: false,
    targetType: FUNCTION,
    targetSchema: functionObjectTarget,
    inputSchema: reExplainInputSchema,
    resultSchema: reExplainResultSchema,
    targetInput: "function",
    targetLabel: (host: Host, target: PanelRecordTarget) => targetLabel(host, target, "/function/queryById", "FUNCTION_UNAVAILABLE"),
    async execute(host: Host, target: PanelOperationTarget, input: Record<string, unknown> = {}): Promise<SinglePanelOperationOutcome> {
      if (target.kind !== "object") throw new Error("Re-explain acts on a selected function");
      const { missingOnly } = reExplainInputSchema.parse(input);
      const envelope = await ownerPost(
        host,
        "/function/reExplain",
        { ids: [target.primaryKey], missingOnly: missingOnly ?? false },
        ownerEnvelopeSchema,
      );
      if (!envelope.success) return ownerWriteFailure(envelope, "FUNCTION_RE_EXPLAIN_FAILED", "The owner could not re-explain the function");
      const job = await pollReExplainJob(host, reExplainResultSchema.parse(envelope.data), {
        targetPrimaryKey: target.primaryKey,
        timeoutCode: "FUNCTION_REEXPLAIN_TIMEOUT",
        timeoutMessage: "Function re-explanation timed out",
        failedCode: "FUNCTION_REEXPLAIN_FAILED",
        failedMessage: "The owner failed to re-explain the function",
        interruptedCode: "FUNCTION_REEXPLAIN_INTERRUPTED",
        interruptedMessage: "Function re-explanation was interrupted before completion",
      });
      return job.kind === "success" ? { ...job, affected: affected(FUNCTION, target.primaryKey, [FUNCTION, METRIC_VIEW]) } : job;
    },
  },
  {
    handlerRef: EXPLAIN_FUNCTION_DRAFT,
    labelKey: "panels.function.operations.explainDraft",
    binding: { kind: "PlatformOperation", id: EXPLAIN_FUNCTION_DRAFT },
    kind: "action",
    effect: "read",
    batch: false,
    target: { source: "draft" },
    targetSchema: functionExplainTarget,
    inputSchema: panelReadOperationInputSchema,
    resultSchema: jsonResultSchema,
    async execute(host: Host, call: z.infer<typeof panelReadOperationCallSchema>) {
      const body = explainDraftBody(call);
      const envelope = await trial(host, "/function/explainDraft", body, "FUNCTION_EXPLAIN_DRAFT_REFUSED");
      return {
        kind: "json" as const,
        value: runtimeJsonValueSchema.parse(envelope.data ?? null),
      };
    },
  },
] satisfies readonly PanelServerOperation[];

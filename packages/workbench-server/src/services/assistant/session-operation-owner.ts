import { z } from "zod";
import {
  agentHostCancelResponseSchema, agentHostErrorSchema, agentHostSendRequestSchema, agentHostSendResultSchema,
} from "@ontomato/contracts/agent-host";
import { runtimeIdSchema } from "@ontomato/contracts/agent-runtime-values";
import { PREVIEW_WRITE_FORBIDDEN, PREVIEW_WRITE_MESSAGE } from "@ontomato/contracts/execution-context";
import type { panelOwnerReceiptSchema } from "@ontomato/contracts/panel-agent";
import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { panelFileInputSchema } from "@ontomato/contracts/panel-upload";
import {
  AGENT_SESSION, ANSWER_AGENT_SESSION, CANCEL_AGENT_SESSION, CREATE_REPORT_DASHBOARD, DASHBOARD, DELETE_AGENT_SESSION,
  DOWNLOAD_REPORT_PDF, FAVORITE, RENAME_AGENT_SESSION, SEND_AGENT_SESSION, STAGE_SESSION_FILE,
} from "@ontomato/contracts/platform-object-types";
import { SESSION_FILE_MAX_BYTES, stagedSessionFileSchema } from "@ontomato/contracts/session-file";
import { tForLocale } from "../../i18n";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { HttpError } from "../../utils/errors";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import { panelOperationStore } from "../product-panels/operation-store";
import type { DeclaredOperation, OperationOwner } from "../product-panels/owner-operation";
import type { PanelImpactInspector, PanelOperationHost, PanelReadServerOperation, PanelRecordTarget } from "../product-panels/server-operations";
import type { PanelUploadedFile } from "../product-panels/upload-store";
import { reportDashboardInputSchema } from "./report-input";
import { cleanSessionDisplayTitle, sessionText } from "./session-display";
import { agentSessionOperationText as text } from "./session-operation-locales";
import { assistantStore, type SessionRow } from "./store";

type PanelOwnerReceipt = z.infer<typeof panelOwnerReceiptSchema>;

const sessionTargetSchema = z.object({
  kind: z.literal("object"),
  objectType: z.literal(AGENT_SESSION),
  primaryKey: z.string().uuid(),
}).strict();

const renameInputSchema = z.object({
  title: z.string().trim().min(1).max(200),
}).strict();

const renameResultSchema = z.object({
  sessionId: z.string().uuid(),
  title: z.string().min(1),
}).strict();

async function ownedSessionLabel(host: PanelOperationHost, { primaryKey }: PanelRecordTarget): Promise<string> {
  const session = await assistantStore.session(primaryKey, host.initiator.owner);
  return cleanSessionDisplayTitle(session.title, sessionText(host.locale, "untitled"));
}

const messageInput = agentHostSendRequestSchema.innerType();
const cancelRunInput = z.object({ runId: runtimeIdSchema }).strict();
const messageReceipt = z.object({
  sessionId: runtimeIdSchema,
  delivery: agentHostSendResultSchema.shape.delivery.pick({ messageId: true, runId: true, delivery: true, status: true }),
  replayed: agentHostSendResultSchema.shape.replayed,
}).strict();
const cancelRunReceipt = cancelRunInput.extend({ sessionId: runtimeIdSchema, accepted: z.literal(true) });
export const sessionAction = {
  kind: "action", effect: "write", batch: false,
  targetType: AGENT_SESSION, targetInput: "session", targetSchema: sessionTargetSchema,
  targetLabel: ownedSessionLabel,
} as const;

async function refusedSessionOperation(response: Response): Promise<PanelOwnerReceipt> {
  const { error } = agentHostErrorSchema.pick({ error: true }).strip().parse(await response.json());
  return { kind: response.status >= 500 ? "failure" : "refusal", ...error };
}

export async function sendSessionMessage(host: PanelOperationHost, { primaryKey: sessionId }: PanelRecordTarget,
  input: Record<string, unknown>, intentId: string): Promise<PanelOwnerReceipt> {
  // The browser dispatches automatic page intents with its own credentials; the frozen intent still identifies the agent.
  const record = await panelOperationStore.get(host.initiator.owner, intentId);
  if (record.kind === "current" && record.intent.source.kind === "agent-page" && record.intent.source.autoMode) {
    return { kind: "refusal", code: "FORBIDDEN", message: text(host.locale, "panels.agentSession.humanSendRequired") };
  }
  // Use the existing human entry so the executor's agent marker and the runtime's idempotency both stay in force.
  const response = await host.requestWorkbench(`/assistant/sessions/${sessionId}/runs`, {
    method: "POST", headers: { "Idempotency-Key": intentId }, body: JSON.stringify(input),
  });
  if (!response.ok) return refusedSessionOperation(response);
  const { delivery: { messageId, runId, delivery, status }, replayed } = agentHostSendResultSchema.parse(await response.json());
  // A started run has passed the owner's prepare callback; a queued run publishes run_started when it gets there.
  const refreshSession = !replayed && input.replyTo === undefined && delivery === "run" && status !== "starting";
  return { kind: "success", data: { sessionId, delivery: { messageId, runId, delivery, status }, replayed, refreshSession } };
}

const reportInputSchema = z.object({ artifactId: runtimeIdSchema }).strict();
const createReportDashboardInputSchema = reportDashboardInputSchema.extend({ ...reportInputSchema.shape, relatedArtifactIds: z.array(runtimeIdSchema).max(50).optional() });

const downloadReportPdf: PanelReadServerOperation["execute"] = async ({ executor: { owner }, locale }, { target, input }) => {
  const { primaryKey: sessionId } = target as PanelRecordTarget;
  const { artifactId } = input as z.infer<typeof reportInputSchema>;
  const { downloadAssistantReport } = await import("./report-actions");
  const { bytes, fileName } = await downloadAssistantReport(sessionId, artifactId, owner, locale);
  return { kind: "file", bytes: new Uint8Array(bytes), suggestedName: fileName, mime: "application/pdf" };
};

async function stageSessionFile({ executor: { owner, credentials } }: PanelOperationHost, { primaryKey: sessionId }: PanelRecordTarget,
  input: Record<string, unknown>) {
  if (credentials.executionKind === "preview")
    throw new HttpError(422, PREVIEW_WRITE_MESSAGE, PREVIEW_WRITE_FORBIDDEN);
  // The host has replaced the validated upload reference with its staged file.
  const { file } = input as { file: PanelUploadedFile };
  await assistantStore.session(sessionId, owner);
  return await new RuntimeClient(owner.domainId, undefined, owner.userId)
    .request(`/v1/sessions/${sessionId}/files`, "POST", { bytes: file.bytes.toString("base64") }) as z.infer<typeof stagedSessionFileSchema>;
}

async function createReportDashboard({ executor: { owner, credentials } }: PanelOperationHost, { primaryKey: sessionId }: PanelRecordTarget,
  input: Record<string, unknown>) {
  const { artifactId, name, relatedArtifactIds = [] } = input as z.infer<typeof createReportDashboardInputSchema>;
  const { createDashboardFromResults } = await import("./report-actions");
  try {
    return await createDashboardFromResults(sessionId, [artifactId, ...relatedArtifactIds], name, owner, credentials);
  } catch (error) {
    if (error instanceof z.ZodError || (error instanceof HttpError && error.code === "METRIC_REFERENCE_REQUIRED")) {
      const code = error instanceof HttpError ? error.code : "DATASET_SOURCE_UNAVAILABLE";
      throw new HttpError(422, tForLocale(credentials.locale, "dashboard.datasetSourceUnavailable"), code);
    }
    throw error;
  }
}

async function cancelSessionRun(host: PanelOperationHost, { primaryKey: sessionId }: PanelRecordTarget,
  input: Record<string, unknown>): Promise<PanelOwnerReceipt> {
  const { runId } = input as z.infer<typeof cancelRunInput>;
  const response = await host.requestWorkbench(`/assistant/sessions/${sessionId}/runs/${runId}/cancel`, {
    method: "POST", body: "{}",
  });
  if (!response.ok) return refusedSessionOperation(response);
  agentHostCancelResponseSchema.parse(await response.json());
  return { kind: "success", data: { sessionId, runId, accepted: true } };
}

async function renameSessionLabel(host: PanelOperationHost, { primaryKey }: PanelRecordTarget) {
  let row: SessionRow;
  try {
    row = await assistantStore.session(primaryKey, host.executor.owner);
  } catch (error) {
    if (error instanceof HttpError && (error.status === 403 || error.status === 404)) return primaryKey;
    throw error;
  }
  return cleanSessionDisplayTitle(row.title, sessionText(host.locale, "untitled"));
}

const inspectDelete: PanelImpactInspector["inspect"] = async (host, [call]) => {
  const target = call.target as PanelRecordTarget;
  const name = await ownedSessionLabel(host, target);
  return {
    summary: text(host.locale, "panels.agentSession.deleteImpact", { name }),
    objects: [{ target: { objectType: AGENT_SESSION, primaryKey: target.primaryKey }, label: name }],
    total: 1,
  };
};

const sessionRefresh = { objectTypes: [AGENT_SESSION, FAVORITE], objects: [{ objectType: AGENT_SESSION, from: "data.sessionId" }] };
const dashboardIdentity = { objectType: DASHBOARD, from: "data.id" };
const sessionRecord = { source: "input", input: sessionAction.targetInput } as const;

function sessionOperation(id: string, label: string,
  input: z.ZodType<Record<string, unknown>>, output: z.ZodTypeAny,
  declaration: Pick<DeclaredOperation, "effect" | "call" | "candidatePreview" | "targetLabelCall" | "result" | "uploads" | "doneKey" | "impact">) {
  const operation: DeclaredOperation = {
    id, kind: "action", batch: false, objectType: AGENT_SESSION,
    target: sessionRecord, targetKey: { format: "uuid" },
    labelKey: `panels.agentSession.${label}`, permission: [],
    inputSchema: cachedZodToRuntimeJsonSchema(input, { effectStrategy: "input" }),
    resultSchema: cachedZodToRuntimeJsonSchema(output, { effectStrategy: "input" }),
    ...declaration,
  };
  return { operation, input, output };
}

const conversationWrite = {
  effect: "write", targetLabelCall: "ownedSession", candidatePreview: true,
} as const;
const messageCall = { name: "sendSessionMessage", response: "ownerReceipt" } as const;
const messageFields = Object.keys(messageReceipt.shape);

const sessionOperations = [
  sessionOperation(DOWNLOAD_REPORT_PDF, "downloadReportPdf", reportInputSchema, panelDownloadReceiptSchema, {
    effect: "read", call: { name: "downloadReportPdf" },
  }),
  sessionOperation(STAGE_SESSION_FILE, "stageFile", z.object({ file: panelFileInputSchema }).strict(), stagedSessionFileSchema, {
    effect: "write", call: { name: "stageSessionFile", refusalCode: "SESSION_FILE_REFUSED" }, targetLabelCall: "ownedSession",
    uploads: [{ input: "/file", accept: "any", maxBytes: SESSION_FILE_MAX_BYTES }], result: {},
  }),
  sessionOperation(CREATE_REPORT_DASHBOARD, "createReportDashboard", createReportDashboardInputSchema, z.object({
    id: runtimeIdSchema, name: z.string().min(1), skippedCharts: z.number().int().positive().optional(),
  }).strict(), {
    effect: "write", call: { name: "createReportDashboard", refusalCode: "REPORT_DASHBOARD_REFUSED" },
    targetLabelCall: "ownedSession",
    result: { created: dashboardIdentity, objects: [dashboardIdentity], objectTypes: [DASHBOARD] },
  }),
  sessionOperation(SEND_AGENT_SESSION, "send", messageInput.omit({ replyTo: true, selectedOption: true }), messageReceipt, {
    ...conversationWrite, call: messageCall,
    result: { fields: messageFields, objects: [{ from: "target" }], objectTypes: [AGENT_SESSION], affectedWhen: "data.refreshSession" },
  }),
  sessionOperation(CANCEL_AGENT_SESSION, "cancel", cancelRunInput, cancelRunReceipt, {
    ...conversationWrite, call: { name: "cancelSessionRun", response: "ownerReceipt" }, result: {},
  }),
  sessionOperation(ANSWER_AGENT_SESSION, "answer", messageInput.required({ replyTo: true }), messageReceipt, {
    ...conversationWrite, call: messageCall, result: { fields: messageFields },
  }),
  sessionOperation(RENAME_AGENT_SESSION, "rename", renameInputSchema, renameResultSchema, {
    effect: "write", call: { name: "renameSession", refusalCode: "SESSION_RENAME_REFUSED" }, targetLabelCall: "renameSession",
    doneKey: "panels.agentSession.renamed", result: sessionRefresh,
  }),
  sessionOperation(DELETE_AGENT_SESSION, "delete", z.object({}).strict(), renameResultSchema.pick({ sessionId: true }), {
    effect: "write", call: { name: "deleteSession", refusalCode: "SESSION_DELETE_REFUSED" }, targetLabelCall: "ownedSession",
    impact: { call: "deleteSession" }, doneKey: "panels.agentSession.deleted", result: sessionRefresh,
  }),
];

export const agentSessionOperationOwner: OperationOwner = {
  operations: sessionOperations.map(({ operation }) => operation),
  text,
  inputSchemas: Object.fromEntries(sessionOperations.filter(({ operation }) => operation.effect === "write")
    .map(({ operation, input }) => [operation.id, input])),
  resultSchemas: Object.fromEntries(sessionOperations.map(({ operation, output }) => [operation.id, output])),
  calls: {
    reads: { downloadReportPdf },
    labels: { ownedSession: ownedSessionLabel, renameSession: renameSessionLabel },
    impacts: { deleteSession: inspectDelete },
    writes: {
      stageSessionFile, createReportDashboard, sendSessionMessage, cancelSessionRun,
      async renameSession({ executor }: PanelOperationHost, { primaryKey }: PanelRecordTarget, input: Record<string, unknown>) {
        const { title } = input as z.infer<typeof renameInputSchema>;
        const { sessionId, title: renamed } = await assistantStore.renameSession(executor.owner, primaryKey, title);
        return { sessionId, title: renamed };
      },
      async deleteSession({ executor }: PanelOperationHost, { primaryKey }: PanelRecordTarget) {
        const { assistantService } = await import("./service");
        await assistantService.delete(primaryKey, executor.owner);
        return { sessionId: primaryKey };
      },
    },
  },
};

import { z } from "zod";
import {
  agentHostCancelResponseSchema, agentHostSendRequestSchema, agentHostSendResultSchema,
} from "@ontomato/contracts/agent-host";
import { runtimeIdSchema } from "@ontomato/contracts/agent-runtime-values";
import { normalizeGatewayTimeoutErrorBody } from "@ontomato/contracts/error-body";
import { PREVIEW_WRITE_FORBIDDEN, PREVIEW_WRITE_MESSAGE } from "@ontomato/contracts/execution-context";
import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { panelFileInputSchema } from "@ontomato/contracts/panel-upload";
import {
  AGENT_SESSION, ANSWER_AGENT_SESSION, ARCHIVE_AGENT_SESSION, RESTORE_AGENT_SESSION, CANCEL_AGENT_SESSION, CREATE_REPORT_DASHBOARD, DASHBOARD, DELETE_AGENT_SESSION,
  DOWNLOAD_REPORT_PDF, FAVORITE, RENAME_AGENT_SESSION, SEND_AGENT_SESSION, STAGE_SESSION_FILE,
} from "@ontomato/contracts/platform-object-types";
import { stagedSessionFileSchema } from "@ontomato/contracts/session-file";
import { tForLocale } from "../../i18n";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { HttpError } from "../../utils/errors";
import { normalizeUpstreamErrorResponse } from "../../utils/error-normalizer";
import {
  codeRefusal,
  describeSchemaFields,
  doneMessage,
  inspectImpact,
  runWithHttpRefusal,
  targetIdentity,
} from "../product-panels/local-operations";
import { panelOperationStore } from "../product-panels/operation-store";
import type { PanelOwnerReceipt } from "../product-panels/owner-operation";
import type {
  PanelImpactInspector, PanelOperationHost, PanelOperationTarget, PanelReadServerOperation, PanelRecordTarget, PanelServerOperation,
  SinglePanelOperationOutcome,
} from "../product-panels/server-operations";
import { readPanelUploadedBytes, type PanelUploadedFile } from "../product-panels/upload-store";
import { reportDashboardInputSchema } from "./report-input";
import { cleanSessionDisplayTitle, sessionText } from "./session-display";
import { assistantStore, type SessionRow } from "./store";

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

/** A dispatch the owner cannot authoritatively answer: success stays unprovable, so it is never released for redispatch. */
export type SessionUnknownOutcome = Extract<SinglePanelOperationOutcome, { kind: "unknown" }>;

async function refusedSessionOperation(host: PanelOperationHost, response: Response): Promise<PanelOwnerReceipt | SessionUnknownOutcome> {
  // The upstream body is classified at this boundary: explicit owner copy stays the message, technical
  // diagnostics move to the structured body's collapsed detail, and its correlation id survives end to end.
  const error = await normalizeUpstreamErrorResponse(response);
  // A gateway timeout answers nothing about delivery: the run may already be accepted behind the proxy, so the
  // outcome stays unknown — never a "not sent, retry" that would double the message. The diagnostic the reader
  // can unfold carries the detail; the correlation id rides inside it because the unknown shape is text-only.
  if (response.status === 504) {
    const normalized = normalizeGatewayTimeoutErrorBody(error);
    const detail = normalized.detail ?? "504 Gateway Timeout";
    return { kind: "unknown", message: normalized.correlationId ? `${detail}\ncorrelationId: ${normalized.correlationId}` : detail };
  }
  return {
    kind: response.status >= 500 ? "failure" : "refusal",
    code: error.code,
    message: error.message ?? tForLocale(host.locale, "panels.agentSession.operationFailed"),
    error,
  };
}

export async function sendSessionMessage(host: PanelOperationHost, { primaryKey: sessionId }: PanelRecordTarget,
  input: Record<string, unknown>, intentId: string): Promise<PanelOwnerReceipt | SessionUnknownOutcome> {
  // The browser dispatches automatic page intents with its own credentials; the frozen intent still identifies the agent.
  const record = await panelOperationStore.get(host.initiator.owner, intentId);
  if (record.kind === "current" && record.intent.source.kind === "agent-page" && record.intent.source.autoMode) {
    return { kind: "refusal", code: "FORBIDDEN", message: tForLocale(host.locale, "panels.agentSession.humanSendRequired") };
  }
  // Use the existing human entry so the executor's agent marker and the runtime's idempotency both stay in force.
  const response = await host.requestWorkbench(`/assistant/sessions/${sessionId}/runs`, {
    method: "POST", headers: { "Idempotency-Key": intentId }, body: JSON.stringify(input),
  });
  if (!response.ok) return refusedSessionOperation(host, response);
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
  const bytes = await readPanelUploadedBytes(file, credentials.locale);
  await assistantStore.session(sessionId, owner);
  return await new RuntimeClient(owner.domainId, undefined, owner.userId)
    .request(`/v1/sessions/${sessionId}/files`, "POST", { bytes: bytes.toString("base64") }) as z.infer<typeof stagedSessionFileSchema>;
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
  input: Record<string, unknown>): Promise<PanelOwnerReceipt | SessionUnknownOutcome> {
  const { runId } = input as z.infer<typeof cancelRunInput>;
  const response = await host.requestWorkbench(`/assistant/sessions/${sessionId}/runs/${runId}/cancel`, {
    method: "POST", body: "{}",
  });
  if (!response.ok) return refusedSessionOperation(host, response);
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
    summary: tForLocale(host.locale, "panels.agentSession.deleteImpact", { name }),
    objects: [{ target: { objectType: AGENT_SESSION, primaryKey: target.primaryKey }, label: name }],
    total: 1,
  };
};

const emptyInputSchema = z.object({}).strict();
const createReportDashboardResultSchema = z.object({
  id: runtimeIdSchema,
  name: z.string().min(1),
  skippedCharts: z.number().int().positive().optional(),
}).strict();
const sendMessageInputSchema = messageInput.omit({ replyTo: true, selectedOption: true });
const answerMessageInputSchema = messageInput.required({ replyTo: true });
const stageFileInputSchema = z.object({ file: panelFileInputSchema }).strict();
const sessionMutationResultSchema = renameResultSchema.pick({ sessionId: true });

function sessionRefresh(sessionId: string) {
  return {
    objects: [{ objectType: AGENT_SESSION, primaryKey: sessionId }],
    objectTypes: [AGENT_SESSION, FAVORITE],
  };
}

function builderSessionArchiveOperation(archived: boolean): PanelServerOperation {
  const id = archived ? ARCHIVE_AGENT_SESSION : RESTORE_AGENT_SESSION;
  return {
    ...sessionAction,
    handlerRef: id,
    binding: { kind: "PlatformOperation", id },
    labelKey: archived ? "panels.agentSession.archive" : "panels.agentSession.restore",
    inputSchema: emptyInputSchema,
    resultSchema: sessionMutationResultSchema,
    execute(host: PanelOperationHost, target: PanelOperationTarget) {
      return runWithHttpRefusal(async () => {
        const { primaryKey } = target as PanelRecordTarget;
        await assistantStore.setBuilderSessionArchived(host.executor.owner, primaryKey, archived);
        return { kind: "success", data: { sessionId: primaryKey }, affected: sessionRefresh(primaryKey) };
      }, codeRefusal("SESSION_ARCHIVE_CHANGE_REFUSED"));
    },
  };
}

export const agentSessionOperations: readonly PanelServerOperation[] = [
  builderSessionArchiveOperation(true),
  builderSessionArchiveOperation(false),
  {
    handlerRef: DOWNLOAD_REPORT_PDF,
    binding: { kind: "PlatformOperation", id: DOWNLOAD_REPORT_PDF },
    labelKey: "panels.agentSession.downloadReportPdf",
    kind: "action",
    effect: "read",
    batch: false,
    target: { source: "input", input: sessionAction.targetInput },
    targetType: AGENT_SESSION,
    targetSchema: sessionTargetSchema,
    inputSchema: reportInputSchema,
    resultSchema: panelDownloadReceiptSchema,
    execute: downloadReportPdf,
  },
  {
    ...sessionAction,
    handlerRef: STAGE_SESSION_FILE,
    binding: { kind: "PlatformOperation", id: STAGE_SESSION_FILE },
    labelKey: "panels.agentSession.stageFile",
    uploads: [{ input: "/file", accept: "any" }],
    inputSchema: stageFileInputSchema,
    resultSchema: stagedSessionFileSchema,
    execute(host: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const data = stagedSessionFileSchema.parse(await stageSessionFile(host, target as PanelRecordTarget, input));
        return { kind: "success", data };
      }, codeRefusal("SESSION_FILE_REFUSED"));
    },
  },
  {
    ...sessionAction,
    handlerRef: CREATE_REPORT_DASHBOARD,
    binding: { kind: "PlatformOperation", id: CREATE_REPORT_DASHBOARD },
    labelKey: "panels.agentSession.createReportDashboard",
    inputSchema: createReportDashboardInputSchema,
    resultSchema: createReportDashboardResultSchema,
    execute(host: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const data = createReportDashboardResultSchema.parse(
          await createReportDashboard(host, target as PanelRecordTarget, createReportDashboardInputSchema.parse(input)),
        );
        const created = { objectType: DASHBOARD, primaryKey: data.id };
        return { kind: "success", data, created, affected: { objects: [created], objectTypes: [DASHBOARD] } };
      }, codeRefusal("REPORT_DASHBOARD_REFUSED"));
    },
  },
  {
    ...sessionAction,
    handlerRef: SEND_AGENT_SESSION,
    binding: { kind: "PlatformOperation", id: SEND_AGENT_SESSION },
    labelKey: "panels.agentSession.send",
    candidatePreview: true,
    inputSchema: sendMessageInputSchema,
    resultSchema: messageReceipt,
    execute(host: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>, intentId: string) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        const receipt = await sendSessionMessage(host, recordTarget, sendMessageInputSchema.parse(input), intentId);
        if (receipt.kind !== "success") return receipt;
        const { refreshSession, ...payload } = receipt.data;
        const data = messageReceipt.parse(payload);
        return {
          kind: "success",
          data,
          ...(receipt.message !== undefined && { message: receipt.message }),
          ...(refreshSession === true && { affected: { objects: [targetIdentity(recordTarget)], objectTypes: [AGENT_SESSION] } }),
        };
      });
    },
  },
  {
    ...sessionAction,
    handlerRef: CANCEL_AGENT_SESSION,
    binding: { kind: "PlatformOperation", id: CANCEL_AGENT_SESSION },
    labelKey: "panels.agentSession.cancel",
    candidatePreview: true,
    inputSchema: cancelRunInput,
    resultSchema: cancelRunReceipt,
    execute(host: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const receipt = await cancelSessionRun(host, target as PanelRecordTarget, cancelRunInput.parse(input));
        if (receipt.kind !== "success") return receipt;
        return {
          kind: "success",
          data: cancelRunReceipt.parse(receipt.data),
          ...(receipt.message !== undefined && { message: receipt.message }),
        };
      });
    },
  },
  {
    ...sessionAction,
    handlerRef: ANSWER_AGENT_SESSION,
    binding: { kind: "PlatformOperation", id: ANSWER_AGENT_SESSION },
    labelKey: "panels.agentSession.answer",
    candidatePreview: true,
    inputSchema: answerMessageInputSchema,
    resultSchema: messageReceipt,
    execute(host: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>, intentId: string) {
      return runWithHttpRefusal(async () => {
        const receipt = await sendSessionMessage(host, target as PanelRecordTarget, answerMessageInputSchema.parse(input), intentId);
        if (receipt.kind !== "success") return receipt;
        const { refreshSession: _refreshSession, ...payload } = receipt.data;
        return {
          kind: "success",
          data: messageReceipt.parse(payload),
          ...(receipt.message !== undefined && { message: receipt.message }),
        };
      });
    },
  },
  {
    ...sessionAction,
    handlerRef: RENAME_AGENT_SESSION,
    binding: { kind: "PlatformOperation", id: RENAME_AGENT_SESSION },
    labelKey: "panels.agentSession.rename",
    targetLabel: renameSessionLabel,
    done: doneMessage("panels.agentSession.renamed"),
    describeLocalInputSchema: (locale?: string) => describeSchemaFields(
      renameInputSchema,
      { title: { titleKey: "panels.agentSession.title" } },
      locale,
    ),
    inputSchema: renameInputSchema,
    resultSchema: renameResultSchema,
    execute(host: PanelOperationHost, target: PanelOperationTarget, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const { title } = renameInputSchema.parse(input);
        const { sessionId, title: renamed } = await assistantStore.renameSession(
          host.executor.owner, (target as PanelRecordTarget).primaryKey, title,
        );
        const data = renameResultSchema.parse({ sessionId, title: renamed });
        return { kind: "success", data, affected: sessionRefresh(data.sessionId) };
      }, codeRefusal("SESSION_RENAME_REFUSED"));
    },
  },
  {
    ...sessionAction,
    handlerRef: DELETE_AGENT_SESSION,
    binding: { kind: "PlatformOperation", id: DELETE_AGENT_SESSION },
    labelKey: "panels.agentSession.delete",
    done: doneMessage("panels.agentSession.deleted"),
    inspectImpact: inspectImpact(DELETE_AGENT_SESSION, inspectDelete),
    inputSchema: emptyInputSchema,
    resultSchema: sessionMutationResultSchema,
    execute(host: PanelOperationHost, target: PanelOperationTarget) {
      return runWithHttpRefusal(async () => {
        const { primaryKey } = target as PanelRecordTarget;
        const { assistantService } = await import("./service");
        await assistantService.delete(primaryKey, host.executor.owner);
        const data = sessionMutationResultSchema.parse({ sessionId: primaryKey });
        return { kind: "success", data, affected: sessionRefresh(data.sessionId) };
      }, codeRefusal("SESSION_DELETE_REFUSED"));
    },
  },
];

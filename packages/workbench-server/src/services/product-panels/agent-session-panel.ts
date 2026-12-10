import { localReadRegistration, type RegisteredDataReadRegistration } from "./registered-data-read";
import { z } from "zod";
import {
  agentHostCancelResponseSchema, agentHostErrorSchema, agentHostSendRequestSchema, agentHostSendResultSchema,
  type AgentHostRunStatus,
} from "@ontomato/contracts/agent-host";
import { runtimeIdSchema } from "@ontomato/contracts/agent-runtime-values";
import { panelDownloadReceiptSchema } from "@ontomato/contracts/panel-download";
import { panelFileInputSchema } from "@ontomato/contracts/panel-upload";
import type { panelOwnerReceiptSchema } from "@ontomato/contracts/panel-agent";
import { SESSION_FILE_MAX_BYTES, stagedSessionFileSchema } from "@ontomato/contracts/session-file";
import { PREVIEW_WRITE_FORBIDDEN, PREVIEW_WRITE_MESSAGE } from "@ontomato/contracts/execution-context";
import type { PanelRecord, PanelRecordQuery } from "@ontomato/contracts/panel-projection";
import {
  AGENT_SESSION, ANSWER_AGENT_SESSION, CANCEL_AGENT_SESSION, CREATE_REPORT_DASHBOARD, DASHBOARD, DELETE_AGENT_SESSION,
  DOWNLOAD_REPORT_PDF, FAVORITE, RENAME_AGENT_SESSION, SEND_AGENT_SESSION, STAGE_SESSION_FILE,
} from "@ontomato/contracts/platform-object-types";
import { resolveLocale, tForLocale } from "../../i18n";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { runOutcome } from "../../platform/agent-runtime/projection";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import { assistantName } from "../assistant/labels";
import { reportDashboardInputSchema } from "../assistant/report-input";
import {
  admitAgentSessionReply,
  openAgentSessionReply,
  readAgentSessionHistory,
  readAgentSessionRunArtifacts,
} from "../assistant/session-panel-reads";
import {
  admitAgentSessionTaskSnapshot,
  openAgentSessionTaskSnapshot,
  readAgentSessionTaskSnapshot,
} from "../assistant/session-panel-tasks";
import { admitAgentSessionTaskProcess, openAgentSessionTaskProcess } from "../assistant/session-panel-task-process";
import { readOwnedSessionDirectoryPage, readOwnedSessionDirectoryRecord, type SessionListOptions } from "../assistant/session-directory";
import { assistantStore } from "../assistant/store";
import { favoriteTargetKey, isFavoriteTarget, readFavoriteKeySet } from "../platform-home/service";
import type { ProductOwner } from "../product-governance/service-authentication";
import { agentSessionOperationText as text } from "./agent-session-operation-locales";
import { panelOperationStore } from "./operation-store";
import type { DeclaredOperation, OperationOwner } from "./owner-operation";
import type { PanelImpactInspector, PanelOperationHost, PanelReadServerOperation, PanelRecordTarget } from "./server-operations";
import type { PanelUploadedFile } from "./upload-store";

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

const sessionText = (locale: string | undefined, key: string) => tForLocale(locale, `panels.agentSession.${key}`);

/** Strip legacy JSON prompt prefixes from older session titles so lists show the business label cleanly. */
export function cleanSessionDisplayTitle(rawTitle: string, fallback: string): string {
  const title = rawTitle ?? "";
  const resourceTitle = title.match(/"(?:resource|kind)"[\s\S]*?"title"\s*:\s*"((?:[^"\\]|\\.)*)"/);
  if (resourceTitle) {
    try {
      const parsed = JSON.parse(`"${resourceTitle[1]}"`);
      if (typeof parsed === "string" && parsed.trim()) return parsed.trim();
    } catch {
      // Fall through to readable cleanup.
    }
  }
  const readable = title
    .replace(/\s*[（(][^()（）]*(?:dashboardId|cardId|sessionId|taskId|runId)\s*[:：][^()（）]*[）)]/gi, "")
    .split(/\n|\{\s*"|(?:dashboardId|cardId|sessionId|taskId|runId)\s*[:：]/i)[0]!
    .replace(/(?:个人工作台协作请求|分析上下文)\s*[:：]\s*/g, "")
    .replace(/(?:请先读取当前信息|对象引用)\s*[:：]?[\s\S]*$/, "")
    .replace(/^请分析对象[「“]([^」”]+)[」”][。.]?$/, "$1 · 对象分析")
    .replace(/[\s，,；;：:]+$/, "")
    .trim();
  return readable || fallback;
}

export function sessionOpenPath(agentId: string, sessionId: string): string {
  return `/agents/chat?agentId=${encodeURIComponent(agentId)}&sessionId=${encodeURIComponent(sessionId)}`;
}

/** Format an ISO timestamp into a compact locale-aware date/time label for workspace list subtitles. */
export function formatShortDateTime(iso: string | undefined, locale: string): string {
  if (!iso) return "";
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return "";
  return new Intl.DateTimeFormat(locale, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(ms));
}

const cursorSchema = z.object({ updatedAt: z.string().datetime(), id: z.string().uuid() }).strict();
type SessionTaskParams = Omit<SessionListOptions, "after" | "hasRun" | "workspaceId"> & {
  cursor?: string;
  workspaceId?: string;
};

function decodeSessionCursor(cursor: string) {
  try {
    return cursorSchema.parse(JSON.parse(Buffer.from(cursor, "base64url").toString()));
  } catch {
    throw new HttpError(400, "Invalid session cursor", "INVALID_REQUEST");
  }
}

function sessionRunFields(latestRun: AgentHostRunStatus | null, locale: string | undefined) {
  const status = latestRun
    ? runOutcome({ ...latestRun, status: latestRun.delegatedRunning ? "running" : latestRun.status })
    : "pending";
  const running = status === "running";
  return {
    status,
    running,
    runningStatus: running ? sessionText(locale, "running") : "",
    latestRun: { kind: "json" as const, value: latestRun },
  };
}

export function createAgentSessionReadAdapter(owner: ProductOwner, viewer: AssistantCredentials) {
  const language = resolveLocale(viewer.locale);
  const untitled = sessionText(viewer.locale, "untitled");
  const fieldLabels = {
    title: sessionText(viewer.locale, "title"),
    agentName: sessionText(viewer.locale, "agentName"),
    updatedAt: sessionText(viewer.locale, "updatedAt"),
  };

  async function readSessions(options: SessionListOptions, paginate: boolean): Promise<PanelRecordQuery> {
    const limit = Math.max(1, Math.min(50, options.limit ?? 20));
    const [{ items, next }, favoriteKeys] = await Promise.all([
      readOwnedSessionDirectoryPage(owner, { ...options, limit, paginate }),
      readFavoriteKeySet(owner),
    ]);
    const rows = items.map(({ session: item, latestRun }): PanelRecord => {
      const displayTitle = cleanSessionDisplayTitle(item.title, untitled);
      const favorited = favoriteKeys.has(favoriteTargetKey(AGENT_SESSION, item.id));
      const updatedAt = item.updated_at.toISOString();
      const agentName = assistantName({ kind: item.agentKind ?? "", name: item.agentName ?? "" }, viewer.locale);
      const subtitle = [agentName, formatShortDateTime(updatedAt, language)].filter(Boolean).join(" · ");
      const run = sessionRunFields(latestRun, viewer.locale);
      return {
        className: AGENT_SESSION,
        primaryKey: item.id,
        label: displayTitle,
        ...(subtitle ? { subtitle } : {}),
        fields: {
          title: displayTitle,
          agentId: item.agent_id,
          agentName,
          ...(item.agentKind === null ? {} : { agentKind: item.agentKind }),
          origin: item.origin,
          ...(item.workspace_id === null ? {} : { workspaceId: item.workspace_id }),
          createdAt: item.created_at.toISOString(),
          updatedAt,
          favorite: favorited,
          ...run,
        },
        ...(run.running ? { tones: { runningStatus: "info" } } : {}),
        fieldLabels,
        outputs: {
          openPath: sessionOpenPath(item.agent_id, item.id),
          favorited,
        },
      };
    });
    return {
      rows,
      hasMore: next !== null,
      ...(next && { nextCursor: Buffer.from(JSON.stringify(next)).toString("base64url") }),
    };
  }

  return {
    async list({ agentKind, ...params }: { search?: string; limit?: number; agentKind?: string; agentId?: string } = {}): Promise<PanelRecord[]> {
      return (await readSessions({
        ...params,
        ...(agentKind !== undefined && { agentKinds: [agentKind] }),
        origins: ["user"],
        hasRun: true,
      }, false)).rows;
    },

    tasks({ cursor, workspaceId, ...params }: SessionTaskParams): Promise<PanelRecordQuery> {
      return readSessions({
        ...params,
        workspaceId: workspaceId === "none" ? null : workspaceId,
        after: cursor === undefined ? undefined : decodeSessionCursor(cursor),
      }, true);
    },

    async record(sessionId: string): Promise<PanelRecord> {
      const { session, latestRun } = await readOwnedSessionDirectoryRecord(owner, sessionId);
      const favorited = await isFavoriteTarget(owner, AGENT_SESSION, sessionId);
      const displayTitle = cleanSessionDisplayTitle(session.title, untitled);
      const openPath = sessionOpenPath(session.agent_id, session.id);
      const run = sessionRunFields(latestRun, viewer.locale);
      return {
        className: AGENT_SESSION,
        primaryKey: session.id,
        label: displayTitle,
        fields: {
          title: displayTitle,
          agentId: session.agent_id,
          updatedAt: session.updated_at.toISOString(),
          favorite: favorited,
          ...run,
        },
        ...(run.running ? { tones: { runningStatus: "info" as const } } : {}),
        fieldLabels,
        outputs: {
          openPath,
          favorited,
        },
      };
    },
  };
}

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
  const { downloadAssistantReport } = await import("../assistant/report-actions");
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
  const { createDashboardFromResults } = await import("../assistant/report-actions");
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
  const untitled = sessionText(host.locale, "untitled");
  try {
    const row = await assistantStore.session(primaryKey, host.executor.owner);
    return cleanSessionDisplayTitle(row.title, untitled);
  } catch {
    return primaryKey;
  }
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
        const { assistantService } = await import("../assistant/service");
        await assistantService.delete(primaryKey, executor.owner);
        return { sessionId: primaryKey };
      },
    },
  },
};

export const agentSessionDataReadRegistrations: RegisteredDataReadRegistration[] = [
  localReadRegistration(AGENT_SESSION, "runArtifacts", {
    read: (owner, _ranges, _facts, _credentials, sessionId, params) =>
      readAgentSessionRunArtifacts(owner, sessionId!, runtimeIdSchema.parse(params.runId)),
  }),
  localReadRegistration(AGENT_SESSION, "history", {
    read: (owner, _ranges, _facts, _credentials, primaryKey, params) =>
      readAgentSessionHistory(owner, primaryKey!, params),
  }),
  {
    ...localReadRegistration(AGENT_SESSION, "reply", {
      read: () => {
        throw new Error("Agent session replies are delivered only as an append read");
      },
    }),
    continuous: {
      delivery: "append",
      admit: admitAgentSessionReply,
      open: openAgentSessionReply,
    },
  },
  localReadRegistration(AGENT_SESSION, "tasks", {
    read: (owner, _ranges, _facts, credentials, _key, params) =>
      createAgentSessionReadAdapter(owner, credentials).tasks(params as SessionTaskParams),
  }),
  {
    ...localReadRegistration(AGENT_SESSION, "taskSnapshot", {
      read: (owner, _ranges, _facts, _credentials, primaryKey) => readAgentSessionTaskSnapshot(owner, primaryKey!),
    }),
    continuous: {
      delivery: "value",
      admit: admitAgentSessionTaskSnapshot,
      open: openAgentSessionTaskSnapshot,
    },
  },
  {
    ...localReadRegistration(AGENT_SESSION, "taskProcess", {
      read: () => {
        throw new Error("Agent session task processes are delivered only as an append read");
      },
    }),
    continuous: {
      delivery: "append",
      admit: admitAgentSessionTaskProcess,
      open: openAgentSessionTaskProcess,
    },
  },
  localReadRegistration(AGENT_SESSION, "list", {
    read: (owner, _ranges, _facts, credentials, _key, params) => createAgentSessionReadAdapter(owner, credentials)
      .list(params as Parameters<ReturnType<typeof createAgentSessionReadAdapter>["list"]>[0]),
  }),
  localReadRegistration(AGENT_SESSION, "record", {
    read: (owner, _ranges, _facts, credentials, primaryKey) => createAgentSessionReadAdapter(owner, credentials).record(primaryKey!),
  }),
];

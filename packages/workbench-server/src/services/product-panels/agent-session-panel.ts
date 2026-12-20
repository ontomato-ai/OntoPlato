import { z } from "zod";
import { agentSessionModelingDraftShape } from "@ontomato/contracts/agent-session-read-values";
import { assertModelingSession, dispatchModeling } from "../gewu/dispatch";
import type { AgentHostRunStatus } from "@ontomato/contracts/agent-host";
import { runtimeIdSchema } from "@ontomato/contracts/agent-runtime-values";
import type { PanelRecord, PanelRecordQuery } from "@ontomato/contracts/panel-projection";
import { AGENT_SESSION } from "@ontomato/contracts/platform-object-types";
import { resolveLocale } from "../../i18n";
import { runOutcome } from "../../platform/agent-runtime/projection";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import { assistantName } from "../assistant/labels";
import { cleanSessionDisplayTitle, formatShortDateTime, sessionOpenPath, sessionText } from "../assistant/session-display";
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
import { favoriteTargetKey, isFavoriteTarget, readFavoriteKeySet } from "../platform-home/service";
import type { ProductOwner } from "../product-governance/service-authentication";
import { localReadPlan, localReadRegistration, type RegisteredDataReadRegistration } from "./registered-data-read";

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

export const agentSessionDataReadRegistrations: RegisteredDataReadRegistration[] = [
  {
    typeId: AGENT_SESSION, method: "modelingDraft",
    plan: async context => localReadPlan(context, {
      async read(owner, _ranges, _facts, credentials, primaryKey) {
        const app = context.entryApplication?.applicationId;
        if (!app || !credentials.interactiveLogin || credentials.executionKind === "preview")
          throw new HttpError(403, "Interactive modeling session required");
        const session_id = z.string().uuid().parse(primaryKey);
        const entry = await assertModelingSession(session_id, owner);
        if (entry.applicationId !== app) throw new HttpError(403, "Modeling application mismatch");
        const result = await dispatchModeling({ operation: "read_session_draft" }, owner, credentials,
          undefined, undefined, { session_id }, entry);
        return agentSessionModelingDraftShape.schema.parse(result.data);
      },
    }),
  },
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

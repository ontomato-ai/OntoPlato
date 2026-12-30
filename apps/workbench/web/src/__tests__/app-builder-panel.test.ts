import { randomUUID } from "node:crypto";
import { afterEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, ref } from "vue";
import { createMemoryHistory, createRouter } from "vue-router";
import { agentSessionHistoryValueSchema } from "@ontomato/contracts/agent-session-read-values";
import { appsSdkComponentCatalogEntrySchema } from "@ontomato/contracts/apps-sdk";
import { expandPanelAuthoringMember } from "@ontomato/contracts/panel-authoring-expansion";
import { panelAuthoringManifestSchema } from "@ontomato/contracts/panel-authoring";
import { panelAddress, type ProductPanelReadRequest } from "@ontomato/contracts/panel-host";
import { definePanel } from "@ontomato/contracts/panel-manifest";
import {
  APPLICATION_ASSET_MAX_FILE_BYTES,
  APPLICATION_ASSET_UPLOAD_ACCEPT,
} from "@ontomato/contracts/application-assets";
import {
  AGENT_DEFINITION,
  AGENT_SESSION,
  APPLICATION,
  APPLICATION_CREATE_DRAFT,
  APPLICATION_IMPORT_PACKAGE,
  APPLICATION_EXPORT_PACKAGE,
  APPLICATION_DELETE_DRAFT,
  APPLICATION_PUBLISH_BUILDER_SOURCE,
  APPLICATION_RESTORE_SOURCE_COMMIT,
  APPLICATION_ROLLBACK_BUILDER_RELEASE,
  APPLICATION_SYNC_BUILDER_SOURCE,
  APPLICATION_UPDATE_BUILDER_META,
  APPLICATION_UPLOAD_BUILDER_ASSET,
  ANSWER_AGENT_SESSION,
  ARCHIVE_AGENT_SESSION,
  DELETE_AGENT_SESSION,
  RESTORE_AGENT_SESSION,
  CANCEL_AGENT_SESSION,
  CREATE_AGENT_SESSION,
  SEND_AGENT_SESSION,
  USER,
  platformObjectTypes,
} from "@ontomato/contracts/platform-object-types";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import { builtinProductProjectionInputSchema, type ProductProjection } from "@ontomato/contracts/product-panels";
import { components } from "../../../../../packages/apps-sdk/src/catalogue";
import { useApplicationCatalog } from "../../../../../packages/platform-web/src/catalog";
import PanelApplicationRoute from "../../../../../packages/platform-web/src/pages/PanelApplicationRoute.vue";
import source from "../../../../../packages/builtin-panels/workspace/app-builder/panel.json";
import html from "../../../../../packages/builtin-panels/workspace/app-builder/panel.html?raw";
import module from "../../../../../packages/builtin-panels/workspace/app-builder/panel.mjs?raw";
import projectionSources from "../../../../../packages/builtin-panels/workspace/app-builder/projections.json";
import platformFrameSource from "../../../../../packages/builtin-panels/workspace/platform-frame/panel.json";
import platformFrameHtml from "../../../../../packages/builtin-panels/workspace/platform-frame/panel.html?raw";
import platformFrameModule from "../../../../../packages/builtin-panels/workspace/platform-frame/panel.mjs?raw";
import {
  frameDatum,
  installPlatform,
  leaveFrame,
  mountPlatformPage,
  nothingAt,
  panelAnswer,
  panelRecord,
  panelSnapshot,
  panelUse,
  type Sent,
} from "./panel-frame";

const APP_ID = "app-builder";
const ENTRY_PATH = "/app-builder";
const AGENT_ID = "11111111-1111-4111-8111-111111111111";
const SESSION_ID = "22222222-2222-4222-8222-222222222222";
const WORKSPACE_COMMIT = "a".repeat(40);
const TIMESTAMP = "2026-11-25T00:00:00Z";
const REPLY_ARTIFACT = {
  id: "88888888-8888-4888-8888-888888888888",
  sessionId: SESSION_ID,
  runId: "33333333-3333-4333-8333-333333333333",
  toolCallId: null,
  path: "outputs/build-notes.txt",
  seq: 1,
  createdAt: TIMESTAMP,
  size: 23,
  sha256: "a".repeat(64),
  mediaType: "text/plain",
};

const use = panelUse(
  "app-builder-main",
  "app-builder",
  "builtin-product-app-builder",
  ENTRY_PATH,
);

const applicationTypeEntry = platformTypeTableEntrySchema.parse({
  ...platformObjectTypes[APPLICATION],
  operations: [
    { id: APPLICATION_IMPORT_PACKAGE, kind: "action", effect: "write", batch: false, inputSchema: { type: "object", properties: { file: { type: "object" } }, required: ["file"] }, target: { source: "none" }, uploads: [{ input: "/file", accept: [{ mime: "application/zip", extension: ".zip" }], maxBytes: 20 * 1024 * 1024 }] },
    { id: APPLICATION_EXPORT_PACKAGE, kind: "action", effect: "read", batch: false, inputSchema: { type: "object" }, target: { source: "input", input: "target" } },
    { id: APPLICATION_DELETE_DRAFT, kind: "action", effect: "write", batch: false, inputSchema: { type: "object" }, target: { source: "input", input: "target" } },
    { id: "applications.delete", kind: "action", effect: "write", batch: false, inputSchema: { type: "object" }, target: { source: "input", input: "target" } },
    { id: APPLICATION_SYNC_BUILDER_SOURCE, kind: "action", effect: "write", batch: false, inputSchema: { type: "object" }, target: { source: "input", input: "target" } },
    { id: APPLICATION_RESTORE_SOURCE_COMMIT, kind: "action", effect: "write", batch: false, inputSchema: { type: "object", properties: { commit: { type: "string" } } }, target: { source: "input", input: "target" } },
    { id: APPLICATION_CREATE_DRAFT, kind: "action", effect: "write", batch: false, inputSchema: { type: "object" }, target: { source: "none" } },
    { id: APPLICATION_UPDATE_BUILDER_META, kind: "action", effect: "write", batch: false, inputSchema: { type: "object" }, target: { source: "input", input: "target" } },
    { id: APPLICATION_PUBLISH_BUILDER_SOURCE, kind: "form.save", effect: "write", batch: false, inputSchema: { type: "object" }, target: { source: "draft" } },
    { id: APPLICATION_ROLLBACK_BUILDER_RELEASE, kind: "action", effect: "write", batch: false, inputSchema: { type: "object", properties: { releaseId: { type: "string" } } }, target: { source: "input", input: "target" } },
    { id: APPLICATION_UPLOAD_BUILDER_ASSET, kind: "action", effect: "write", batch: false, inputSchema: { type: "object", properties: { file: { type: "object" } }, required: ["file"] }, target: { source: "input", input: "app" }, uploads: [{ input: "/file", accept: [...APPLICATION_ASSET_UPLOAD_ACCEPT], maxBytes: APPLICATION_ASSET_MAX_FILE_BYTES }] },
  ],
});

const { members: authoring, ...manifest } = panelAuthoringManifestSchema.parse(source.manifest);
const catalogue = components.map((component) =>
  appsSdkComponentCatalogEntrySchema.parse({
    ...component,
    ...(component.componentId === "FileUploadControl" || component.componentId === "OperationButton"
      ? { config: [{ name: "operation", type: "string", required: true, description: "Operation local name" }] }
      : {}),
    ports: { props: [], events: [], slots: [] },
  }),
);
function platformProjection(
  id: string,
  input: ReturnType<typeof builtinProductProjectionInputSchema.parse>,
): ProductProjection {
  return {
    ...input,
    id,
    domainId: null,
    ownerId: null,
    editable: false,
    revision: 1,
    createdAt: TIMESTAMP,
    updatedAt: TIMESTAMP,
  };
}

const projections = new Map(projectionSources.map(({ id, input }) =>
  [id, platformProjection(id, builtinProductProjectionInputSchema.parse(input))] as const,
));
const members = Object.fromEntries(
  Object.entries(authoring).map(([name, definition]) => {
    if (!("component" in definition)) return [name, definition];
    const { projection, placement } = expandPanelAuthoringMember(name, definition, {
      state: manifest.state,
      typeTable: {
        objectTypes: {
          [APPLICATION]: applicationTypeEntry,
          [AGENT_SESSION]: platformTypeTableEntrySchema.parse({
            ...platformObjectTypes[AGENT_SESSION],
            operations: [ARCHIVE_AGENT_SESSION, RESTORE_AGENT_SESSION, DELETE_AGENT_SESSION].map(id => ({
              id, kind: "action", effect: "write", batch: false, inputSchema: { type: "object" },
              target: { source: "input", input: "session" },
            })),
          }),
          [AGENT_DEFINITION]: platformTypeTableEntrySchema.parse({ ...platformObjectTypes[AGENT_DEFINITION], operations: [] }),
          [USER]: platformTypeTableEntrySchema.parse({ ...platformObjectTypes[USER], operations: [] }),
        },
      },
      components: catalogue,
    });
    projections.set(definition.id!, platformProjection(definition.id!, builtinProductProjectionInputSchema.parse({
      ...projection,
      name,
      description: name,
      visibility: "platform",
    })));
    return [name, { ...placement, target: { projectionId: definition.id! } }];
  }),
);

const chatProjection = projections.get("builtin-product-app-builder-chat")!;

type AcceptedChatMessage = {
  id: string;
  runId: string;
  messageSeq: number;
  contextSeq: number;
  message: { role: "user"; content: string; timestamp: number };
};
type AcceptedChatRun = {
  id: string;
  status: "stopped";
  stopReason: "stop";
  errorMessage: null;
  answerMessageId: null;
  createdAt: string;
  finishedAt: string;
  process: [];
};

function readBuilderChat(
  request: Sent,
  options: { running?: boolean; replyArtifact?: boolean; acceptedMessages?: Map<string, AcceptedChatMessage[]>; acceptedRuns?: Map<string, AcceptedChatRun[]> } = {},
) {
  const read = frameDatum(request, "chat", chatProjection);
  if (!read) return;
  if (read.dataName === "candidates") {
    return read.ready([{
      className: AGENT_DEFINITION,
      primaryKey: AGENT_ID,
      label: "App Builder",
      subtitle: "Builds applications",
      fields: { icon: "" },
      outputs: { applicationId: APP_ID, kind: "app-builder", attachmentFiles: true, attachmentImages: true },
    }]);
  }
  const sessionTarget = read.inputs.sessionTarget as { primaryKey?: string } | undefined;
  const sessionId = sessionTarget?.primaryKey ?? SESSION_ID;
  if (read.dataName === "taskSnapshot") {
    return read.ready({ sessionId, tasks: [], queuedRuns: [], preparationFailures: [] });
  }
  if (read.dataName === "runArtifacts") return read.ready(options.replyArtifact && sessionId === SESSION_ID ? [REPLY_ARTIFACT] : []);
  if (read.dataName !== "history") return;

  if (sessionId !== SESSION_ID) {
    const messages = options.acceptedMessages?.get(sessionId) ?? [];
    const runs = options.acceptedRuns?.get(sessionId) ?? [];
    const latest = runs.at(-1) ?? null;
    return read.ready(agentSessionHistoryValueSchema.parse({
      session: {
        id: sessionId, agentId: AGENT_ID, applicationId: APP_ID, title: "New orders conversation",
        createdAt: TIMESTAMP, updatedAt: TIMESTAMP,
        latestRun: latest ? { id: latest.id, status: latest.status, stopReason: latest.stopReason } : null,
      },
      messages, pendingQuestions: [], runs, latestRun: null, replyPosition: null,
      page: { messageSeq: messages.length, olderCursor: null, nextCursor: null, throughCursor: `new-cursor:${messages.length}` },
    }));
  }

  const running = options.running === true;
  const run = {
    id: REPLY_ARTIFACT.runId,
    status: running ? "running" : "stopped",
    stopReason: running ? null : "stop",
    errorMessage: null,
    answerMessageId: running ? null : "44444444-4444-4444-8444-444444444444",
    createdAt: TIMESTAMP,
    finishedAt: running ? null : TIMESTAMP,
    process: [],
  };
  const userMessage = {
    id: "55555555-5555-4555-8555-555555555555", runId: run.id, messageSeq: 1, contextSeq: 1,
    message: { role: "user", content: "Build an orders list", timestamp: 1 },
  };
  const assistantMessage = {
    id: "44444444-4444-4444-8444-444444444444", runId: run.id, messageSeq: 2, contextSeq: 2,
    message: {
      role: "assistant",
      content: [{ type: "text", text: options.replyArtifact ? "[Build notes](outputs/build-notes.txt)" : "Built the orders list" }],
      stopReason: "stop", timestamp: 2,
    },
  };
  const messages = running ? [userMessage] : [userMessage, assistantMessage];
  const pendingQuestion = {
    requestId: "77777777-7777-4777-8777-777777777777",
    source: { session: { providerId: "workbench", sessionId }, runId: run.id },
    message: "Publish this application?",
    defaultAssumption: "Publish it",
    options: [
      { label: "Publish it", isDefault: true },
      { label: "Do not publish", isDefault: false },
    ],
  };
  const pendingQuestions = running ? [] : [pendingQuestion];
  return read.ready(agentSessionHistoryValueSchema.parse({
    session: {
      id: sessionId, agentId: AGENT_ID, applicationId: APP_ID, title: "Build orders list",
      createdAt: TIMESTAMP, updatedAt: TIMESTAMP,
      latestRun: { id: run.id, status: run.status, stopReason: run.stopReason },
    },
    messages,
    pendingQuestions,
    runs: [run],
    latestRun: {
      run, cursor: { runId: run.id, streamId: "66666666-6666-4666-8666-666666666666", seq: running ? 1 : 2 }, messages,
      pendingQuestions, pendingMessages: [], artifacts: options.replyArtifact ? [REPLY_ARTIFACT] : [],
    },
    replyPosition: null,
    page: { messageSeq: running ? 1 : 2, olderCursor: null, nextCursor: null, throughCursor: "orders-cursor" },
  }));
}

const appBuilderPanel = {
  ...panelRecord(use.panelId, "App builder", definePanel({ ...manifest, members })),
  visibility: "platform" as const,
  domainId: null,
  ownerId: null,
  editable: false as const,
  content: { html, module, messages: source.content.messages },
};

async function waitFor(check: () => boolean, label: string): Promise<void> {
  for (let i = 0; i < 120; i += 1) {
    if (check()) return;
    await new Promise((resolve) => setTimeout(resolve, 15));
  }
  throw new Error(`Timed out waiting for: ${label}`);
}


const previewOrdersUse = {
  id: "orders",
  pageKey: "orders",
  panelId: "orders-panel",
  path: "/applications/app-orders/orders",
  names: { en: "Orders" },
};
const previewCustomersUse = {
  id: "customers",
  pageKey: "customers",
  panelId: "customers-panel",
  path: "/applications/app-orders/customers",
  names: { en: "Customers" },
};
const previewHiddenUse = {
  id: "hidden-detail",
  pageKey: "hidden-detail",
  panelId: "detail-panel",
  path: "/applications/app-orders/detail",
  names: { en: "Hidden detail" },
  inMenu: false,
};

function previewEntryPanel(label: string) {
  return {
    manifest: { components: {}, state: {}, members: {} },
    content: {
      html: `<div id="app" class="preview-entry">${label} working tree</div>`,
      messages: { en: { "panel.name": label } },
    },
  };
}

function framedPreviewAnswer(activeId: string) {
  const uses = [previewOrdersUse, previewCustomersUse, previewHiddenUse];
  const activeUse = uses.find(entry => entry.id === activeId) ?? previewOrdersUse;
  const label = activeUse.id === "customers" ? "Customers" : "Orders";
  const entryCandidate = {
    kind: "app-candidate",
    app: { id: "app-orders", ref: "working", entryId: activeUse.id },
    panel: previewEntryPanel(label),
    previewContext: { kind: "preview" },
  };
  return {
    kind: "panel",
    appId: "app-orders",
    materialized: true,
    workspaceId: "workspace-orders",
    entries: uses.map(entry => ({ id: entry.id, panelId: entry.panelId, label: entry.names.en, path: entry.path })),
    activeEntryId: activeUse.id,
    candidate: entryCandidate,
    uses,
    use: activeUse,
    menu: {
      names: { en: "Orders Portal" },
      singleEntry: false,
      groups: [],
      panelUses: [previewOrdersUse, previewCustomersUse],
    },
    framePanelId: "builtin-product-platform-frame",
    frameCandidate: {
      kind: "app-candidate",
      app: { id: "app-orders", ref: "working", entryId: activeUse.id, panel: "frame" },
      panel: {
        manifest: platformFrameSource.manifest,
        content: {
          html: platformFrameHtml,
          module: platformFrameModule,
          messages: platformFrameSource.content.messages,
        },
      },
      previewContext: { kind: "preview" },
    },
  };
}

afterEach(() => {
  leaveFrame();
  useApplicationCatalog().applications.value = [];
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

const NEW_CHAT_SESSION_ID = "88888888-8888-4888-8888-888888888888";

function builderChatOperations() {
  const descriptor = (handlerRef: string, input: "agentTarget" | "sessionTarget") => ({
    handlerRef,
    kind: "action",
    effect: "write",
    batch: false,
    label: handlerRef,
    target: { source: "input", input },
    inputSchema: { type: "object" },
    resultSchema: { type: "object" },
  });
  return {
    createSession: descriptor(CREATE_AGENT_SESSION, "agentTarget"),
    send: descriptor(SEND_AGENT_SESSION, "sessionTarget"),
    cancel: descriptor(CANCEL_AGENT_SESSION, "sessionTarget"),
    answer: descriptor(ANSWER_AGENT_SESSION, "sessionTarget"),
  };
}

interface ConcurrentPanelOptions {
  /** The live definition changed outside the builder, so the publish drawer offers sync. */
  drift?: boolean;
  /** The owner's refusal when sync is prepared. */
  refuseSync?: string;
  /** The project row's delete operation is offered and succeeds. */
  deletable?: boolean;
  /** The applications the rail lists, in order; the first is "app-orders" unless given. */
  apps?: string[];
  /** The application the link opens; null opens none. */
  openApp?: string | null;
  replyArtifact?: boolean;
  sessionCleanup?: boolean;
}

function ownerOperation(handlerRef: string, target: Record<string, unknown>) {
  return {
    handlerRef, kind: "action", effect: "write", batch: false, label: handlerRef, target,
    inputSchema: { type: "object" }, resultSchema: { type: "object" },
  };
}

async function mountConcurrentBuilderPanel(activeRunCount: number, options: ConcurrentPanelOptions = {}) {
  const projectReads: Array<Record<string, unknown>> = [];
  const gateway = { down: false, failApp: null as string | null, transport: null as null | "network" | "abort" };
  const appLabels: Record<string, string> = { "app-orders": "Orders Portal", "app-billing": "Billing Portal" };
  const badGateway = () => new Response(
    "<html><head><title>502 Bad Gateway</title></head><body><center><h1>502 Bad Gateway</h1></center><hr><center>nginx/1.27.5</center></body></html>",
    { status: 502, headers: { "Content-Type": "text/html", "X-Request-ID": "req-builder-502" } },
  );
  let projectsReads = 0;
  let sessionState: "active" | "archived" | "deleted" = "active";
  let listedApps = options.apps ?? ["app-orders"];
  const openApp = options.openApp === undefined ? "app-orders" : options.openApp;
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: use.path, component: { template: "<div />" } }],
  });
  const confirmationFor = (operationId: string) => operationId === "sessions.deleteConversation"
    ? { kind: "impact", impact: { summary: "Confirm deleting conversation", total: 1, objects: [] } }
    : { kind: "none" };
  const preparations = new Map<string, { operationId: string; call: { input?: Record<string, unknown>; target?: { primaryKey?: string } } }>();
  const acceptedMessages = new Map<string, AcceptedChatMessage[]>();
  const acceptedRuns = new Map<string, AcceptedChatRun[]>();
  const sent = installPlatform((request: Sent) => {
    const { path } = request;
    if (options.replyArtifact && path === `/api/assistant/sessions/${SESSION_ID}/runs/${REPLY_ARTIFACT.runId}/artifacts/resolve`) {
      return Response.json({ artifact: REPLY_ARTIFACT });
    }
    if (options.replyArtifact && path === `/api/assistant/sessions/${SESSION_ID}/artifacts/${REPLY_ARTIFACT.id}/content`) {
      return new Response("Sample build notes text", { headers: { "content-type": "text/plain" } });
    }
    if (path === `/api/assistant/sessions/${SESSION_ID}/feedback` && request.method === "GET") {
      return Response.json({ feedback: [] });
    }
    if (path === `/api/data-query/platform/applications/${APP_ID}/panel-uses`) {
      return Response.json({
        data: { applicationId: APP_ID, entry: { path: ENTRY_PATH, renderer: "panels" }, panelUses: [use] },
      });
    }
    if (path === `/api/product-panels/${appBuilderPanel.id}`) return panelAnswer(appBuilderPanel, request);
    if (path === `/api/product-panels/${appBuilderPanel.id}/snapshot`) {
      return panelSnapshot(appBuilderPanel, Object.fromEntries(projections), request);
    }
    if (path.startsWith("/api/product-projections/")) {
      return Response.json({ projection: projections.get(path.split("/").at(-1)!) });
    }
    if (path.startsWith("/api/product-panels/preview/app/")) {
      return Response.json({
        kind: "empty", appId: "app-orders", materialized: true, workspaceId: "workspace-orders",
        entries: [], activeEntryId: null, previewContext: { kind: "preview" },
      });
    }
    if (path === "/api/product-panels/live-reads") {
      const { reads } = request.body as { reads: Array<{ dataName?: string; inputs?: { sessionTarget?: { primaryKey?: string } } }> };
      const index = reads.findIndex((read) => read.dataName === "taskSnapshot");
      return new Response(new ReadableStream({
        start(controller) {
          if (index >= 0) {
            const sessionId = reads[index]!.inputs?.sessionTarget?.primaryKey ?? SESSION_ID;
            const frame = {
              kind: "value",
              index,
              response: { status: "ready", value: { sessionId, tasks: [], queuedRuns: [], preparationFailures: [] } },
            };
            controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(frame)}\n\n`));
          }
        },
      }), { headers: { "content-type": "text/event-stream" } });
    }
    if (request.method === "POST" && path === "/api/panel-operations/intents") {
      const body = request.body as { operationId: string; call: { input?: Record<string, unknown> } };
      if (body.operationId === "project.sync" && options.refuseSync) {
        return Response.json({ success: false, error: options.refuseSync, code: "WORKSPACE_BUSY" }, { status: 409 });
      }
      const intentId = randomUUID();
      preparations.set(intentId, body);
      return Response.json({ intentId, operationId: body.operationId, label: body.operationId, confirmation: confirmationFor(body.operationId) });
    }
    if (request.method === "GET" && path.startsWith("/api/panel-operation-intents/")) {
      const intentId = path.split("/").at(-1)!;
      const preparation = preparations.get(intentId);
      if (!preparation) return nothingAt(request);
      return Response.json({
        intentId,
        operationId: preparation.operationId,
        label: preparation.operationId,
        confirmation: confirmationFor(preparation.operationId),
      });
    }
    if (request.method === "POST" && path.startsWith("/api/panel-operations/intents/") && path.endsWith("/dispatch")) {
      const intentId = path.split("/").at(-2)!;
      const preparation = preparations.get(intentId);
      if (!preparation) return nothingAt(request);
      if (preparation.operationId === "chat.send") {
        if (gateway.transport === "network") throw new TypeError("Failed to fetch");
        if (gateway.transport === "abort") throw new DOMException("The user aborted a request.", "AbortError");
        if (gateway.down) return badGateway();
      }
      if (preparation.operationId === "projects.deleteDraft") {
        const deleted = (preparation.call as { target?: { primaryKey?: string } }).target?.primaryKey;
        listedApps = listedApps.filter((id) => id !== deleted);
      }
      if (preparation.operationId.startsWith("sessions.")) {
        sessionState = preparation.operationId === "sessions.archiveConversation" ? "archived"
          : preparation.operationId === "sessions.restoreConversation" ? "active" : "deleted";
        return Response.json({
          kind: "dispatched", intentId,
          outcome: { kind: "success", data: { sessionId: SESSION_ID }, affected: {
            objects: [{ objectType: AGENT_SESSION, primaryKey: SESSION_ID }], objectTypes: [AGENT_SESSION],
          } },
        });
      }
      const messageId = randomUUID();
      const runId = randomUUID();
      if (preparation.operationId === "chat.send") {
        const targetSession = preparation.call.target?.primaryKey ?? NEW_CHAT_SESSION_ID;
        const content = typeof preparation.call.input?.message === "string" ? preparation.call.input.message : "";
        const messages = acceptedMessages.get(targetSession) ?? [];
        const runs = acceptedRuns.get(targetSession) ?? [];
        const seq = messages.length + 1;
        messages.push({
          id: messageId, runId, messageSeq: seq, contextSeq: seq,
          message: { role: "user", content, timestamp: seq },
        });
        runs.push({
          id: runId, status: "stopped", stopReason: "stop", errorMessage: null, answerMessageId: null,
          createdAt: TIMESTAMP, finishedAt: TIMESTAMP, process: [],
        });
        acceptedMessages.set(targetSession, messages);
        acceptedRuns.set(targetSession, runs);
      }
      const data = preparation.operationId === "chat.createSession"
        ? { sessionId: NEW_CHAT_SESSION_ID }
        : preparation.operationId === "chat.send"
          ? {
              sessionId: preparation.call.target?.primaryKey ?? NEW_CHAT_SESSION_ID,
              delivery: { messageId, runId, delivery: "run", status: "completed" },
            }
          : {};
      return Response.json({
        kind: "dispatched",
        intentId,
        outcome: { kind: "success", data, affected: { objects: [], objectTypes: [] } },
      });
    }
    if (path === "/api/product-panels/read") {
      const body = request.body as ProductPanelReadRequest;
      const member = body.memberPath[0]?.member;
      if ("operations" in body) {
        if (member === "chat") return Response.json({ status: "ready", value: builderChatOperations() });
        if (member === "project" && options.drift) {
          return Response.json({ status: "ready", value: {
            sync: ownerOperation("applications.syncBuilderSource", {
              source: "literal", literal: { className: APPLICATION, primaryKey: "app-orders" },
            }),
          } });
        }
        if (member === "sessions" && options.sessionCleanup) {
          return Response.json({ status: "ready", value: {
            archiveConversation: ownerOperation(ARCHIVE_AGENT_SESSION, { source: "row" }),
            restoreConversation: ownerOperation(RESTORE_AGENT_SESSION, { source: "row" }),
            deleteConversation: ownerOperation(DELETE_AGENT_SESSION, { source: "row" }),
          } });
        }
        if (member === "projects" && options.deletable) {
          return Response.json({ status: "ready", value: {
            deleteDraft: ownerOperation("applications.deleteDraft", { source: "row" }),
          } });
        }
        return Response.json({ status: "ready", value: {} });
      }
      if (member === "chat") return readBuilderChat(request, {
        running: !options.replyArtifact, replyArtifact: options.replyArtifact, acceptedMessages, acceptedRuns,
      }) ?? nothingAt(request);
      if (member === "projects") {
        projectsReads += 1;
        if (listedApps.length === 0) return Response.json({ status: "empty" });
        return Response.json({
          status: "ready",
          value: listedApps.map((id) => ({
            className: APPLICATION,
            primaryKey: id,
            label: appLabels[id] ?? id,
            fields: { icon: "package", statusTag: "Draft", published: false },
          })),
        });
      }
      if (member === "sessions") {
        const archived = Object.values(body.inputs).some(value => value === true);
        const visible = !options.sessionCleanup || sessionState === (archived ? "archived" : "active");
        return Response.json({
          status: "ready",
          sourceObjectTypes: [AGENT_SESSION],
          value: {
            rows: visible ? [{
              className: AGENT_SESSION,
              primaryKey: SESSION_ID,
              label: "Build orders list",
              fields: options.sessionCleanup ? { archived, running: false } : { runningDot: "Session is running" },
            }] : [],
            hasMore: false,
          },
        });
      }
      if (member === "project") {
        projectReads.push(body.inputs);
        const requestedApp = (body.inputs.target as { primaryKey?: string } | undefined)?.primaryKey ?? "app-orders";
        if (gateway.down || gateway.failApp === requestedApp) return badGateway();
        // The owner leaves the viewer's running session out; in this fixture SESSION_ID is the running one.
        const otherActiveRunCount = activeRunCount - Number(body.inputs.session === SESSION_ID);
        const name = appLabels[requestedApp] ?? requestedApp;
        return Response.json({
          status: "ready",
          value: {
            className: APPLICATION,
            primaryKey: requestedApp,
            label: name,
            fields: { shortHeadCommit: "abc1234", busyLabel: "Busy" },
            outputs: {
              appId: requestedApp,
              name,
              icon: "package",
              published: false,
              openPath: "",
              managePath: "",
              headCommit: "abc1234567890",
              busy: activeRunCount > 0,
              activeRunCount,
              otherActiveRunCount,
              hasDrift: options.drift === true,
              driftCount: options.drift ? 1 : 0,
              driftItemsJson: options.drift ? JSON.stringify([{ kind: "panel", id: "orders", name: "Orders", status: "modified" }]) : "[]",
              hasConflicts: false,
              conflictCount: 0,
              conflictFilesJson: "[]",
              previewEntriesJson: JSON.stringify([{ id: "orders", label: "Orders" }]),
            },
          },
        });
      }
      if (member === "releases" || member === "sourceFiles") return Response.json({ status: "ready", value: [] });
      return Response.json({ status: "empty" });
    }
    return nothingAt(request);
  }, router);

  useApplicationCatalog().applications.value = [{
    id: APP_ID,
    kind: "product",
    names: { en: "App builder" },
    descriptions: {},
    icon: "builder",
    rail: "apps",
    category: "build",
    sort: 0,
    entry: { path: ENTRY_PATH, renderer: "panels" },
    scheduleAdapter: null,
    releaseId: null,
    panelUses: [use],
  }];

  await router.push(panelAddress(
    use.path,
    openApp ? { app: { className: APPLICATION, primaryKey: openApp }, session: SESSION_ID } : {},
    appBuilderPanel.manifest,
  ));
  const mounted = mountPlatformPage(() => h(PanelApplicationRoute, { applicationId: APP_ID }), router);
  await waitFor(
    () => mounted.element.querySelector(".ab-chat-col textarea") !== null,
    "embedded app-builder composer rendered",
  );
  await waitFor(
    () => mounted.element.querySelector(".ab-composer-context .ab-context-row") !== null,
    "project detail loaded into the composer context",
  );
  if (openApp && !options.replyArtifact) {
    await waitFor(
      () => mounted.element.querySelector(".composer-button.stop") !== null,
      "the current conversation is running",
    );
  }
  return { mounted, preparations, sent, router, projectReads, projectsReads: () => projectsReads, gateway };
}

describe("builtin-product-app-builder three-column panel", () => {
  it("moves a conversation between lists and deletes only that conversation", async () => {
    const { mounted, preparations, router } = await mountConcurrentBuilderPanel(0, { sessionCleanup: true });
    const row = () => mounted.element.querySelector(".ab-rail-sessions .sdk-object-list-item-btn");
    const more = () => mounted.element.querySelector<HTMLButtonElement>('.ab-rail-sessions button[aria-label="More actions for Build orders list"]');
    const filter = mounted.element.querySelector<HTMLButtonElement>('.ab-nav-btn[aria-pressed]')!;
    async function action(label: string) {
      await waitFor(() => more() !== null, "conversation row actions");
      more()!.click();
      const item = () => [...document.body.querySelectorAll<HTMLElement>("[role='menuitem']")]
        .find((element) => element.textContent?.trim() === label);
      await waitFor(() => item() !== undefined, "conversation action offered");
      item()!.click();
    }
    await action("Archive conversation");
    await waitFor(() => row() === null, "archived conversation removed from active list");
    filter.click();
    await waitFor(() => row() !== null, "archived conversation listed");
    await action("Restore conversation");
    await waitFor(() => row() === null, "restored conversation removed from archive");
    filter.click();
    await waitFor(() => row() !== null, "restored conversation listed");
    await action("Delete conversation");
    const confirmDelete = () => document.querySelector<HTMLButtonElement>(".el-message-box__btns .el-button--danger");
    await waitFor(() => confirmDelete() !== null, "delete confirmation shown");
    expect(row()).not.toBeNull();
    confirmDelete()!.click();
    await waitFor(() => row() === null, "deleted conversation removed");
    expect([...preparations.values()].filter(({ operationId }) => operationId.startsWith("sessions."))
      .map(({ call }) => call.target?.primaryKey)).toEqual([SESSION_ID, SESSION_ID, SESSION_ID]);
    expect(router.currentRoute.value.fullPath).toContain("app-orders");
  });

  it("opens a conversation file and restores the workspace tab when the preview is closed", async () => {
    const { mounted } = await mountConcurrentBuilderPanel(0, { replyArtifact: true });
    const root = mounted.element;
    const workspace = () => root.querySelector<HTMLElement>(".ab-files-tab")?.closest<HTMLElement>(".ab-pane");
    root.querySelector<HTMLButtonElement>('.ab-tab[aria-selected="false"]')!.click();
    await waitFor(() => Boolean(workspace()), "Files tab opened");
    const originalWorkspace = workspace();
    const card = () => root.querySelector<HTMLButtonElement>(".artifact-card");
    await waitFor(() => card()?.disabled === false, "conversation file card resolved");
    card()!.click();
    await waitFor(
      () => Boolean(root.querySelector(".agent-artifact-preview")?.textContent?.includes("Sample build notes text")),
      "the selected conversation file content is visible",
    );
    const preview = root.querySelector(".agent-artifact-preview")!;
    expect(originalWorkspace?.style.display).toBe("none");
    preview.querySelector("dialog")!.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    await waitFor(() => !root.querySelector(".agent-artifact-preview"), "conversation file preview closed");
    expect(workspace()).toBe(originalWorkspace);
    expect(originalWorkspace?.style.display).not.toBe("none");
  });

  it.each([
    { activeRunCount: 2, showsBanner: true, label: "another conversation is running too" },
    { activeRunCount: 1, showsBanner: false, label: "only this conversation is running" },
  ])("shows the non-blocking concurrent-edit notice only when $label", async ({ activeRunCount, showsBanner }) => {
    const { mounted, projectReads } = await mountConcurrentBuilderPanel(activeRunCount);
    // The owner is asked about the other conversations for the session this page shows.
    expect(projectReads.at(-1)).toMatchObject({ session: SESSION_ID });
    if (showsBanner) {
      await waitFor(
        () => (mounted.element.querySelector(".ab-busy-banner")?.textContent ?? "").includes("Another conversation is also editing this application"),
        "concurrent-edit notice shown while another conversation runs",
      );
    } else {
      expect(mounted.element.querySelector(".ab-busy-banner")).toBeNull();
    }
    expect(mounted.element.querySelector<HTMLTextAreaElement>(".ab-chat-col textarea")!.disabled).toBe(false);
  });

  it("lets a new conversation submit while another conversation is running", async () => {
    const { mounted, preparations, projectReads, projectsReads } = await mountConcurrentBuilderPanel(1);
    const newConversation = mounted.element.querySelector<HTMLButtonElement>(".ab-nav-btn.is-primary");
    expect(newConversation).not.toBeNull();
    expect(newConversation!.disabled).toBe(false);
    const listReadsBefore = projectsReads();
    newConversation!.click();
    await waitFor(
      () => projectReads.at(-1)?.session === null,
      "who else is running read again for the new conversation",
    );
    await waitFor(() => projectsReads() > listReadsBefore, "the rail's run state read again with it");
    await waitFor(
      () => mounted.element.querySelector(".composer-button.stop") === null,
      "the new conversation is no longer bound to the running session",
    );
    await waitFor(
      () => (mounted.element.querySelector(".ab-busy-banner")?.textContent ?? "").includes("Another conversation is also editing this application"),
      "the single running conversation is another conversation once this one is new",
    );

    const textarea = mounted.element.querySelector<HTMLTextAreaElement>(".ab-chat-col textarea")!;
    textarea.value = "Add a customers page";
    textarea.dispatchEvent(new InputEvent("input", { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    await waitFor(() => {
      const button = mounted.element.querySelector<HTMLButtonElement>(".composer-button:not(.stop)");
      return button !== null && !button.disabled;
    }, "new conversation submit button enabled");
    const readsBeforeTurn = projectReads.length;
    mounted.element.querySelector<HTMLButtonElement>(".composer-button:not(.stop)")!.click();

    await waitFor(
      () => [...preparations.values()].map(({ operationId }) => operationId).join(",") === "chat.createSession,chat.send",
      "new conversation create and send operations prepared",
    );
    await waitFor(() => projectReads.length > readsBeforeTurn, "who else is running read again when this turn starts");
    const [create, send] = [...preparations.values()];
    expect(create!.call.input).toMatchObject({ context: { appId: "app-orders" } });
    expect(send!.call.input).toMatchObject({ message: "Add a customers page" });
  });

  it("keeps the input, a readable send failure, and the application name through a gateway 502, then sends after recovery", async () => {
    const { mounted, preparations, projectReads, gateway, sent } = await mountConcurrentBuilderPanel(1);
    const newSessionHistoryReads = () => sent.filter((request) => {
      const read = frameDatum(request, "chat", chatProjection);
      if (read?.dataName !== "history") return false;
      const target = read.inputs.sessionTarget as { primaryKey?: unknown } | undefined;
      return target?.primaryKey === NEW_CHAT_SESSION_ID;
    }).length;
    mounted.element.querySelector<HTMLButtonElement>(".ab-nav-btn.is-primary")!.click();
    await waitFor(
      () => projectReads.at(-1)?.session === null,
      "who else is running read again for the new conversation",
    );
    await waitFor(
      () => mounted.element.querySelector(".composer-button.stop") === null,
      "the new conversation is no longer bound to the running session",
    );

    const text = "Add a customers page";
    const textarea = () => mounted.element.querySelector<HTMLTextAreaElement>(".ab-chat-col textarea")!;
    textarea().value = text;
    textarea().dispatchEvent(new InputEvent("input", { bubbles: true }));
    await waitFor(() => {
      const button = mounted.element.querySelector<HTMLButtonElement>(".composer-button:not(.stop)");
      return button !== null && !button.disabled;
    }, "new conversation submit button enabled");

    gateway.down = true;
    mounted.element.querySelector<HTMLButtonElement>(".composer-button:not(.stop)")!.click();

    await waitFor(
      () => mounted.element.querySelector('[data-error-code="UPSTREAM_UNAVAILABLE"]') !== null,
      "the gateway failure shown as a structured send error",
    );
    await waitFor(
      () => projectReads.at(-1)?.session === NEW_CHAT_SESSION_ID,
      "the project read tried again for the created session",
    );
    const failure = () => mounted.element.querySelector<HTMLElement>('[data-error-code="UPSTREAM_UNAVAILABLE"]')!;
    expect(failure().textContent).toContain("The message was not sent. Try sending it again.");
    expect(failure().textContent).not.toContain("UPSTREAM_UNAVAILABLE");
    expect(failure().textContent).not.toContain("req-builder-502");
    expect(failure().textContent).not.toContain("<html>");
    expect(failure().textContent).not.toContain("nginx");
    expect(failure().querySelector("[data-error-detail-body]")).toBeNull();
    expect(textarea().value).toBe(text);
    expect(mounted.element.querySelector(".empty .greeting")?.textContent).toContain("Orders Portal");
    expect(mounted.element.querySelector(".empty .greeting")?.textContent).not.toContain("app-orders");

    failure().querySelector<HTMLButtonElement>("[data-error-details-toggle]")!.click();
    await waitFor(
      () => (failure().querySelector("[data-error-detail-body]")?.textContent ?? "").includes("nginx/1.27.5"),
      "the gateway HTML stays available only inside collapsed technical details",
    );
    expect(failure().textContent).toContain("UPSTREAM_UNAVAILABLE");
    expect(failure().textContent).toContain("req-builder-502");

    gateway.down = false;
    const sendsBeforeRetry = [...preparations.values()].filter(({ operationId }) => operationId === "chat.send").length;
    const historyReadsBeforeRetry = newSessionHistoryReads();
    mounted.element.querySelector<HTMLButtonElement>(".composer-button:not(.stop)")!.click();
    await waitFor(
      () => [...preparations.values()].filter(({ operationId }) => operationId === "chat.send").length > sendsBeforeRetry,
      "the preserved message prepared again after recovery",
    );
    await waitFor(
      () => newSessionHistoryReads() > historyReadsBeforeRetry,
      "the accepted retry refreshed the conversation",
    );
    await waitFor(
      () => textarea().value === "",
      "the composer cleared after the retry was accepted",
    );
    await waitFor(
      () => [...mounted.element.querySelectorAll<HTMLElement>(".user-bubble:not(.pending)")]
        .some((bubble) => bubble.textContent?.includes(text)),
      "the recovered send is visible as its accepted user message",
    );
    expect(mounted.element.querySelector('[data-error-code="UPSTREAM_UNAVAILABLE"]')).toBeNull();
  });

  it("keeps a newly selected application's listed name instead of its internal ID when its first project read fails", async () => {
    const { mounted, projectReads, gateway } = await mountConcurrentBuilderPanel(0, {
      apps: ["app-orders", "app-billing"],
    });
    const billingButton = () => [
      ...mounted.element.querySelectorAll<HTMLButtonElement>(".ab-rail-projects .sdk-object-list-item-btn"),
    ].find((node) => node.textContent?.includes("Billing Portal"));
    await waitFor(() => billingButton() !== undefined, "the rail lists the second named application");

    gateway.failApp = "app-billing";
    billingButton()!.click();

    await waitFor(
      () => projectReads.some((inputs) => (inputs.target as { primaryKey?: string } | undefined)?.primaryKey === "app-billing"),
      "the first project read for the selected application ran and failed",
    );
    await waitFor(
      () => mounted.element.querySelector(".empty .greeting")?.textContent?.includes("Billing Portal") === true,
      "the greeting displays the selected application's listed name",
    );
    expect(mounted.element.querySelector(".empty .greeting")?.textContent).not.toContain("app-billing");
    const nameInputs = [...mounted.element.querySelectorAll<HTMLInputElement>("input")]
      .map((input) => input.value);
    expect(nameInputs).not.toContain("app-billing");
  });

  it.each([
    { transport: "network" as const, technical: "Failed to fetch", label: "network failure" },
    { transport: "abort" as const, technical: "The user aborted a request.", label: "aborted request" },
  ])("keeps the input and shows one localized $label, then sends visibly after recovery", async ({ transport, technical }) => {
    const { mounted, preparations, gateway } = await mountConcurrentBuilderPanel(1);
    mounted.element.querySelector<HTMLButtonElement>(".ab-nav-btn.is-primary")!.click();
    await waitFor(
      () => mounted.element.querySelector(".composer-button.stop") === null,
      "the new conversation is no longer bound to the running session",
    );

    const text = "Add a customers page";
    const textarea = () => mounted.element.querySelector<HTMLTextAreaElement>(".ab-chat-col textarea")!;
    textarea().value = text;
    textarea().dispatchEvent(new InputEvent("input", { bubbles: true }));
    await waitFor(() => {
      const button = mounted.element.querySelector<HTMLButtonElement>(".composer-button:not(.stop)");
      return button !== null && !button.disabled;
    }, "new conversation submit button enabled");

    gateway.transport = transport;
    mounted.element.querySelector<HTMLButtonElement>(".composer-button:not(.stop)")!.click();

    await waitFor(
      () => mounted.element.querySelector('[data-error-code="NETWORK_UNREACHABLE"]') !== null,
      "the transport failure shown as a structured send error",
    );
    expect(mounted.element.querySelectorAll("[data-error-display]")).toHaveLength(1);
    expect(mounted.element.querySelector(".fui-error-display-headline")?.textContent)
      .toBe("Could not connect to the service. Try again later.");
    expect(mounted.element.textContent).not.toContain(technical);
    expect(mounted.element.textContent).not.toContain("Failed to fetch");
    expect(textarea().value).toBe(text);
    expect(mounted.element.querySelector(".empty .greeting")?.textContent).toContain("Orders Portal");
    expect(mounted.element.querySelector(".empty .greeting")?.textContent).not.toContain("app-orders");

    gateway.transport = null;
    const sendsBeforeRetry = [...preparations.values()].filter(({ operationId }) => operationId === "chat.send").length;
    mounted.element.querySelector<HTMLButtonElement>(".composer-button:not(.stop)")!.click();
    await waitFor(
      () => [...preparations.values()].filter(({ operationId }) => operationId === "chat.send").length > sendsBeforeRetry,
      "the preserved message prepared again after recovery",
    );
    await waitFor(
      () => [...mounted.element.querySelectorAll<HTMLElement>(".user-bubble:not(.pending)")]
        .some((bubble) => bubble.textContent?.includes(text)),
      "the recovered send is visible as its accepted user message",
    );
    expect(mounted.element.querySelector('[data-error-code="NETWORK_UNREACHABLE"]')).toBeNull();
    expect(textarea().value).toBe("");
  });

  it("tells a refused sync as a notice and keeps the builder on screen", async () => {
    const refusal = "A conversation is editing this application. Sync after it finishes.";
    const { mounted } = await mountConcurrentBuilderPanel(2, { drift: true, refuseSync: refusal });
    const syncButton = () => [...document.body.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent?.trim() === "Sync from live definition");
    const publish = () => [...mounted.element.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent?.trim() === "Publish");
    await waitFor(() => publish() !== undefined, "the publish drawer entry");
    publish()!.click();
    await waitFor(() => syncButton() !== undefined && !syncButton()!.disabled, "sync offered in the open publish drawer");
    syncButton()!.click();
    await waitFor(() => (document.body.textContent ?? "").includes(refusal), "the refusal told to the person");
    expect(mounted.element.querySelector(".ab-chat-col textarea")).not.toBeNull();
    expect(syncButton()).toBeDefined();
  });

  async function deleteOpenApplication(mounted: Awaited<ReturnType<typeof mountConcurrentBuilderPanel>>) {
    const more = () => mounted.mounted.element.querySelector<HTMLButtonElement>('button[aria-label="More actions for Orders Portal"]');
    await waitFor(() => more() !== null, "the open application's row actions");
    more()!.click();
    const deleteItem = () => [...document.body.querySelectorAll<HTMLElement>("li, [role='menuitem']")]
      .find((item) => item.textContent?.trim() === "Delete");
    await waitFor(() => deleteItem() !== undefined, "delete offered for the open application");
    deleteItem()!.click();
    await waitFor(
      () => [...mounted.preparations.values()].some(({ operationId }) => operationId === "projects.deleteDraft"),
      "the delete dispatched",
    );
  }

  it("chooses the next listed application once the open one is deleted", async () => {
    const mounted = await mountConcurrentBuilderPanel(1, { deletable: true, apps: ["app-orders", "app-billing"] });
    await deleteOpenApplication(mounted);
    await waitFor(() => mounted.router.currentRoute.value.fullPath.includes("app-billing"), "the remaining application chosen");
    expect(mounted.router.currentRoute.value.fullPath).not.toContain("app-orders");
  });

  it("shows that there are no applications only once the last one is deleted", async () => {
    const mounted = await mountConcurrentBuilderPanel(1, { deletable: true });
    await deleteOpenApplication(mounted);
    await waitFor(() => !mounted.router.currentRoute.value.fullPath.includes("app-orders"), "the deleted application left");
    await waitFor(() => (mounted.mounted.element.textContent ?? "").includes("No applications yet"), "the no-applications state");
  });

  it("chooses the first listed application when the link opens none", async () => {
    const { router } = await mountConcurrentBuilderPanel(1, { openApp: null, apps: ["app-orders", "app-billing"] });
    expect(router.currentRoute.value.fullPath).toContain("app-orders");
  });

  it("mounts without Vue warnings, renders left rail, AgentChat, AppPreview, tabs, and publish drawer", async () => {
    const vueWarnings: string[] = [];
    vi.spyOn(console, "warn").mockImplementation((...args: unknown[]) => {
      const msg = args.map(String).join(" ");
      if (msg.includes("[Vue warn]")) vueWarnings.push(msg);
    });

    const previewRequests: string[] = [];
    const objectRefresh = ref<InstanceType<typeof PanelApplicationRoute>["$props"]["objectRefresh"]>(null);
    let sessionRunning = false;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: use.path, component: { template: "<div />" } }],
    });

    const feedbackPath = `/api/assistant/sessions/${SESSION_ID}/feedback`;
    const sent = installPlatform((request: Sent) => {
      const { path } = request;
      if (path === feedbackPath && request.method === "GET") return Response.json({ feedback: [] });
      if (path === `/api/data-query/platform/applications/${APP_ID}/panel-uses`) {
        return Response.json({
          data: { applicationId: APP_ID, entry: { path: ENTRY_PATH, renderer: "panels" }, panelUses: [use] },
        });
      }
      if (path === `/api/product-panels/${appBuilderPanel.id}`) return panelAnswer(appBuilderPanel, request);
      if (path === `/api/product-panels/${appBuilderPanel.id}/snapshot`) {
        return panelSnapshot(appBuilderPanel, Object.fromEntries(projections), request);
      }
      if (path.startsWith("/api/product-projections/")) {
        return Response.json({ projection: projections.get(path.split("/").at(-1)!) });
      }
      if (path.startsWith("/api/product-panels/preview/app/")) {
        previewRequests.push(`${path}${request.search}`);
        const entryId = new URLSearchParams(request.search).get("entryId") ?? "orders";
        return Response.json(framedPreviewAnswer(entryId));
      }
      if (path === "/api/product-panels/read") {
        const body = request.body as ProductPanelReadRequest;
        const member = body.memberPath[0]?.member;
        if ("operations" in body) {
          if (member === "publishForm") {
            return Response.json({
              status: "ready",
              value: {
                publishBuilderSource: {
                  handlerRef: APPLICATION_PUBLISH_BUILDER_SOURCE,
                  kind: "form.save",
                  effect: "write",
                  batch: false,
                  label: "Publish",
                  target: { source: "draft", slot: "publishForm" },
                  inputSchema: { type: "object" },
                  resultSchema: { type: "object" },
                },
              },
            });
          }
          return Response.json({ status: "ready", value: {} });
        }
        if (member === "chat") return readBuilderChat(request) ?? nothingAt(request);
        if (member === "projects") {
          return Response.json({
            status: "ready",
            value: [
              {
                className: APPLICATION,
                primaryKey: "app-orders",
                label: "Orders Portal",
                fields: { icon: "package", statusTag: "Draft", published: false },
              },
              {
                className: APPLICATION,
                primaryKey: "app-billing",
                label: "Billing Console",
                fields: { icon: "wallet", statusTag: "", published: true },
              },
            ],
          });
        }
        if (member === "sessions") {
          const targetKey = (body.inputs?.target as { primaryKey?: string } | undefined)?.primaryKey;
          if (targetKey === "app-orders") {
            return Response.json({
              status: "ready",
              sourceObjectTypes: [AGENT_SESSION],
              value: {
                rows: [
                  {
                    className: AGENT_SESSION,
                    primaryKey: SESSION_ID,
                    label: "Build orders list",
                    fields: { runningDot: sessionRunning ? "Session is running" : "" },
                  },
                ],
                hasMore: true,
                nextCursor: "cursor-page-2",
              },
            });
          }
          return Response.json({ status: "ready", value: { rows: [], hasMore: false }, sourceObjectTypes: [AGENT_SESSION] });
        }
        if (member === "project") {
          return Response.json({
            status: "ready",
            value: {
              className: APPLICATION,
              primaryKey: "app-orders",
              label: "Orders Portal",
              fields: {
                shortHeadCommit: "abc1234",
                busyLabel: "Idle",
              },
              outputs: {
                appId: "app-orders",
                name: "Orders Portal",
                icon: "package",
                published: false,
                openPath: "",
                managePath: "",
                headCommit: "abc1234567890",
                busy: false,
                activeRunCount: 0,
                hasDrift: true,
                driftCount: 1,
                driftItemsJson: JSON.stringify([{ kind: "panel", id: "panel-orders", label: "Orders Panel", status: "modified" }]),
                hasConflicts: false,
                conflictCount: 0,
                conflictFilesJson: "[]",
                previewEntriesJson: JSON.stringify([{ id: "orders", label: "Orders" }, { id: "customers", label: "Customers" }]),
              },
            },
          });
        }
        if (member === "sourceFiles") {
          return Response.json({
            status: "ready",
            value: [
              {
                primaryKey: "application.json",
                label: "application.json",
                fields: { path: "application.json", size: 120, isText: true, language: "json" },
              },
            ],
          });
        }
        if (member === "sourceFile") {
          return Response.json({
            status: "ready",
            value: {
              primaryKey: "application.json",
              label: "application.json",
              fields: {
                path: "application.json",
                content: '{"id":"app-orders"}',
                language: "json",
                isText: true,
                nonTextNotice: "",
              },
            },
          });
        }
        if (member === "sourceDiff") {
          return Response.json({
            status: "ready",
            value: {
              className: APPLICATION,
              primaryKey: "app-orders",
              label: "Diff",
              fields: {
                content: "diff --git a/application.json b/application.json\n--- a/application.json\n+++ b/application.json\n@@ -1 +1 @@\n-old\n+new",
              },
            },
          });
        }
        if (member === "sourceCommits") {
          return Response.json({
            status: "ready",
            value: {
              rows: [
                {
                  className: APPLICATION,
                  primaryKey: "abc1234567890",
                  label: "Initial scaffold",
                  fields: {
                    id: "abc1234567890",
                    shortId: "abc1234",
                    message: "Initial scaffold",
                    createdAt: "2026-11-25T10:00:00Z",
                    isHead: true,
                  },
                },
              ],
              hasMore: false,
              total: 1,
            },
          });
        }
        if (member === "publishForm") {
          expect(body.inputs?.appId).toBe("app-orders");
          return Response.json({
            status: "ready",
            value: {
              fields: [
                { path: "/appId", label: "appId", required: true, readOnly: true, valueSchema: { type: "string" }, control: { kind: "hidden" } },
                { path: "/name", label: "Application name", required: true, readOnly: false, valueSchema: { type: "string" }, control: { kind: "text" } },
                { path: "/commit", label: "Commit to publish", required: true, readOnly: false, valueSchema: { type: "string" }, control: { kind: "select", options: [{ value: WORKSPACE_COMMIT, label: "aaaaaaa · Initial scaffold", description: null, disabled: false, disabledReason: null }] } },
              ],
              values: { appId: "app-orders", name: "Orders Portal", commit: WORKSPACE_COMMIT },
              errors: [],
              save: { operation: APPLICATION_PUBLISH_BUILDER_SOURCE, method: "POST", path: "/api/app-builder/projects/app-orders/publish", bodySchema: {} },
            },
          });
        }
        if (member === "releases") {
          return Response.json({ status: "ready", value: [] });
        }
        return Response.json({ status: "empty" });
      }
      return nothingAt(request);
    });

    useApplicationCatalog().applications.value = [
      {
        id: APP_ID,
        kind: "product",
        names: { en: "App builder" },
        descriptions: {},
        icon: "builder",
        rail: "apps",
        category: "build",
        sort: 0,
        entry: { path: ENTRY_PATH, renderer: "panels" },
        scheduleAdapter: null,
        releaseId: null,
        panelUses: [use],
      },
    ];

    await router.push(panelAddress(use.path, {}, appBuilderPanel.manifest));
    const Host = defineComponent({
      setup() {
        return () => h(PanelApplicationRoute, { applicationId: APP_ID, objectRefresh: objectRefresh.value });
      },
    });

    const mounted = mountPlatformPage(() => h(Host), router);
    await waitFor(() => mounted.element.querySelector(".ab-rail") !== null, "app-builder rail rendered");
    await waitFor(
      () => {
        const chatCol = mounted.element.querySelector(".ab-chat-col");
        return chatCol !== null && chatCol.querySelector("textarea") !== null;
      },
      "embedded AgentChat resolved app-builder preset and rendered composer",
    );

    // An app with previewable entries opens the right workspace on the preview by default.
    await waitFor(() => mounted.element.querySelector(".ab-pane") !== null, "pane opened by default for a previewable app");
    expect(mounted.element.querySelector(".ab-preview-tab")).not.toBeNull();
    await waitFor(
      () => previewRequests.some((url) => url.includes("/api/product-panels/preview/app/app-orders")),
      "AppPreview queried preview descriptor for app-orders",
    );
    await waitFor(
      () => mounted.element.querySelector(".platform-app-menu") !== null
        && (mounted.element.querySelector(".ab-preview-stage")?.textContent ?? "").includes("Orders working tree"),
      "preview renders the application frame and working-tree entry",
    );
    const menuText = mounted.element.querySelector(".platform-app-menu")?.textContent ?? "";
    expect(menuText).toContain("Orders Portal");
    expect(menuText).toContain("Orders");
    expect(menuText).toContain("Customers");
    expect(menuText).not.toContain("Hidden detail");
    const outerPathBeforeMenuNavigation = router.currentRoute.value.fullPath;
    const customersRow = Array.from(mounted.element.querySelectorAll<HTMLButtonElement>(".platform-app-menu .page-row"))
      .find(row => (row.textContent ?? "").includes("Customers"));
    expect(customersRow).toBeDefined();
    customersRow!.click();
    await waitFor(
      () => (mounted.element.querySelector(".ab-preview-stage")?.textContent ?? "").includes("Customers working tree"),
      "menu switches the preview to the customers working-tree entry",
    );
    await waitFor(
      () => previewRequests.some((url) => url.includes("entryId=customers") || new URLSearchParams(url.split("?")[1] ?? "").get("entryId") === "customers"),
      "switching entries reads the customers candidate definition",
    );
    expect(router.currentRoute.value.fullPath).toBe(outerPathBeforeMenuNavigation);
    const initialReopenBtn = mounted.element.querySelector<HTMLButtonElement>(".ab-chat-col > .ab-reopen-pane");
    expect(initialReopenBtn).toBeNull();
    expect(mounted.element.querySelector(".ab-composer-context")).not.toBeNull();
    expect(mounted.element.querySelector(".ab-chat-col")?.textContent ?? "").not.toContain("This agent is not available");

    // Left rail renders a Codex-style project tree: no search bar, no leading expand column, active app auto-expanded.
    expect(mounted.element.querySelector(".ab-rail .sdk-object-list-search")).toBeNull();
    expect(mounted.element.querySelector(".ab-rail-projects .sdk-object-list-row-expand")).toBeNull();
    await waitFor(
      () => {
        const sessions = mounted.element.querySelector(".ab-rail-sessions");
        return sessions !== null && (sessions.textContent ?? "").includes("Build orders list");
      },
      "active app auto-expanded and rendered nested session",
    );
    expect(mounted.element.querySelector(".ab-rail-sessions .sdk-object-list-load-more")).not.toBeNull();

    const runningDot = () => mounted.element.querySelector('.ab-rail-sessions [data-tooltip="Session is running"]');
    const changedSession = { objectType: AGENT_SESSION, primaryKey: SESSION_ID };
    expect(runningDot()).toBeNull();
    sessionRunning = true;
    objectRefresh.value = {
      seq: 1,
      target: changedSession,
      affected: { objectTypes: [AGENT_SESSION], objects: [changedSession] },
    };
    await waitFor(() => runningDot() !== null, "session run change rereads the mounted project list");

    // Expanding a second app keeps the first expanded (multiple expand) and selects the newly expanded app.
    const projectButtons = Array.from(
      mounted.element.querySelectorAll<HTMLButtonElement>(
        ".ab-rail-projects > .sdk-object-list > .sdk-object-list-items > .sdk-object-list-row > .sdk-object-list-row-main > .sdk-object-list-item-btn",
      ),
    );
    expect(projectButtons.length).toBe(2);
    projectButtons[1]!.click();
    await waitFor(
      () =>
        mounted.element.querySelectorAll(
          '.ab-rail-projects > .sdk-object-list > .sdk-object-list-items > .sdk-object-list-row[data-expanded="true"]',
        ).length === 2,
      "multiple applications stay expanded simultaneously",
    );
    // Clicking a session under Orders Portal switches back to Orders Portal.
    const orderSessionBtn = Array.from(
      mounted.element.querySelectorAll<HTMLButtonElement>(".ab-rail-sessions .sdk-object-list-item-btn"),
    ).find((btn) => (btn.textContent ?? "").includes("Build orders list"));
    expect(orderSessionBtn).toBeDefined();
    orderSessionBtn!.click();

    // The workspace is already open by default for this previewable app.
    await waitFor(
      () => (mounted.element.querySelector(".ab-composer-context")?.textContent ?? "").includes("app-preview/app-orders"),
      "carried page chip follows the previewed application page",
    );
    await waitFor(
      () => (mounted.element.textContent ?? "").includes("Built the orders list"),
      "the finished reply is rendered",
    );
    const chatRequests = sent.filter(({ path }) => path === "/api/assistant/agents" || path.startsWith("/api/assistant/sessions"));
    expect(chatRequests.map(({ method, path }) => ({ method, path }))).toEqual([{ method: "GET", path: feedbackPath }]);

    // Switch right pane tabs to Files, Changes, and History, waiting for each tab's data read to settle.
    const tabs = Array.from(mounted.element.querySelectorAll<HTMLButtonElement>(".ab-tab"));
    expect(tabs.length).toBe(4);
    tabs[1]!.click();
    await waitFor(
      () => {
        const filesTab = mounted.element.querySelector(".ab-files-tab");
        return filesTab !== null && (filesTab.textContent ?? "").includes("application.json");
      },
      "Files tab rendered sourceFiles tree",
    );
    tabs[2]!.click();
    await waitFor(
      () => {
        const changesTab = mounted.element.querySelector(".ab-changes-tab");
        return changesTab !== null && (changesTab.textContent ?? "").includes("application.json");
      },
      "Changes tab rendered sourceDiff content",
    );
    tabs[3]!.click();
    await waitFor(
      () => {
        const historyTab = mounted.element.querySelector(".ab-history-tab");
        return historyTab !== null && (historyTab.textContent ?? "").includes("Initial scaffold");
      },
      "History tab rendered sourceCommits row",
    );

    // Close pane and restore via the top-right reopen button.
    const fullBtn = mounted.element.querySelector<HTMLButtonElement>(".ab-tool-btn[aria-label]");
    expect(fullBtn).not.toBeNull();
    const closeBtn = Array.from(mounted.element.querySelectorAll<HTMLButtonElement>(".ab-tool-btn")).at(-1)!;
    closeBtn.click();
    await waitFor(() => mounted.element.querySelector(".ab-pane") === null, "pane closed");
    const personalWrites = () => sent.filter(({ method, path }) => method === "PUT" && path === "/api/product-panels/personal-state");
    await waitFor(() => personalWrites().length === 1, "closing the workspace saves the reader's choice for this app");
    expect(personalWrites()[0]!.body).toMatchObject({ values: { workspaceClosedApps: ["app-orders"] } });
    await waitFor(() => mounted.element.querySelector(".ab-chat-col > .ab-reopen-pane") !== null, "top-right reopen button rendered");
    const reopenBtn = mounted.element.querySelector<HTMLButtonElement>(".ab-chat-col > .ab-reopen-pane")!;
    reopenBtn.click();
    await waitFor(() => mounted.element.querySelector(".ab-pane") !== null, "pane re-expanded");
    await waitFor(() => personalWrites().length === 2, "reopening the workspace clears the reader's closed mark for this app");
    expect(personalWrites()[1]!.body).toMatchObject({ values: { workspaceClosedApps: [] } });

    // Open Publish Drawer and verify live-definition drift banner and enabled Publish submit button appear.
    const publishBtn = Array.from(mounted.element.querySelectorAll<HTMLButtonElement>(".ab-pane-tools button"))
      .find((btn) => (btn.textContent ?? "").includes("Publish"));
    expect(publishBtn).toBeDefined();
    publishBtn!.click();
    await waitFor(
      () => (document.body.textContent ?? "").includes("Orders Panel"),
      "Publish drawer renders drift item",
    );
    await waitFor(
      () => {
        const submitBtn = document.body.querySelector<HTMLButtonElement>(".sdk-owner-form-actions button.el-button--primary");
        return submitBtn !== null && (submitBtn.textContent ?? "").trim() === "Publish" && !submitBtn.disabled;
      },
      "Publish drawer create form renders enabled Publish button by default",
    );

    // The publish drawer is part of the right workspace pane: it never reaches left over the conversation column.
    const chatColumn = mounted.element.querySelector<HTMLElement>(".ab-chat-col");
    const workspacePane = mounted.element.querySelector<HTMLElement>(".ab-pane");
    const publishDrawer = document.body.querySelector<HTMLElement>(".el-drawer");
    expect(chatColumn).not.toBeNull();
    expect(workspacePane).not.toBeNull();
    expect(publishDrawer).not.toBeNull();
    expect(workspacePane!.contains(publishDrawer!)).toBe(true);
    expect(chatColumn!.contains(publishDrawer!)).toBe(false);
    expect(publishDrawer!.parentElement?.classList.contains("ab-publish-drawer-overlay")).toBe(true);
    expect(html).toContain("position: absolute !important");
    expect(publishDrawer!.style.width).toBe("460px");
    for (const viewportWidth of [1280, 1440, 1512]) {
      const railWidth = 260;
      const mainWidth = viewportWidth - railWidth;
      const chatWidth = mainWidth * (1 / 2.25);
      const paneWidth = mainWidth * (1.25 / 2.25);
      const drawerWidth = Math.min(460, paneWidth);
      const chatRight = railWidth + chatWidth;
      const drawerLeft = viewportWidth - drawerWidth;
      expect(drawerLeft).toBeGreaterThanOrEqual(chatRight);
    }

    // The pending question stays clickable and focusable beside the drawer; choosing an answer focuses
    // the card's native submit button, so Enter submits through the form without moving focus into the drawer.
    await waitFor(
      () => chatColumn!.querySelector(".questions-submit") !== null,
      "pending question card rendered beside the publish drawer",
    );
    const questionSubmit = chatColumn!.querySelector<HTMLButtonElement>(".questions-submit")!;
    const firstChoice = chatColumn!.querySelector<HTMLButtonElement>("button.question-option")!;
    expect(questionSubmit.type).toBe("submit");
    firstChoice.dispatchEvent(new MouseEvent("mousedown", { bubbles: true }));
    firstChoice.click();
    await waitFor(
      () => document.activeElement === questionSubmit && !questionSubmit.disabled,
      "choosing a pending answer enables and focuses its submit button",
    );
    expect(publishDrawer!.contains(document.activeElement)).toBe(false);

    // Closing again is remembered when the same app is entered again from its bare address.
    document.querySelector<HTMLButtonElement>(".el-drawer__close-btn")?.click();
    await new Promise((resolve) => setTimeout(resolve, 0));
    const personalReadsBeforeRemount = sent.filter(({ method, path }) =>
      method === "POST" && path === "/api/product-panels/personal-state/read",
    ).length;
    const previewRequestsBeforeRemount = previewRequests.length;
    Array.from(mounted.element.querySelectorAll<HTMLButtonElement>(".ab-tool-btn")).at(-1)!.click();
    await waitFor(() => personalWrites().length === 3, "closing the workspace again saves the closed mark again");
    expect(personalWrites()[2]!.body).toMatchObject({ values: { workspaceClosedApps: ["app-orders"] } });
    mounted.app.unmount();
    mounted.element.remove();
    await router.push(use.path);
    const remounted = mountPlatformPage(() => h(Host), router);
    await waitFor(() => remounted.element.querySelector(".ab-rail") !== null, "app-builder rail rendered again");
    await waitFor(
      () => sent.filter(({ method, path }) =>
        method === "POST" && path === "/api/product-panels/personal-state/read",
      ).length > personalReadsBeforeRemount,
      "saved workspace choice read after returning to the same app",
    );
    await new Promise((resolve) => setTimeout(resolve, 150));
    expect(remounted.element.querySelector(".ab-pane")).toBeNull();
    expect(previewRequests.length).toBe(previewRequestsBeforeRemount);
    remounted.app.unmount();

    // Assert zero Vue undefined-property warnings occurred.
    expect(vueWarnings.filter((w) => w.includes("was accessed during render"))).toEqual([]);
  });

  it("reconciles a stale ?app= query to the first available project once projects load", async () => {
    const previewRequests: string[] = [];
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: use.path, component: { template: "<div />" } }],
    });

    installPlatform((request: Sent) => {
      const { path } = request;
      if (path === `/api/data-query/platform/applications/${APP_ID}/panel-uses`) {
        return Response.json({
          data: { applicationId: APP_ID, entry: { path: ENTRY_PATH, renderer: "panels" }, panelUses: [use] },
        });
      }
      if (path === `/api/product-panels/${appBuilderPanel.id}`) return panelAnswer(appBuilderPanel, request);
      if (path === `/api/product-panels/${appBuilderPanel.id}/snapshot`) {
        return panelSnapshot(appBuilderPanel, Object.fromEntries(projections), request);
      }
      if (path.startsWith("/api/product-projections/")) {
        return Response.json({ projection: projections.get(path.split("/").at(-1)!) });
      }
      if (path.startsWith("/api/product-panels/preview/app/")) {
        previewRequests.push(path);
        return Response.json({
          kind: "empty", appId: path.split("/").at(-1), materialized: true, workspaceId: "workspace-orders",
          entries: [], activeEntryId: null, previewContext: { kind: "preview" },
        });
      }
      if (path === "/api/product-panels/read") {
        const body = request.body as ProductPanelReadRequest;
        const member = body.memberPath[0]?.member;
        if ("operations" in body) return Response.json({ status: "ready", value: {} });
        if (member === "chat") return readBuilderChat(request) ?? nothingAt(request);
        if (member === "projects") {
          return Response.json({
            status: "ready",
            value: [
              {
                className: APPLICATION,
                primaryKey: "app-orders",
                label: "Orders Portal",
                fields: { icon: "package", statusTag: "Draft", published: false },
              },
            ],
          });
        }
        if (member === "project") {
          const targetKey = (body.inputs?.target as { primaryKey?: string } | undefined)?.primaryKey;
          if (targetKey !== "app-orders") {
            return Response.json({ status: "error", error: { code: "PANEL_READ_FAILED", message: "Application not found" } });
          }
          return Response.json({
            status: "ready",
            value: {
              className: APPLICATION,
              primaryKey: "app-orders",
              label: "Orders Portal",
              fields: { shortHeadCommit: "abc1234", busyLabel: "Idle" },
              outputs: {
                appId: "app-orders",
                name: "Orders Portal",
                icon: "package",
                published: false,
                openPath: "",
                managePath: "",
                headCommit: "abc1234567890",
                busy: false,
                activeRunCount: 0,
                hasDrift: false,
                driftCount: 0,
                driftItemsJson: "[]",
                hasConflicts: false,
                conflictCount: 0,
                conflictFilesJson: "[]",
                previewEntriesJson: "[]",
              },
            },
          });
        }
        if (member === "sessions") {
          return Response.json({ status: "ready", value: { rows: [], hasMore: false } });
        }
        if (member === "releases" || member === "sourceFiles") {
          return Response.json({ status: "ready", value: [] });
        }
        return Response.json({ status: "ready", value: { primaryKey: "app-orders", label: "Orders Portal", fields: {} } });
      }
      return nothingAt(request);
    });

    const catalog = useApplicationCatalog();
    catalog.applications.value = [
      {
        id: APP_ID,
        kind: "product",
        names: { en: "App builder" },
        descriptions: {},
        icon: "builder",
        rail: "apps",
        category: "build",
        sort: 0,
        entry: { path: ENTRY_PATH, renderer: "panels" },
        scheduleAdapter: null,
        releaseId: null,
        panelUses: [use],
      },
    ];

    await router.push(
      panelAddress(
        use.path,
        { app: { className: APPLICATION, primaryKey: "app-deleted-stale" }, pane: "side" },
        appBuilderPanel.manifest,
      ),
    );
    const Host = defineComponent({
      setup() {
        return () => h(PanelApplicationRoute, { applicationId: APP_ID });
      },
    });
    const mounted = mountPlatformPage(() => h(Host), router);
    await waitFor(
      () => (mounted.element.textContent ?? "").includes("Orders Portal"),
      "stale app state reconciled to first available project app-orders",
    );
    // The rail lists Orders Portal either way; the link itself must move to it.
    await waitFor(() => {
      const path = router.currentRoute.value.fullPath;
      return path.includes("app-orders") && !path.includes("app-deleted-stale");
    }, "the stale link replaced by the first listed application");
  });

  it("uploads static assets from the Files tab into assets/, refreshes the file tree, and refuses unsupported or oversized files", async () => {
    const uploadedId = "9a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d";
    let sourceFiles = [
      { primaryKey: "application.json", label: "application.json", fields: { path: "application.json", size: 120, isText: true, language: "json" } },
    ];
    let uploadStageRequests = 0;
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{ path: use.path, component: { template: "<div />" } }],
    });
    const preparations = new Map<string, { operationId: string; call: { target?: unknown; input?: Record<string, unknown> } }>();

    installPlatform((request: Sent) => {
      const { path } = request;
      if (path === `/api/data-query/platform/applications/${APP_ID}/panel-uses`) {
        return Response.json({
          data: { applicationId: APP_ID, entry: { path: ENTRY_PATH, renderer: "panels" }, panelUses: [use] },
        });
      }
      if (path === `/api/product-panels/${appBuilderPanel.id}`) return panelAnswer(appBuilderPanel, request);
      if (path === `/api/product-panels/${appBuilderPanel.id}/snapshot`) {
        return panelSnapshot(appBuilderPanel, Object.fromEntries(projections), request);
      }
      if (path.startsWith("/api/product-projections/")) {
        return Response.json({ projection: projections.get(path.split("/").at(-1)!) });
      }
      if (request.method === "POST" && path === "/api/panel-operations/uploads") {
        uploadStageRequests += 1;
        return Response.json({ uploadId: uploadedId, name: "hero.png", size: 12, mime: "image/png" });
      }
      if (request.method === "POST" && path === "/api/panel-operations/intents") {
        const body = request.body as { operationId: string; call: { target?: unknown; input?: Record<string, unknown> } };
        const intentId = randomUUID();
        preparations.set(intentId, body);
        return Response.json({ intentId, operationId: body.operationId, label: body.operationId, confirmation: { kind: "none" } });
      }
      if (request.method === "GET" && path.startsWith("/api/panel-operation-intents/")) {
        const intentId = path.split("/").at(-1)!;
        const preparation = preparations.get(intentId);
        if (!preparation) return nothingAt(request);
        return Response.json({
          intentId,
          operationId: preparation.operationId,
          label: preparation.operationId,
          confirmation: { kind: "none" },
        });
      }
      if (request.method === "POST" && path.startsWith("/api/panel-operations/intents/") && path.endsWith("/dispatch")) {
        const intentId = path.split("/").at(-2)!;
        const preparation = preparations.get(intentId);
        if (!preparation) return nothingAt(request);
        if (preparation.operationId === "uploadAsset.uploadBuilderAsset") {
          sourceFiles = [
            ...sourceFiles,
            { primaryKey: "assets/hero.png", label: "hero.png", fields: { path: "assets/hero.png", size: 12, isText: false, language: "" } },
          ];
          return Response.json({
            kind: "dispatched",
            intentId,
            outcome: {
              kind: "success",
              message: "Uploaded “assets/hero.png”.",
              data: { path: "assets/hero.png", commit: WORKSPACE_COMMIT, size: 12, mime: "image/png" },
              affected: { objects: [{ objectType: APPLICATION, primaryKey: "app-orders" }], objectTypes: [APPLICATION] },
            },
          });
        }
        return Response.json({ kind: "dispatched", intentId, outcome: { kind: "success", data: {}, affected: { objects: [], objectTypes: [] } } });
      }
      if (path === "/api/product-panels/read") {
        const body = request.body as ProductPanelReadRequest;
        const member = body.memberPath[0]?.member;
        if ("operations" in body) {
          if (member === "uploadAsset") {
            return Response.json({
              status: "ready",
              value: {
                uploadBuilderAsset: {
                  handlerRef: APPLICATION_UPLOAD_BUILDER_ASSET,
                  kind: "action",
                  effect: "write",
                  batch: false,
                  label: "Upload static asset",
                  target: { source: "input", input: "app" },
                  inputSchema: { type: "object", properties: { file: { type: "object" } }, required: ["file"] },
                  resultSchema: { type: "object" },
                  uploads: [{ input: "/file", accept: [...APPLICATION_ASSET_UPLOAD_ACCEPT], maxBytes: APPLICATION_ASSET_MAX_FILE_BYTES }],
                },
              },
            });
          }
          return Response.json({ status: "ready", value: {} });
        }
        if (member === "chat") return readBuilderChat(request) ?? nothingAt(request);
        if (member === "projects") {
          return Response.json({
            status: "ready",
            value: [{ className: APPLICATION, primaryKey: "app-orders", label: "Orders Portal", fields: { icon: "package", statusTag: "Draft", published: false } }],
          });
        }
        if (member === "project") {
          return Response.json({
            status: "ready",
            value: {
              className: APPLICATION,
              primaryKey: "app-orders",
              label: "Orders Portal",
              fields: { shortHeadCommit: "abc1234", busyLabel: "Idle" },
              outputs: { appId: "app-orders", name: "Orders Portal", icon: "package", published: false, headCommit: WORKSPACE_COMMIT, busy: false, activeRunCount: 0, otherActiveRunCount: 0, previewEntriesJson: "[]" },
            },
          });
        }
        if (member === "sessions") return Response.json({ status: "ready", value: { rows: [], hasMore: false } });
        if (member === "sourceFiles") return Response.json({ status: "ready", value: sourceFiles });
        if (member === "sourceFile") {
          const requestedPath = String(body.inputs?.path ?? "application.json");
          const isPng = requestedPath.endsWith(".png");
          return Response.json({
            status: "ready",
            value: {
              primaryKey: requestedPath,
              label: requestedPath,
              fields: { path: requestedPath, content: isPng ? "" : "{}", binary: isPng, isText: !isPng },
            },
          });
        }
        return Response.json({ status: "ready", value: [] });
      }
      return nothingAt(request);
    }, router);

    useApplicationCatalog().applications.value = [{
      id: APP_ID, kind: "product", names: { en: "App builder" }, descriptions: {}, icon: "builder",
      rail: "apps", category: "build", sort: 0, entry: { path: ENTRY_PATH, renderer: "panels" },
      scheduleAdapter: null, releaseId: null, panelUses: [use],
    }];

    await router.push(panelAddress(
      use.path,
      { app: { className: APPLICATION, primaryKey: "app-orders" }, tab: "files", pane: "side" },
      appBuilderPanel.manifest,
    ));
    const mounted = mountPlatformPage(() => h(PanelApplicationRoute, { applicationId: APP_ID }), router);

    const uploadBar = () => mounted.element.querySelector(".ab-files-bar");
    await waitFor(
      () => uploadBar()?.querySelector<HTMLButtonElement>(".sdk-file-upload-trigger")?.disabled === false,
      "Files tab static asset upload control ready",
    );

    const fileInput = uploadBar()!.querySelector<HTMLInputElement>('input[type="file"]')!;
    expect(fileInput.getAttribute("accept")).toBe(".png,.jpg,.jpeg,.webp,.gif,.webm");

    // Unsupported type (.svg) is refused locally without staging.
    const svg = new File(["<svg/>"], "vector.svg", { type: "image/svg+xml" });
    Object.defineProperty(fileInput, "files", { value: [svg], configurable: true });
    fileInput.dispatchEvent(new Event("change"));
    await waitFor(
      () => (uploadBar()!.querySelector(".sdk-file-upload-error")?.textContent ?? "").includes(".png,.jpg,.jpeg,.webp,.gif,.webm"),
      "unsupported extension refused locally",
    );
    expect(uploadStageRequests).toBe(0);

    // Oversized file (> 8 MiB) is refused locally without staging.
    const huge = new File(["x"], "huge.png", { type: "image/png" });
    Object.defineProperty(huge, "size", { value: APPLICATION_ASSET_MAX_FILE_BYTES + 1 });
    Object.defineProperty(fileInput, "files", { value: [huge], configurable: true });
    fileInput.dispatchEvent(new Event("change"));
    await waitFor(
      () => (uploadBar()!.querySelector(".sdk-file-upload-error")?.textContent ?? "").includes("8 MB"),
      "oversized file refused locally",
    );
    expect(uploadStageRequests).toBe(0);

    // Valid PNG uploads, refreshes sourceFiles tree, and shows assets/hero.png immediately.
    const png = new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x01, 0x02, 0x03, 0x04])], "hero.png", { type: "image/png" });
    Object.defineProperty(fileInput, "files", { value: [png], configurable: true });
    fileInput.dispatchEvent(new Event("change"));
    await waitFor(
      () => (mounted.element.querySelector(".ab-files-tree")?.textContent ?? "").includes("hero.png"),
      "uploaded assets/hero.png visible in Files tree immediately",
    );
    expect(uploadStageRequests).toBe(1);
    expect(router.currentRoute.value.query.file).toBe("assets/hero.png");
    await waitFor(
      () => mounted.element.querySelector(".sdk-object-text-reader-binary") !== null,
      "binary file reader notice shown for uploaded PNG",
    );
  });
});

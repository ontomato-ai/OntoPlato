import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { builtinPanelDir } from "@ontomato/builtin-panels";
import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { h } from "vue";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import ElementPlus from "element-plus";
import { appsSdkComponentCatalogEntrySchema } from "@ontomato/contracts/apps-sdk";
import { expandPanelAuthoringMember } from "@ontomato/contracts/panel-authoring-expansion";
import { panelAuthoringManifestSchema } from "@ontomato/contracts/panel-authoring";
import { AGENT_DEFINITION, AGENT_SESSION } from "@ontomato/contracts/platform-object-identifiers";
import {
  APPLICATION_ASSET_MAX_FILE_BYTES,
  APPLICATION_ASSET_UPLOAD_ACCEPT,
} from "@ontomato/contracts/application-assets";
import {
  APPLICATION,
  APPLICATION_CREATE_DRAFT,
  APPLICATION_DELETE_DRAFT,
  APPLICATION_EXPORT_PACKAGE,
  APPLICATION_IMPORT_PACKAGE,
  APPLICATION_PUBLISH_BUILDER_SOURCE,
  APPLICATION_RESTORE_SOURCE_COMMIT,
  APPLICATION_ROLLBACK_BUILDER_RELEASE,
  APPLICATION_SYNC_BUILDER_SOURCE,
  APPLICATION_UPDATE_BUILDER_META,
  APPLICATION_UPLOAD_BUILDER_ASSET,
  platformObjectTypes,
} from "@ontomato/contracts/platform-object-types";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import { PanelHost } from "@ontomato/panel-runtime";
import {
  builtinProductProjectionInputSchema,
  productPanelResponseSchema,
  type ApplicationOpenResponse,
  type ApplicationPanelUse,
} from "@ontomato/contracts/product-panels";
import type { PresentationFrame } from "@ontomato/contracts/agent-presentation";
import { workbenchI18n } from "@ontomato/platform-core/i18n";
import { components } from "../../../apps-sdk/src/catalogue";
import { noticeStreamDouble } from "../features/workbench/__tests__/host-double";
import ApplicationFrameHost from "../ApplicationFrameHost.vue";
import PanelApplicationRoute from "../pages/PanelApplicationRoute.vue";
import { APPLICATION_ENTRY_PATH, applicationEntryPageContext, installPlatform, nothingAt, panelSnapshot } from "./panel-frame";

const shared = vi.hoisted(() => ({ stream: null as unknown as ReturnType<typeof noticeStreamDouble> }));
vi.mock("@ontomato/platform-core/assistant-host", async (original) => {
  const { assistantHostDouble } = await import("../features/workbench/__tests__/host-double");
  return {
    ...await original<object>(),
    createAssistantClient: () => assistantHostDouble({ sessionRuns: shared.stream.port }),
    createAssistantFeedback: () => undefined,
    createPanelOperationSettings: () => undefined,
  };
});

const date = new Date(0).toISOString();
const metadata = { domainId: null, ownerId: null, editable: false, revision: 1, createdAt: date, updatedAt: date };
const appBuilderDir = builtinPanelDir("app-builder");
const readBuilderFile = (file: string) => readFileSync(join(appBuilderDir, file), "utf8");
const registeredBuilder = JSON.parse(readBuilderFile("registration.json")).panels[0];
const authoredBuilder = JSON.parse(readBuilderFile("panel.json"));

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

const catalogue = components.map((component) =>
  appsSdkComponentCatalogEntrySchema.parse({
    ...component,
    ports: { props: [], events: [], slots: [] },
  }),
);
const { members: authoringMembers, ...builderManifest } = panelAuthoringManifestSchema.parse(authoredBuilder.manifest);
const builderProjections = new Map<string, Record<string, unknown>>(
  (JSON.parse(readBuilderFile("projections.json")) as { id: string; input: Record<string, unknown> }[])
    .map(({ id, input }) => [id, builtinProductProjectionInputSchema.parse(input)]),
);
const expandedBuilderMembers = Object.fromEntries(
  Object.entries(authoringMembers).map(([name, definition]) => {
    if (!("component" in definition)) return [name, definition];
    const { projection, placement } = expandPanelAuthoringMember(name, definition, {
      state: builderManifest.state,
      typeTable: {
        objectTypes: {
          [APPLICATION]: applicationTypeEntry,
          [AGENT_SESSION]: platformTypeTableEntrySchema.parse({ ...platformObjectTypes[AGENT_SESSION], operations: [] }),
          [AGENT_DEFINITION]: platformTypeTableEntrySchema.parse({ ...platformObjectTypes[AGENT_DEFINITION], operations: [] }),
        },
      },
      components: catalogue,
    });
    builderProjections.set(definition.id!, { ...projection, name, description: name, visibility: "platform" });
    return [name, { ...placement, target: { projectionId: definition.id! } }];
  }),
);

const builderContent = productPanelResponseSchema.parse({
  panel: {
    ...registeredBuilder.input,
    ...authoredBuilder,
    manifest: { ...builderManifest, members: expandedBuilderMembers },
    ...metadata,
    id: registeredBuilder.id,
    visibility: "platform",
    content: { ...authoredBuilder.content, html: readBuilderFile("panel.html"), module: readBuilderFile("panel.mjs") },
  },
  projections: Object.fromEntries(
    [...builderProjections].map(([id, input]) => [id, { status: "ready", projection: { ...input, ...metadata, id } }]),
  ),
});

const app = "example-app";
const builderUse: ApplicationPanelUse = {
  id: "app-builder",
  pageKey: "app-builder",
  path: "/app-builder",
  names: { en: "App builder" },
  panelId: registeredBuilder.id,
  pageComposer: "none",
};
const builderOpened: ApplicationOpenResponse = {
  applicationId: "app-builder",
  use: builderUse,
  content: builderContent,
  frame: null,
  allowStandalone: false,
  menu: { names: builderUse.names, singleEntry: true, groups: [], panelUses: [builderUse] },
  pageSkillContext: applicationEntryPageContext("app-builder", builderUse),
};
const builderProjectionsMap = builderContent.projections ?? {};
const builderRevisions = Object.fromEntries(Object.keys(builderProjectionsMap).map((id) => [id, { revision: 1 }]));
const ready = (value: unknown) => Response.json({ status: "ready", value });
const base = `/app-builder?app=${app}`;

const disposal: (() => void)[] = [];
afterEach(() => {
  while (disposal.length) disposal.pop()!();
  vi.restoreAllMocks();
});

async function setupAppBuilder(options?: {
  initialHistory?: (sessionId: string, agentId: string) => Record<string, unknown>;
  locale?: "zh-CN" | "en";
}) {
  const A = randomUUID();
  const B = randomUUID();
  const agent = randomUUID();
  const run = randomUUID();
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
  shared.stream = noticeStreamDouble();
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: "/app-builder", component: PanelApplicationRoute, props: { applicationId: "app-builder" } }],
  });
  router.beforeEach((to) => { to.meta.openedPanelEntry = builderOpened; });
  const sent: Array<{ sessionId: string; message: string }> = [];
  const intents = new Map<string, any>();
  let created = false;
  const rows = () => (created ? [A, B] : [A]).map((primaryKey) => ({
    className: AGENT_SESSION, primaryKey, label: primaryKey === A ? "Earlier" : "New", fields: {},
  }));
  const defaultHistory = (sessionId: string) => ({
    session: { id: sessionId, agentId: agent, applicationId: "app-builder", title: "Conversation", origin: "user", createdAt: date, updatedAt: date, latestRun: null },
    messages: [], runs: [], pendingQuestions: [], latestRun: null, replyPosition: null,
    page: { olderCursor: null, nextCursor: null, throughCursor: `${sessionId}:0`, messageSeq: 0 },
  });

  installPlatform((request) => {
    if (request.path === APPLICATION_ENTRY_PATH) return Response.json(builderOpened);
    if (request.path === `/api/product-panels/${registeredBuilder.id}/snapshot`) return panelSnapshot(builderContent.panel, builderRevisions, request);
    if (request.path.startsWith("/api/product-projections/")) {
      const projection = builderProjectionsMap[request.path.split("/").at(-1)!];
      if (projection?.status === "ready") return Response.json({ projection: projection.projection });
    }
    if (request.path === "/api/product-panels/read") {
      const body = request.body as Record<string, any>;
      if (body.operations) {
        if (body.memberPath?.[0]?.member !== "chat") return ready({});
        const projection = builderProjectionsMap["builtin-product-app-builder-chat"];
        if (projection?.status !== "ready") throw new Error("Chat projection unavailable");
        return ready(Object.fromEntries(Object.entries(projection.projection.operations ?? {}).map(([name, binding]) => [name, {
          kind: "action", effect: "write", batch: false, label: name, handlerRef: binding.operation.id,
          target: { source: "input", input: binding.target && "input" in binding.target ? binding.target.input : "" },
          inputSchema: { type: "object" }, resultSchema: { type: "object" },
        }])));
      }
      const { dataName, memberPath, inputs } = body;
      const slot = body.member ?? body.slot ?? memberPath?.[0]?.member;
      if (dataName === "candidates") {
        return ready([{ className: AGENT_DEFINITION, primaryKey: agent, label: "Builder", fields: {}, outputs: { kind: "app-builder", attachmentFiles: true, attachmentImages: true } }]);
      }
      if (dataName === "rows") {
        if (slot === "sessions") return ready({ rows: rows() });
        return ready([{ className: APPLICATION, primaryKey: app, label: "Example", fields: {} }]);
      }
      if (dataName === "record") return ready({ className: APPLICATION, primaryKey: app, label: "Example", fields: {}, outputs: {} });
      const sessionId = inputs?.sessionTarget?.primaryKey;
      if (dataName === "taskSnapshot") return ready({ sessionId, tasks: [], queuedRuns: [], preparationFailures: [] });
      if (dataName === "history") return ready(options?.initialHistory ? options.initialHistory(sessionId, agent) : defaultHistory(sessionId));
    }
    if (request.path === "/api/product-panels/live-reads") {
      return new Response(new ReadableStream({}), { headers: { "content-type": "text/event-stream" } });
    }
    if (request.path === "/api/panel-operations/intents") {
      const intent = request.body as any;
      const intentId = randomUUID();
      intents.set(intentId, intent);
      return Response.json({ intentId, operationId: intent.operationId, label: intent.operationId, confirmation: { kind: "none" } });
    }
    const dispatch = request.path.match(/^\/api\/panel-operations\/intents\/([^/]+)\/dispatch$/);
    const preparation = request.path.match(/^\/api\/panel-operation-intents\/([^/]+)$/);
    const key = dispatch?.[1] ?? preparation?.[1];
    const intent = key && intents.get(key);
    if (intent) {
      if (!dispatch) return Response.json({ intentId: key, operationId: intent.operationId, label: intent.operationId, confirmation: { kind: "none" } });
      let data: unknown;
      if (intent.operationId === "chat.createSession") {
        created = true;
        data = { sessionId: B };
      } else if (intent.operationId === "chat.send") {
        const targetSession = intent.call.target.primaryKey as string;
        sent.push({ sessionId: targetSession, message: intent.call.input.message as string });
        data = { sessionId: targetSession, delivery: { messageId: randomUUID(), runId: run, delivery: "run", status: "completed" } };
      }
      return Response.json({ kind: "dispatched", intentId: dispatch[1], outcome: { kind: "success", data } });
    }
    return nothingAt(request);
  }, router);

  await router.push(`${base}&session=${A}&tab=files`);
  const i18n = workbenchI18n();
  i18n.global.locale.value = options?.locale ?? "en";
  const wrapper = mount({ render: () => h(RouterView) }, {
    attachTo: document.body,
    global: { plugins: [i18n, ElementPlus, router] },
  });
  disposal.push(() => wrapper.unmount());
  await vi.waitFor(() => expect(wrapper.find(".sdk-agent-chat textarea").exists(), wrapper.text()).toBe(true), { timeout: 4000 });
  await shared.stream.current().frame({ type: "ready", connectionId: randomUUID() });

  function frame(sessionId: string, target: PresentationFrame["target"]) {
    const toolCallId = randomUUID();
    shared.stream.current().view!.frame({ type: "presentation", toolCallId, sessionId, runId: run, target });
    return toolCallId;
  }

  function receipt(toolCallId: string) {
    return vi.waitFor(() => {
      const answer = shared.stream.receipts.find((entry) => entry.receipt.toolCallId === toolCallId);
      expect(answer).toBeDefined();
      return answer!.receipt.result;
    });
  }

  async function sendNew(waitForAddress = true) {
    await wrapper.get(".ab-nav-btn.is-primary").trigger("click");
    await flushPromises();
    await wrapper.get(".sdk-agent-chat textarea").setValue("First message");
    const button = wrapper.get<HTMLButtonElement>(".sdk-agent-chat .composer-button:not(.stop)");
    await vi.waitFor(() => expect(button.element.disabled).toBe(false));
    await button.trigger("click");
    await vi.waitFor(() => expect(sent.map((entry) => entry.sessionId)).toContain(B));
    if (waitForAddress) await vi.waitFor(() => expect(router.currentRoute.value.query.session).toBe(B));
  }

  return { A, B, agent, run, wrapper, router, frame, receipt, sendNew, sent };
}

describe("viewed session binding is immune to agent navigation", () => {
  it.each([false, true])(
    "discards a late present from A after switching to B and keeps B bound (delay B URL: %s)",
    async (delayNewAddress) => {
      const { A, B, wrapper, router, frame, receipt, sendNew } = await setupAppBuilder();
      const mountHost = wrapper.getComponent(PanelHost).vm.$.exposed!;
      let releaseGuard!: () => void;
      const guardGate = new Promise<void>((resolve) => { releaseGuard = resolve; });
      const guard = vi.spyOn(mountHost, "guardAgentPresentation").mockImplementation(async () => {
        await guardGate;
        return { ok: true };
      });

      const lateFromA = frame(A, { kind: "page", address: base, state: { tab: "preview" } });
      await vi.waitFor(() => expect(guard).toHaveBeenCalled());

      let releaseNewAddress!: () => void;
      const newAddressGate = new Promise<void>((resolve) => { releaseNewAddress = resolve; });
      const delayedNavigation = vi.fn();
      if (delayNewAddress) {
        router.beforeEach(async (to) => {
          if (to.query.session === B) {
            delayedNavigation();
            await newAddressGate;
          }
        });
      }

      await sendNew(!delayNewAddress);
      if (delayNewAddress) await vi.waitFor(() => expect(delayedNavigation).toHaveBeenCalled());

      // Release A's late guard after B is already bound: A's presentation must be discarded cleanly.
      releaseGuard();
      expect(await receipt(lateFromA)).toEqual({
        status: "not_opened",
        reason: "not_viewing_session",
        current: { known: false, reason: "not_viewing_session" },
      });

      releaseNewAddress();
      await flushPromises();
      await vi.waitFor(() => expect(router.currentRoute.value.query.session).toBe(B));

      // B's live page tools must keep working on B without returning not_viewing_session.
      expect(await receipt(frame(B, { kind: "observe" }))).toMatchObject({
        status: "observed",
        reason: "current_display",
      });
      expect(await receipt(frame(B, { kind: "page", address: base, state: { tab: "changes" } }))).toMatchObject({
        status: "opened",
        reason: "target_selected",
      });
      expect(router.currentRoute.value.query.session).toBe(B);
      expect(router.currentRoute.value.query.tab).toBe("changes");
    },
  );

  it("keeps the viewed session unchanged when agent presents explicit addresses with no session, same session, another session, or session in state", async () => {
    const { A, B, router, frame, receipt, sendNew } = await setupAppBuilder();
    await sendNew();

    // 1. Explicit address without `session` query param: must keep B and apply other state.
    expect(await receipt(frame(B, { kind: "page", address: base, state: { tab: "files" } }))).toMatchObject({
      status: "opened",
      reason: "target_selected",
    });
    await flushPromises();
    expect(router.currentRoute.value.query.session).toBe(B);
    expect(router.currentRoute.value.query.app).toBe(app);
    expect(router.currentRoute.value.query.tab).toBe("files");
    expect(await receipt(frame(B, { kind: "observe" }))).toMatchObject({ reason: "current_display" });

    // 2. Explicit address naming the current session B: must keep B and apply `tab=changes`.
    expect(await receipt(frame(B, { kind: "page", address: `${base}&session=${B}&tab=changes` }))).toMatchObject({
      status: "opened",
      reason: "target_selected",
    });
    await flushPromises();
    expect(router.currentRoute.value.query.session).toBe(B);
    expect(router.currentRoute.value.query.tab).toBe("changes");
    expect(await receipt(frame(B, { kind: "observe" }))).toMatchObject({ reason: "current_display" });

    // 3. Explicit address naming a different session A: must keep B and still apply `tab=history`.
    expect(await receipt(frame(B, { kind: "page", address: `${base}&session=${A}&tab=history` }))).toMatchObject({
      status: "opened",
      reason: "target_selected",
    });
    await flushPromises();
    expect(router.currentRoute.value.query.session).toBe(B);
    expect(router.currentRoute.value.query.tab).toBe("history");
    expect(await receipt(frame(B, { kind: "observe" }))).toMatchObject({ reason: "current_display" });

    // 4. Bare address with a state patch attempting to overwrite `session` and `selectedSession`: must keep B and apply `tab=files`.
    expect(await receipt(frame(B, {
      kind: "page",
      address: "/app-builder",
      state: {
        tab: "files",
        session: A,
        selectedSession: { className: AGENT_SESSION, primaryKey: A },
      },
    }))).toMatchObject({
      status: "opened",
      reason: "target_selected",
    });
    await flushPromises();
    expect(router.currentRoute.value.query.session).toBe(B);
    expect(router.currentRoute.value.query.tab).toBe("files");
    expect(await receipt(frame(B, { kind: "observe" }))).toMatchObject({ reason: "current_display" });

    // 5. Explicit address without `session` and without a `state` patch: resets `tab` to default while keeping B.
    expect(await receipt(frame(B, { kind: "page", address: base }))).toMatchObject({
      status: "opened",
      reason: "target_selected",
    });
    await flushPromises();
    expect(router.currentRoute.value.query.session).toBe(B);
    expect(router.currentRoute.value.query.app).toBe(app);
    expect(router.currentRoute.value.query.tab).toBeUndefined();
    expect(await receipt(frame(B, { kind: "observe" }))).toMatchObject({ reason: "current_display" });

    // 6. Bare address without state patch: still keeps B in the address.
    expect(await receipt(frame(B, { kind: "page", address: "/app-builder" }))).toMatchObject({
      status: "opened",
      reason: "target_selected",
    });
    await flushPromises();
    expect(router.currentRoute.value.query.session).toBe(B);
  });

  it("preserves a custom frame panel's viewed session binding across cross-page agent navigation without app-builder special cases", async () => {
    const A = randomUUID();
    const B = randomUUID();
    const agent = randomUUID();
    const run = randomUUID();
    const framePanelId = "builtin-product-framed-chat-frame";
    const chatProjectionId = "builtin-product-framed-chat-projection";
    const pageAPanelId = "builtin-product-framed-page-a";
    const pageBPanelId = "builtin-product-framed-page-b";

    const frameChatProjection = {
      ...metadata,
      id: chatProjectionId,
      name: "Frame chat",
      description: "Frame chat",
      visibility: "platform" as const,
      componentId: "@ontomato/sdk:AgentChat",
      config: {},
      inputs: {
        agentTarget: { kind: "object" as const, objectType: AGENT_DEFINITION },
        sessionTarget: { kind: "object" as const, objectType: AGENT_SESSION },
        sessionId: { kind: "scalar" as const, type: "string" as const },
      },
      outputs: {
        agentTarget: { kind: "object" as const, objectType: AGENT_DEFINITION },
        sessionTarget: { kind: "object" as const, objectType: AGENT_SESSION },
        sessionId: { kind: "scalar" as const, type: "string" as const },
      },
      data: {
        candidates: { source: { type: { kind: "PlatformObjectType" as const, id: AGENT_DEFINITION } }, read: "conversationCandidates", params: {} },
        history: { source: { object: { input: "sessionTarget" } }, read: "history", params: {} },
        reply: { source: { object: { input: "sessionTarget" } }, read: "reply", params: {} },
        taskSnapshot: { source: { object: { input: "sessionTarget" } }, read: "taskSnapshot", params: {} },
        taskProcess: { source: { object: { input: "sessionTarget" } }, read: "taskProcess", params: {} },
        runArtifacts: { source: { object: { input: "sessionTarget" } }, read: "runArtifacts", params: {} },
      },
      operations: {
        createSession: { operation: { kind: "PlatformOperation" as const, id: "agents.createSession" }, target: { input: "agentTarget" } },
        send: { operation: { kind: "PlatformOperation" as const, id: "agentSessions.send" }, target: { input: "sessionTarget" } },
        cancel: { operation: { kind: "PlatformOperation" as const, id: "agentSessions.cancel" }, target: { input: "sessionTarget" } },
        answer: { operation: { kind: "PlatformOperation" as const, id: "agentSessions.answer" }, target: { input: "sessionTarget" } },
      },
    };

    const frameContent = productPanelResponseSchema.parse({
      panel: {
        ...metadata,
        id: framePanelId,
        name: "Framed chat shell",
        description: "Generic frame mounting AgentChat under a custom state key",
        visibility: "platform",
        manifest: {
          state: {
            viewedConv: { type: { kind: "scalar", type: "string" }, default: null, deepLink: true },
            convRef: { type: { kind: "object", objectType: AGENT_SESSION }, default: null },
            agentRef: { type: { kind: "object", objectType: AGENT_DEFINITION }, default: null },
          },
          members: {
            chat: {
              target: { projectionId: chatProjectionId },
              inputs: {
                agentTarget: { state: "agentRef" },
                sessionTarget: { state: "convRef" },
                sessionId: { state: "viewedConv" },
              },
              outputs: {
                agentTarget: { state: "agentRef" },
                sessionTarget: { state: "convRef" },
                sessionId: { state: "viewedConv" },
              },
            },
            entry: { target: { fromPlatform: "currentEntry", candidates: { rule: "applicationEntry" } } },
          },
        },
        content: {
          html: `<div id="app" class="framed-shell"><Projection slot="chat" /><Projection slot="entry" /></div>`,
          module: `
            import { watch } from "vue";
            import { mountPanel, usePanelContext } from "@ontomato/sdk/panel";
            await mountPanel({
              setup() {
                const { instance } = usePanelContext();
                watch(() => instance.state.values.value.viewedConv, (id) => {
                  if ((instance.state.values.value.convRef?.primaryKey ?? null) !== id) {
                    instance.state.set("convRef", id ? { className: "platform:AgentSession", primaryKey: id } : null);
                  }
                }, { immediate: true });
                return {};
              },
            });
          `,
        },
      },
      projections: { [chatProjectionId]: { status: "ready", projection: frameChatProjection } },
    });

    const makePageContent = (id: string, title: string) => productPanelResponseSchema.parse({
      panel: {
        ...metadata,
        id,
        name: title,
        description: title,
        visibility: "platform",
        manifest: {
          state: {
            filter: { type: { kind: "scalar", type: "string" }, default: "all", deepLink: true },
          },
          members: {},
        },
        content: {
          html: `<div id="app" data-page="${id}">{{ filter }}</div>`,
          module: `
            import { computed } from "vue";
            import { mountPanel, usePanelContext } from "@ontomato/sdk/panel";
            await mountPanel({
              setup() {
                const { instance } = usePanelContext();
                return { filter: computed(() => instance.state.values.value.filter) };
              },
            });
          `,
        },
      },
      projections: {},
    });

    const pageAContent = makePageContent(pageAPanelId, "Page A");
    const pageBContent = makePageContent(pageBPanelId, "Page B");
    const useA: ApplicationPanelUse = { id: "page-a", pageKey: "page-a", path: "/framed/page-a", names: { en: "Page A" }, panelId: pageAPanelId, pageComposer: "none" };
    const useB: ApplicationPanelUse = { id: "page-b", pageKey: "page-b", path: "/framed/page-b", names: { en: "Page B" }, panelId: pageBPanelId, pageComposer: "none" };
    const menu = { names: { en: "Framed app" }, singleEntry: false, groups: [], panelUses: [useA, useB] };
    const openedFor = (use: ApplicationPanelUse, content: typeof pageAContent): ApplicationOpenResponse => ({
      applicationId: "framed-app",
      use,
      content,
      framePanelId,
      frame: frameContent,
      allowStandalone: false,
      menu,
      pageSkillContext: applicationEntryPageContext("framed-app", use),
    });
    const openedA = openedFor(useA, pageAContent);
    const openedB = openedFor(useB, pageBContent);

    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
    shared.stream = noticeStreamDouble();
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: "/framed/page-a", component: PanelApplicationRoute, props: { applicationId: "framed-app" } },
        { path: "/framed/page-b", component: PanelApplicationRoute, props: { applicationId: "framed-app" } },
      ],
    });
    router.beforeEach((to) => {
      to.meta.openedPanelEntry = to.path === "/framed/page-b" ? openedB : openedA;
    });

    installPlatform((request) => {
      if (request.path === APPLICATION_ENTRY_PATH) {
        const targetPath = new URLSearchParams(request.search).get("path");
        return Response.json(targetPath === "/framed/page-b" ? openedB : openedA);
      }
      if (request.path === `/api/product-panels/${framePanelId}/snapshot`) return panelSnapshot(frameContent.panel, { [chatProjectionId]: { revision: 1 } }, request);
      if (request.path === `/api/product-panels/${pageAPanelId}/snapshot`) return panelSnapshot(pageAContent.panel, {}, request);
      if (request.path === `/api/product-panels/${pageBPanelId}/snapshot`) return panelSnapshot(pageBContent.panel, {}, request);
      if (request.path === `/api/product-projections/${chatProjectionId}`) return Response.json({ projection: frameChatProjection });
      if (request.path === "/api/product-panels/read") {
        const body = request.body as Record<string, any>;
        if (body.operations) return ready({});
        if (body.dataName === "candidates") {
          return ready([{ className: AGENT_DEFINITION, primaryKey: agent, label: "Helper", fields: {}, outputs: { kind: "regular", attachmentFiles: true, attachmentImages: true } }]);
        }
        const sessionId = body.inputs?.sessionTarget?.primaryKey;
        if (body.dataName === "taskSnapshot") return ready({ sessionId, tasks: [], queuedRuns: [], preparationFailures: [] });
        if (body.dataName === "history") {
          return ready({
            session: { id: sessionId, agentId: agent, applicationId: "framed-app", title: "Framed conv", origin: "user", createdAt: date, updatedAt: date, latestRun: null },
            messages: [], runs: [], pendingQuestions: [], latestRun: null, replyPosition: null,
            page: { olderCursor: null, nextCursor: null, throughCursor: `${sessionId}:0`, messageSeq: 0 },
          });
        }
      }
      if (request.path === "/api/product-panels/live-reads") {
        return new Response(new ReadableStream({}), { headers: { "content-type": "text/event-stream" } });
      }
      return nothingAt(request);
    }, router);

    await router.push(`/framed/page-a?frame.viewedConv=${B}`);
    const wrapper = mount(
      {
        render: () => h(ApplicationFrameHost, { openedEntry: openedA }, { default: () => h(RouterView) }),
      },
      { attachTo: document.body, global: { plugins: [workbenchI18n(), ElementPlus, router] } },
    );
    disposal.push(() => wrapper.unmount());
    await vi.waitFor(() => expect(wrapper.find(".sdk-agent-chat textarea").exists()).toBe(true), { timeout: 4000 });
    await vi.waitFor(() => expect(wrapper.find(`[data-page="${pageAPanelId}"]`).exists()).toBe(true), { timeout: 4000 });
    await shared.stream.current().frame({ type: "ready", connectionId: randomUUID() });

    const presentFrame = (target: PresentationFrame["target"]) => {
      const toolCallId = randomUUID();
      shared.stream.current().view!.frame({ type: "presentation", toolCallId, sessionId: B, runId: run, target });
      return vi.waitFor(() => {
        const answer = shared.stream.receipts.find((entry) => entry.receipt.toolCallId === toolCallId);
        expect(answer).toBeDefined();
        return answer!.receipt.result;
      });
    };

    // Cross-page navigation omitting frame.viewedConv must preserve B.
    expect(await presentFrame({ kind: "page", address: "/framed/page-b?filter=open" })).toMatchObject({
      status: "opened",
      reason: "target_selected",
    });
    await flushPromises();
    expect(router.currentRoute.value.path).toBe("/framed/page-b");
    expect(router.currentRoute.value.query["frame.viewedConv"]).toBe(B);
    expect(router.currentRoute.value.query.filter).toBe("open");
    expect(await presentFrame({ kind: "observe" })).toMatchObject({ reason: "current_display" });

    // Cross-page navigation attempting to switch frame.viewedConv to A must still preserve B.
    expect(await presentFrame({ kind: "page", address: `/framed/page-a?frame.viewedConv=${A}&filter=closed` })).toMatchObject({
      status: "opened",
      reason: "target_selected",
    });
    await flushPromises();
    expect(router.currentRoute.value.path).toBe("/framed/page-a");
    expect(router.currentRoute.value.query["frame.viewedConv"]).toBe(B);
    expect(router.currentRoute.value.query.filter).toBe("closed");
    expect(await presentFrame({ kind: "observe" })).toMatchObject({ reason: "current_display" });
  });

  it.each([
    { locale: "zh-CN" as const, prompt: "请回到页面再试" },
    { locale: "en" as const, prompt: "Please return to the page and try again." },
  ])("shows the localized run error '$prompt' in AgentChat and lets the user start the next turn", async ({ locale, prompt }) => {
    const stoppedRunId = randomUUID();
    const { A, wrapper, sent } = await setupAppBuilder({
      locale,
      initialHistory: (sessionId, agentId) => ({
        session: {
          id: sessionId,
          agentId,
          applicationId: "app-builder",
          title: "Conversation",
          origin: "user",
          createdAt: date,
          updatedAt: date,
          latestRun: { id: stoppedRunId, status: "stopped", stopReason: "error" },
        },
        messages: [
          { id: randomUUID(), runId: stoppedRunId, messageSeq: 1, contextSeq: 1, message: { role: "user", content: "Open preview", timestamp: 1 } },
          { id: randomUUID(), runId: stoppedRunId, messageSeq: 2, contextSeq: 2, message: { role: "assistant", content: [], stopReason: "error", errorMessage: prompt, timestamp: 2 } },
        ],
        runs: [
          {
            id: stoppedRunId,
            status: "stopped",
            stopReason: "error",
            createdAt: date,
            finishedAt: date,
            errorMessage: prompt,
            answerMessageId: null,
            process: [],
          },
        ],
        pendingQuestions: [],
        latestRun: null,
        replyPosition: null,
        page: { olderCursor: null, nextCursor: null, throughCursor: `${sessionId}:1`, messageSeq: 1 },
      }),
    });

    await vi.waitFor(() => {
      const alert = wrapper.find(".sdk-agent-chat [role='alert']");
      expect(alert.exists()).toBe(true);
      expect(alert.text()).toContain(prompt);
    });

    // User is back on the page viewing session A and can start the next turn cleanly.
    await wrapper.get(".sdk-agent-chat textarea").setValue("Try again now");
    const button = wrapper.get<HTMLButtonElement>(".sdk-agent-chat .composer-button:not(.stop)");
    await vi.waitFor(() => expect(button.element.disabled).toBe(false));
    await button.trigger("click");
    await vi.waitFor(() => expect(sent).toContainEqual({ sessionId: A, message: expect.stringContaining("Try again now") }));
  });
});

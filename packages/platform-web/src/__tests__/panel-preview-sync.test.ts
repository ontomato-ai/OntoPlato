import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { computed, effectScope, nextTick, ref, watch } from "vue";
import { definePanel } from "@ontomato/contracts/panel-manifest";
import type { DirectPanelMount, PanelHostPort } from "@ontomato/panel-runtime";
import { AppPreview, panelPreviewHostKey } from "@ontomato/apps-sdk/preview";
import { installWorkbenchI18n } from "@ontomato/platform-core/i18n";
import { runPanel } from "@ontomato/panel-runtime/core/lifecycle";
import { createPanelState, type PanelStateStore } from "@ontomato/panel-runtime/core/state";
import type { PanelInstance } from "@ontomato/panel-runtime/core/instance";
import { createPanelPreviewHost, type ResolvedPreviewTarget } from "@ontomato/panel-runtime";

const i18n = installWorkbenchI18n();

let activeWrapper: VueWrapper | null = null;

afterEach(() => {
  activeWrapper?.unmount();
  activeWrapper = null;
});

function createDataAgentPreviewPort(setupPanel: (state: PanelStateStore) => void) {
  const manifest = definePanel({
    state: {
      agentId: { type: { kind: "scalar", type: "string" }, deepLink: true },
      sessionId: { type: { kind: "scalar", type: "string" }, deepLink: true },
      agent: { type: { kind: "object", objectType: "platform:AgentDefinition" } },
      session: { type: { kind: "object", objectType: "platform:AgentSession" } },
    },
    members: {},
  });

  const addressCalls: string[] = [];
  let stateStore: PanelStateStore | null = null;

  const port: PanelHostPort = {
    async source() {
      return {
        kind: "app-candidate",
        app: { id: "app-data-agent-workbench", ref: "working", entryId: "data-agent-workbench-use" },
        panel: {
          manifest,
          content: { html: '<div id="app">DataAgent preview</div>', messages: {} },
        },
        previewContext: { kind: "preview" },
      };
    },
    pageKey: "data-agent-workbench-use",
    use: null,
    async panel() {
      throw new Error("panel() should not be called for app-candidate");
    },
    async snapshot() {
      throw new Error("snapshot() should not be called for app-candidate");
    },
    async coded(_source, run) {
      const scope = effectScope(true);
      const result = scope.run(() => {
        const address = ref(run.url());
        const state = createPanelState(manifest, run.initial);
        stateStore = state;
        const instance = {
          manifest,
          state,
          deepLink: () => state.deepLinkable(),
          pageContext: computed(() => ({
            pageKey: run.pageKey,
            url: address.value,
            label: run.label(),
            selection: [],
            state: state.values.value,
          })),
          operations: computed(() => []),
        } as unknown as PanelInstance;

        const panelRun = runPanel({
          instance,
          address,
          isDirty: () => false,
          projectionChanged() {},
          refreshObject() {},
          reports: {
            state: run.state,
            context: run.context,
            dirty: run.dirty,
            operations: run.operations,
            failed: run.failed,
          },
        });

        setupPanel(state);

        const mountHandle: DirectPanelMount = {
          address(next) {
            addressCalls.push(next);
            panelRun.address(next);
          },
          publicState: () => state.values.value,
          refresh() {},
          projectionsChanged() {},
          activate(active) {
            panelRun.activity(active);
          },
          invoke: async () => undefined,
          dispose() {
            scope.stop();
          },
        };
        return mountHandle;
      })!;
      return result;
    },
    mode: { kind: "view" },
  };

  return {
    port,
    addressCalls,
    getState: () => stateStore,
  };
}

describe("createPanelPreviewHost real PanelHost address synchronization", () => {
  it("preserves deep-link state and never bounces syncAddress back into a panel with bidirectional agentId/agent sync", async () => {
    const preview = createDataAgentPreviewPort((state) => {
      // Mirrors DataAgent's bidirectional deep-link sync: agentId <-> agent.primaryKey.
      watch(
        () => [state.values.value.agentId, (state.values.value.agent as { primaryKey?: string } | null)?.primaryKey],
        ([id, agentPk]) => {
          if (id && agentPk !== id) {
            void state.setState({ agent: { className: "platform:AgentDefinition", primaryKey: String(id) } });
          } else if (!id && agentPk) {
            void state.setState({ agentId: agentPk });
          }
        },
        { immediate: true },
      );
    });

    const baseAddress = "/app-preview/app-data-agent-workbench/working/data-agent-workbench-use";
    const host = createPanelPreviewHost({
      resolvePreview: vi.fn(async (): Promise<ResolvedPreviewTarget> => ({
        kind: "panel",
        port: preview.port,
        address: baseAddress,
        label: "DataAgent Preview",
      })),
    });

    activeWrapper = mount(AppPreview, {
      attachTo: document.body,
      props: { appId: "app-data-agent-workbench", revision: "working", entryId: "data-agent-workbench-use" },
      global: {
        plugins: [i18n],
        provide: { [panelPreviewHostKey as symbol]: host },
      },
    });
    await flushPromises();
    await nextTick();

    expect(activeWrapper.attributes("data-preview-status")).toBe("ready");
    const state = preview.getState()!;
    expect(state).not.toBeNull();

    // Simulate ObjectList fallbackToFirst selecting an agent -> bidirectional watcher sets deep-link agentId.
    state.set("agent", { className: "platform:AgentDefinition", primaryKey: "agent-1" });
    await flushPromises();
    await nextTick();

    expect(preview.addressCalls).toEqual([]);
    expect(state.values.value.agentId).toBe("agent-1");
    expect(state.values.value.agent).toEqual({ className: "platform:AgentDefinition", primaryKey: "agent-1" });
    expect(activeWrapper.attributes("data-preview-status")).toBe("ready");
    expect(activeWrapper.emitted("contextChange")?.at(-1)).toEqual([
      {
        page: `${baseAddress}?agentId=agent-1`,
        selection: [],
      },
    ]);

    // Subsequent deep-link update (opening a session) must also persist without triggering syncAddress rollback.
    state.setState({
      session: { className: "platform:AgentSession", primaryKey: "sess-42" },
      sessionId: "sess-42",
    });
    await flushPromises();
    await nextTick();

    expect(preview.addressCalls).toEqual([]);
    expect(state.values.value.agentId).toBe("agent-1");
    expect(state.values.value.sessionId).toBe("sess-42");
    expect(activeWrapper.emitted("contextChange")?.at(-1)).toEqual([
      {
        page: `${baseAddress}?agentId=agent-1&sessionId=sess-42`,
        selection: [],
      },
    ]);
  });

  it("does not clear deep-link agentId or sessionId on panels with one-way agent -> agentId sync", async () => {
    const preview = createDataAgentPreviewPort((state) => {
      // Mirrors shipped applications/data-agent one-way watch(agent -> agentId).
      watch(
        () => state.values.value.agent as { primaryKey?: string } | null,
        (agent) => {
          if (agent?.primaryKey) void state.setState({ agentId: agent.primaryKey });
        },
      );
    });

    const baseAddress = "/app-preview/app-data-agent-workbench/working/data-agent-workbench-use";
    const host = createPanelPreviewHost({
      resolvePreview: vi.fn(async (): Promise<ResolvedPreviewTarget> => ({
        kind: "panel",
        port: preview.port,
        address: baseAddress,
      })),
    });

    activeWrapper = mount(AppPreview, {
      attachTo: document.body,
      props: { appId: "app-data-agent-workbench", revision: "working", entryId: "data-agent-workbench-use" },
      global: {
        plugins: [i18n],
        provide: { [panelPreviewHostKey as symbol]: host },
      },
    });
    await flushPromises();
    await nextTick();

    const state = preview.getState()!;
    state.set("agent", { className: "platform:AgentDefinition", primaryKey: "agent-2" });
    await flushPromises();
    await nextTick();

    expect(preview.addressCalls).toEqual([]);
    expect(state.values.value.agentId).toBe("agent-2");

    state.setState({
      session: { className: "platform:AgentSession", primaryKey: "sess-9" },
      sessionId: "sess-9",
    });
    await flushPromises();
    await nextTick();

    expect(preview.addressCalls).toEqual([]);
    expect(state.values.value.sessionId).toBe("sess-9");
  });
});

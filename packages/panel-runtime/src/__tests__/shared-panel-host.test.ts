import { afterEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h } from "vue";
import { createMemoryHistory, createRouter } from "vue-router";
import type { ApplicationPanelUse, ProductPanel, ProductPanelResponse } from "@ontomato/contracts/product-panels";
import { installWorkbenchI18n } from "@ontomato/platform-core/i18n";
import { workbenchAuth } from "@ontomato/platform-core/utils/auth";
import { currentAuthScopeKey } from "../core/auth-scope";
import { usePanelContext } from "../core/context";
import { useLocalDraftStore } from "../core/local-drafts";
import { useMember, useMemberData, useMemberOperations } from "../core/member";
import { configurePanelRuntimeHost } from "../host-ports";
import { registerPanelSdkCatalog, type OfficialSdkModuleLoaders } from "../sdk-catalog";
import { sharedPanelHost, type SharePanelTransport } from "../host/shared-panel-host";
import type { DirectPanelRun } from "../host/panel-instance";

function samplePanel(overrides: Partial<ProductPanel> = {}): ProductPanel {
  return {
    id: "panel-1",
    domainId: "domain-1",
    ownerId: "user-1",
    name: "Canvas List",
    description: "",
    revision: 1,
    createdAt: "2026-12-17T00:00:00Z",
    updatedAt: "2026-12-17T00:00:00Z",
    editable: false,
    content: {
      html: `<div class="page">
        <projection slot="list"></projection>
        <projection slot="submitBtn"></projection>
        <projection slot="chat"></projection>
        <operation-button operation="save"></operation-button>
        <conversation-entry></conversation-entry>
      </div>`,
    },
    manifest: {
      state: {
        savedTab: { type: { kind: "scalar", type: "string" }, default: "all", personal: true, deepLink: false, external: false },
      },
      members: {
        list: { target: { projectionId: "proj-list" }, inputs: {}, outputs: {} },
        submitBtn: { target: { projectionId: "proj-op" }, inputs: {}, outputs: {} },
        chat: { target: { projectionId: "proj-chat" }, inputs: {}, outputs: {} },
      },
      operations: {},
    },
    ...overrides,
  } as ProductPanel;
}

function sampleUse(): ApplicationPanelUse {
  return {
    id: "use-list",
    pageKey: "list",
    panelId: "panel-1",
    path: "/applications/app-canvas/list",
    names: { en: "Canvas List" },
  };
}

function sampleInitialResponse(): ProductPanelResponse {
  return {
    panel: samplePanel(),
    projections: {
      "proj-list": {
        status: "ready",
        projection: {
          id: "proj-list",
          domainId: "domain-1",
          ownerId: "user-1",
          name: "Canvas Table",
          description: "",
          revision: 1,
          createdAt: "2026-12-17T00:00:00Z",
          updatedAt: "2026-12-17T00:00:00Z",
          editable: false,
          componentId: "@ontomato/sdk:TestList",
          data: {
            rows: {
              source: { type: { kind: "ObjectType", id: "Canvas" } },
              read: "query",
              params: {},
            },
          },
          operations: {
            remove: { operation: "delete" },
          },
          inputs: {},
          outputs: {},
          config: {},
        } as unknown as Extract<NonNullable<ProductPanelResponse["projections"]>[string], { status: "ready" }>["projection"],
      },
      "proj-op": {
        status: "ready",
        projection: {
          id: "proj-op",
          domainId: "domain-1",
          ownerId: "user-1",
          name: "Submit",
          description: "",
          revision: 1,
          createdAt: "2026-12-17T00:00:00Z",
          updatedAt: "2026-12-17T00:00:00Z",
          editable: false,
          componentId: "@ontomato/sdk:OperationButton",
          data: {},
          operations: { submit: { operation: "submit" } },
          inputs: {},
          outputs: {},
          config: {},
        } as unknown as Extract<NonNullable<ProductPanelResponse["projections"]>[string], { status: "ready" }>["projection"],
      },
      "proj-chat": {
        status: "ready",
        projection: {
          id: "proj-chat",
          domainId: "domain-1",
          ownerId: "user-1",
          name: "Chat",
          description: "",
          revision: 1,
          createdAt: "2026-12-17T00:00:00Z",
          updatedAt: "2026-12-17T00:00:00Z",
          editable: false,
          componentId: "@ontomato/sdk:AgentChat",
          data: {},
          operations: {},
          inputs: {},
          outputs: {},
          config: {},
        } as unknown as Extract<NonNullable<ProductPanelResponse["projections"]>[string], { status: "ready" }>["projection"],
      },
    },
  };
}

function makeRun(): DirectPanelRun {
  return {
    pageKey: "list",
    url: () => "/applications/app-canvas/list",
    label: () => "Canvas List",
    initial: {},
    state: vi.fn(),
    context: vi.fn(),
    dirty: vi.fn(),
    operations: vi.fn(),
    failed: vi.fn(),
  };
}

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

describe("sharedPanelHost", () => {
  it("uses authScopeKey port without touching ambient workbenchAuth credentials", () => {
    const getToken = vi.spyOn(workbenchAuth, "getToken");
    const getApiKey = vi.spyOn(workbenchAuth, "getApiKey");
    const getUserInfo = vi.spyOn(workbenchAuth, "getUserInfo");
    const router = createRouter({ history: createMemoryHistory(), routes: [] });
    configurePanelRuntimeHost({
      router: () => router,
      themeMode: () => "light",
      confirmPanelIntent: () => Promise.reject(new Error("forbidden")),
      expandDeclaredComposer: () => Promise.reject(new Error("forbidden")),
      servePageComposer: () => () => {},
      createNavigator: () => async () => {},
      authScopeKey: () => "share:isolated",
    });

    expect(currentAuthScopeKey()).toBe("share:isolated");
    expect(getToken).not.toHaveBeenCalled();
    expect(getApiKey).not.toHaveBeenCalled();
    expect(getUserInfo).not.toHaveBeenCalled();
  });

  it("omits operation and conversation controls, skips operations/personal-state/drafts, and reads data over share transport", async () => {
    installWorkbenchI18n();
    const router = createRouter({ history: createMemoryHistory(), routes: [] });
    configurePanelRuntimeHost({
      router: () => router,
      themeMode: () => "light",
      confirmPanelIntent: () => Promise.reject(new Error("Operations are unavailable")),
      expandDeclaredComposer: () => Promise.reject(new Error("Conversations are unavailable")),
      servePageComposer: () => () => {},
      createNavigator: () => async () => {},
      authScopeKey: () => "share:test-1",
    });

    let observedCurrentUser: unknown = "unset";
    let observedDraftStore: unknown = "unset";
    let observedOperationsStatus = "";
    let observedOperationsCount = -1;
    let expandRejected = false;

    const TestList = defineComponent({
      name: "TestList",
      setup() {
        const panel = usePanelContext();
        const member = useMember();
        const rows = useMemberData("rows");
        const ops = useMemberOperations();
        observedCurrentUser = panel.currentUser.value;
        observedDraftStore = useLocalDraftStore();
        void panel.expandPageComposer({ target: { kind: "page-default" } }).catch(() => {
          expandRejected = true;
        });
        return () => {
          observedOperationsStatus = ops.value.status;
          observedOperationsCount = ops.value.status === "ready" ? Object.keys(ops.value.value).length : -1;
          return h("div", { class: "test-list", "data-member-key": member.key, "data-status": rows.value.status }, [
            rows.value.status === "ready" ? JSON.stringify(rows.value.value) : rows.value.status,
          ]);
        };
      },
    });
    const FakeOperationButton = defineComponent({
      name: "FakeOperationButton",
      render: () => h("button", { class: "should-not-render-op" }, "Submit"),
    });
    const FakeConversationEntry = defineComponent({
      name: "FakeConversationEntry",
      render: () => h("div", { class: "should-not-render-conv" }, "Ask"),
    });
    const FakeAgentChat = defineComponent({
      name: "FakeAgentChat",
      render: () => h("div", { class: "should-not-render-chat" }, "Chat"),
    });

    registerPanelSdkCatalog({
      baseComponents: {
        OperationButton: () => Promise.resolve(FakeOperationButton),
        ConversationEntry: () => Promise.resolve(FakeConversationEntry),
      },
      elementComponents: {},
      officialModuleLoaders: {} as OfficialSdkModuleLoaders,
      secretDeliveryDialog: defineComponent({ render: () => null }),
      preloadCatalogueComponents: async () => {},
      componentMeta: (id) => ({
        componentId: id,
        module: "@ontomato/sdk/test",
        exportName: id,
        role: "presentation",
        meaning: "Test component",
        ...(id === "OperationButton" || id === "ConversationEntry" || id === "AgentChat" ? { omitInReadOnlyHost: true as const } : {}),
      }),
      findComponentMeta: (id) => ({
        componentId: id,
        module: "@ontomato/sdk/test",
        exportName: id,
        role: "presentation",
        meaning: "Test component",
        ...(id === "OperationButton" || id === "ConversationEntry" || id === "AgentChat" ? { omitInReadOnlyHost: true as const } : {}),
      }),
      componentFor: async (id) => {
        if (id === "TestList" || id === "@ontomato/sdk:TestList") return TestList;
        if (id === "OperationButton" || id === "@ontomato/sdk:OperationButton") return FakeOperationButton;
        if (id === "AgentChat" || id === "@ontomato/sdk:AgentChat") return FakeAgentChat;
        throw new Error(`Unknown test component: ${id}`);
      },
    });

    const readSpy = vi.fn(async () => ({
      status: "ready" as const,
      value: { rows: [{ primaryKey: "c-1", label: "Canvas A", fields: {} }], hasMore: false },
    }));
    const transport: SharePanelTransport = {
      open: vi.fn(),
      read: readSpy,
      readBatch: vi.fn(),
      nested: vi.fn(),
      liveReads: vi.fn(),
      asset: vi.fn(),
      readPlatformPackage: vi.fn(),
      resolvePackage: vi.fn(),
      packageAsset: vi.fn(),
    };

    const host = sharedPanelHost({
      transport,
      applicationId: "app-canvas",
      use: sampleUse(),
      sourceKind: "registered",
      initialPanel: sampleInitialResponse(),
      router,
    });

    const source = await host.source();
    const element = document.createElement("div");
    document.body.appendChild(element);
    const run = makeRun();
    const mount = await host.coded(source, run, { element, template: source.panel.content.html });

    await vi.waitFor(() => {
      expect(element.innerHTML).toContain("test-list");
      expect(element.querySelector(".test-list")?.getAttribute("data-status")).toBe("ready");
    });

    // Data read ran, operation admission read was never sent.
    expect(readSpy).toHaveBeenCalledTimes(1);
    expect(readSpy).toHaveBeenCalledWith(expect.objectContaining({
      source: { kind: "registered", applicationId: "app-canvas", useId: "use-list" },
      dataName: "rows",
    }));
    expect(observedOperationsStatus).toBe("ready");
    expect(observedOperationsCount).toBe(0);

    // Current user is null, local drafts are disabled, conversation expansion rejects.
    expect(observedCurrentUser).toBeNull();
    expect(observedDraftStore).toBeNull();
    expect(expandRejected).toBe(true);

    // OperationButton, AgentChat projections and inline tags are completely omitted.
    expect(element.querySelector(".should-not-render-op")).toBeNull();
    expect(element.querySelector(".should-not-render-conv")).toBeNull();
    expect(element.querySelector(".should-not-render-chat")).toBeNull();
    expect(element.querySelector('[data-member="submitBtn"]')?.hasAttribute("hidden")).toBe(true);
    expect(element.querySelector('[data-member="chat"]')?.hasAttribute("hidden")).toBe(true);

    mount.dispose();
  });

  it("resolves platform component packages through readPlatformPackage with panel scope", async () => {
    const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/:pathMatch(.*)*", component: { render: () => null } }] });
    await router.push("/applications/app-canvas/list");
    configurePanelRuntimeHost({
      router: () => router,
      themeMode: () => "light",
      createNavigator: () => () => Promise.resolve(),
      confirmPanelIntent: () => Promise.reject(new Error("forbidden")),
      expandDeclaredComposer: () => Promise.reject(new Error("forbidden")),
      servePageComposer: () => () => {},
      authScopeKey: () => "share:platform-pkg",
    });

    const FakeChart = defineComponent({ name: "FakeChart", render: () => h("div", { class: "pkg-chart" }, "Chart") });
    const pkgRelease = {
      name: "@example/charts",
      version: "1.0.0",
      author: "Example",
      digest: "c".repeat(64),
      artifactRoot: `/apps-sdk/component-packages/example-charts/${"c".repeat(64)}/`,
      components: [] as never,
      entries: { "@example/charts": "dist/index.mjs" },
    };
    const readPlatformPackage = vi.fn(async () => pkgRelease);
    const componentFor = vi.fn(async (id: string, readPackage?: { resolve(pkgRef: string, ids: readonly string[]): Promise<unknown> }) => {
      if (id === "@example/charts:LineChart" && readPackage) {
        await readPackage.resolve("@example/charts", [id]);
        return FakeChart;
      }
      throw new Error(`Unexpected component ${id}`);
    });
    registerPanelSdkCatalog({
      baseComponents: {},
      elementComponents: {},
      officialModuleLoaders: {} as OfficialSdkModuleLoaders,
      secretDeliveryDialog: defineComponent({ render: () => null }),
      preloadCatalogueComponents: async () => {},
      componentMeta: (id) => ({ componentId: id, module: "@ontomato/sdk/test", exportName: id, role: "presentation", meaning: "Test" }),
      findComponentMeta: () => undefined,
      componentFor,
    });

    const transport: SharePanelTransport = {
      open: vi.fn(),
      read: vi.fn(),
      readBatch: vi.fn(),
      nested: vi.fn(),
      liveReads: vi.fn(),
      asset: vi.fn(),
      readPlatformPackage,
      resolvePackage: vi.fn(),
      packageAsset: vi.fn(),
    };

    const panel = samplePanel({
      content: { html: "<div class=\"page\"><projection slot=\"chart\"></projection></div>" },
      manifest: {
        state: {},
        members: { chart: { target: { projectionId: "proj-chart" } } },
      },
    });
    const host = sharedPanelHost({
      transport,
      applicationId: "app-canvas",
      use: sampleUse(),
      sourceKind: "registered",
      initialPanel: {
        panel,
        projections: {
          "proj-chart": {
            status: "ready",
            projection: {
              id: "proj-chart",
              domainId: "domain-1",
              ownerId: "user-1",
              name: "Chart",
              description: "",
              revision: 1,
              createdAt: "2026-12-17T00:00:00Z",
              updatedAt: "2026-12-17T00:00:00Z",
              editable: false,
              visibility: "domain",
              componentId: "@example/charts:LineChart",
              inputs: {},
              outputs: {},
              config: {},
              data: {},
            },
          },
        },
      },
      router,
    });

    const source = await host.source();
    const element = document.createElement("div");
    document.body.appendChild(element);
    const mount = await host.coded(source, makeRun(), { element, template: source.panel.content.html });

    await vi.waitFor(() => {
      expect(element.querySelector(".pkg-chart")?.textContent).toBe("Chart");
    });
    expect(readPlatformPackage).toHaveBeenCalledWith({
      panel: { source: { kind: "registered", applicationId: "app-canvas", useId: "use-list" } },
      name: "@example/charts",
      componentIds: ["@example/charts:LineChart"],
    });
    mount.dispose();
  });
});

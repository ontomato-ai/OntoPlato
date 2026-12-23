import { readFileSync } from "node:fs";
import { join } from "node:path";
import { flushPromises, mount } from "@vue/test-utils";
import { computed, shallowRef } from "vue";
import { createI18n } from "vue-i18n";
import { describe, expect, it, vi } from "vitest";
import { createMemoryHistory, createRouter } from "vue-router";
import { builtinPanelDir } from "@ontomato/builtin-panels";
import type { RuntimeJsonObject, RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { panelManifestSchema } from "@ontomato/contracts/panel-manifest";
import type { PanelOwnerOperationDescriptor } from "@ontomato/contracts/panel-operations";
import type { ProductProjection } from "@ontomato/contracts/product-panels";
import { ObjectList } from "@ontomato/apps-sdk/base";
import { panelContextKey, projectionKey, type PanelContext } from "@ontomato/panel-runtime/core/context";
import { PanelFormAdapters } from "@ontomato/panel-runtime/core/forms";
import type { PanelInstance } from "@ontomato/panel-runtime/core/instance";
import { panelMemberKey, type PanelMemberContext } from "@ontomato/panel-runtime/core/member";
import type { MemberOperationsState } from "@ontomato/panel-runtime/core/member-operations";
import type { PlatformObjectRecord } from "@ontomato/panel-runtime/core/platform-objects";
import { createPanelState } from "@ontomato/panel-runtime/core/state";
import { platformRoutes } from "@ontomato/platform-shell/routes";
import { installPanelApplicationOpener, panelNavigator } from "../panel-navigate";
import { catalogPartition } from "../native-layouts";

describe("application gallery panel entry and host application opener", () => {
  it("delegates application landing addresses to the installed shell opener", async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: "/agents/chat", name: "Chat", component: { render: () => null } },
        { ...platformRoutes.unknown, component: { render: () => null } },
      ],
    });
    const opened: string[] = [];
    const uninstall = installPanelApplicationOpener((address, { beside }) => {
      if (address === "/__external/data-governance" || (!beside && address === "/settings")) {
        opened.push(address);
        return true;
      }
      return false;
    });
    try {
      const navigate = panelNavigator(router);
      await navigate("/__external/data-governance");
      await navigate("/settings");
      await navigate("/agents/chat?agentId=a1");
      expect(opened).toEqual(["/__external/data-governance", "/settings"]);
      expect(router.currentRoute.value.fullPath).toBe("/agents/chat?agentId=a1");
    } finally {
      uninstall();
    }
  });

  it("includes panel-backed application-gallery in catalogPartition without a native layout entry", () => {
    const partitions = catalogPartition([{
      id: "application-gallery",
      kind: "native",
      rail: "top",
      category: "business",
      sort: 2,
      entry: { path: "/applications", renderer: "application-gallery", home: "/applications" },
      scheduleAdapter: null,
      releaseId: null,
      names: { en: "Application gallery", "zh-CN": "应用广场" },
      descriptions: { en: "Discover apps", "zh-CN": "发现应用" },
      icon: "gallery",
      allowStandalone: false,
      panelUses: [{
        id: "application-gallery",
        pageKey: "application-gallery",
        panelId: "builtin-product-application-gallery",
        path: "/applications",
        names: { en: "Application gallery", "zh-CN": "应用广场" },
      }],
    }], "en");

    expect(partitions).toHaveLength(1);
    expect(partitions[0]).toMatchObject({
      id: "application-gallery",
      prefix: "/applications",
      home: "/applications",
    });
  });

  it("shows the maintainable-apps export action only for applications with canEditEntries=true", async () => {
    const panelJson = JSON.parse(
      readFileSync(join(builtinPanelDir("workspace/application-gallery"), "panel.json"), "utf8"),
    ) as {
      manifest: {
        members: {
          maintainableApps: {
            config: RuntimeJsonObject;
          };
        };
      };
    };
    const config = panelJson.manifest.members.maintainableApps.config;

    const projection: ProductProjection = {
      id: "proj-maintainable-apps",
      name: "Maintainable applications",
      description: "",
      visibility: "domain",
      domainId: "domain",
      ownerId: "owner",
      editable: false,
      revision: 1,
      createdAt: "",
      updatedAt: "",
      componentId: "@ontomato/sdk:ObjectList",
      inputs: {},
      outputs: {},
      config,
      data: {
        rows: {
          read: "query",
          source: { type: { kind: "PlatformObjectType", id: "platform:Application" } },
          params: { scope: { literal: "maintainable" } },
        },
      },
      operations: {
        localMaintenance: {
          operation: { kind: "PlatformOperation", id: "platform:Market.market.localMaintenance" },
          target: { row: true },
        },
      },
    };

    const manifest = panelManifestSchema.parse({
      state: {},
      members: {
        maintainableApps: { target: { projectionId: projection.id } },
      },
    });
    const state = createPanelState(manifest, {});
    const instance = {
      instanceId: "inst-gallery-maintainable",
      isDisposed: () => false,
      manifest,
      state,
      forms: new PanelFormAdapters(),
      writeOperation: vi.fn(),
      isObjectWriteInFlight: () => false,
      readOperation: vi.fn(),
      onObjectChanged: () => () => {},
      onOperationCompleted: () => () => {},
      operationIdOf: (slot: string, name: string) => `${slot}.${name}`,
      memberPathOf: (slot: string) => [{ member: slot }],
      ownParams: () => ({}),
      output: () => {},
      memberParam: () => ({ value: computed(() => null), set: () => {} }),
      registerActionHandler: () => () => {},
      nameObjects: () => {},
      nameChildObjects: () => {},
      objectName: () => null,
      setMemberOutput: () => {},
      outputs: {},
    } as unknown as PanelInstance;

    const i18n = createI18n({
      legacy: false,
      locale: "en",
      missingWarn: false,
      fallbackWarn: false,
      messages: {
        en: {
          common: { more: "More" },
          platform: { dataEmpty: "No data", dataNoMatch: "No match", readerLoading: "Loading", retry: "Retry" },
          market: {
            export: "Export",
            transferLocal: "Transfer to local maintenance",
            managedTag: "Managed",
            localTag: "Local",
          },
          maintain: {
            empty: "Empty",
            colName: "Name",
            colSource: "Source",
            colManaged: "Maintenance",
          },
        },
      },
    });

    const panel = {
      instance,
      manifest,
      notify: vi.fn(),
      navigate: vi.fn(),
      expandPageComposer: vi.fn(),
      t: (key: string, params?: Record<string, unknown>) =>
        (i18n.global.te(key) ? (params ? i18n.global.t(key, params) : i18n.global.t(key)) : key),
    } as unknown as PanelContext;

    const rows: PlatformObjectRecord[] = [
      {
        className: "platform:Application",
        primaryKey: "app-registered-directory",
        label: "Registered Directory",
        fields: { id: "app-registered-directory", source: "registered", managed: false, canEditEntries: false },
      },
      {
        className: "platform:Application",
        primaryKey: "app-registered-portal",
        label: "Registered Portal",
        fields: { id: "app-registered-portal", source: "registered", managed: false, canEditEntries: false },
      },
      {
        className: "platform:Application",
        primaryKey: "app-custom-ops",
        label: "Custom Ops",
        fields: { id: "app-custom-ops", source: "custom", managed: false, canEditEntries: true },
      },
      {
        className: "platform:Application",
        primaryKey: "app-managed-editable",
        label: "Managed Editable",
        fields: { id: "app-managed-editable", source: "custom", managed: true, canEditEntries: true },
      },
    ];

    type MemberDataState = Awaited<ReturnType<PanelMemberContext["data"]["read"]>>;
    const datumState = shallowRef<MemberDataState>({ status: "ready", value: rows as unknown as RuntimeJsonValue });
    const localMaintenanceOp: PanelOwnerOperationDescriptor = {
      kind: "action",
      handlerRef: "platform:Market.market.localMaintenance",
      effect: "write",
      target: { source: "row" },
      batch: false,
      label: "Transfer to local maintenance",
      inputSchema: {},
      resultSchema: {},
    };
    const operations = shallowRef<MemberOperationsState>({
      status: "ready",
      value: { localMaintenance: localMaintenanceOp },
    });

    const member: PanelMemberContext = {
      key: "maintainableApps",
      projection,
      scoped: true,
      operations: computed(() => operations.value),
      inputs: computed(() => ({})),
      data: {
        follow: () => {},
        observe: () => () => {},
        read: async () => datumState.value,
        use: () => computed(() => datumState.value),
        refresh: vi.fn(),
      },
    };

    const wrapper = mount(ObjectList, {
      props: config as Record<string, unknown>,
      global: {
        plugins: [i18n],
        provide: {
          [panelContextKey as symbol]: panel,
          [panelMemberKey as symbol]: () => member,
          [projectionKey as symbol]: { slot: "maintainableApps", projection, inputs: {} },
        },
      },
    });
    await flushPromises();

    const rowActionTexts = (appId: string) => {
      const row = wrapper.findAll("tbody tr").find(tr => tr.text().includes(appId));
      expect(row, `expected rendered row for ${appId}`).toBeDefined();
      return row!.findAll("button").map(button => button.text().trim());
    };

    expect(rowActionTexts("app-registered-directory")).not.toContain("Export");
    expect(rowActionTexts("app-registered-portal")).not.toContain("Export");
    expect(rowActionTexts("app-custom-ops")).toContain("Export");
    expect(rowActionTexts("app-custom-ops")).not.toContain("Transfer to local maintenance");
    expect(rowActionTexts("app-managed-editable")).toContain("Export");
    expect(rowActionTexts("app-managed-editable")).toContain("Transfer to local maintenance");
    wrapper.unmount();
  });
});

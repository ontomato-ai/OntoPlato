import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, h, nextTick, provide, ref } from "vue";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import publicEn from "@ontomato/platform-core/locales/en";
import type { DirectPanelManifest } from "@ontomato/contracts/panel-manifest";
import type { DirectProjection } from "@ontomato/contracts/product-panels";
import { METRIC_VIEW, OBJECT_TYPE } from "@ontomato/contracts/panel-client-requests";
import { PRODUCT_PANEL } from "@ontomato/contracts/platform-object-types";
import { panelContextKey, type PanelContext } from "@ontomato/panel-runtime/core/context";
import { createDirectPanelInstance } from "@ontomato/panel-runtime/core/direct";
import PanelMember from "@ontomato/panel-runtime/core/PanelMember.vue";
import { createPanelText } from "@ontomato/panel-runtime/core/text";
import EntryLink from "../../../../../packages/apps-sdk/src/base/EntryLink.vue";
import ObjectRefCard from "../../../../../packages/apps-sdk/src/base/ObjectRefCard.vue";
import ProductAssetGraph from "../../../../../packages/apps-sdk/src/base/ProductAssetGraph.vue";
import type { ProductAssetGraphData, ProductAssetGraphTarget } from "../../../../../packages/apps-sdk/src/base/product-asset-graph-types";
import RecordTemplate from "../../../../../packages/apps-sdk/src/base/RecordTemplate.vue";
import TypedValue from "../../../../../packages/apps-sdk/src/base/TypedValue.vue";
import { provideEntryTargets } from "../../../../../packages/apps-sdk/src/base/entry-navigation";
import { noOperations } from "./panel-frame";

const cleanups: (() => void)[] = [];

afterEach(() => {
  while (cleanups.length) cleanups.pop()!();
  document.body.innerHTML = "";
});

function mountWithOpenable(
  renderRoot: () => unknown,
  options: {
    openablePaths: readonly string[];
    navigate?: (address: string) => Promise<void>;
    targets?: Record<string, string>;
  },
) {
  const openable = new Set(options.openablePaths);
  const navigate = options.navigate ?? vi.fn(async () => undefined);
  const canOpenEntry = (address: string) => {
    const bare = address.split("#", 1)[0]!.split("?", 1)[0]!;
    return openable.has(bare);
  };
  const container = document.createElement("div");
  document.body.append(container);
  const i18n = createI18n({
    legacy: false,
    locale: "en",
    fallbackLocale: "en",
    messages: { en: publicEn },
  });
  const app = createApp({
    setup() {
      provide(panelContextKey, {
        navigate,
        canOpenEntry,
        navigateBack: navigate,
        t: createPanelText({}, ref("en"), "en"),
        notify: vi.fn(),
        manifest: { state: {}, members: {} },
      } as unknown as PanelContext);
      if (options.targets) provideEntryTargets(options.targets);
      return () => renderRoot();
    },
  });
  app.use(i18n);
  app.use(ElementPlus);
  app.mount(container);
  cleanups.push(() => app.unmount());
  return { container, navigate };
}

describe("shared entry link & display degradation when target entry cannot be opened", () => {
  it("EntryLink renders a clickable link for openable targets and plain non-clickable text otherwise", async () => {
    const navigate = vi.fn(async () => undefined);
    const { container } = mountWithOpenable(
      () => h("div", [
        h(EntryLink, { to: "/permissions/roles/detail?selected=r1", label: "Analyst" }),
        h(EntryLink, { to: "/permissions/policies/detail?selected=p1", label: "Default Policy" }),
        h(EntryLink, {
          to: "/permissions/members?inspectPolicy=p1",
          label: "Inspect",
          appearance: "button",
          hideWhenUnavailable: true,
        }),
      ]),
      { openablePaths: ["/permissions/roles/detail"], navigate },
    );
    await nextTick();

    const links = container.querySelectorAll("a.sdk-entry-link, button.sdk-entry-link");
    expect(links).toHaveLength(1);
    expect(links[0]!.textContent?.trim()).toBe("Analyst");
    expect(links[0]!.getAttribute("href")).toBe("#/permissions/roles/detail?selected=r1");

    (links[0] as HTMLElement).click();
    await nextTick();
    expect(navigate).toHaveBeenCalledWith("/permissions/roles/detail?selected=r1");

    const plainText = container.querySelector(".sdk-entry-link-text");
    expect(plainText?.textContent?.trim()).toBe("Default Policy");
    expect(container.textContent).not.toContain("Inspect");
  });

  it("TypedValue and RecordTemplate degrade unopenable object references to plain text", async () => {
    const onNavigate = vi.fn();
    const metricRef = { kind: "reference" as const, className: METRIC_VIEW, primaryKey: "mv-1", label: "Revenue" };
    const roleRef = { kind: "reference" as const, className: "platform:Role", primaryKey: "r-1", label: "Viewer" };
    const { container } = mountWithOpenable(
      () => h("div", [
        h(TypedValue, { value: metricRef, onNavigate }),
        h(TypedValue, { value: [metricRef, roleRef], listStyle: "tags", onNavigate }),
        h(RecordTemplate, {
          template: "Metric {metric} for {role}",
          values: { metric: metricRef, role: roleRef },
          onNavigate,
        }),
      ]),
      {
        openablePaths: ["/permissions/roles/detail"],
        targets: {
          [METRIC_VIEW]: "/ontology/assets/metrics/detail",
          "platform:Role": "/permissions/roles/detail",
        },
      },
    );
    await nextTick();

    const linkButtons = [...container.querySelectorAll("button")].map((el) => el.textContent?.trim());
    // Role is openable (rendered as clickable button in tag list and RecordTemplate); Metric is NOT openable (plain text only).
    expect(linkButtons).toEqual(["Viewer", "Viewer"]);
    expect(container.textContent).toContain("Revenue");
    expect(container.textContent).toContain("Metric Revenue for Viewer");
  });

  it("ObjectRefCard degrades card to non-clickable div and hides action button when target entry is unopenable", async () => {
    const onNavigate = vi.fn();
    const metricRef = { className: METRIC_VIEW, primaryKey: "mv-1", label: "Revenue" };
    const roleRef = { className: "platform:Role", primaryKey: "r-1", label: "Analyst" };
    const { container } = mountWithOpenable(
      () => h("div", [
        h(ObjectRefCard, { reference: metricRef, appearance: "card", onNavigate }),
        h(ObjectRefCard, { reference: metricRef, appearance: "button", buttonLabel: "Open metric", onNavigate }),
        h(ObjectRefCard, { reference: roleRef, appearance: "card", onNavigate }),
      ]),
      {
        openablePaths: ["/permissions/roles/detail"],
        targets: {
          [METRIC_VIEW]: "/ontology/assets/metrics/detail",
          "platform:Role": "/permissions/roles/detail",
        },
      },
    );
    await nextTick();

    const cards = container.querySelectorAll(".sdk-object-ref-card");
    expect(cards).toHaveLength(2);
    // Unopenable metric card renders as non-clickable <div> without chevron.
    expect(cards[0]!.tagName).toBe("DIV");
    expect(cards[0]!.classList.contains("is-interactive")).toBe(false);
    expect(cards[0]!.querySelector(".sdk-object-ref-card-chevron")).toBeNull();
    // Unopenable button appearance is omitted.
    expect(container.querySelector(".sdk-object-ref-button")).toBeNull();
    // Openable role card remains a clickable <button> with chevron.
    expect(cards[1]!.tagName).toBe("BUTTON");
    expect(cards[1]!.classList.contains("is-interactive")).toBe(true);
    expect(cards[1]!.querySelector(".sdk-object-ref-card-chevron")).not.toBeNull();

    (cards[0] as HTMLElement).click();
    expect(onNavigate).not.toHaveBeenCalled();
    (cards[1] as HTMLElement).click();
    expect(onNavigate).toHaveBeenCalledWith(roleRef);
  });

  it("ObjectSummary degrades unopenable references to plain text while keeping openable references clickable", async () => {
    const manifest: DirectPanelManifest = {
      state: {},
      members: {
        summary: { target: { projectionId: "p-summary" } },
      },
    };
    const projection: DirectProjection = {
      id: "p-summary",
      name: "Summary",
      description: "",
      domainId: "d",
      ownerId: "o",
      revision: 1,
      createdAt: "",
      updatedAt: "",
      editable: false,
      visibility: "domain",
      componentId: "@ontomato/sdk:ObjectSummary",
      inputs: {},
      outputs: {},
      data: { record: { source: { object: { literal: { className: OBJECT_TYPE, primaryKey: "ot-1" } } }, read: "record", params: {} } },
      config: { showTitle: false, fields: ["metric", "role"] },
    };
    const instance = createDirectPanelInstance(manifest, {
      pageKey: "entry-openable-summary-test",
      url: () => "/summary",
      label: () => "Summary",
      text: createPanelText({}, ref("en"), "en"),
      ...noOperations,
      readProjection: async () => projection,
      read: async () => ({
        status: "ready",
        value: {
          primaryKey: "card-1",
          className: "platform:DashboardCard",
          label: "Card",
          fields: {
            metric: { kind: "reference", className: METRIC_VIEW, primaryKey: "mv-1", label: "Revenue" },
            role: { kind: "reference", className: "platform:Role", primaryKey: "r-1", label: "Analyst" },
          },
          fieldLabels: { metric: "Metric", role: "Role" },
        } as never,
      }),
      navigate: vi.fn(async () => undefined),
      canOpenEntry: (address: string) => address.split("?", 1)[0] === "/permissions/roles/detail",
    });
    const container = document.createElement("div");
    document.body.append(container);
    const i18n = createI18n({ legacy: false, locale: "en", fallbackLocale: "en", messages: { en: publicEn } });
    const app = createApp({
      setup() {
        provideEntryTargets({
          [METRIC_VIEW]: "/ontology/assets/metrics/detail",
          "platform:Role": "/permissions/roles/detail",
        });
        return () => h(PanelMember, { instance, member: "summary" });
      },
    });
    app.use(i18n);
    app.use(ElementPlus);
    app.mount(container);
    cleanups.push(() => {
      app.unmount();
    });
    await vi.waitFor(() => {
      expect(container.querySelectorAll("button.sdk-object-ref-link")).toHaveLength(1);
    });
    const refButtons = container.querySelectorAll("button.sdk-object-ref-link");
    expect(refButtons[0]!.textContent?.trim()).toBe("Analyst");

    const plainRefs = container.querySelectorAll(".sdk-object-ref-text");
    expect(plainRefs).toHaveLength(1);
    expect(plainRefs[0]!.textContent?.trim()).toBe("Revenue");
  });

  it("respects panel-provided entry target overrides via provideEntryTargets", async () => {
    const { container } = mountWithOpenable(
      () => h(EntryLink, {
        reference: { className: "platform:AgentDefinition", primaryKey: "ag-1", label: "Ops Agent" },
      }),
      {
        openablePaths: ["/agents/settings/detail"],
        targets: { "platform:AgentDefinition": "/agents/settings/detail" },
      },
    );
    await nextTick();
    const link = container.querySelector(".sdk-entry-link");
    expect(link?.textContent?.trim()).toBe("Ops Agent");
  });

  it("ObjectList degrades unopenable single and array reference cells to plain text while keeping openable references clickable", async () => {
    const manifest: DirectPanelManifest = {
      state: {},
      members: {
        list: { target: { projectionId: "p-list-refs" } },
      },
    };
    const projection: DirectProjection = {
      id: "p-list-refs",
      name: "Ref List",
      description: "",
      domainId: "d",
      ownerId: "o",
      revision: 1,
      createdAt: "",
      updatedAt: "",
      editable: false,
      visibility: "domain",
      componentId: "@ontomato/sdk:ObjectList",
      inputs: {},
      outputs: {},
      data: { rows: { source: { type: { kind: "PlatformObjectType", id: "platform:User" } }, read: "query", params: {} } },
      config: {
        layout: "table",
        searchable: false,
        showFooter: false,
        columns: [
          { key: "label", label: "Name" },
          { key: "metric", label: "Metric" },
          { key: "roles", label: "Roles", kind: "tags" },
        ],
      },
    };
    const onNavigate = vi.fn();
    const instance = createDirectPanelInstance(manifest, {
      pageKey: "entry-openable-object-list-refs",
      url: () => "/members",
      label: () => "Members",
      text: createPanelText({}, ref("en"), "en"),
      ...noOperations,
      readProjection: async () => projection,
      read: async () => ({
        status: "ready",
        value: {
          total: 2,
          rows: [
            {
              primaryKey: "u-1",
              className: "platform:User",
              label: "Alice",
              fields: {
                metric: { kind: "reference", className: METRIC_VIEW, primaryKey: "mv-1", label: "Revenue" },
                roles: [
                  { kind: "reference", className: "platform:Role", primaryKey: "r-1", label: "Analyst" },
                  { kind: "reference", className: "platform:PermissionPolicy", primaryKey: "pol-1", label: "Restricted Policy" },
                ],
              },
            },
            {
              primaryKey: "u-2",
              className: "platform:User",
              label: "Bob",
              fields: {
                metric: { kind: "reference", className: "platform:Role", primaryKey: "r-2", label: "Viewer" },
                roles: [],
              },
            },
          ],
        } as never,
      }),
      navigate: vi.fn(async () => undefined),
      canOpenEntry: (address: string) => address.split("?", 1)[0] === "/permissions/roles/detail",
    });
    const container = document.createElement("div");
    document.body.append(container);
    const i18n = createI18n({ legacy: false, locale: "en", fallbackLocale: "en", messages: { en: publicEn } });
    const app = createApp({
      setup() {
        provideEntryTargets({
          [METRIC_VIEW]: "/ontology/assets/metrics/detail",
          "platform:Role": "/permissions/roles/detail",
          "platform:PermissionPolicy": "/permissions/policies/detail",
        });
        return () => h(PanelMember, { instance, member: "list", onNavigate });
      },
    });
    app.use(i18n);
    app.use(ElementPlus);
    app.mount(container);
    cleanups.push(() => app.unmount());

    await vi.waitFor(() => {
      expect(container.querySelectorAll("tbody tr")).toHaveLength(2);
    });

    const refButtons = [...container.querySelectorAll<HTMLButtonElement>("button.sdk-object-ref-link")];
    expect(refButtons.map((btn) => btn.textContent?.trim())).toEqual(["Analyst", "Viewer"]);

    const plainRefs = [...container.querySelectorAll<HTMLElement>(".sdk-object-ref-text")];
    expect(plainRefs.map((el) => el.textContent?.trim())).toEqual(["Revenue", "Restricted Policy"]);

    // Clicking degraded text does not trigger navigate; clicking openable button does.
    plainRefs[0]!.click();
    plainRefs[1]!.click();
    expect(onNavigate).not.toHaveBeenCalled();

    refButtons[0]!.click();
    expect(onNavigate).toHaveBeenCalledWith(
      { className: "platform:Role", primaryKey: "r-1", label: "Analyst" },
      "roles",
    );
  });

  it("ObjectList disables unopenable openOutput row clicks while preserving in-page selection and @choose", async () => {
    // 1. Pure openOutput table without selection binding: unopenable row loses clickable styling and navigation.
    const pureNavigate = vi.fn(async () => undefined);
    const pureManifest: DirectPanelManifest = {
      state: {},
      members: {
        list: { target: { projectionId: "p-list-open-only" } },
      },
    };
    const pureProjection: DirectProjection = {
      id: "p-list-open-only",
      name: "Shortcuts",
      description: "",
      domainId: "d",
      ownerId: "o",
      revision: 1,
      createdAt: "",
      updatedAt: "",
      editable: false,
      visibility: "domain",
      componentId: "@ontomato/sdk:ObjectList",
      inputs: {},
      outputs: {},
      data: { rows: { source: { type: { kind: "PlatformObjectType", id: "platform:Favorite" } }, read: "list", params: {} } },
      config: {
        layout: "table",
        searchable: false,
        showFooter: false,
        pinPrimaryColumn: true,
        openOutput: "openPath",
        columns: [{ key: "label", label: "Name" }],
      },
    };
    const pureInstance = createDirectPanelInstance(pureManifest, {
      pageKey: "entry-openable-object-list-pure-open",
      url: () => "/home",
      label: () => "Home",
      text: createPanelText({}, ref("en"), "en"),
      ...noOperations,
      readProjection: async () => pureProjection,
      read: async () => ({
        status: "ready",
        value: [
          { primaryKey: "fav-1", className: "platform:Favorite", label: "Sales Board", fields: {}, outputs: { openPath: "/dashboards?id=1" } },
          { primaryKey: "fav-2", className: "platform:Favorite", label: "Admin Members", fields: {}, outputs: { openPath: "/permissions/members" } },
        ] as never,
      }),
      navigate: pureNavigate,
      canOpenEntry: (address: string) => address.split("?", 1)[0] === "/dashboards",
    });

    const container = document.createElement("div");
    document.body.append(container);
    const i18n = createI18n({ legacy: false, locale: "en", fallbackLocale: "en", messages: { en: publicEn } });
    const pureApp = createApp({
      render: () => h(PanelMember, { instance: pureInstance, member: "list" }),
    });
    pureApp.use(i18n);
    pureApp.use(ElementPlus);
    pureApp.mount(container);
    cleanups.push(() => pureApp.unmount());

    await vi.waitFor(() => {
      expect(container.querySelectorAll("tbody tr")).toHaveLength(2);
    });

    const pureRows = [...container.querySelectorAll<HTMLTableRowElement>("tbody tr")];
    expect(pureRows[0]!.classList.contains("is-non-selectable")).toBe(false);
    expect(pureRows[0]!.querySelector("button.sdk-object-list-primary-link")).not.toBeNull();
    expect(pureRows[1]!.classList.contains("is-non-selectable")).toBe(true);
    expect(pureRows[1]!.querySelector("button.sdk-object-list-primary-link")).toBeNull();

    pureRows[1]!.click();
    await nextTick();
    expect(pureNavigate).not.toHaveBeenCalled();

    pureRows[0]!.click();
    await nextTick();
    expect(pureNavigate).toHaveBeenCalledWith("/dashboards?id=1");

    // 2. openOutput combined with outputs.selected + @choose: unopenable row skips navigation but still selects and emits choose.
    const selectNavigate = vi.fn(async () => undefined);
    const onChoose = vi.fn();
    const selectManifest: DirectPanelManifest = {
      state: {
        picked: {
          type: { kind: "object", objectType: OBJECT_TYPE },
          personal: false,
          deepLink: false,
          external: false,
        },
      },
      members: {
        list: {
          target: { projectionId: "p-list-open-select" },
          outputs: { selected: { state: "picked" } },
        },
      },
    };
    const selectProjection: DirectProjection = {
      ...pureProjection,
      id: "p-list-open-select",
      outputs: { selected: { kind: "object", objectType: OBJECT_TYPE } },
      data: { rows: { source: { type: { kind: "PlatformObjectType", id: OBJECT_TYPE } }, read: "list", params: {} } },
      config: {
        layout: "table",
        searchable: false,
        showFooter: false,
        openOutput: "detailPath",
        columns: [{ key: "label", label: "Name" }],
      },
    };
    const selectInstance = createDirectPanelInstance(selectManifest, {
      pageKey: "entry-openable-object-list-select-open",
      url: () => "/browser",
      label: () => "Browser",
      text: createPanelText({}, ref("en"), "en"),
      ...noOperations,
      readProjection: async () => selectProjection,
      read: async () => ({
        status: "ready",
        value: [
          { primaryKey: "ord-1", className: OBJECT_TYPE, label: "Openable Order", fields: {}, outputs: { detailPath: "/browser/views?selected=ord-1" } },
          { primaryKey: "ord-2", className: OBJECT_TYPE, label: "Blocked Order", fields: {}, outputs: { detailPath: "/ontology/panels/detail?selected=ord-2" } },
        ] as never,
      }),
      navigate: selectNavigate,
      canOpenEntry: (address: string) => address.split("?", 1)[0] === "/browser/views",
    });

    const container2 = document.createElement("div");
    document.body.append(container2);
    const selectApp = createApp({
      render: () => h(PanelMember, { instance: selectInstance, member: "list", onChoose }),
    });
    selectApp.use(i18n);
    selectApp.use(ElementPlus);
    selectApp.mount(container2);
    cleanups.push(() => selectApp.unmount());

    await vi.waitFor(() => {
      expect(container2.querySelectorAll("tbody tr")).toHaveLength(2);
    });

    const selectRows = [...container2.querySelectorAll<HTMLTableRowElement>("tbody tr")];
    // Blocked row does not navigate, but still updates outputs.selected and emits choose.
    selectRows[1]!.click();
    await nextTick();
    expect(selectNavigate).not.toHaveBeenCalled();
    expect(selectInstance.state.values.value.picked).toEqual({ className: OBJECT_TYPE, primaryKey: "ord-2" });
    expect(onChoose).toHaveBeenCalledWith({ className: OBJECT_TYPE, primaryKey: "ord-2" });

    // Openable row navigates directly.
    selectRows[0]!.click();
    await nextTick();
    expect(selectNavigate).toHaveBeenCalledWith("/browser/views?selected=ord-1");
  });

  it("ObjectList reactively toggles row clickability when a panel passes rowOpenEntryPath for a cross-entry @choose", async () => {
    const allowed = ref(false);
    const onChoose = vi.fn();
    const manifest: DirectPanelManifest = {
      state: {},
      members: {
        relations: { target: { projectionId: "p-relations-cond" } },
      },
    };
    const projection: DirectProjection = {
      id: "p-relations-cond",
      name: "Relations",
      description: "",
      domainId: "d",
      ownerId: "o",
      revision: 1,
      createdAt: "",
      updatedAt: "",
      editable: false,
      visibility: "domain",
      componentId: "@ontomato/sdk:ObjectList",
      inputs: {},
      outputs: {},
      data: { rows: { source: { type: { kind: "PlatformObjectType", id: OBJECT_TYPE } }, read: "list", params: {} } },
      config: {
        layout: "table",
        searchable: false,
        showFooter: false,
        columns: [{ key: "label", label: "Relation" }],
      },
    };
    const instance = createDirectPanelInstance(manifest, {
      pageKey: "entry-openable-object-list-cond-choose",
      url: () => "/ontology/objects",
      label: () => "Objects",
      text: createPanelText({}, ref("en"), "en"),
      ...noOperations,
      readProjection: async () => projection,
      read: async () => ({
        status: "ready",
        value: [
          { primaryKey: "rel-1", className: OBJECT_TYPE, label: "Order -> Item", fields: {} },
        ] as never,
      }),
      navigate: vi.fn(async () => undefined),
      canOpenEntry: (address: string) => allowed.value && address.split("?", 1)[0] === "/ontology/relations/detail",
    });
    const container = document.createElement("div");
    document.body.append(container);
    const i18n = createI18n({ legacy: false, locale: "en", fallbackLocale: "en", messages: { en: publicEn } });
    const app = createApp({
      render: () => h(PanelMember, {
        instance,
        member: "relations",
        values: { rowOpenEntryPath: "/ontology/relations/detail" },
        onChoose,
      }),
    });
    app.use(i18n);
    app.use(ElementPlus);
    app.mount(container);
    cleanups.push(() => app.unmount());

    await vi.waitFor(() => {
      expect(container.querySelectorAll("tbody tr")).toHaveLength(1);
    });

    const row = container.querySelector<HTMLTableRowElement>("tbody tr")!;
    // Unopenable: row renders as non-selectable and clicking does not emit choose.
    expect(row.classList.contains("is-non-selectable")).toBe(true);
    row.click();
    await nextTick();
    expect(onChoose).not.toHaveBeenCalled();

    // Once entry becomes openable, row reactively becomes clickable and emits choose.
    allowed.value = true;
    await nextTick();
    expect(row.classList.contains("is-non-selectable")).toBe(false);
    row.click();
    await nextTick();
    expect(onChoose).toHaveBeenCalledWith({ className: OBJECT_TYPE, primaryKey: "rel-1" });
  });

  it("ProductAssetGraph removes interactive attributes and click/Enter navigation on unopenable nodes", async () => {
    const graph: ProductAssetGraphData = {
      nodes: [
        { id: "asset:app-1", assetId: "app-1", name: "Ops Suite", kind: "application", category: "bundle" },
        { id: "asset:page-1", assetId: "page-1", name: "Overview Panel", kind: "page", category: "composition" },
        { id: "asset:proj-1", assetId: "proj-1", name: "Order List", kind: "object-projection", category: "element" },
      ],
      edges: [
        { source: "asset:app-1", target: "asset:page-1", relation: "contains" },
        { source: "asset:page-1", target: "asset:proj-1", relation: "contains" },
      ],
    };
    const opened: ProductAssetGraphTarget[] = [];
    const navigated: ProductAssetGraphTarget[] = [];
    const { container } = mountWithOpenable(
      () => h(ProductAssetGraph, {
        graph,
        onOpen: (target: ProductAssetGraphTarget) => opened.push(target),
        onNavigate: (target: ProductAssetGraphTarget) => navigated.push(target),
      }),
      {
        openablePaths: ["/ontology/panels/detail"],
        targets: {
          "platform:Application": "/ontology/applications/detail",
          [PRODUCT_PANEL]: "/ontology/panels/detail",
          "platform:ProductProjection": "/ontology/projections/detail",
        },
      },
    );
    await nextTick();

    const appNode = container.querySelector<SVGGElement>("[data-product-graph-node='asset:app-1']")!;
    const pageNode = container.querySelector<SVGGElement>("[data-product-graph-node='asset:page-1']")!;
    const projNode = container.querySelector<SVGGElement>("[data-product-graph-node='asset:proj-1']")!;

    // Unopenable nodes lose is-asset, role, tabindex, and click/Enter activation while keeping their labels.
    for (const blocked of [appNode, projNode]) {
      expect(blocked.classList.contains("is-asset")).toBe(false);
      expect(blocked.getAttribute("role")).toBeNull();
      expect(blocked.getAttribute("tabindex")).toBeNull();
      blocked.dispatchEvent(new MouseEvent("click", { bubbles: true }));
      blocked.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    }
    expect(appNode.textContent).toContain("Ops Suite");
    expect(projNode.textContent).toContain("Order List");
    expect(opened).toHaveLength(0);
    expect(navigated).toHaveLength(0);

    // Openable node retains is-asset, role="link", tabindex="0", and emits open/navigate on click and Enter.
    expect(pageNode.classList.contains("is-asset")).toBe(true);
    expect(pageNode.getAttribute("role")).toBe("link");
    expect(pageNode.getAttribute("tabindex")).toBe("0");
    pageNode.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    expect(opened).toHaveLength(1);
    expect(opened[0]).toMatchObject({ assetId: "page-1", className: PRODUCT_PANEL, primaryKey: "page-1" });
    expect(navigated).toEqual(opened);

    pageNode.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(opened).toHaveLength(2);
  });

  it("does not guess platform routes for unmapped references", async () => {
    const onNavigate = vi.fn();
    const canOpenCalls: string[] = [];
    const metricRef = { kind: "reference" as const, className: METRIC_VIEW, primaryKey: "mv-1", label: "Revenue" };
    const customerRef = { kind: "reference" as const, className: "Order", primaryKey: "ord-1", label: "Order #1" };
    const container = document.createElement("div");
    document.body.append(container);
    const i18n = createI18n({ legacy: false, locale: "en", fallbackLocale: "en", messages: { en: publicEn } });
    const app = createApp({
      setup() {
        provide(panelContextKey, {
          navigate: vi.fn(async () => undefined),
          canOpenEntry: (address: string) => {
            canOpenCalls.push(address);
            return false;
          },
          navigateBack: vi.fn(async () => undefined),
          t: createPanelText({}, ref("en"), "en"),
          notify: vi.fn(),
          manifest: { state: {}, members: {} },
        } as unknown as PanelContext);
        return () => h("div", [
          h(TypedValue, { value: metricRef, onNavigate }),
          h(TypedValue, { value: customerRef, onNavigate }),
        ]);
      },
    });
    app.use(i18n);
    app.use(ElementPlus);
    app.mount(container);
    cleanups.push(() => app.unmount());
    await nextTick();

    expect(canOpenCalls).toEqual([]);
    const buttons = [...container.querySelectorAll<HTMLButtonElement>("button")];
    expect(buttons.map((el) => el.textContent?.trim())).toEqual(["Revenue", "Order #1"]);
  });

  it("ObjectList gates declarative local rowActions with openEntryPath", async () => {
    const allowed = ref(false);
    const onRowAction = vi.fn();
    const manifest: DirectPanelManifest = {
      state: {},
      members: {
        panels: { target: { projectionId: "p-used-panels" } },
      },
    };
    const projection: DirectProjection = {
      id: "p-used-panels",
      name: "Used Panels",
      description: "",
      domainId: "d",
      ownerId: "o",
      revision: 1,
      createdAt: "",
      updatedAt: "",
      editable: false,
      visibility: "domain",
      componentId: "@ontomato/sdk:ObjectList",
      inputs: {},
      outputs: {},
      data: { rows: { source: { type: { kind: "PlatformObjectType", id: OBJECT_TYPE } }, read: "list", params: {} } },
      config: {
        layout: "table",
        searchable: false,
        showFooter: false,
        columns: [{ key: "label", label: "Panel" }],
        rowActions: {
          maxVisible: 1,
          items: [
            {
              kind: "local",
              id: "openPanel",
              label: "Open panel",
              openEntryPath: "/ontology/panels/detail",
            },
          ],
        },
      },
    };
    const instance = createDirectPanelInstance(manifest, {
      pageKey: "entry-openable-local-row-action",
      url: () => "/ontology/applications/detail",
      label: () => "App Detail",
      text: createPanelText({}, ref("en"), "en"),
      ...noOperations,
      readProjection: async () => projection,
      read: async () => ({
        status: "ready",
        value: [
          { primaryKey: "panel-1", className: PRODUCT_PANEL, label: "Overview", fields: {} },
        ] as never,
      }),
      navigate: vi.fn(async () => undefined),
      canOpenEntry: (address: string) => allowed.value && address.split("?", 1)[0] === "/ontology/panels/detail",
    });
    const container = document.createElement("div");
    document.body.append(container);
    const i18n = createI18n({ legacy: false, locale: "en", fallbackLocale: "en", messages: { en: publicEn } });
    const app = createApp({
      render: () => h(PanelMember, { instance, member: "panels", onRowAction }),
    });
    app.use(i18n);
    app.use(ElementPlus);
    app.mount(container);
    cleanups.push(() => app.unmount());

    await vi.waitFor(() => {
      expect(container.querySelectorAll("tbody tr")).toHaveLength(1);
    });
    expect(container.textContent).not.toContain("Open panel");

    allowed.value = true;
    await nextTick();
    const actionButton = [...container.querySelectorAll<HTMLButtonElement>("button")]
      .find((el) => el.textContent?.trim() === "Open panel");
    expect(actionButton).toBeTruthy();
    actionButton!.click();
    await nextTick();
    expect(onRowAction).toHaveBeenCalledWith(expect.objectContaining({ id: "openPanel" }));
  });
});

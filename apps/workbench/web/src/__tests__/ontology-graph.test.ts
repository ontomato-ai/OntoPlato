import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { builtinPanelDir } from "@ontomato/builtin-panels";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick } from "vue";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { panelAuthoringManifestSchema } from "@ontomato/contracts/panel-authoring";
import { definePanel, type PanelManifest } from "@ontomato/contracts/panel-manifest";
import { panelAddress, type ProductPanelReadRequest } from "@ontomato/contracts/panel-host";
import { builtinProductProjectionInputSchema, type ProductProjection } from "@ontomato/contracts/product-panels";
import { OBJECT_TYPE } from "@ontomato/contracts/platform-object-types";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type {
  GraphCanvasEdge,
  GraphCanvasNode,
  GraphCanvasStyleOverrides,
} from "@ontomato/foundation-ui/graph/g6";
import { provideUnsavedChanges } from "@ontomato/platform-shell";
import { useApplicationCatalog } from "../../../../../packages/platform-web/src/catalog";
import PanelApplicationRoute from "../../../../../packages/platform-web/src/pages/PanelApplicationRoute.vue";
import { useTemplateCompiler } from "@ontomato/panel-runtime";
import { baseComponents } from "../../../../../packages/apps-sdk/src/base-components";
import AppMenu from "../../../../../packages/apps-sdk/src/base/AppMenu.vue";
import {
  APPLICATION_ENTRY_PATH,
  installPlatform,
  leaveFrame,
  mountPlatformPage,
  nothingAt,
  panelRecord,
  panelSnapshot,
  panelUse,
  type Sent,
} from "./panel-frame";

/*
 * Built-in ontology-graph panel contract (OG-08 / OG-10 / OG-11):
 * - OG-08: Main graph member uses OntologyTypeGraph with 5px node strokes, 6px/7px selected/path strokes,
 *   4px selected/path edge strokes, and 0.16 node / 0.12 edge non-match dimming.
 * - OG-10: PNG export passes solid background to G6 exportImage and downloads with dated `ontology-graph-YYYY-MM-DD.png`.
 * - OG-11: Technical/stack read errors are sanitized to reader-safe text and same-target reread failures keep
 *   previous content visible under an inline retry banner.
 */

const graphCanvasState = {
  nodes: [] as readonly GraphCanvasNode[],
  edges: [] as readonly GraphCanvasEdge[],
  styleOverrides: undefined as GraphCanvasStyleOverrides | undefined,
  exportCalls: [] as Array<Record<string, unknown> | undefined>,
  fitCalls: [] as Array<{ nodes: string[]; options: Record<string, unknown> }>,
};
const savedFiles: Array<{ mime: string; suggestedName: string; size: number }> = [];

vi.mock("@ontomato/panel-runtime/core/save-file", () => ({
  savePanelFile: (file: { bytes: Uint8Array; mime: string; suggestedName: string }) => {
    savedFiles.push({ mime: file.mime, suggestedName: file.suggestedName, size: file.bytes.byteLength });
  },
}));

vi.mock("@ontomato/foundation-ui/graph/g6", async () => {
  const actual = await vi.importActual<typeof import("@ontomato/foundation-ui/graph/g6")>(
    "@ontomato/foundation-ui/graph/g6",
  );
  const G6GraphCanvas = defineComponent({
    name: "G6GraphCanvas",
    props: {
      label: { type: String, required: true },
      nodes: { type: Array, default: () => [] },
      edges: { type: Array, default: () => [] },
      selected: { type: Array, default: () => [] },
      selectedEdges: { type: Array, default: () => [] },
      styleOverrides: { type: Object, default: undefined },
    },
    emits: ["update:selected", "update:selected-edges", "blank", "move", "connect", "activate", "viewport"],
    setup(props, { expose }) {
      expose({
        fit: async (options: Record<string, unknown>) => {
          graphCanvasState.fitCalls.push({ nodes: (props.nodes as GraphCanvasNode[]).map(node => node.id), options });
          return true;
        },
        focus: async () => undefined,
        zoomBy: async () => 1,
        relayout: async () => undefined,
        exportImage: async (options?: Record<string, unknown>) => {
          graphCanvasState.exportCalls.push(options);
          return new Blob(["png"], { type: "image/png" });
        },
      });
      return () => {
        graphCanvasState.nodes = props.nodes as readonly GraphCanvasNode[];
        graphCanvasState.edges = props.edges as readonly GraphCanvasEdge[];
        graphCanvasState.styleOverrides = props.styleOverrides as GraphCanvasStyleOverrides | undefined;
        return h("div", { class: "mock-g6-canvas" });
      };
    },
  });
  return { ...actual, G6GraphCanvas };
});

const appId = "ontology";
const use = panelUse(
  "ontology-playground",
  "ontology-playground",
  "builtin-product-ontology-graph",
  "/ontology/playground",
);

const dir = builtinPanelDir("ontology-graph");
const source = JSON.parse(readFileSync(resolve(dir, "panel.json"), "utf8"));
const html = readFileSync(resolve(dir, "panel.html"), "utf8");
const module = readFileSync(resolve(dir, "panel.mjs"), "utf8");
const projectionFile = JSON.parse(readFileSync(resolve(dir, "projections.json"), "utf8")) as {
  id: string; input: Record<string, unknown>;
}[];
const { members: manifestMembers, ...manifest } = panelAuthoringManifestSchema.parse(source.manifest);
// This harness reads the business ontology only: the four-layer projections never place here.
const businessProjections = projectionFile.filter(({ id }) => !id.includes("capability"));
const projections = new Map<string, ProductProjection>(businessProjections.map(({ id, input }) => [id, {
  ...builtinProductProjectionInputSchema.parse(input),
  id,
  domainId: null,
  ownerId: null,
  editable: false,
  revision: 1,
  createdAt: "2026-11-26T00:00:00Z",
  updatedAt: "2026-11-26T00:00:00Z",
} as ProductProjection]));
const projectionComponents = [...new Set(businessProjections.map(({ input }) => String(input.componentId).split(":").at(-1)!))];

const ontologyGraphPanel = {
  // The parsed authoring members keep their authoring shape; the formal manifest takes the resolved ones.
  ...panelRecord(use.panelId, "Ontology graph", definePanel({ ...manifest, members: manifestMembers as PanelManifest["members"] })),
  visibility: "platform" as const,
  domainId: null,
  ownerId: null,
  editable: false as const,
  content: {
    html,
    module,
    messages: source.content.messages,
  },
};

const sampleObjects = [
  {
    primaryKey: "Order",
    label: "订单",
    fields: {
      className: "Order",
      showName: "订单",
      classDesc: "客户销售订单",
      searchableAttributes: "Order 订单",
    },
  },
  {
    primaryKey: "Customer",
    label: "客户",
    fields: {
      className: "Customer",
      showName: "客户",
      classDesc: "企业与个人客户",
      searchableAttributes: "Customer 客户",
    },
  },
];

const sampleRelations = [
  {
    primaryKey: "placedBy",
    label: "下单客户",
    fields: {
      relationship: "placedBy",
      desc: "下单客户",
      fromclass: "Order",
      toclass: "Customer",
      fromObject: { kind: "reference" as const, className: OBJECT_TYPE, primaryKey: "Order", label: "订单" },
      toObject: { kind: "reference" as const, className: OBJECT_TYPE, primaryKey: "Customer", label: "客户" },
    },
  },
];

const sampleAttributes = [
  {
    primaryKey: JSON.stringify(["Order", "id"]),
    label: "订单编号",
    fields: {
      name: "id",
      showName: "订单编号",
      type: "STRING",
      primaryKey: "true",
      businessKey: "true",
      enable: "true",
    },
  },
];

type DataReadRequest = Extract<ProductPanelReadRequest, { dataName: string }>;
type PageControllerHandle = {
  applyState(patch: Readonly<Record<string, RuntimeJsonValue>>): void;
};

function mountOntologyGraph(options: {
  initialState?: Record<string, unknown>;
  onRead?: (body: DataReadRequest) => Response | Promise<Response> | undefined;
  fromSidebar?: boolean;
} = {}) {
  graphCanvasState.nodes = [];
  graphCanvasState.edges = [];
  graphCanvasState.styleOverrides = undefined;
  graphCanvasState.exportCalls = [];
  graphCanvasState.fitCalls = [];
  savedFiles.length = 0;

  let controller: PageControllerHandle | null = null;
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/ontology", component: { render: () => null } },
      {
        path: use.path,
        component: PanelApplicationRoute,
        props: {
          applicationId: appId,
          registerPageController(next: PageControllerHandle) {
            controller = next;
            return () => {
              if (controller === next) controller = null;
            };
          },
        },
      },
      { path: "/ontology/panels/detail", component: { render: () => h("div", { class: "mock-panel-detail" }) } },
      { path: "/ontology/projections/detail", component: { render: () => h("div", { class: "mock-projection-detail" }) } },
      { path: "/ontology/applications/detail", component: { render: () => h("div", { class: "mock-app-detail" }) } },
      { path: "/ontology/agents/detail", component: { render: () => h("div", { class: "mock-agent-detail" }) } },
      { path: "/ontology/visual-modeling", component: { render: () => h("div", { class: "mock-visual-modeling" }) } },
    ],
  });

  const panelProjections = Object.fromEntries([...projections].map(([id, projection]) => [id, { status: "ready", projection }]));
  const sent = installPlatform((request: Sent) => {
    const { path } = request;
    if (path === APPLICATION_ENTRY_PATH) {
      return Response.json({
        applicationId: appId, use, allowStandalone: true, frame: null,
        content: { panel: ontologyGraphPanel, projections: panelProjections },
        menu: { singleEntry: true, groups: [], panelUses: [use] },
      });
    }
    if (path === `/api/data-query/platform/applications/${appId}/panel-uses`) {
      return Response.json({
        data: { applicationId: appId, entry: { path: "/ontology", renderer: "panels" }, panelUses: [use] },
      });
    }
    if (path === `/api/product-panels/${ontologyGraphPanel.id}`) {
      const bundle = new URLSearchParams(request.search).has("includeProjections");
      return Response.json({
        panel: ontologyGraphPanel,
        ...(bundle && { projections: panelProjections }),
      });
    }
    if (path === `/api/product-panels/${ontologyGraphPanel.id}/snapshot`) {
      return panelSnapshot(ontologyGraphPanel, Object.fromEntries(projections), request);
    }
    if (path.startsWith("/api/product-projections/")) {
      return Response.json({ projection: projections.get(path.split("/").at(-1)!) });
    }
    if (path === "/api/product-panels/read") {
      const body = request.body as ProductPanelReadRequest;
      const member = body.memberPath[0]?.member;
      if ("operations" in body) {
        return Response.json({ status: "ready", value: {} });
      }
      const custom = options.onRead?.(body);
      if (custom) return custom;
      if (member === "objectStats") return Response.json({ status: "ready", value: { rows: [], total: sampleObjects.length } });
      if (member === "attributeStats") return Response.json({ status: "ready", value: { rows: [], total: sampleAttributes.length } });
      if (member === "relationStats") return Response.json({ status: "ready", value: { rows: [], total: sampleRelations.length } });
      if (member === "objectList" || (member === "graph" && body.dataName === "nodes") || member === "pathFromPicker" || member === "pathToPicker") {
        return Response.json({ status: "ready", value: sampleObjects });
      }
      if (member === "relationList" || (member === "graph" && body.dataName === "edges")) {
        return Response.json({ status: "ready", value: sampleRelations });
      }
      if ((member === "objectHeader" || member === "objectDesc") && body.dataName === "record") {
        const pk = (body.inputs.target as { primaryKey?: string } | undefined)?.primaryKey ?? "";
        const found = sampleObjects.find((item) => item.primaryKey === pk);
        return found ? Response.json({ status: "ready", value: found }) : Response.json({ status: "empty" });
      }
      if (member === "objectAttributes" && body.dataName === "rows") {
        return Response.json({ status: "ready", value: sampleAttributes });
      }
      if (member === "objectRelations" && body.dataName === "rows") {
        return Response.json({ status: "ready", value: sampleRelations });
      }
      if ((member === "relationHeader" || member === "relationFrom" || member === "relationTo" || member === "relationName") && body.dataName === "record") {
        const pk = (body.inputs.target as { primaryKey?: string } | undefined)?.primaryKey ?? "";
        const found = sampleRelations.find((item) => item.primaryKey === pk);
        return found ? Response.json({ status: "ready", value: found }) : Response.json({ status: "empty" });
      }
      return Response.json({ status: "empty" });
    }
    return nothingAt(request);
  }, router);

  return {
    router,
    sent,
    controller: () => controller,
    async open() {
      useApplicationCatalog().applications.value = [
        {
          id: appId,
          kind: "product",
          names: { en: "Ontology" },
          descriptions: {},
          icon: "ontology",
          rail: "apps",
          category: "build",
          sort: 0,
          entry: { path: "/ontology", renderer: "panels" },
          scheduleAdapter: null,
          releaseId: null,
          entryPaths: [use.path, "/browser/data"],
          panelUses: [use],
        },
      ];
      await router.push(options.fromSidebar ? "/ontology" : panelAddress(use.path, options.initialState ?? {}, ontologyGraphPanel.manifest));
      const Shell = defineComponent({
        setup() {
          provideUnsavedChanges(async () => true);
          return () => options.fromSidebar
            ? h("main", [
                h(AppMenu, {
                  groups: [{ key: "facts", label: "Facts", items: [{ id: use.path, label: "Ontology graph" }] }],
                  onSelect: path => { void router.push(path); },
                }),
                h(RouterView),
              ])
            : h(RouterView);
        },
      });
      const page = mountPlatformPage(() => h(Shell), router);
      if (options.fromSidebar) page.element.querySelector<HTMLButtonElement>(".page-row")!.click();
      return page;
    },
  };
}

const waitFor = <T>(check: () => T | Promise<T>) => vi.waitFor(check);

beforeAll(async () => {
  await Promise.all([
    useTemplateCompiler(),
    ...projectionComponents.map((name) => {
      const load = baseComponents[name as keyof typeof baseComponents];
      return load ? load() : Promise.resolve();
    }),
  ]);
});

afterEach(() => {
  leaveFrame();
  vi.restoreAllMocks();
});

describe("ontology-graph builtin panel (OG-08 / OG-10 / OG-11)", () => {
  it("switches model layers for lists, counts, graph edges and path choices without keeping a stale selection", async () => {
    const document = { primaryKey: "episteme_document", label: "Document", fields: { className: "episteme_document" } };
    const version = { primaryKey: "episteme_version", label: "Version", fields: { className: "episteme_version" } };
    const knowledgeEdge = { primaryKey: "hasVersion", label: "Version", fields: { fromclass: "episteme_document", toclass: "episteme_version" } };
    const reads: DataReadRequest[] = [];
    const harness = mountOntologyGraph({
      initialState: { modelLayer: "business", objectType: { className: OBJECT_TYPE, primaryKey: "Order" } },
      onRead(body) {
        reads.push(body);
        const slot = body.memberPath[0]?.member;
        const knowledge = body.inputs.modelLayer === "knowledge";
        if (slot === "graph" || slot === "objectList" || slot === "pathFromPicker" || slot === "pathToPicker") {
          return Response.json({ status: "ready", value: body.dataName === "edges"
            ? (knowledge ? [knowledgeEdge] : sampleRelations)
            : (knowledge ? [document, version] : sampleObjects) });
        }
        if (slot === "relationList" || slot === "relationEdges") {
          return Response.json({ status: "ready", value: knowledge ? [knowledgeEdge] : sampleRelations });
        }
      },
    });
    const { app, element } = await harness.open();
    try {
      await waitFor(() => expect(graphCanvasState.nodes.some(node => node.id === "Order")).toBe(true));
      const knowledgeTab = [...element.querySelectorAll<HTMLElement>(".og-model-tabs .sdk-segmented-option")]
        .find(node => node.textContent?.trim() === "Knowledge model");
      expect(knowledgeTab).toBeDefined();
      knowledgeTab!.click();
      await waitFor(() => expect(graphCanvasState.nodes.map(node => node.id).sort())
        .toEqual(["episteme_document", "episteme_version"]));
      expect(graphCanvasState.edges.map(edge => edge.id)).toEqual(["hasVersion"]);
      await waitFor(() => expect(graphCanvasState.fitCalls.some(call =>
        call.nodes.includes("episteme_document") && call.nodes.includes("episteme_version") && call.options.keepNames !== true,
      )).toBe(true));
      expect(harness.router.currentRoute.value.query.objectType).toBeUndefined();
      for (const member of ["objectStats", "attributeStats", "relationStats", "objectList", "relationList", "graph", "pathFromPicker", "pathToPicker"]) {
        expect(reads.some(read => read.memberPath[0]?.member === member && read.inputs.modelLayer === "knowledge"), member).toBe(true);
      }
    } finally {
      app.unmount();
    }
  });

  it("uses the record's layer for an old knowledge deep link without requesting the combined model", async () => {
    const document = {
      primaryKey: "episteme_document", label: "Document", fields: { className: "episteme_document" },
      outputs: { modelLayer: "knowledge" },
    };
    const reads: DataReadRequest[] = [];
    const harness = mountOntologyGraph({
      initialState: { modelLayer: "all", objectType: { className: OBJECT_TYPE, primaryKey: document.primaryKey } },
      onRead(body) {
        reads.push(body);
        const slot = body.memberPath[0]?.member;
        if (slot === "objectHeader") return Response.json({ status: "ready", value: document });
        if ((slot === "graph" && body.dataName === "nodes") || slot === "objectList") {
          return Response.json({ status: "ready", value: body.inputs.modelLayer === "knowledge" ? [document] : sampleObjects });
        }
      },
    });
    const { app } = await harness.open();
    try {
      await waitFor(() => expect(harness.router.currentRoute.value.query.modelLayer).toBe("knowledge"));
      await waitFor(() => expect(graphCanvasState.nodes.map(node => node.id)).toEqual([document.primaryKey]));
      expect(harness.router.currentRoute.value.query.objectType).toBeDefined();
      expect(reads.some(read => read.inputs.modelLayer === "all")).toBe(false);
    } finally {
      app.unmount();
    }
  });

  it("toggles full screen without replacing the graph and follows browser exit", async () => {
    const harness = mountOntologyGraph();
    const { app, element } = await harness.open();
    const fullscreenDescriptor = Object.getOwnPropertyDescriptor(document, "fullscreenElement");
    const exitDescriptor = Object.getOwnPropertyDescriptor(document, "exitFullscreen");
    let fullscreenElement: Element | null = null;
    Object.defineProperty(document, "fullscreenElement", { configurable: true, get: () => fullscreenElement });
    const changeFullscreen = (next: Element | null) => {
      fullscreenElement = next;
      document.dispatchEvent(new Event("fullscreenchange"));
    };
    Object.defineProperty(document, "exitFullscreen", {
      configurable: true,
      value: vi.fn(async () => changeFullscreen(null)),
    });
    try {
      await waitFor(() => expect(graphCanvasState.nodes).toHaveLength(2));
      const frame = element.querySelector<HTMLElement>(".sdk-ontology-type-graph")!;
      const canvas = frame.querySelector(".mock-g6-canvas");
      const toggle = frame.querySelector<HTMLButtonElement>("[data-graph-action='fullscreen']")!;
      frame.requestFullscreen = vi.fn(async () => changeFullscreen(frame));
      toggle.click();
      await waitFor(() => expect(toggle.getAttribute("aria-pressed")).toBe("true"));
      expect(fullscreenElement).toBe(frame);
      expect(frame.querySelector(".mock-g6-canvas")).toBe(canvas);
      toggle.click();
      await waitFor(() => expect(toggle.getAttribute("aria-pressed")).toBe("false"));
      expect(fullscreenElement).toBeNull();
      toggle.click();
      await waitFor(() => expect(fullscreenElement).toBe(frame));
      // Escape and the browser's own exit control report the same fullscreenchange event.
      changeFullscreen(null);
      await waitFor(() => expect(toggle.getAttribute("aria-pressed")).toBe("false"));
      frame.requestFullscreen = vi.fn(async () => { throw new Error("Fullscreen denied"); });
      toggle.click();
      await waitFor(() => expect(toggle.getAttribute("aria-pressed")).toBe("true"));
      expect(frame.querySelector(".mock-g6-canvas")).toBe(canvas);
      toggle.click();
      await waitFor(() => expect(toggle.getAttribute("aria-pressed")).toBe("false"));
    } finally {
      app.unmount();
      if (fullscreenDescriptor) Object.defineProperty(document, "fullscreenElement", fullscreenDescriptor);
      else Reflect.deleteProperty(document, "fullscreenElement");
      if (exitDescriptor) Object.defineProperty(document, "exitFullscreen", exitDescriptor);
      else Reflect.deleteProperty(document, "exitFullscreen");
    }
  });

  it("OG-08 / OG-10: wires OntologyTypeGraph styling overrides and solid-background dated PNG export", async () => {
    expect(businessProjections.find(({ id }) => id === "builtin-product-b24e84c6-ca27-4ed9-8479-79b076b0f378")?.input.componentId)
      .toBe("@ontomato/sdk:OntologyTypeGraph");

    const harness = mountOntologyGraph();
    const { app, element } = await harness.open();
    try {
      await waitFor(() => {
        expect(graphCanvasState.nodes).toHaveLength(2);
        expect(graphCanvasState.edges).toHaveLength(1);
      });

      // OG-08: Exact OntologyTypeGraph fixed visual language.
      expect(graphCanvasState.styleOverrides).toEqual({
        nodeLineWidth: 5,
        highlightedNodeLineWidth: 7,
        selectedNodeLineWidth: 6,
        nodeShadowBlur: 12,
        nodeLabelOffsetY: 8,
        mutedNodeOpacity: 0.16,
        edgeLineWidth: 2,
        highlightedEdgeLineWidth: 4,
        selectedEdgeLineWidth: 4,
        mutedEdgeOpacity: 0.12,
        edgeLabelShape: "plain",
        edgeLabelFontSize: 11,
        edgeLabelRadius: 4,
      });

      // OG-10: PNG download passes solid exportBackground and saves under dated ontology-graph-YYYY-MM-DD.png.
      const downloadBtn = element.querySelector<HTMLButtonElement>("[data-graph-action='download']");
      expect(downloadBtn).not.toBeNull();
      downloadBtn!.click();
      await waitFor(() => {
        expect(graphCanvasState.exportCalls).toHaveLength(1);
        expect(savedFiles).toHaveLength(1);
      });
      expect(graphCanvasState.exportCalls[0]).toMatchObject({ background: expect.any(String) });
      expect((graphCanvasState.exportCalls[0] as { background?: string }).background?.trim().length).toBeGreaterThan(0);
      expect(savedFiles[0]!.mime).toBe("image/png");
      expect(savedFiles[0]!.suggestedName).toMatch(/^ontology-graph-\d{4}-\d{2}-\d{2}\.png$/);
    } finally {
      app.unmount();
    }
  });

  it("OG-11: sanitizes raw backend stack traces to reader-safe error text and preserves loaded graph on reread failure", async () => {
    let failGraph = true;
    const harness = mountOntologyGraph({
      onRead: (body) => {
        if (body.memberPath[0]?.member === "graph" && body.dataName === "nodes" && failGraph) {
          return Response.json({
            status: "error",
            error: {
              code: "UPSTREAM_UNAVAILABLE",
              detail: "Error: ECONNREFUSED 192.0.2.12:8080\n    at fetch (http://internal-service:8080/api)",
            },
          });
        }
        return undefined;
      },
    });
    const { app, element } = await harness.open();
    try {
      // Initial read failure hides empty canvas and renders reader-safe error without technical stack text.
      await waitFor(() => {
        const banner = element.querySelector("[data-graph-read-error]");
        expect(banner).not.toBeNull();
        expect(banner!.textContent).toContain("Unable to read the ontology graph right now");
        expect(banner!.textContent).not.toContain("ECONNREFUSED");
        expect(banner!.textContent).not.toContain("192.0.2.12");
      });
      expect(element.querySelector<HTMLElement>(".og-grid")?.style.display).toBe("none");

      // Retry succeeds and loads the graph workspace.
      failGraph = false;
      const retryBtn = element.querySelector<HTMLButtonElement>("[data-graph-read-error] button")!;
      retryBtn.click();
      await waitFor(() => {
        expect(element.querySelector("[data-graph-read-error]")).toBeNull();
        expect(graphCanvasState.nodes).toHaveLength(2);
      });
      expect(element.querySelector<HTMLElement>(".og-grid")?.style.display).not.toBe("none");

      // Subsequent reread failure preserves the workspace and previous nodes while showing a compact reader-safe banner.
      failGraph = true;
      const headerRefreshBtn = element.querySelector<HTMLButtonElement>("button[aria-label='Refresh']")!;
      headerRefreshBtn.click();
      await waitFor(() => {
        const banner = element.querySelector("[data-graph-read-error]");
        expect(banner).not.toBeNull();
        expect(banner!.textContent).toContain("Unable to read the ontology graph right now");
        expect(banner!.textContent).not.toContain("ECONNREFUSED");
      });
      expect(element.querySelector<HTMLElement>(".og-grid")?.style.display).not.toBe("none");
      expect(graphCanvasState.nodes).toHaveLength(2);
    } finally {
      app.unmount();
    }
  });

  it("OG-12: opens on the business ontology's projections and holds no four-layer-only member there", async () => {
    const harness = mountOntologyGraph({ fromSidebar: true });
    const { app } = await harness.open();
    try {
      await waitFor(() => {
        expect(graphCanvasState.nodes).toHaveLength(2);
      });
      expect(harness.sent.filter(({ method, path }) => method === "GET" && (
        path === `/api/product-panels/${ontologyGraphPanel.id}` || path.startsWith("/api/product-projections/")
      ))).toEqual([]);

      const reads = harness.sent.flatMap(({ path, body }) => {
        if (path === "/api/product-panels/read") return [(body as DataReadRequest).memberPath[0]?.member];
        if (path !== "/api/product-panels/read-batch") return [];
        return (body as { reads: DataReadRequest[] }).reads.map((item) => item.memberPath[0]?.member);
      });
      expect(reads).toContain("attributeStats");
      // The four-layer-only members are not held here, so no read is made for them.
      expect(reads).not.toContain("objectSummaryExtra");
      expect(reads).not.toContain("objectReads");
      expect(reads).not.toContain("objectOperations");
    } finally {
      app.unmount();
    }
  });

  it("OG-13: offers the browse-instances action and takes it itself when no outer panel bound the request", async () => {
    const harness = mountOntologyGraph();
    const { app, element } = await harness.open();
    try {
      await waitFor(() => {
        expect(element.querySelectorAll("[data-member='objectList'] .sdk-object-list-item-btn").length).toBe(2);
      });
      // Selecting a type brings the inspector in with the modeling address its own read published.
      element.querySelector<HTMLButtonElement>("[data-member='objectList'] .sdk-object-list-item-btn")!.click();
      await waitFor(() => {
        expect(element.querySelector("button.og-instances")).not.toBeNull();
      });
      element.querySelector<HTMLButtonElement>("button.og-instances")!.click();
      await waitFor(() => {
        const current = harness.router.currentRoute.value;
        expect(current.path).toBe("/browser/data");
        expect(current.query.viewMode).toBe("table");
        expect(current.query.selectedClass).toBe(`${OBJECT_TYPE}~Order`);
      });
    } finally {
      app.unmount();
    }
  });

  it("OG-14: shows loading instead of flashing a stale object read error when switching selection to another node", async () => {
    let resolveSecondHeader: ((res: Response) => void) | null = null;
    const harness = mountOntologyGraph({
      onRead: (body) => {
        if (body.memberPath[0]?.member === "objectHeader" && body.dataName === "record") {
          const target = body.inputs.target as { primaryKey?: string } | undefined;
          if (target?.primaryKey === "Order") {
            return Response.json({ status: "error", error: { code: "PANEL_READ_FAILED", message: "Temporary failure" } });
          }
          if (target?.primaryKey === "Customer") {
            return new Promise<Response>((resolve) => {
              resolveSecondHeader = resolve;
            });
          }
        }
        return undefined;
      },
    });
    const { app, element } = await harness.open();
    try {
      await waitFor(() => {
        expect(element.querySelectorAll("[data-member='objectList'] .sdk-object-list-item-btn").length).toBe(2);
      });
      const buttons = [...element.querySelectorAll<HTMLButtonElement>("[data-member='objectList'] .sdk-object-list-item-btn")];
      // Select first node (Order) which fails -> error state box appears.
      buttons[0]!.click();
      await waitFor(() => {
        expect(element.querySelector("[data-graph-error-selection]")).not.toBeNull();
      });

      // Switch to second node (Customer) while its header read is still pending -> error disappears immediately and loading skeleton shows.
      buttons[1]!.click();
      await nextTick();
      expect(element.querySelector("[data-graph-error-selection]")).toBeNull();
      await waitFor(() => {
        expect(element.querySelector(".og-detail [aria-busy='true']")).not.toBeNull();
      });
      expect(element.querySelector("[data-graph-error-selection]")).toBeNull();

      // Once Customer's header resolves, detail content renders cleanly.
      resolveSecondHeader!(Response.json({
        status: "ready",
        value: {
          className: OBJECT_TYPE,
          primaryKey: "Customer",
          label: "Customer",
          fields: { className: "Customer" },
        },
      }));
      await waitFor(() => {
        expect(element.querySelector(".og-detail-header")?.textContent).toContain("Customer");
      });
      expect(element.querySelector("[data-graph-error-selection]")).toBeNull();
    } finally {
      app.unmount();
    }
  });

  it("OG-15: shows localized no-permission state instead of load failure when ontology model read is forbidden", async () => {
    const ownerReason = "You do not have permission for this management operation.";
    const harness = mountOntologyGraph({
      onRead: (body) => {
        if (body.memberPath[0]?.member === "graph" && body.dataName === "nodes") {
          return Response.json({ status: "forbidden", reason: ownerReason });
        }
        return Response.json({ status: "forbidden", reason: ownerReason });
      },
    });
    const { app, element } = await harness.open();
    try {
      await waitFor(() => {
        const banner = element.querySelector("[data-graph-forbidden]");
        expect(banner).not.toBeNull();
        expect(banner!.textContent).toContain("No permission to view ontology graph");
        expect(banner!.textContent).toContain(ownerReason);
      });
      expect(element.querySelector("[data-graph-read-error]")).toBeNull();
      expect(element.textContent).not.toContain("Failed to load ontology graph");
      expect(element.querySelector<HTMLElement>(".og-grid")?.style.display).toBe("none");
    } finally {
      app.unmount();
    }
  });

  it("OG-16: falls back to localized no-permission description when forbidden response omits owner reason", async () => {
    const harness = mountOntologyGraph({
      onRead: () => Response.json({ status: "forbidden" }),
    });
    const { app, element } = await harness.open();
    try {
      await waitFor(() => {
        const banner = element.querySelector("[data-graph-forbidden]");
        expect(banner).not.toBeNull();
        expect(banner!.textContent).toContain("No permission to view ontology graph");
        expect(banner!.textContent).toContain("Your account does not have permission to read the ontology model.");
      });
      expect(element.querySelector("[data-graph-read-error]")).toBeNull();
      expect(element.querySelector<HTMLElement>(".og-grid")?.style.display).toBe("none");
    } finally {
      app.unmount();
    }
  });
});

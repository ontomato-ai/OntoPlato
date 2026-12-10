import { applicationOperationText } from "../application-operation-text";
import {
  APPLICATION,
  APPLICATION_PANEL_USE,
  OBJECT_TYPE,
  ONTOLOGY_TYPE,
  PRODUCT_PANEL,
  PRODUCT_PROJECTION,
  TRIGGER,
  SDK_COMPONENT,
} from "@ontomato/contracts/platform-object-types";
import { panelReadResultSchemas } from "@ontomato/contracts/panel-operations";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { en } from "../../../i18n/locales/en";

const listCurrentProductsMock = vi.hoisted(() => vi.fn());
const listProjectionFilterFacetsMock = vi.hoisted(() => vi.fn());
const currentProductUsedByMock = vi.hoisted(() => vi.fn());
const readObjectPermissionSummariesMock = vi.hoisted(() => vi.fn());
const copyCurrentProductMock = vi.hoisted(() => vi.fn());
const deleteCurrentProductMock = vi.hoisted(() => vi.fn());
const readCurrentPanelMock = vi.hoisted(() => vi.fn());
const readCataloguePanelMock = vi.hoisted(() => vi.fn());
const readCataloguePanelInRangesMock = vi.hoisted(() => vi.fn());
const backendPostMock = vi.hoisted(() => vi.fn());

import { ready, refusalsOf } from "./availability-fixture";
vi.mock("../../product-governance/authorization", async original => ({
  ...await original<typeof import("../../product-governance/authorization")>(),
  readObjectPermissionSummaries: readObjectPermissionSummariesMock,
}));
vi.mock("../catalog", () => {
  const listCurrentProductRecords: typeof import("../catalog").listCurrentProductRecords = async (owner, viewer, kind) => {
    const records: Awaited<ReturnType<typeof listCurrentProductRecords>> = new Map();
    let cursor: string | undefined;
    do {
      const page = await listCurrentProductsMock(owner, viewer, kind, { q: "", scope: "all", sort: "name", limit: 100, cursor });
      for (const item of page.items) records.set(item.id, item);
      cursor = page.nextCursor ?? undefined;
    } while (cursor !== undefined);
    return records;
  };

  const listCurrentProductNames: typeof import("../catalog").listCurrentProductNames = async (owner, viewer, kind) => {
    const records = await listCurrentProductRecords(owner, viewer, kind);
    return new Map([...records].map(([id, item]) => [id, item.name || id]));
  };

  return {
    listCurrentProducts: listCurrentProductsMock,
    listCurrentProductRecords,
    listCurrentProductNames,
    listProjectionFilterFacets: listProjectionFilterFacetsMock,
    readCataloguePanel: readCataloguePanelMock,
    readCataloguePanelInRanges: readCataloguePanelInRangesMock,
    currentProductUsedBy: currentProductUsedByMock,
    copyCurrentProduct: copyCurrentProductMock,
    deleteCurrentProduct: deleteCurrentProductMock,
  };
});

vi.mock("../current", () => ({
  readCurrentPanel: readCurrentPanelMock,
  readCurrentPanelLabel: vi.fn(),
  readCurrentProjection: vi.fn(),
  requireCurrentProduct: vi.fn(),
  saveCurrentPanel: vi.fn(),
  saveCurrentProjection: vi.fn(),
}));

vi.mock("../../../utils/backend-client", async original => ({
  ...await original<typeof import("../../../utils/backend-client")>(),
  backendPost: backendPostMock,
}));

import { createProductPanelReadAdapter, createProductProjectionReadAdapter } from "../catalog-reads";


const { productCatalogServerOperations } = await import("../catalog-operations");

const owner = { domainId: "domain-1", userId: "user-1" };
const viewer = {
  token: "token-1",
  apiKey: "reader-key",
  locale: "en",
  headers: { "X-Request-Id": "catalogue-read" },
  executionUserId: "executor",
};

const samplePanel = {
  id: "orders-panel",
  domainId: "domain-1",
  ownerId: "user-1",
  name: "Orders Overview",
  description: "Tracks open orders",
  visibility: "domain" as const,
  template: true,
  editable: true,
  revision: 3,
  createdAt: "2026-11-20T08:00:00.000Z",
  updatedAt: "2026-11-23T10:00:00.000Z",
  content: {
    html: "<div id=\"app\"><h1>Orders</h1></div>",
    module: "import { mountPanel } from '@ontomato/sdk/panel';\nawait mountPanel({});",
    style: ".orders { color: var(--sdk-text-color-primary); }",
    recipes: "# Orders\nSelect an order.",
    messages: { en: { "panel.name": "Orders" } },
  },
  manifest: {
    state: {
      selected: { type: { kind: "object", objectType: "Order" }, deepLink: true, personal: false, external: false },
    },
    members: {
      list: {
        target: { projectionId: "proj-orders-list" },
        inputs: { search: { state: "search" } },
        outputs: { selected: { state: "selected" } },
      },
      child: {
        target: { panelId: "panel-order-detail" },
      },
      preview: {
        target: { fromState: "selected", candidates: { rule: "usable" } },
      },
      content: {
        target: { fromPlatform: "currentEntry", candidates: { rule: "applicationEntry" } },
      },
    },
  },
  theme: { light: { "--sdk-color-primary": "#336699" } },
};

beforeEach(() => {
  vi.clearAllMocks();
  readCurrentPanelMock.mockResolvedValue(samplePanel);
  readCataloguePanelMock.mockResolvedValue({ panel: samplePanel });
  backendPostMock.mockResolvedValue({
    text: JSON.stringify({ options: [{ id: "user-1", name: "Alice Chen", kind: "member" }] }),
  });
  readObjectPermissionSummariesMock.mockImplementation(async (items: Array<{ kind: string; id: string; name?: string; fixedDistribution?: boolean }>) =>
    items.map(item => ({
      kind: item.kind,
      kindLabel: item.kind === "PANEL" ? "Panel" : "Projection",
      id: item.id,
      name: item.name ?? item.id,
      fixedDistribution: Boolean(item.fixedDistribution),
      domainWide: item.fixedDistribution
        ? { supported: true, enabled: true, fixedDistribution: true, level: "USE", levelLabel: "Platform built-in", statusLabel: "Yes" }
        : { supported: true, enabled: item.id === "orders-panel", fixedDistribution: false, level: item.id === "orders-panel" ? "USE" : null, levelLabel: item.id === "orders-panel" ? "Use" : null, statusLabel: item.id === "orders-panel" ? "Yes" : "No" },
      myPermission: { hasAccess: true, level: item.id === "orders-panel" ? "EDIT" : "USE", levelLabel: item.id === "orders-panel" ? "Edit" : "Use" },
    })),
  );
  currentProductUsedByMock.mockResolvedValue({
    applicationEntries: [
      { applicationId: "app-orders", applicationName: "Orders App", entryId: "entry-1", path: "/applications/app-orders/list" },
    ],
    applicationFrames: [{ applicationId: "app-framed", applicationName: "Framed App" }],
    panels: [{ id: "panel-home", name: "Operations Home" }],
    classNames: ["Order"],
    hiddenCount: 2,
  });
});

describe("createProductPanelReadAdapter", () => {
  it("returns panelRecordQuery with resolved owner display names, counts, and unavailable diagnostics", async () => {
    listCurrentProductsMock.mockResolvedValue({
      items: [
        {
          id: "orders-panel",
          ownerId: "user-1",
          name: "Orders Overview",
          description: "Tracks open orders",
          visibility: "domain",
          template: true,
          revision: 3,
          updatedAt: "2026-11-23T10:00:00.000Z",
          editable: true,
        },
        {
          id: "builtin-product-home",
          ownerId: null,
          name: "Built-in Home",
          description: "",
          visibility: "platform",
          revision: 1,
          updatedAt: "2026-11-21T00:00:00.000Z",
          editable: false,
        },
        {
          id: "archived-author-panel",
          ownerId: "archived-author",
          name: "Archived Orders",
          description: "",
          visibility: "domain",
          revision: 1,
          updatedAt: "2026-11-20T00:00:00.000Z",
          editable: false,
        },
      ],
      nextCursor: "cursor-next",
      total: 3,
      unavailableItems: [{ id: "broken-panel", reason: "Invalid manifest" }],
    });

    const adapter = createProductPanelReadAdapter(owner, viewer);
    const result = panelReadResultSchemas.panelRecordQuery.parse(await adapter.query({ scope: "all", sort: "updated", template: true }));

    expect(backendPostMock).toHaveBeenCalledTimes(1);
    expect(backendPostMock).toHaveBeenCalledWith(
      expect.any(String),
      expect.stringMatching(/\/platform\/identity\/principals$/u),
      { kind: "member", ids: ["user-1", "archived-author"] },
      expect.objectContaining({ headers: expect.objectContaining({
        tk: viewer.token, "X-API-Key": viewer.apiKey, "Accept-Language": viewer.locale, ...viewer.headers,
      }) }),
    );
    expect(backendPostMock.mock.calls[0][3].headers).not.toHaveProperty("uid");
    expect(result.total).toBe(3);
    expect(result.nextCursor).toBe("cursor-next");
    expect(result.diagnostics).toEqual(["broken-panel: Invalid manifest"]);
    expect(result.rows[0]).toMatchObject({
      primaryKey: "orders-panel",
      className: PRODUCT_PANEL,
      label: "Orders Overview",
      subtitle: "Tracks open orders",
      fields: {
        owner: "Alice Chen",
        domainWide: "Yes",
        myPermission: "Edit",
        template: "Template",
        isTemplate: true,
        revision: 3,
      },
      tones: { domainWide: "success", myPermission: "success", template: "info" },
    });
    expect(result.rows[1]).toMatchObject({
      primaryKey: "builtin-product-home",
      fields: {
        owner: "Platform",
        domainWide: "Platform built-in",
        myPermission: "Use",
        template: "Ordinary",
        isTemplate: false,
      },
      tones: { domainWide: "info", myPermission: "info", template: "default" },
    });
    expect(result.rows[2].fields.owner).toBe("");
  });

  it("propagates an author directory failure from panel details", async () => {
    const error = new Error("Identity directory unavailable");
    backendPostMock.mockRejectedValueOnce(error);
    const adapter = createProductPanelReadAdapter(owner, viewer);

    await expect(adapter.record("orders-panel")).rejects.toBe(error);
  });

  it("returns panelRecord with formatted overview fields and scalar outputs", async () => {
    const adapter = createProductPanelReadAdapter(owner, viewer);
    const record = panelReadResultSchemas.panelRecord.parse(await adapter.record("orders-panel"));

    expect(record).toMatchObject({
      primaryKey: "orders-panel",
      className: PRODUCT_PANEL,
      label: "Orders Overview",
      subtitle: "Tracks open orders",
      fields: {
        id: "orders-panel",
        owner: "Alice Chen",
        template: "Template",
        editable: "Editable",
        revision: 3,
        objectType: PRODUCT_PANEL,
        hiddenUsedByCount: 2,
        unavailable: false,
        unavailableReason: "",
      },
      outputs: {
        canEdit: true,
        canViewPermissions: true,
        canDelete: true,
        isBuiltin: false,
        isTemplate: true,
        revision: 3,
        hiddenUsedByCount: 2,
        unavailable: false,
        unavailableReason: "",
      },
    });
  });

  it("projects all member kinds including projection metadata and bindings in memberRows", async () => {
    listCurrentProductsMock.mockImplementation(async (_owner, _viewer, kind) => {
      if (kind === "projection") {
        return {
          items: [{ id: "proj-orders-list", name: "Orders Table", description: "Lists orders", componentId: "ObjectList" }],
          nextCursor: null,
          total: 1,
        };
      }
      return {
        items: [{ id: "panel-order-detail", name: "Order Detail", description: "" }],
        nextCursor: null,
        total: 1,
      };
    });

    const adapter = createProductPanelReadAdapter(owner, viewer);
    const rows = panelReadResultSchemas.panelRecordList.parse(await adapter.memberRows("orders-panel"));

    expect(rows).toHaveLength(4);
    expect(rows[0]).toMatchObject({
      primaryKey: "proj-orders-list",
      className: PRODUCT_PROJECTION,
      label: "Orders Table",
      subtitle: "Lists orders",
      fields: {
        slot: "list",
        kindLabel: "Projection",
        componentId: "ObjectList",
        inputs: "search: state search",
        outputs: "selected: state selected",
        target: { kind: "reference", className: PRODUCT_PROJECTION, primaryKey: "proj-orders-list", label: "Orders Table" },
      },
    });
    expect(rows[1]).toMatchObject({
      primaryKey: "panel-order-detail",
      className: PRODUCT_PANEL,
      fields: {
        slot: "child",
        kindLabel: "Panel",
        target: { kind: "reference", className: PRODUCT_PANEL, primaryKey: "panel-order-detail", label: "Order Detail" },
      },
    });
    expect(rows[2]).toMatchObject({
      primaryKey: "preview",
      fields: { slot: "preview", kindLabel: "State-chosen", target: "selected: usable" },
    });
    expect(rows[3]).toMatchObject({
      primaryKey: "content",
      fields: { slot: "content", kindLabel: "Current entry", target: "currentEntry" },
    });
  });

  it("returns normalized usedByRows", async () => {
    const adapter = createProductPanelReadAdapter(owner, viewer);
    const usedByRows = panelReadResultSchemas.panelRecordList.parse(await adapter.usedByRows("orders-panel"));
    expect(usedByRows).toEqual([
      expect.objectContaining({
        primaryKey: "/applications/app-orders/list",
        className: APPLICATION_PANEL_USE,
        label: "Orders App",
        fields: expect.objectContaining({
          kindLabel: "Application entry",
          usageKind: "entry",
          path: "/applications/app-orders/list",
          canOpenPath: true,
          target: { kind: "reference", className: APPLICATION, primaryKey: "app-orders", label: "Orders App" },
        }),
      }),
      expect.objectContaining({
        primaryKey: "app-framed",
        className: APPLICATION,
        label: "Framed App",
        fields: expect.objectContaining({
          kindLabel: "Application frame",
          usageKind: "frame",
          canOpenPath: false,
          target: { kind: "reference", className: APPLICATION, primaryKey: "app-framed", label: "Framed App" },
        }),
      }),
      expect.objectContaining({
        primaryKey: "panel-home",
        className: PRODUCT_PANEL,
        label: "Operations Home",
        fields: expect.objectContaining({
          kindLabel: "Panel",
          usageKind: "panel",
          canOpenPath: false,
          target: { kind: "reference", className: PRODUCT_PANEL, primaryKey: "panel-home", label: "Operations Home" },
        }),
      }),
      expect.objectContaining({
        primaryKey: "Order",
        className: OBJECT_TYPE,
        label: "Order",
        fields: expect.objectContaining({
          kindLabel: "Object detail",
          usageKind: "class",
          canOpenPath: false,
          target: { kind: "reference", className: OBJECT_TYPE, primaryKey: "Order", label: "Order" },
        }),
      }),
    ]);
  });

  it("lists and reads virtual panel source files for ObjectTree and ObjectTextReader", async () => {
    const adapter = createProductPanelReadAdapter(owner, viewer);
    const files = panelReadResultSchemas.panelRecordList.parse(await adapter.sourceFiles("orders-panel"));
    expect(files.map(file => file.primaryKey)).toEqual([
      "panel.html",
      "panel.mjs",
      "panel.css",
      "recipes.md",
      "messages.json",
      "manifest.json",
      "theme.json",
    ]);

    const html = panelReadResultSchemas.panelRecord.parse(await adapter.sourceFile("orders-panel", "panel.html"));
    expect(html.fields.content).toBe(samplePanel.content.html);

    const manifestFile = panelReadResultSchemas.panelRecord.parse(await adapter.sourceFile("orders-panel", "manifest.json"));
    expect(manifestFile.fields.content).toContain("proj-orders-list");

    await expect(adapter.sourceFile("orders-panel", "missing.txt")).rejects.toMatchObject({
      status: 404,
      code: "PANEL_SOURCE_FILE_NOT_FOUND",
    });
  });

  it("supports optional template flag on productPanels.copy and guards productPanels.delete availability", async () => {
    const copyOp = productCatalogServerOperations.find(op => op.handlerRef === "productPanels.copy");
    const deleteOp = productCatalogServerOperations.find(op => op.handlerRef === "productPanels.delete");
    expect(copyOp).toBeDefined();
    expect(deleteOp).toBeDefined();

    copyCurrentProductMock.mockResolvedValueOnce({ id: "orders-template" });
    const actor = { owner, credentials: viewer };
    const unusedRequest = async () => { throw new Error("unexpected"); };
    const host = { initiator: actor, executor: actor, request: unusedRequest, requestWorkbench: unusedRequest, locale: "en" };

    const copied = await copyOp!.execute(
      host as never,
      { kind: "object", objectType: PRODUCT_PANEL, primaryKey: "orders-panel" } as never,
      { id: "orders-template", name: "Orders Template", template: true },
      "req-copy",
    );
    expect(copied).toMatchObject({ kind: "success", data: { id: "orders-template" } });
    expect(copyCurrentProductMock).toHaveBeenCalledWith(owner, viewer, "panel", "orders-panel", {
      id: "orders-template",
      name: "Orders Template",
      template: true,
    });

    const ranges = { VIEW: { fixed: true, authorId: null, objectIds: [], all: true }, EDIT: { fixed: false, authorId: "u", objectIds: [], all: false } };
    const deleteRefusal = async () => (await refusalsOf(deleteOp!, [{ kind: "object", objectType: PRODUCT_PANEL, primaryKey: "orders-panel" }],
      () => ready(undefined, { PANEL: ranges }), { context: { ...actor, locale: "en" } })).refusals[0];
    readCataloguePanelInRangesMock.mockResolvedValueOnce({ panel: { ...samplePanel, editable: false } });
    expect(await deleteRefusal()).toEqual({ reason: applicationOperationText("en", "panels.productCatalog.application.readOnly") });
    expect(readCataloguePanelInRangesMock).toHaveBeenLastCalledWith(owner.domainId, "orders-panel", ranges);

    readCataloguePanelInRangesMock.mockResolvedValueOnce({ panel: samplePanel });
    expect(await deleteRefusal()).toBeUndefined();
  });

  it("forwards projection componentId and objectType filters and exposes localized facet options", async () => {
    listCurrentProductsMock.mockResolvedValueOnce({
      items: [
        {
          id: "proj-sched-list",
          ownerId: null,
          name: "Scheduled tasks",
          description: "Lists tasks",
          visibility: "platform",
          revision: 1,
          updatedAt: "2026-11-25T00:00:00.000Z",
          editable: false,
          componentId: "@ontomato/sdk:ObjectList",
          objectTypes: [TRIGGER, "Student"],
        },
        {
          id: "proj-chat",
          ownerId: "user-1",
          name: "Chat entry",
          description: "",
          visibility: "private",
          revision: 1,
          updatedAt: "2026-11-25T00:00:00.000Z",
          editable: true,
          componentId: "@ontomato/sdk:ConversationEntry",
          objectTypes: [],
        },
      ],
      total: 2,
      nextCursor: null,
    });
    const adapter = createProductProjectionReadAdapter(owner, viewer);
    const result = panelReadResultSchemas.panelRecordQuery.parse(await adapter.query({
      search: "tasks",
      scope: "all",
      sort: "name",
      size: 20,
      componentId: "@ontomato/sdk:ObjectList",
      objectType: TRIGGER,
    }));
    expect(listCurrentProductsMock).toHaveBeenCalledWith(owner, viewer, "projection", {
      q: "tasks",
      scope: "all",
      sort: "name",
      limit: 20,
      cursor: undefined,
      componentId: "@ontomato/sdk:ObjectList",
      objectType: TRIGGER,
      standaloneOnly: undefined,
    });
    expect(result.total).toBe(2);
    expect(result.rows[0]?.fields.objectTypes).toContain("Student");
    expect(result.rows[1]?.fields.objectTypes).toBeUndefined();

    listProjectionFilterFacetsMock.mockResolvedValue({
      componentIds: ["@ontomato/sdk:ObjectForm", "@ontomato/sdk:ObjectList", "domain-component:custom-card"],
      objectTypes: [TRIGGER, "Student"],
    });
    const compOptions = panelReadResultSchemas.panelRecordList.parse(await adapter.componentOptions());
    expect(compOptions.map(row => ({ key: row.primaryKey, className: row.className, pkg: row.fields.package }))).toEqual([
      { key: "@ontomato/sdk:ObjectForm", className: SDK_COMPONENT, pkg: "@ontomato/sdk" },
      { key: "@ontomato/sdk:ObjectList", className: SDK_COMPONENT, pkg: "@ontomato/sdk" },
      { key: "domain-component:custom-card", className: SDK_COMPONENT, pkg: en["panels.sdkComponent.domain"] },
    ]);

    const typeOptions = panelReadResultSchemas.panelRecordList.parse(await adapter.objectTypeOptions());
    expect(typeOptions.map(row => ({ key: row.primaryKey, className: row.className, group: row.fields.group }))).toEqual([
      { key: "Student", className: ONTOLOGY_TYPE, group: en["panels.productCatalog.projection.objectTypeGroupCustom"] },
      { key: TRIGGER, className: ONTOLOGY_TYPE, group: en["platformOntology.layers.capability"] },
    ]);

    listCurrentProductsMock.mockClear();
    listCurrentProductsMock.mockResolvedValue({ items: [], nextCursor: null, total: 0 });
    await adapter.query({ scope: "all", sort: "name", standaloneOnly: true });
    expect(listCurrentProductsMock).toHaveBeenCalledWith(owner, viewer, "projection", expect.objectContaining({
      standaloneOnly: true,
    }));
  });

  it("offers only private and domain publicationAccess options on panel and projection create forms without policyId", async () => {
    const panelAdapter = createProductPanelReadAdapter(owner, viewer);
    const projectionAdapter = createProductProjectionReadAdapter(owner, viewer, {
      record: vi.fn(),
      facets: vi.fn(),
      components: vi.fn(async () => new Map()),
      usage: vi.fn(),
      graphUsage: vi.fn(),
    });

    const panelForm = panelAdapter.presentCreateForm({});
    const projectionForm = await projectionAdapter.presentCreateForm({});

    for (const form of [panelForm, projectionForm]) {
      expect(form.values.publicationAccess).toEqual({ kind: "private" });
      const accessField = form.fields.find(field => field.path === "/publicationAccess/kind");
      expect(accessField?.control).toMatchObject({
        kind: "select",
        options: [
          expect.objectContaining({ value: "private", label: en["panels.agentForm.publication.private"] }),
          expect.objectContaining({ value: "domain", label: en["panels.agentForm.publication.domain"] }),
        ],
      });
      expect(form.fields.find(field => field.path === "/publicationAccess/policyId")).toBeUndefined();
    }
  });
});

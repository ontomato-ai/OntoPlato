import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  registerDomainComponentRequestSchema, updateDomainComponentRequestSchema, type DomainComponentInput,
} from "@ontomato/contracts/domain-components";
import { BackendResponseError } from "../../../utils/backend-client";
import { HttpError } from "../../../utils/errors";
import {
  checkDomainComponentSource, deleteDomainComponent, domainComponentUsedBy, registerDomainComponent, updateDomainComponent,
} from "../catalog";
import { domainComponentRecord, listVisibleDomainComponents } from "../store";

const mocks = vi.hoisted(() => ({
  query: vi.fn(),
  getStoredProduct: vi.fn(),
  listStoredProducts: vi.fn(),
  upsertStoredProduct: vi.fn(),
  deleteStoredProduct: vi.fn(),
  readStoredProductUsedBy: vi.fn(),
  findComponentUsers: vi.fn(),
  requireObject: vi.fn(),
  decideObjects: vi.fn(),
}));
vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool: () => ({ query: mocks.query }),
  qualifiedTable: (table: string) => table,
}));
vi.mock("../../../infrastructure/product-storage-client", async original => ({
  ...await original<typeof import("../../../infrastructure/product-storage-client")>(),
  getStoredProduct: mocks.getStoredProduct,
  listStoredProducts: mocks.listStoredProducts,
  upsertStoredProduct: mocks.upsertStoredProduct,
  deleteStoredProduct: mocks.deleteStoredProduct,
  readStoredProductUsedBy: mocks.readStoredProductUsedBy,
}));
vi.mock("../../product-panels/component-users", () => ({ findComponentUsers: mocks.findComponentUsers, declarationChanges: vi.fn() }));
vi.mock("../../product-governance/authorization", async original => ({
  ...await original<typeof import("../../product-governance/authorization")>(),
  requireObject: mocks.requireObject,
  decideObjects: mocks.decideObjects,
  requireAllowed: (decision: { allowed: boolean }) => {
    if (!decision.allowed) throw new Error("USE denied");
  },
}));

function componentInput(module: string): DomainComponentInput {
  return {
    name: "OrderBadge",
    declaration: {
      componentId: "domain-component:00000000-0000-0000-0000-000000000001",
      role: "presentation",
      meaning: "Shows order status",
      data: {},
      config: [],
      inputs: {},
      outputs: {},
      operations: [],
      ports: { props: [], events: [], slots: [] },
    },
    source: {
      template: "<sdk-button>{{ label }}</sdk-button>",
      module,
    },
  };
}

describe("checkDomainComponentSource", () => {
  it("allows @ontomato/sdk/ui, @ontomato/sdk/chart, and vue imports with a default export", async () => {
    const source = [
      'import { computed } from "vue";',
      'import { SdkButton } from "@ontomato/sdk/ui";',
      'import { EChart } from "@ontomato/sdk/chart";',
      'export default { components: { SdkButton, EChart }, setup() { return { label: computed(() => "ok") }; } };',
    ].join("\n");

    await expect(checkDomainComponentSource(componentInput(source))).resolves.toBeUndefined();
  });

  it("rejects illegal third-party package imports including element-plus, lodash, and bare echarts", async () => {
    await expect(checkDomainComponentSource(componentInput(
      'import { ElButton } from "element-plus"; export default { components: { ElButton } };',
    ))).rejects.toThrow(HttpError);

    await expect(checkDomainComponentSource(componentInput(
      'import { ElButton } from "element-plus"; export default { components: { ElButton } };',
    ))).rejects.toThrow(/@ontomato\/sdk\/ui/u);

    await expect(checkDomainComponentSource(componentInput(
      'import { chunk } from "lodash"; export default { setup() { return { chunk }; } };',
    ))).rejects.toThrow(/outside the official SDK entries/u);

    await expect(checkDomainComponentSource(componentInput(
      'import * as echarts from "echarts"; export default { setup() { return { echarts }; } };',
    ))).rejects.toThrow(/@ontomato\/sdk\/chart/u);
  });

  it("rejects direct business API calls and hardcoded /api/ paths with projection/operation guidance", async () => {
    const cases = [
      'export default { async setup() { await fetch("https://example.com/x"); return {}; } };',
      'export default { setup() { const xhr = new XMLHttpRequest(); return { xhr }; } };',
      'export default { setup() { const es = new EventSource("https://example.com/s"); return { es }; } };',
      'export default { setup() { const ws = new WebSocket("wss://example.com/w"); return { ws }; } };',
      'export default { setup() { const endpoint = "/api/orders"; return { endpoint }; } };',
      "export default { setup() { const endpoint = '/api/orders'; return { endpoint }; } };",
      'export default { setup() { const endpoint = `/api/orders/${1}`; return { endpoint }; } };',
    ];

    for (const source of cases) {
      await expect(checkDomainComponentSource(componentInput(source)))
        .rejects.toThrow(/declared projection.*registered operation/u);
    }
  });

  it("allows comments and safe identifiers that resemble network API names", async () => {
    const source = [
      '// Do not call fetch("/api/orders") or new XMLHttpRequest() here',
      '/* EventSource / WebSocket / "/api/internal" in block comment */',
      'import { SdkTag } from "@ontomato/sdk/ui";',
      'const prefetchData = true;',
      'const fetchCount = 2;',
      'const label = "fetch status from projection";',
      'export default { components: { SdkTag }, setup() { return { prefetchData, fetchCount, label }; } };',
    ].join("\n");

    await expect(checkDomainComponentSource(componentInput(source))).resolves.toBeUndefined();
  });
});


describe("domain component result references", () => {
  const owner = { domainId: "d", userId: "author" };
  const credentials = { token: "viewer-token" };
  const base = componentInput("export default {}");

  function withResults(results: unknown) {
    return {
      ...base,
      declaration: {
        ...base.declaration,
        data: { output: { results, required: true } },
      },
    };
  }

  function createRequest(results: unknown) {
    return registerDomainComponentRequestSchema.parse({
      ...withResults(results), publicationAccess: { kind: "domain" },
    });
  }

  it("rejects a retired owner short name with the exact path and owner replacement on POST and PUT", async () => {
    const create = createRequest(["metricOutput"]);
    await expect(registerDomainComponent(owner, credentials, create)).rejects.toMatchObject({
      status: 400, code: "PANEL_READ_RESULT_UNDECLARED",
    });
    await expect(registerDomainComponent(owner, credentials, create)).rejects.toThrow(
      /data\.output\.results entry 'metricOutput'.*platform:MetricView\/Output/u,
    );

    const update = updateDomainComponentRequestSchema.parse({ ...withResults(["metricOutput"]), revision: 1 });
    await expect(updateDomainComponent(owner, credentials, base.declaration.componentId, update)).rejects.toThrow(
      /data\.output\.results entry 'metricOutput'.*platform:MetricView\/Output/u,
    );
  });

  it("rejects unknown qualified names and retired catalogue names with their rewrite direction", async () => {
    await expect(registerDomainComponent(owner, credentials, createRequest(["platform:MetricView/Missing"]))).rejects.toThrow(
      /data\.output\.results references undeclared result 'platform:MetricView\/Missing'/u,
    );
    await expect(registerDomainComponent(owner, credentials, createRequest(["productPanelRecord"]))).rejects.toThrow(
      /data\.output\.results entry 'productPanelRecord'.*panel record read.*panelRecord/u,
    );
  });

  it("accepts the transparent string alone and rejects it as an array member before registration", () => {
    expect(() => createRequest("fromBinding")).not.toThrow();
    for (const results of [["fromBinding"], ["panelRecord", "fromBinding"]]) {
      const parsed = registerDomainComponentRequestSchema.safeParse({
        ...withResults(results), publicationAccess: { kind: "domain" },
      });
      expect(parsed.success).toBe(false);
      expect(parsed.success ? undefined : parsed.error.issues.map(issue => issue.message).join("\n"))
        .toContain('Use results: "fromBinding" alone');
    }
  });
});

describe("domain component authorization", () => {
  const owner = { domainId: "d", userId: "author" };
  const credentials = { token: "viewer-token" };
  const definition = componentInput("export default {}");
  const id = definition.declaration.componentId;
  const row = {
    id, domainId: owner.domainId, ownerId: owner.userId, definition, revision: 1,
    createdAt: new Date(), updatedAt: new Date(),
  };

  beforeEach(() => { vi.resetAllMocks(); });

  it("checks the save operation and assigns the selected publication access only on registration", async () => {
    const publicationAccess = { kind: "policy" as const, policyId: "policy" };
    const createRequest = registerDomainComponentRequestSchema.parse({ ...definition, publicationAccess });
    const nowIso = row.createdAt.toISOString();
    const storedRecord = (revision: number, def: Record<string, unknown> = definition as unknown as Record<string, unknown>) => ({
      domainId: owner.domainId,
      kind: "COMPONENT" as const,
      id,
      ownerId: owner.userId,
      name: String(def.name ?? ""),
      status: "ACTIVE",
      revision,
      storageVersion: String(revision),
      createdAt: nowIso,
      updatedAt: nowIso,
      definition: def,
    });
    mocks.upsertStoredProduct
      .mockResolvedValueOnce({ record: storedRecord(1), created: true })
      .mockResolvedValueOnce({ record: storedRecord(2, { ...definition, name: "Renamed" }), created: false });
    mocks.getStoredProduct.mockResolvedValue(storedRecord(1));

    await expect(registerDomainComponent(owner, credentials, createRequest)).resolves.toMatchObject({ revision: 1 });
    expect(mocks.requireObject).toHaveBeenCalledWith({ save: "COMPONENT" }, credentials);
    expect(mocks.upsertStoredProduct).toHaveBeenNthCalledWith(1, expect.objectContaining({
      domainId: owner.domainId,
      kind: "COMPONENT",
      id,
      expectedRevision: 0,
      firstPublication: { access: "policy", policyId: "policy" },
      enforceUserAuthorization: true,
    }), credentials);
    expect(mocks.upsertStoredProduct.mock.calls[0]![0].definition).not.toHaveProperty("publicationAccess");

    const update = updateDomainComponentRequestSchema.parse({ ...definition, name: "Renamed", revision: 1 });
    await expect(updateDomainComponent(owner, credentials, id, update)).resolves.toMatchObject({ revision: 2 });
    expect(mocks.requireObject).toHaveBeenCalledWith({
      target: { domainId: owner.domainId, kind: "COMPONENT", id },
      ownerFacts: { ownerId: owner.userId, state: "PUBLISHED" }, verb: "EDIT",
    }, credentials);
    expect(mocks.upsertStoredProduct.mock.calls[1]![0].firstPublication).toBeUndefined();
  });

  it("uses USE to filter the list and preserves a missing author on legacy records", async () => {
    const missingAuthor = { ...row, ownerId: null, definition: { ...definition, visibility: "private" } };
    const deniedId = "domain-component:00000000-0000-0000-0000-000000000002";
    const nowIso = row.createdAt.toISOString();
    mocks.listStoredProducts.mockResolvedValue({
      items: [
        {
          domainId: owner.domainId, kind: "COMPONENT", id, ownerId: "", name: definition.name, status: "ACTIVE",
          revision: 1, storageVersion: "1", createdAt: nowIso, updatedAt: nowIso,
          definition: { ...definition, visibility: "private" },
        },
        {
          domainId: owner.domainId, kind: "COMPONENT", id: deniedId, ownerId: owner.userId, name: definition.name, status: "ACTIVE",
          revision: 1, storageVersion: "1", createdAt: nowIso, updatedAt: nowIso,
          definition: { ...definition, declaration: { ...definition.declaration, componentId: deniedId }, visibility: "domain" },
        },
      ],
      total: 2,
    });
    mocks.decideObjects.mockResolvedValue([
      { allowed: true }, { allowed: false }, { allowed: true }, { allowed: true },
    ]);
    expect(domainComponentRecord(missingAuthor, false)).toMatchObject({ ownerId: null });
    const list = await listVisibleDomainComponents(owner.domainId, credentials);
    expect(list.map(item => item.declaration.componentId)).toEqual([id]);
    expect(list[0]).toMatchObject({ editable: true });
    expect(list[0]).not.toHaveProperty("source");
  });

  it("reads viewer-filtered component usage directly from Java including hiddenCounts", async () => {
    const nowIso = row.createdAt.toISOString();
    mocks.getStoredProduct.mockResolvedValue({
      domainId: owner.domainId, kind: "COMPONENT", id, ownerId: owner.userId, name: definition.name, status: "ACTIVE",
      revision: 1, storageVersion: "1", createdAt: nowIso, updatedAt: nowIso, definition,
    });
    mocks.decideObjects.mockResolvedValue([{ allowed: true }, { allowed: true }]);
    mocks.readStoredProductUsedBy.mockResolvedValue({
      applications: [],
      frames: [],
      panels: [{ domainId: owner.domainId, id: "visible-panel", name: "Visible panel", builtin: false }],
      projections: [{ domainId: owner.domainId, id: "visible-proj", name: "Visible projection", builtin: false }],
      objectDetails: [],
      components: [],
      agents: [],
      hiddenCounts: { panels: 2, projections: 1, components: 0, agents: 0 },
    });

    await expect(domainComponentUsedBy(owner, credentials, id)).resolves.toEqual({
      projections: [{ id: "visible-proj" }],
      panels: [{ id: "visible-panel" }],
      hiddenProjectionCount: 1,
      hiddenPanelCount: 2,
    });
    expect(mocks.readStoredProductUsedBy).toHaveBeenCalledWith({
      domainId: owner.domainId,
      targetKind: "COMPONENT",
      targetId: id,
      allDomains: false,
      filterByViewer: true,
    }, credentials);
    expect(mocks.findComponentUsers).not.toHaveBeenCalled();
  });

  it("delegates component deletion protection and hidden referrer counts directly to Java without pre-scanning", async () => {
    const nowIso = row.createdAt.toISOString();
    mocks.getStoredProduct.mockResolvedValue({
      domainId: owner.domainId, kind: "COMPONENT", id, ownerId: owner.userId, name: definition.name, status: "ACTIVE",
      revision: 1, storageVersion: "1", createdAt: nowIso, updatedAt: nowIso, definition,
    });
    mocks.deleteStoredProduct.mockRejectedValue(new BackendResponseError(409, JSON.stringify({
      code: "OBJECT_IN_USE",
      message: "Object is in use",
      usedBy: {
        applications: [],
        frames: [],
        panels: [],
        projections: [{ domainId: owner.domainId, id: "visible-proj", name: "Visible projection", builtin: false }],
        objectDetails: [],
        components: [],
        agents: [],
        hiddenCounts: { panels: 1, projections: 2, components: 0, agents: 0 },
      },
    })));

    await expect(deleteDomainComponent(owner, credentials, id, 1)).rejects.toMatchObject({
      status: 409,
      code: "COMPONENT_IN_USE",
      details: {
        projections: [{ id: "visible-proj" }],
        panels: [],
        hiddenProjectionCount: 2,
        hiddenPanelCount: 1,
      },
    });
    expect(mocks.deleteStoredProduct).toHaveBeenCalledWith({
      domainId: owner.domainId,
      kind: "COMPONENT",
      id,
      expectedRevision: 1,
      enforceUserAuthorization: true,
    }, credentials);
    expect(mocks.findComponentUsers).not.toHaveBeenCalled();
  });
});

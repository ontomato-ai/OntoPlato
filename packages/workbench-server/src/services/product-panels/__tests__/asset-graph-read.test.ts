import { afterEach, beforeAll, expect, it, vi } from "vitest";
import { OBJECT_TYPE } from "@ontomato/contracts/platform-object-types";
import type { ProductProjection } from "@ontomato/contracts/product-panels";
import type { JavaPanelRead } from "../java-panel-reads";

let readPanelOwnerData: typeof import("../registered-read-plan").readPanelOwnerData;

const mocks = vi.hoisted(() => ({
  agents: vi.fn(),
  readDefinition: vi.fn(),
  post: vi.fn(),
}));

vi.mock("../../assistant/store", async original => {
  const actual = await original<typeof import("../../assistant/store")>();
  return { ...actual, assistantStore: { ...actual.assistantStore, agents: mocks.agents } };
});
vi.mock("../../business-definitions/definitions", async original => ({
  ...await original<typeof import("../../business-definitions/definitions")>(),
  readDefinition: mocks.readDefinition,
}));
vi.mock("../../../utils/backend-client", async original => ({
  ...await original<typeof import("../../../utils/backend-client")>(),
  backendPost: mocks.post,
}));

beforeAll(async () => {
  ({ readPanelOwnerData } = await import("../registered-read-plan"));
});

afterEach(() => {
  vi.unstubAllEnvs();
  mocks.agents.mockReset();
  mocks.readDefinition.mockReset();
  mocks.post.mockReset();
});

it("reads product graph directly from Java /internal/product-storage/product-graph and merges enabled agents", async () => {
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "graph-test-service");
  const owner = { domainId: "test-domain", userId: "executor" };
  mocks.agents.mockResolvedValue([
    { id: "agent-sales", kind: "custom", name: "Sales Assistant", enabled: true },
    { id: "agent-disabled", kind: "custom", name: "Disabled", enabled: false },
  ]);

  const scopeHeader = "X-Ontomato-Retrieval-Caller-Id";
  const ready = (payload: unknown) => ({ status: "ready", payload });

  mocks.post.mockImplementation(async (_endpoint, url: string, body, options) => {
    const pathname = new URL(url, "http://data-engine.test").pathname;
    const headers = new Headers(options.headers);
    if (pathname === "/internal/workbench-panel-reads") {
      // Local read registration only admits entry/uses without invoking removed WorkbenchProductGraphRead.
      expect(body.reads).toHaveLength(1);
      expect(body.reads[0].call).toBeUndefined();
      return { text: JSON.stringify({ viewer: owner, results: [ready(null)] }) };
    }
    expect(pathname).toBe("/internal/product-storage/product-graph");
    expect(headers.get("X-API-Key")).toBe("executor-key");
    expect(headers.get("X-Ontomato-Query-Service-Token")).toBe("graph-test-service");
    expect(body).toEqual({ domainId: owner.domainId, locale: "en" });
    const scope = headers.get(scopeHeader);
    if (scope !== null) expect(scope).toBe("stored-caller");

    return {
      text: JSON.stringify({
        panels: [{
          id: "orders",
          name: "orders",
          revision: 1,
          template: false,
          builtin: false,
          references: [
            { targetKind: "PROJECTION", targetId: "orders-view", usage: "member.projection" },
            { targetKind: "PROJECTION", targetId: "payroll-view", usage: "member.projection" },
          ],
        }],
        projections: [
          {
            id: "orders-view",
            name: "orders-view",
            revision: 1,
            shared: false,
            builtin: false,
            references: [
              { targetKind: "OBJECT_TYPE", targetId: "Order", usage: "projection.object-type" },
              { targetKind: "ACTION", targetId: "approve", usage: "projection.action" },
              { targetKind: "METRIC", targetId: "orders-total", usage: "projection.metric" },
            ],
          },
          {
            id: "payroll-view",
            name: "payroll-view",
            revision: 1,
            shared: false,
            builtin: false,
            references: [
              { targetKind: "OBJECT_TYPE", targetId: "Order", usage: "projection.object-type" },
              { targetKind: "METRIC", targetId: "payroll-total", usage: "projection.metric" },
            ],
          },
          {
            id: "obsolete",
            name: "obsolete",
            revision: 1,
            shared: false,
            builtin: false,
            references: [
              { targetKind: "OBJECT_TYPE", targetId: "platform:Application", usage: "projection.object-type" },
            ],
          },
        ],
        objectDetailMappings: [{ className: "NotMounted", panelId: "unregistered" }],
        applications: [{
          id: "app",
          names: { en: "Application" },
          canMaintain: true,
          framePanelId: null,
          panelIds: ["orders"],
          defaultAgentIds: ["agent-sales", "agent-disabled"],
        }],
        authorization: {
          entries: [],
          rolePolicies: [{ policyId: "policy", roleId: "role", kind: "OBJECT" }],
          policyGrants: [{ policyId: "policy", targetKind: "APPLICATION", targetKey: "app", verb: "EDIT", levelLabel: "Edit" }],
        },
        objectTypes: { Order: "Orders" },
        actions: { approve: "Approve" },
        metrics: scope
          ? { "orders-total": "Orders total" }
          : { "orders-total": "Orders total", "payroll-total": "Payroll total" },
      }),
    };
  });

  const path: JavaPanelRead = {
    source: { kind: "registered", applicationId: "app", useId: "graph" },
    registration: { panelId: "orders", framePanelId: "frame", inputs: {} },
    uses: [],
  };
  const read = (caller?: string) => readPanelOwnerData(
    owner,
    { apiKey: "executor-key", locale: "en", headers: caller ? { [scopeHeader]: caller } : {} },
    { kind: "platform", typeId: OBJECT_TYPE, method: "productGraph" },
    {},
    {} as ProductProjection,
    path,
  );
  const ordinary = await read();
  const scoped = await read("stored-caller");

  for (const [reply, payrollLabel] of [[ordinary, "Payroll total"], [scoped, "payroll-total"]] as const) {
    expect(reply).toMatchObject({
      fields: {
        graph: {
          value: {
            nodes: expect.arrayContaining([
              expect.objectContaining({ id: "metric:orders-total", name: "Orders total" }),
              expect.objectContaining({ id: "metric:payroll-total", name: payrollLabel }),
              expect.objectContaining({ id: "object-type:Order", name: "Orders" }),
              expect.objectContaining({ id: "action:approve", name: "Approve" }),
              expect.objectContaining({ id: "agent:agent-sales", name: "Sales Assistant" }),
            ]),
            edges: expect.arrayContaining([
              { source: "asset:app", target: "asset:orders", relation: "navigates", storage: "product-index" },
              { source: "asset:app", target: "agent:agent-sales", relation: "identity", storage: "product-index" },
              { source: "policy:policy", target: "asset:app", relation: "edit", storage: "governance", label: "Edit" },
              { source: "grant:role:role", target: "policy:policy", relation: "uses-policy", storage: "governance" },
            ]),
          },
        },
      },
    });
    const nodes = (reply as { fields: { graph: { value: { nodes: Array<{ id: string }> } } } }).fields.graph.value.nodes;
    expect(nodes.some(node => node.id === "asset:obsolete")).toBe(false);
    expect(nodes.some(node => node.id === "agent:agent-disabled")).toBe(false);
  }
});

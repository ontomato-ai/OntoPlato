import { createHash } from "node:crypto";
import type { Request, Response } from "express";
import { beforeEach, expect, it, vi } from "vitest";
import { APPLICATION_SHARE_HEADER } from "@ontomato/contracts/application-share-links";
import { dashboardCardPrimaryKey } from "@ontomato/contracts/dashboard";
import { AGENT_SESSION, APPLICATION_SHARE_LINK, DASHBOARD, DASHBOARD_CARD, METRIC_VIEW, OBJECT_TYPE, customerOntologyReads, platformObjectTypes } from "@ontomato/contracts/platform-object-types";
import { METRIC_CHART_COMPONENT } from "@ontomato/contracts/product-panels";
import type { JavaPanelRead } from "../../../services/product-panels/java-panel-reads";
import { HttpError } from "../../../utils/errors";

const mocks = vi.hoisted(() => ({
  post: vi.fn(), open: vi.fn(), member: vi.fn(), history: vi.fn(), subscribe: vi.fn(),
  dashboard: vi.fn(), listDashboards: vi.fn(),
  readComponentPackage: vi.fn(), bundledProjections: vi.fn(), panelDomainComponents: vi.fn(),
}));
vi.mock("../../../utils/backend-client", async original => ({
  ...await original<typeof import("../../../utils/backend-client")>(),
  backendPost: mocks.post,
}));
vi.mock("../../../services/product-governance/service-authentication", async original => ({
  ...await original<typeof import("../../../services/product-governance/service-authentication")>(),
  productGovernanceServiceHeaders: () => ({ "X-Ontomato-Query-Service-Token": "workbench" }),
}));
vi.mock("../../../services/product-panels/open-entry", () => ({ openApplicationDefinitions: mocks.open }));
vi.mock("../../../services/product-panels/bundled-projections", async original => ({
  ...await original<typeof import("../../../services/product-panels/bundled-projections")>(),
  readBundledPanelProjections: mocks.bundledProjections,
}));
vi.mock("../../../services/product-panels/component-catalogue", async original => ({
  ...await original<typeof import("../../../services/product-panels/component-catalogue")>(),
  readPanelDomainComponents: mocks.panelDomainComponents,
}));
vi.mock("../../../services/component-packages/store", async original => ({
  ...await original<typeof import("../../../services/component-packages/store")>(),
  readComponentPackage: mocks.readComponentPackage,
}));

vi.mock("../../../services/product-panels/data-reads", async original => ({
  ...await original<typeof import("../../../services/product-panels/data-reads")>(),
  resolveReadMember: mocks.member,
}));
vi.mock("../../../services/assistant/session-panel-reads", async original => ({
  ...await original<typeof import("../../../services/assistant/session-panel-reads")>(),
  readAgentSessionHistory: mocks.history,
  openAgentSessionReply: mocks.subscribe,
}));
vi.mock("../../../services/dashboard/store", async original => ({
  ...await original<typeof import("../../../services/dashboard/store")>(),
  getDashboard: mocks.dashboard,
  listDashboards: mocks.listDashboards,
}));
vi.mock("../../../utils/sse", async original => ({
  ...await original<typeof import("../../../utils/sse")>(),
  openSseResponse: () => ({ closed: false }),
}));

import { createApplicationShareRouter } from "../application-share-links";

const router = createApplicationShareRouter((_req, _res, next) => next());
const shareToken = "A".repeat(43);
const source = { kind: "registered", applicationId: "app-shared", useId: "use-start" };
const read = { source, memberPath: [{ member: "list" }], inputs: {} };

function call(method: string, path: string, body?: unknown, headers: Record<string, string> = { [APPLICATION_SHARE_HEADER]: shareToken }) {
  return new Promise<{ status: number; body: unknown }>((resolve, reject) => {
    let status = 200;
    const res = {
      locals: {},
      write(chunk: string) {
        resolve({ status, body: JSON.parse(chunk.trim().slice("data: ".length)) });
      },
      status(code: number) { status = code; return this; },
      json(value: unknown) { resolve({ status, body: value }); return this; },
    } as Response;
    const req = {
      method, url: path, path, query: {}, body, headers, res,
      header(name: string) { return headers[name]; },
    } as unknown as Request;
    router(req, res, error => {
      if (error instanceof HttpError) {
        resolve({ status: error.status, body: { error: { code: error.code } } });
      } else {
        reject(error ?? new Error("No matching share route"));
      }
    });
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  mocks.post.mockResolvedValue({ text: JSON.stringify({ applicationId: "app-shared", startAddress: "/applications/app-shared" }) });
});

it("only counts the external request once and maps the owner's limit to 429", async () => {
  mocks.post.mockRejectedValueOnce(new HttpError(429, "Limit reached"));
  expect(await call("GET", "/open")).toEqual({ status: 429, body: { error: { code: "SHARE_RATE_LIMITED" } } });
  expect(mocks.post).toHaveBeenCalledTimes(1);
  expect(mocks.post).toHaveBeenCalledWith(
    "application-share-access", expect.stringContaining("/internal/share-links/access"), {},
    expect.objectContaining({ retries: 0, headers: expect.objectContaining({ [APPLICATION_SHARE_HEADER]: shareToken }) }),
  );
  expect(mocks.open).not.toHaveBeenCalled();
});

it("rejects cross-application reads and operation reads before the registered plan runs", async () => {
  const forbidden = await call("POST", "/product-panels/read-batch", {
    reads: [{ ...read, source: { ...source, applicationId: "app-other" }, dataName: "rows" }],
  });
  expect(forbidden).toMatchObject({ status: 403, body: { error: { code: "SHARED_SOURCE_FORBIDDEN" } } });
  const operations = await call("POST", "/product-panels/read", { ...read, operations: true });
  expect(operations).toMatchObject({ status: 403, body: { error: { code: "SHARED_OPERATION_FORBIDDEN" } } });
  expect(mocks.post).toHaveBeenCalledTimes(2);
  expect(mocks.open).not.toHaveBeenCalled();
});

it("requires the dedicated share header", async () => {
  const missing = await call("GET", "/open", undefined, {});
  expect(missing).toMatchObject({ status: 401, body: { error: { code: "SHARE_UNAVAILABLE" } } });
  expect(mocks.post).not.toHaveBeenCalled();
});

const viewer = { userId: "reader", domainId: "domain" };
const locatedEntry = {
  applicationId: source.applicationId, use: {
    id: source.useId, pageKey: "start", panelId: "start-panel", path: "/applications/app-shared/start", names: { en: "Start" },
  },
};

function javaReads(handle: (item: JavaPanelRead) => object) {
  mocks.post.mockImplementation(async (_operation, url: string, request) => {
    if (url.endsWith("/internal/share-links/access")) {
      return { text: JSON.stringify({ applicationId: source.applicationId, startAddress: locatedEntry.use.path }) };
    }
    if (!url.endsWith("/internal/workbench-panel-reads")) throw new Error(`Unexpected Java read: ${url}`);
    const data = request.kind === "locate"
      ? { viewer, entries: [{ kind: "ready", entry: locatedEntry }] }
      : { viewer, results: request.reads.map(handle) };
    return { text: JSON.stringify(data) };
  });
}

function placedProjection(data: Record<string, object>, definition: Record<string, unknown> = {}) {
  mocks.member.mockImplementationOnce(async (_owner, _credentials, _request, _cache, collectUse) => {
    const id = (definition.id as string | undefined) ?? "projection";
    collectUse("projection", { id, domainId: viewer.domainId, ownerId: "author" });
    return {
      inputs: {}, member: {}, projection: { id, inputs: {}, outputs: {}, componentId: "fixture", data, ...definition },
    };
  });
}

it("keeps local read permission out of the public signature and refuses conversation history and reply before dispatch", async () => {
  expect(Object.hasOwn(customerOntologyReads.query, "shareable")).toBe(false);
  expect(Object.hasOwn(platformObjectTypes[METRIC_VIEW].reads!.result, "shareable")).toBe(false);
  const session = { object: { literal: { className: AGENT_SESSION, primaryKey: "session" } } };
  const objectRows = [{ primaryKey: "order-1", label: "Order", fields: {} }];
  javaReads(item => {
    expect(item.call).toMatchObject({ type: "customer:ObjectType", name: "query" });
    return { status: "ready", payload: { rows: objectRows, hasMore: false } };
  });
  placedProjection({ history: { source: session, read: "history", params: {} } });
  placedProjection({ rows: { source: { type: { kind: "ObjectType", id: "Order" } }, read: "query", params: {} } });
  const batch = await call("POST", "/product-panels/read-batch", {
    reads: [{ ...read, dataName: "history" }, { ...read, dataName: "rows" }],
  });
  expect(batch).toMatchObject({ status: 200, body: { results: [
    { status: "forbidden" }, { status: "ready", value: { rows: objectRows } },
  ] } });
  placedProjection({ reply: { source: session, read: "reply", params: { position: { literal: "position" } } } });
  const stream = await call("POST", "/product-panels/live-reads", {
    reads: [{ ...read, dataName: "reply", position: "position" }],
  });
  expect(stream).toMatchObject({ status: 200, body: { kind: "status", response: { status: "forbidden" } } });
  expect(mocks.history).not.toHaveBeenCalled();
  expect(mocks.subscribe).not.toHaveBeenCalled();
});

it.each(["mine", "domain"])("refuses the share-management list in %s scope before dispatch", async scope => {
  javaReads(item => {
    expect(item.call?.type).not.toBe(APPLICATION_SHARE_LINK);
    return { status: "ready" };
  });
  placedProjection({ rows: {
    source: { type: { kind: "PlatformObjectType", id: APPLICATION_SHARE_LINK } },
    read: "list",
    params: { scope: { literal: scope } },
  } });
  const response = await call("POST", "/product-panels/read-batch", {
    reads: [{ ...read, dataName: "rows" }],
  });
  expect(response).toMatchObject({ status: 200, body: { results: [{ status: "forbidden" }] } });
});

it("refuses ObjectType.instances locally while serving the bound business object's query", async () => {
  const rows = [{ primaryKey: "order-1", label: "Order", fields: {} }];
  javaReads(item => {
    expect(item.call).toMatchObject({ type: "customer:ObjectType", name: "query" });
    return { status: "ready", payload: { rows, hasMore: false } };
  });
  placedProjection({ instances: {
    source: { type: { kind: "PlatformObjectType", id: OBJECT_TYPE } },
    read: "instances",
    params: { className: { literal: "Order" } },
  } });
  placedProjection({ rows: { source: { type: { kind: "ObjectType", id: "Order" } }, read: "query", params: {} } });
  const batch = await call("POST", "/product-panels/read-batch", {
    reads: [{ ...read, dataName: "instances" }, { ...read, dataName: "rows" }],
  });
  expect(batch).toMatchObject({ status: 200, body: { results: [
    { status: "forbidden" }, { status: "ready", value: { rows } },
  ] } });
});

it("requires a registered chart, its projection USE and the metric USE before reading the source card", async () => {
  const sourceBoard = { dashboardId: "board", cardId: "chart" };
  const primaryKey = dashboardCardPrimaryKey(sourceBoard);
  const id = "metric-chart-" + createHash("sha256").update(JSON.stringify([viewer.domainId, sourceBoard.dashboardId, sourceBoard.cardId])).digest("hex");
  const cardSource = { object: { literal: { className: DASHBOARD_CARD, primaryKey } } };
  const data = { template: { source: cardSource, read: "chartTemplate", params: {} }, result: { source: cardSource, read: "result", params: {} } };
  const chart = { id, componentId: METRIC_CHART_COMPONENT, ownerId: "author", metricId: "metric" };
  const chartFile = {
    name: "trend.chart.json",
    content: { dataset: [{ id: "metric", dimensions: ["x", "y"], source: [] }],
      series: [{ id: "line", type: "line", datasetId: "metric", encode: { x: "x", y: "y" } }], ontomato: {} },
  };
  const output = { rows: [{ y: 7 }], columns: [{ key: "y", label: "Total", type: null }], truncation: null };
  mocks.dashboard.mockResolvedValue({ groups: [{
    charts: [{ id: sourceBoard.cardId, chartFile, query: { metricId: "metric", parameters: {} } }],
  }] });
  javaReads(item => {
    if (!item.call) return { status: "ready" };
    expect(item.uses).toMatchObject([{ target: { kind: "PROJECTION", id } }]);
    if (item.call.name === "describe") {
      expect(item.call).toMatchObject({ type: METRIC_VIEW, parameters: { primaryKey: "metric" } });
      return { status: "ready", payload: { status: "available", metric: {
        id: "metric", revision: "r1", status: "published", name: "Metric", parameterDefs: [], outputColumns: [],
      } } };
    }
    expect(item.call).toMatchObject({ type: METRIC_VIEW, name: "result", parameters: { primaryKey: "metric" } });
    return { status: "ready", payload: output };
  });
  placedProjection(data, chart);
  placedProjection(data, chart);
  placedProjection(data);
  placedProjection(data, { ...chart, id: "different-projection" });
  placedProjection({ rows: { source: { type: { kind: "PlatformObjectType", id: DASHBOARD } }, read: "list", params: {} } });
  const batch = await call("POST", "/product-panels/read-batch", {
    reads: ["template", "result", "result", "result", "rows"].map(dataName => ({ ...read, dataName })),
  });
  expect(batch).toMatchObject({ status: 200, body: { results: [
    { status: "ready", value: { chartFile: { name: "trend.chart.json" } } },
    { status: "ready", value: output },
    { status: "forbidden" }, { status: "forbidden" }, { status: "forbidden" },
  ] } });
  expect(mocks.dashboard).toHaveBeenCalledTimes(2);
  expect(mocks.dashboard).toHaveBeenCalledWith("author", viewer.domainId, "board", undefined);
  expect(mocks.listDashboards).not.toHaveBeenCalled();

  javaReads(() => ({ status: "ready", payload: { status: "unavailable" } }));
  mocks.dashboard.mockClear();
  placedProjection(data, chart);
  const denied = await call("POST", "/product-panels/read", { ...read, dataName: "template" });
  expect(denied).toMatchObject({ body: { status: "forbidden" } });
  expect(mocks.dashboard).not.toHaveBeenCalled();
});

it("serves current platform component package releases strictly for components the shared panel depends on", async () => {
  const pkgName = "@example/charts";
  const projectedId = `${pkgName}:TrendChart`;
  const directId = `${pkgName}:LegendBadge`;
  const release = {
    name: pkgName,
    version: "1.2.0",
    author: "Example",
    digest: "b".repeat(64),
    artifactRoot: `/apps-sdk/component-packages/example-charts/${"b".repeat(64)}/`,
    components: [{
      componentId: projectedId,
      module: pkgName,
      exportName: "TrendChart",
      role: "presentation",
      meaning: "Trend chart",
      ports: { props: [], events: [], slots: [] },
    }],
    entries: { [pkgName]: "dist/index.mjs" },
  };
  mocks.open.mockResolvedValue({
    owner: { domainId: "domain-a", userId: "reader" },
    entry: { applicationId: "app-shared", use: { id: "use-start" } },
    projections: new Map(),
    componentUsable: new Map(),
    frame: null,
    content: {
      panel: { id: "panel-1", domainId: "domain-a", content: { html: "<div></div>" }, manifest: { state: {}, members: {} } },
      projectionIds: ["proj-chart"],
    },
  });
  mocks.bundledProjections.mockResolvedValue({
    "proj-chart": { status: "ready", projection: { id: "proj-chart", componentId: projectedId } },
  });
  mocks.panelDomainComponents.mockResolvedValue({
    [directId]: { componentId: directId, packageRef: pkgName },
  });
  mocks.readComponentPackage.mockResolvedValue(release);

  const ok = await call("POST", "/component-packages/platform", {
    panel: { source },
    name: pkgName,
    componentIds: [projectedId, directId],
  });
  expect(ok).toEqual({ status: 200, body: release });
  expect(mocks.readComponentPackage).toHaveBeenCalledWith(pkgName);

  mocks.readComponentPackage.mockClear();
  const undeclared = await call("POST", "/component-packages/platform", {
    panel: { source },
    name: pkgName,
    componentIds: [`${pkgName}:OtherWidget`],
  });
  expect(undeclared).toMatchObject({ status: 403, body: { error: { code: "SHARED_COMPONENT_FORBIDDEN" } } });
  expect(mocks.readComponentPackage).not.toHaveBeenCalled();

  const mismatchedPackage = await call("POST", "/component-packages/platform", {
    panel: { source },
    name: "@example/other",
    componentIds: [projectedId],
  });
  expect(mismatchedPackage).toMatchObject({ status: 403, body: { error: { code: "SHARED_COMPONENT_FORBIDDEN" } } });

  const domainOnPlatformRoute = await call("POST", "/component-packages/platform", {
    panel: { source },
    name: pkgName,
    componentIds: ["domain-package:@example/local:Matrix"],
  });
  expect(domainOnPlatformRoute).toMatchObject({ status: 403, body: { error: { code: "SHARED_COMPONENT_FORBIDDEN" } } });
});

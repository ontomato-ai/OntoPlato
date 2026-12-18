import { once } from "node:events";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import express, { type RequestHandler } from "express";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { APPLICATION_SHARE_HEADER } from "@ontomato/contracts/application-share-links";
import { EXECUTION_CONTEXT_HEADER, previewExecutionContextHeader } from "@ontomato/contracts/execution-context";
import { PANEL_NESTED_READ_PATH, PANEL_READ_BATCH_PATH } from "@ontomato/contracts/panel-host";
import { APPLICATION_OPEN_PATH } from "@ontomato/contracts/product-panels";
import { METRIC_VIEW, PERSONAL_BOARD, PRODUCT_PANEL } from "@ontomato/contracts/platform-object-types";
import { createProductPanelReadRouter } from "../product-panel-data";
import { productPanelOpeningRouter, productPanelsRouter } from "../product-panels";
import { getApiKeyFromRequest, getTokenFromRequest } from "../../../utils/request";

const mocks = vi.hoisted(() => ({ post: vi.fn(), query: vi.fn(), panel: vi.fn(), panels: vi.fn(), storage: vi.fn(), candidate: vi.fn() }));
vi.mock("../../../utils/backend-client", async original => ({
  ...await original<typeof import("../../../utils/backend-client")>(), backendPost: mocks.post,
}));
vi.mock("../../../infrastructure/product-storage-client", async original => ({
  ...await original<typeof import("../../../infrastructure/product-storage-client")>(), postStorage: mocks.storage,
}));
vi.mock("../../../infrastructure/product-current", async original => ({
  ...await original<typeof import("../../../infrastructure/product-current")>(),
  findCurrentProduct: mocks.panel, findCurrentProducts: mocks.panels,
}));
vi.mock("../../../infrastructure/postgres", async original => ({
  ...await original<typeof import("../../../infrastructure/postgres")>(),
  getPostgresPool: () => ({ query: mocks.query }), qualifiedTable: (name: string) => name,
}));
vi.mock("../../../services/product-panels/component-catalogue", async original => ({
  ...await original<typeof import("../../../services/product-panels/component-catalogue")>(), validateProjectionComponent: async () => undefined,
}));
vi.mock("../../../services/product-panels/access", async original => ({
  ...await original<typeof import("../../../services/product-panels/access")>(), requireCurrentDefinitionUse: async () => {},
}));

vi.mock("../../../services/workspaces/panel-candidate", () => ({ resolvePanelCandidateMember: mocks.candidate }));

const root = "builtin-product-personal-workspace";
const boardId = "board-second";
const defaultBoardId = "board-first";
const tile = "metric-tile";
const source = { kind: "registered", applicationId: "home", useId: "home" };
const use = { id: "home", pageKey: "home", path: "/home", panelId: root, names: { en: "Home" } };
const entry = { applicationId: "home", use };
const owner = { userId: "reader", domainId: "domain-a" };
const login = { tk: "reader-token" };
const boardStep = (panelId: string) => ({
  member: "activeBoard", selection: { stateValue: { className: PRODUCT_PANEL, primaryKey: panelId }, target: { panelId } },
});
const boardList = { source, memberPath: [{ member: "boardTabs" }], dataName: "items", inputs: {} };
const boardRead = { source, memberPath: [boardStep(boardId), { member: "tile" }], dataName: "result", inputs: {} };
const time = "2026-12-18T00:00:00Z";
const metadata = { status: "ACTIVE", storageVersion: "1", ownerId: owner.userId, domainId: owner.domainId,
  revision: 1, createdAt: time, updatedAt: time };
const savedRow = { membership_seq: 2, home_panel_id: "legacy-override", personal_boards: { panelIds: [defaultBoardId, boardId], selectedPanelId: defaultBoardId } };
const homeDefinition = {
  name: "Personal workspace", visibility: "platform", description: "", content: { html: "<main></main>" },
  manifest: { state: { selectedBoard: { type: { kind: "object", objectType: PRODUCT_PANEL } } }, members: {
    activeBoard: { target: { fromState: "selectedBoard", candidates: { rule: "usable" } } },
    boardTabs: { target: { projectionId: "builtin-product-personal-workspace-tabs" } },
  } },
};
const projection = { visibility: "private", description: "", config: {}, inputs: {}, outputs: {} };
const tabProjection = { ...projection, visibility: "platform", name: "Board tabs", componentId: "@ontomato/sdk:DataTable", data: {
  items: { source: { type: { kind: "PlatformObjectType", id: PERSONAL_BOARD } }, read: "list", params: {} },
} };
const metricProjection = { ...projection, name: "Tile", componentId: "@ontomato/sdk:MetricTable", data: {
  result: { source: { object: { literal: { className: METRIC_VIEW, primaryKey: "metric-a" } } }, read: "result", params: {} },
} };
const metric = { columns: [{ key: "count", label: "Count", type: "number" }], rows: [{ count: 1 }], truncation: null };
let interactiveLogin: boolean;
let server: Server;
let base: string;

beforeAll(async () => {
  const authenticate: RequestHandler = (req, _res, next) => {
    Object.assign(req, { ...owner, interactiveLogin: true, token: getTokenFromRequest(req), apiKey: getApiKeyFromRequest(req), locale: "en" });
    next();
  };
  const app = express();
  app.use(express.json());
  app.use("/api", createProductPanelReadRouter(authenticate));
  app.use("/share/api", createProductPanelReadRouter(authenticate, () => ({
    credentials: { headers: { [APPLICATION_SHARE_HEADER]: "shared-token" } },
    options: { shared: true }, requireRead: () => {}, cacheControl: "no-store",
  })));
  app.use("/api/product-panels", productPanelOpeningRouter);
  app.use("/api/product-panels", authenticate, productPanelsRouter);
  server = app.listen(0, "127.0.0.1");
  await once(server, "listening");
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "fixture-service");
});

afterAll(async () => {
  vi.unstubAllEnvs();
  await new Promise<void>((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
});

beforeEach(() => {
  vi.resetAllMocks();
  interactiveLogin = true;
  const rows = new Map([
    [root, { ...metadata, id: root, domainId: null, ownerId: null, createdAt: new Date(time), updatedAt: new Date(time), definition: homeDefinition }],
    ["builtin-product-personal-workspace-tabs", { ...metadata, id: "builtin-product-personal-workspace-tabs", domainId: null, ownerId: null, createdAt: new Date(time), updatedAt: new Date(time), definition: tabProjection }],
  ]);
  mocks.panel.mockImplementation(async (_domain, _kind, id) => rows.get(id));
  mocks.panels.mockImplementation(async (_domain, _kind, ids: string[]) =>
    new Map(ids.flatMap(id => rows.has(id) ? [[id, rows.get(id)]] : [])));
  mocks.query.mockImplementation(async (sql: string, params: unknown[]) => {
    expect(sql).toMatch(/SELECT personal_boards FROM platform_home_preferences/u);
    expect(params).toEqual([owner.domainId, owner.userId, "M2", 2]);
    return { rows: [savedRow] };
  });
  const personalRows = new Map([defaultBoardId, boardId, tile].map(id => {
    const kind = id === tile ? "PROJECTION" : "PANEL";
    const definition = id === tile ? metricProjection : { name: id, visibility: "private", description: "", content: { html: "<main></main>" },
      manifest: { state: {}, members: { tile: { target: { projectionId: tile } } } },
    };
    return [id, { ...metadata, kind, id, name: definition.name, scope: "personal", definition }];
  }));
  mocks.storage.mockImplementation(async (_operation, path: string, input) => {
    if (path.endsWith("/revisions")) {
      expect(input.includePersonal).toBe(true);
      return { items: input.targets.map(({ id }: { id: string }) => {
        const { definition: _definition, ...record } = personalRows.get(id)!;
        return record;
      }) };
    }
    expect(path).toMatch(/\/personal\/get$/u);
    return { items: input.keys.map(({ id }: { id: string }) => personalRows.get(id)) };
  });
  mocks.candidate.mockResolvedValue({
    panel: { id: "candidate-panel" },
    member: { target: { projectionId: tile } },
    projection: { ...metricProjection, id: tile },
  });
  mocks.post.mockImplementation(async (_operation, url: string, body, { headers }) => {
    expect(url).toMatch(/\/internal\/workbench-panel-reads$/u);
    const preview = headers[EXECUTION_CONTEXT_HEADER] === previewExecutionContextHeader;
    const viewer = { ...owner, membershipId: "M2", membershipSeq: 2, interactiveLogin: interactiveLogin && !preview };
    switch (body.kind) {
      case "open":
        expect(body.entry).toEqual({ path: "/home" });
        return { text: JSON.stringify({ viewer, entry: { ...entry, allowStandalone: true,
          menu: { groups: [], panelUses: [use], singleEntry: true } },
          visibility: { PROJECTION: { USE: { all: true, objectIds: [], authorId: null } } },
        }) };
      case "locate":
        return { text: JSON.stringify({ viewer, entries: [{ kind: "ready", entry }] }) };
      case "read":
        return { text: JSON.stringify({ viewer, results: body.reads.map((item: {
          call?: { type: string }; personalPlacement?: unknown;
        }) => {
          if (item.call?.type === METRIC_VIEW && (preview || !item.personalPlacement)) {
            return { status: "forbidden", error: "Personal metric requires an interactive placement" };
          }
          return { status: "ready", ...(item.call !== undefined && { payload: metric }) };
        }) }) };
      default:
        throw new Error(`Unexpected Java request ${body.kind}`);
    }
  });
});

function post(path: string, body: unknown, headers: Record<string, string> = login, prefix = "/api") {
  return fetch(base + prefix + path, { method: "POST", headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify(body) });
}

it("opens the built-in workspace and resolves the exact pinned tab despite a stored legacy home override", async () => {
  for (const address of ["/home", `/home?board=${boardId}`]) {
    const location = new URL(address, base);
    const opened = await fetch(base + "/api" + APPLICATION_OPEN_PATH + "?" + new URLSearchParams({ path: location.pathname }), { headers: login });
    const openedBody = await opened.json();
    expect(opened.status, JSON.stringify(openedBody)).toBe(200);
    expect(openedBody).toMatchObject({ use: { panelId: root }, content: { panel: { id: root } } });

    const panelId = location.searchParams.get("board") ?? defaultBoardId;
    const nested = await post(PANEL_NESTED_READ_PATH, { source, memberPath: [boardStep(panelId)] });
    const nestedBody = await nested.json();
    expect(nested.status, JSON.stringify(nestedBody)).toBe(200);
    expect(nestedBody).toMatchObject({ panel: { id: panelId } });
  }
});

it("uses Java-verified login for boardTabs and a personal activeBoard metric from a token-only batch", async () => {
  const response = await post(PANEL_READ_BATCH_PATH, { reads: [boardList, boardRead] });
  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body, JSON.stringify(body)).toMatchObject({ results: [
    { status: "ready", value: [{ primaryKey: defaultBoardId }, { primaryKey: boardId }] },
    { status: "ready", value: metric },
  ] });
  const batch = mocks.post.mock.calls.find(([, , body]) => body.kind === "read")![2];
  expect(batch.reads[0]).not.toHaveProperty("personalPlacement");
  expect(batch.reads[1]).toMatchObject({
    personalPlacement: { panelId: boardId, projectionId: tile },
    call: { type: METRIC_VIEW, name: "result" },
  });
});

it.each([
  ["preview", { ...login, [EXECUTION_CONTEXT_HEADER]: previewExecutionContextHeader }, "/api"],
  ["API key", { "x-api-key": "key" }, "/api"],
  ["share", {}, "/share/api"],
  ["agent run", { ...login, [AGENT_EXECUTION_HEADER]: "run" }, "/api"],
  ["retrieval", { ...login, "X-Ontomato-Retrieval-Caller-Id": "caller" }, "/api"],
  ["non-interactive Java viewer", login, "/api"],
] as const)("rejects personal board reads for %s", async (kind, headers, prefix) => {
  interactiveLogin = kind !== "non-interactive Java viewer";
  const response = await post(PANEL_READ_BATCH_PATH, { reads: [boardList, boardRead] }, headers, prefix);
  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body, JSON.stringify(body)).toMatchObject({ results: [{ status: "forbidden" }, { status: "forbidden" }] });
  expect(mocks.storage).not.toHaveBeenCalled();
  if (kind === "preview") {
    expect(mocks.post.mock.calls.map(([, , , options]) => options.headers[EXECUTION_CONTEXT_HEADER]))
      .toEqual([previewExecutionContextHeader, previewExecutionContextHeader]);
  }
});

it("uses the membership returned by Java to hide tabs from a removed membership", async () => {
  mocks.query.mockImplementation(async (sql: string, params: unknown[]) => {
    expect(sql).toMatch(/membership_seq=\$4/u);
    expect(params).toEqual([owner.domainId, owner.userId, "M2", 2]);
    return { rows: [] };
  });
  const response = await post(PANEL_READ_BATCH_PATH, { reads: [boardList, boardRead] });
  expect(response.status).toBe(200);
  expect(await response.json()).toMatchObject({ results: [{ status: "empty" }, { status: "forbidden" }] });
  expect(mocks.storage).not.toHaveBeenCalled();
});

it.each([false, true])("isolates the candidate in a mixed Home batch with request preview=%s", async requestPreview => {
  const candidate = {
    ...boardRead,
    source: { kind: "candidate", workspace: { id: "11111111-1111-4111-8111-111111111111", ref: "working" } },
    memberPath: [{ member: "tile" }],
  };
  const headers = requestPreview ? { ...login, [EXECUTION_CONTEXT_HEADER]: previewExecutionContextHeader } : login;
  const response = await post(PANEL_READ_BATCH_PATH, { reads: [boardList, candidate, boardRead] }, headers);
  expect(response.status).toBe(200);
  const candidateResult = { status: "forbidden", reason: "Personal metric requires an interactive placement" };
  expect(await response.json()).toMatchObject({ results: requestPreview
    ? [{ status: "forbidden" }, candidateResult, { status: "forbidden" }]
    : [
      { status: "ready", value: [{ primaryKey: defaultBoardId }, { primaryKey: boardId }] },
      candidateResult,
      { status: "ready", value: metric },
    ] });
  expect(mocks.candidate).toHaveBeenCalledWith(expect.objectContaining(owner), expect.objectContaining({
    interactiveLogin: false, executionKind: "preview", headers: expect.objectContaining({
      [EXECUTION_CONTEXT_HEADER]: previewExecutionContextHeader,
    }),
  }), candidate.source.workspace, candidate.memberPath);

  const calls = mocks.post.mock.calls.map(([, , body, options]) => ({ body, preview: options.headers[EXECUTION_CONTEXT_HEADER] }));
  expect(calls.map(call => [call.body.kind, call.preview])).toEqual(requestPreview
    ? [["locate", previewExecutionContextHeader], ["read", previewExecutionContextHeader]]
    : [["locate", undefined], ["read", undefined], ["read", previewExecutionContextHeader]]);
  const previewBatch = calls.find(call => call.preview && call.body.kind === "read")!.body;
  expect(previewBatch.reads.filter((read: { source: { kind: string } }) => read.source.kind === "direct")).toEqual([
    expect.objectContaining({ call: expect.objectContaining({ type: METRIC_VIEW, name: "result" }) }),
  ]);
  for (const read of previewBatch.reads) expect(read).not.toHaveProperty("personalPlacement");
  if (!requestPreview) {
    expect(calls[1].body.reads).toMatchObject([{ source }, { source, personalPlacement: { panelId: boardId, projectionId: tile } }]);
  }
});

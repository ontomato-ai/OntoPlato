import { beforeEach, expect, it, vi } from "vitest";
import { JAVA_PERSONAL_PRODUCT_STORAGE_PATHS as paths, JAVA_PRODUCT_STORAGE_PATHS, personalMetricPlaceholder,
  type PersonalProductBatchUpsertRequest, type PersonalProductRecord } from "@ontomato/contracts/java-product-storage";
import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { parseApplicationSource } from "../../app-builder/source-codec";
import { HttpError } from "../../../utils/errors";
import type { PersonalBoardPreferences } from "@ontomato/contracts/platform-home";
import type { PanelOperationHost } from "../../product-panels/server-operations";

const mocks = vi.hoisted(() => ({
  post: vi.fn(), preferences: vi.fn(), change: vi.fn(), readPublic: vi.fn(), requireObject: vi.fn(), createDraft: vi.fn(),
  artifact: vi.fn(), content: vi.fn(), resolve: vi.fn(), dataset: vi.fn(), describe: vi.fn(),
}));
vi.mock("../../../infrastructure/product-storage-client", async original => ({
  ...await original<typeof import("../../../infrastructure/product-storage-client")>(), postStorage: mocks.post,
}));
vi.mock("../../platform-home/store", () => ({ platformHomeStore: { personalBoards: mocks.preferences, changePersonalBoards: mocks.change } }));
vi.mock("../../product-panels/current", async original => ({
  ...await original<typeof import("../../product-panels/current")>(), readCurrentPanel: mocks.readPublic,
}));
vi.mock("../../product-governance/authorization", async original => ({
  ...await original<typeof import("../../product-governance/authorization")>(), requireObject: mocks.requireObject,
}));
vi.mock("../../app-builder/project-service", async original => ({
  ...await original<typeof import("../../app-builder/project-service")>(), createDraftProject: mocks.createDraft,
}));
vi.mock("../../assistant/service", () => ({ assistantService: mocks }));
vi.mock("../metric-client", () => ({ BoardMetricClient: class { describe = mocks.describe; } }));

import { attachPersonalBoard, createPersonalBoard, deletePersonalBoard, detachPersonalBoard, pinPersonalBoard,
  readPersonalBoards, reorderPersonalBoards, savePersonalBoard } from "../service";
import { promotePersonalBoard } from "../promotion";
import { personalBoardOperations } from "../operations";

const owner = { domainId: "domain", userId: "reader", membershipId: "membership-1", membershipSeq: 1 };
const credentials = { token: "session-token", interactiveLogin: true, locale: "en" };
const actor = { owner, credentials };
const run = { sessionId: "session", runId: "run" };
const chartArtifact = { ...run, id: "chart", path: "outputs/sales.chart.json" };
const datasetArtifact = { ...run, id: "dataset", path: "outputs/sales.dataset.json" };
const reportArtifact = { ...run, id: "report", path: "outputs/report.md" };
const artifacts = [chartArtifact, datasetArtifact, reportArtifact];
const columns = [{ key: "name", label: "Name", type: "string" }, { key: "sales", label: "Sales", type: "number" }];
const definition = {
  dataset: [{ id: "metric", dimensions: ["name", "sales"], source: [{ name: "A", sales: 1 }] }],
  series: [{ id: "sales", type: "bar", datasetId: "metric", encode: { x: "name", y: "sales" } }],
  ontomato: { dataset: { path: datasetArtifact.path } },
};
let preferences: PersonalBoardPreferences;
let assets: Map<string, PersonalProductRecord>;
const batches = () => mocks.post.mock.calls.filter(([, path]) => path === paths.batchUpsert)
  .map(([, , request]) => request as PersonalProductBatchUpsertRequest);

beforeEach(() => {
  vi.resetAllMocks();
  preferences = { panelIds: [], selectedPanelId: null };
  assets = new Map();
  mocks.preferences.mockImplementation(async () => preferences);
  mocks.change.mockImplementation(async (_owner, change) => {
    preferences = await change(preferences);
    return preferences;
  });
  mocks.artifact.mockImplementation(async (_session, id) => artifacts.find(artifact => artifact.id === id));
  mocks.resolve.mockImplementation(async (_session, _run, path) => ({ artifact: artifacts.find(artifact => artifact.path === path) ?? null }));
  mocks.content.mockImplementation(async (_session, id) => Buffer.from(id === "report"
    ? "[Sales](sales.chart.json)\n\n[Rows](./sales.dataset.json)\n\n![Again](sales.chart.json)" : JSON.stringify(definition)));
  mocks.dataset.mockResolvedValue({ payload: {
    title: "Sales", question: "Sales by item", columns,
    recipe: { kind: "files", filesSha256: "server-digest", parameters: { year: 2026 } },
    execution: { receiptId: "receipt" },
  } });
  mocks.post.mockImplementation(async (_operation, path, input, viewer) => {
    expect(viewer).toBe(credentials);
    expect(input.domainId).toBe(owner.domainId);
    if (path === JAVA_PRODUCT_STORAGE_PATHS.revisions) {
      expect(input.includePersonal).toBe(true);
      return { items: input.targets.flatMap(({ id }: { id: string }) => {
        const record = assets.get(id);
        if (!record) return [];
        const { definition: _definition, references: _references, personalDependencies: _dependencies, ...revision } = record;
        return [revision];
      }) };
    }
    if (path === paths.get) return { items: input.keys.flatMap(({ id }: { id: string }) => assets.get(id) ?? []) };
    if (path === paths.delete) {
      assets.delete(input.id);
      return { deleted: [{ kind: input.kind, id: input.id }] };
    }
    if (path !== paths.batchUpsert) throw new Error(`Unexpected storage path ${path}`);
    const batch = input as PersonalProductBatchUpsertRequest;
    const records = batch.items.map(item => {
      const current = assets.get(item.id);
      if ((current?.revision ?? null) !== item.expectedRevision) throw new HttpError(409, "Revision changed", "REVISION_CONFLICT");
      return {
        kind: item.kind, id: item.id, name: item.name, definition: item.definition, references: item.references,
        domainId: owner.domainId, ownerId: owner.userId, scope: "personal" as const, status: "ACTIVE",
        revision: (current?.revision ?? 0) + 1, storageVersion: "v1", createdAt: "2026-12-18", updatedAt: "2026-12-18",
        personalDependencies: [],
      };
    });
    for (const record of records) assets.set(record.id, record);
    return { records: records.map(({ personalDependencies: _dependencies, ...record }) => record), metricIds: {} };
  });
});

it.each([
  ["chart", chartArtifact, ["MetricChart"]],
  ["dataset", datasetArtifact, ["MetricTable"]],
  ["report", reportArtifact, ["MetricChart", "MetricTable"]],
] as const)("pins a %s with all referenced assets in one Java transaction", async (kind, artifact, components) => {
  const result = await pinPersonalBoard(actor, { ...run, kind, artifactPath: artifact.path, boardName: "Sales review" });
  expect(result.createdBoard).toBe(true);
  expect(preferences).toEqual({ panelIds: [result.panelId], selectedPanelId: result.panelId });
  expect(batches()).toHaveLength(1);
  const [batch] = batches();
  expect(batch.personalMetrics).toEqual([expect.objectContaining({
    metricRefKey: datasetArtifact.id, source: { ...run, artifactId: datasetArtifact.id }, receiptId: "receipt",
  })]);
  expect(batch.items.map(item => item.kind)).toEqual([...components.map(() => "PROJECTION"), "PROJECTION", "PANEL"]);
  for (const [index, component] of components.entries()) {
    const item = batch.items[index];
    const metricId = personalMetricPlaceholder(datasetArtifact.id);
    expect(item).toMatchObject({
      expectedRevision: null,
      definition: { componentId: `@ontomato/sdk:${component}`,
        data: { result: { source: { object: { literal: { primaryKey: metricId } } }, params: { year: { literal: 2026 } } } } },
      references: expect.arrayContaining([expect.objectContaining({ targetKind: "METRIC", targetId: metricId })]),
    });
  }
});

it("appends to a standard board with both current revisions and refuses a stale write", async () => {
  const { panelId } = await createPersonalBoard(actor, { name: "Sales" });
  const pin = { ...run, artifactId: "dataset", kind: "dataset" as const };
  const added = await pinPersonalBoard(actor, pin);
  expect(added).toMatchObject({ panelId, createdBoard: false });
  expect(batches().at(-1)?.items.slice(-2).map(item => item.expectedRevision)).toEqual([1, 1]);
  expect((await readPersonalBoards(actor)).boards[0]).toMatchObject({ layoutKind: "standard", revision: 2 });
  const original = mocks.post.getMockImplementation()!;
  mocks.post.mockImplementation(async (...args) => {
    if (args[1] === paths.batchUpsert) throw new HttpError(409, "Revision changed", "REVISION_CONFLICT");
    return original(...args);
  });
  await expect(pinPersonalBoard(actor, pin)).rejects.toMatchObject({ status: 409, code: "REVISION_CONFLICT" });
  expect(preferences).toEqual({ panelIds: [panelId], selectedPanelId: panelId });
});

it("leaves custom source untouched and pins into a separate standard tab", async () => {
  const { panelId } = await createPersonalBoard(actor, { name: "Custom" });
  const content = { html: "<main>Edited by the owner</main>" };
  await savePersonalBoard(actor, { panelId, expectedRevision: 1, content, manifest: { state: {}, members: {} }, projections: [] });
  expect((await readPersonalBoards(actor)).boards[0].layoutKind).toBe("custom");
  const before = assets.get(panelId);
  const pinned = await pinPersonalBoard(actor, { ...run, boardPanelId: panelId, artifactId: "dataset", kind: "dataset" });
  expect(pinned.createdBoard).toBe(true);
  expect(assets.get(panelId)).toEqual(before);
  expect(preferences).toEqual({ panelIds: [panelId, pinned.panelId], selectedPanelId: pinned.panelId });
});

it("detaches tabs without deleting an asset and refuses to delete a public panel", async () => {
  const { panelId } = await createPersonalBoard(actor, { name: "Mine" });
  mocks.readPublic.mockResolvedValue({ name: "Shared", description: "", revision: 1 });
  await attachPersonalBoard(actor, { panelId: "shared" });
  await expect(reorderPersonalBoards(actor, { panelIds: ["new", panelId], selectedPanelId: panelId }))
    .rejects.toMatchObject({ status: 400, code: "PERSONAL_BOARD_REORDER_ONLY" });
  await expect(deletePersonalBoard(actor, { panelId: "shared", expectedRevision: 1 })).rejects.toMatchObject({ status: 404 });
  expect(mocks.post.mock.calls.some(([, path]) => path === paths.delete)).toBe(false);
  await detachPersonalBoard(actor, { panelId });
  expect(assets.has(panelId)).toBe(true);
  await deletePersonalBoard(actor, { panelId, expectedRevision: 1 });
  expect(assets.has(panelId)).toBe(false);
  expect(mocks.post).toHaveBeenCalledWith(expect.any(String), paths.delete,
    { domainId: owner.domainId, id: panelId, kind: "PANEL", expectedRevision: 1 }, credentials);
});

it("saves an interactive owner's candidate but refuses execution credentials", async () => {
  const { panelId } = await createPersonalBoard(actor, { name: "Mine" });
  const operation = personalBoardOperations.find(operation => operation.handlerRef === "personalBoards.savePanel")!;
  if (operation.kind !== "action" || operation.targetInput !== undefined) throw new Error("Expected an untargeted action");
  const request = async () => { throw new Error("Unexpected request"); };
  const host: PanelOperationHost = { initiator: actor, executor: actor, request, requestWorkbench: request };
  const input = { panelId, expectedRevision: 1, content: { html: "<main>Candidate</main>" }, manifest: { state: {}, members: {} } };
  expect(await operation.execute({ ...host, executor: { owner, credentials: { ...credentials, headers: { [AGENT_EXECUTION_HEADER]: "run" } } } },
    null, input, "intent")).toMatchObject({ kind: "refusal", code: "PERSONAL_BOARD_INTERACTIVE_REQUIRED" });
  expect(batches()).toHaveLength(1);
  expect(await operation.execute(host, null, input, "intent")).toMatchObject({ kind: "success", data: { panelId, revision: 2 } });
  expect(batches()).toHaveLength(2);
});

it("blocks promotion with private metrics and copies eligible definitions under fresh public IDs", async () => {
  const { panelId } = await createPersonalBoard(actor, { name: "Sales" });
  const panel = assets.get(panelId)!;
  const gridId = panel.references!.find(edge => edge.targetKind === "PROJECTION")!.targetId;
  panel.personalDependencies = [{ kind: "PROJECTION", id: gridId, name: "Board grid" }, { kind: "METRIC", id: "private-metric", name: "Private" }];
  await expect(promotePersonalBoard(actor, { panelId })).rejects.toMatchObject({ status: 409,
    details: { code: "PERSONAL_DEPENDENCIES_BLOCK_PROMOTION", dependencies: [{ kind: "METRIC", id: "private-metric", name: "Private" }] } });
  expect(mocks.createDraft).not.toHaveBeenCalled();
  panel.personalDependencies.pop();
  const original = structuredClone([...assets]);
  mocks.createDraft.mockImplementation(async (_owner, _credentials, _input, source) => {
    const files = source("app-public", { names: { en: "Sales" }, descriptions: {}, icon: "app-window" });
    const copy = parseApplicationSource(files);
    expect(copy.kind).toBe("panel-app");
    if (copy.kind !== "panel-app") throw new Error("Expected a panel application draft");
    expect(copy.panels[0].id).not.toBe(panelId);
    expect(copy.projections[0].id).not.toBe(gridId);
    expect(copy.panels[0].input.manifest.members.boardGrid.target).toEqual({ projectionId: copy.projections[0].id });
    return { appId: "app-public", workspaceId: "workspace" };
  });
  expect(await promotePersonalBoard(actor, { panelId })).toMatchObject({ applicationId: "app-public" });
  expect(mocks.requireObject.mock.calls.map(([input]) => input)).toEqual([{ save: "APPLICATION" }, { save: "PANEL" }, { save: "PROJECTION" }]);
  expect([...assets]).toEqual(original);
  expect(batches()).toHaveLength(1);
});

it("lists public tabs using their authoritative scope without calling personal/get", async () => {
  preferences = { panelIds: ["published"], selectedPanelId: "published" };
  mocks.readPublic.mockResolvedValue({ name: "Published", description: "", revision: 3 });
  expect(await readPersonalBoards(actor)).toMatchObject({
    boards: [{ panelId: "published", scope: "domain", available: true }],
  });
  expect(mocks.post.mock.calls).toEqual([["revisions", JAVA_PRODUCT_STORAGE_PATHS.revisions,
    { domainId: owner.domainId, targets: [{ kind: "PANEL", id: "published" }], includePersonal: true }, credentials]]);
});

it("sends direct-metric charts through Java settlement in the same batch as the projection", async () => {
  const metric = { metricId: "published-sales", parameters: { year: 2026 } };
  mocks.describe.mockResolvedValue({ metric: { revision: "r7", outputColumns: columns } });
  mocks.content.mockResolvedValue(Buffer.from(JSON.stringify({ ...definition, ontomato: { metric } })));
  await pinPersonalBoard(actor, { ...run, artifactId: chartArtifact.id, kind: "chart" });
  const [batch] = batches();
  expect(batch.personalMetrics).toEqual([{
    metricRefKey: chartArtifact.id, source: { ...run, artifactId: chartArtifact.id },
    question: "sales.chart.json", title: "sales.chart.json", recipe: { kind: "metric", ...metric, revision: "r7" },
  }]);
  expect(batch.items[0].definition.data).toMatchObject({ result: {
    source: { object: { literal: { primaryKey: personalMetricPlaceholder(chartArtifact.id) } } },
    params: { year: { literal: 2026 } },
  } });
});

it.each(["missing result", "invalid chart file", "non-MetricView result"])("rejects a MetricChart with %s before saving", async fault => {
  const { panelId } = await createPersonalBoard(actor, { name: "Mine" });
  const projectionId = "projection-invalid";
  const chartFile = { ...definition, ontomato: {}, dataset: [{ id: "metric", dimensions: ["name", "sales"] }] };
  const input: Parameters<typeof savePersonalBoard>[1] = {
    panelId, expectedRevision: 1, content: { html: "<div></div>" },
    manifest: { state: {}, members: { chart: { target: { projectionId } } } },
    projections: [{
      id: projectionId, expectedRevision: 0,
      definition: { name: "Chart", description: "", visibility: "private", componentId: "@ontomato/sdk:MetricChart",
        inputs: {}, outputs: {}, config: { chartFile: fault === "invalid chart file" ? {} : chartFile },
        data: fault === "missing result" ? {} : { result: {
          source: { object: { literal: { className: fault === "non-MetricView result" ? "platform:ProductPanel" : "platform:MetricView", primaryKey: "source" } } },
          read: fault === "non-MetricView result" ? "record" : "result", params: {},
        } },
      },
    }],
  };
  await expect(savePersonalBoard(actor, input)).rejects.toMatchObject({ status: 422, code: "PERSONAL_BOARD_INVALID_PROJECTION" });
  const operation = personalBoardOperations.find(operation => operation.handlerRef === "personalBoards.savePanel")!;
  const request = async () => { throw new Error("Unexpected request"); };
  const host: PanelOperationHost = { initiator: actor, executor: actor, request, requestWorkbench: request };
  if (operation.kind !== "action" || operation.targetInput !== undefined) throw new Error("Expected an untargeted action");
  await expect(operation.execute(host, null, input, "intent")).resolves.toMatchObject({
    kind: "refusal", code: "PERSONAL_BOARD_INVALID_PROJECTION",
  });
  expect(batches()).toHaveLength(1);
});

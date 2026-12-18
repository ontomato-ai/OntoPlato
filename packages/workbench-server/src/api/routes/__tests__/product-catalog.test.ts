import { objectDecisions } from "../../../__tests__/fixtures/agent-object-decisions";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import express from "express";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";
import { METRIC_VIEW, TRIGGER } from "@ontomato/contracts/platform-object-types";
import {
  METRIC_CHART_COMPONENT, productPanelInUseErrorSchema, productPanelListResponseSchema, productPanelResponseSchema,
  productProjectionInUseErrorSchema, productProjectionListResponseSchema, productProjectionResponseSchema,
  projectionBoundObjectTypes,
} from "@ontomato/contracts/product-panels";
import { writeBundledAppSdkFixture } from "../../../__tests__/fixtures/bundled-app-sdk";
import { config } from "../../../config/application";
import { overrideContentPaths } from "../../../content/layout";
import { en } from "../../../i18n/locales/en";
import type { CurrentProductRow } from "../../../infrastructure/product-current";
import { clearProductStorageCache } from "../../../infrastructure/product-storage-client";
import { storedPanelTargets } from "../../../services/product-panels/references";

const db = vi.hoisted(() => ({ query: vi.fn(), release: vi.fn() }));
vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool: () => ({ query: db.query, connect: async () => db }),
  qualifiedTable: (name: string) => name,
}));
vi.mock("../../../utils/request-identity", async original => ({
  ...await original<typeof import("../../../utils/request-identity")>(),
  requireDomainId: () => "domain",
}));

type Verb = "use" | "edit";
type Grant = { principalKind: "principal" | "role" | "domain"; principalId: string; verb: Verb };
type Table = "panels" | "projections";
type Location = { applicationId: string; names: Record<string, string>; useId: string; path: string };
const ownerGrant = (principalId: string, verb: Verb): Grant => ({ principalKind: "principal", principalId, verb });
const projectionDefinition = {
  name: "Metrics", description: "Sales overview", visibility: "domain",
  componentId: "@ontomato/sdk:ObjectSummary", inputs: {}, outputs: {}, config: {},
  data: {
    record: {
      source: { object: { literal: { className: TRIGGER, primaryKey: "00000000-0000-4000-8000-000000000001" } } },
      read: "record", params: {},
    },
  },
};
const chartDefinition = {
  ...projectionDefinition, componentId: METRIC_CHART_COMPONENT,
  config: { chartFile: {
    ontomato: {},
    dataset: [{ id: "metric", dimensions: ["name", "value"], source: [] }],
    series: [{ id: "main", type: "bar", datasetId: "metric", encode: { x: "name", y: "value" } }],
  } },
  data: { result: { source: { object: { literal: { className: METRIC_VIEW, primaryKey: "metric" } } }, read: "result", params: {} } },
};
function panelDefinition(projectionId?: string) {
  return {
    name: "Overview", description: "", visibility: "private",
    content: { html: "<main></main>", module: "export {}" },
    manifest: { state: {}, members: projectionId ? { kpi: { target: { projectionId }, inputs: {} } } : {} },
  };
}
let records: Record<Table, Map<string, CurrentProductRow>>;
let grants: Map<string, Grant[]>;
let locations: Map<string, Location[]>;
let frames: Map<string, { applicationId: string; names: Record<string, string> }[]>;
let deregistered: string[];
let server: Server;
let base: string;
let root: string;
const previousQueryUrl = config.dataQuery.baseUrl;

function allowed(id: string, verb: Verb, caller: string) {
  return grants.get(id)?.some(grant => grant.verb === verb &&
    (grant.principalKind === "domain" || grant.principalKind === "principal" && grant.principalId === caller)) ?? false;
}

beforeAll(async () => {
  root = await mkdtemp(join(tmpdir(), "catalog-owners-"));
  await writeBundledAppSdkFixture(root);
  overrideContentPaths({ runtimeRoot: root, skillsRoot: root, prompts: [], knowledgeRoot: root, runtimeResources: [] });
  const { productPanelsRouter, productProjectionsRouter } = await import("../product-panels");
  const app = express();
  app.use(express.json());
  const objectRoute = "/java/authorization/objects";
  function checkDefinition(req: express.Request, definition: { target: { domainId: string; kind: string; id: string }; ownerFacts: object }, state = "PUBLISHED") {
    expect(req.get("X-Ontomato-Query-Service-Token")).toBe("governance");
    const { target, ownerFacts } = definition;
    expect(target.domainId).toBe("domain");
    const row = (target.kind === "PANEL" ? records.panels : records.projections).get(target.id);
    expect(row).toBeDefined();
    expect(ownerFacts).toEqual({ ownerId: row!.ownerId, state });
  }
  const fixtureAccess = (id: string, verb: "USE" | "VIEW" | "EDIT", caller: string) =>
    verb === "VIEW" ? allowed(id, "use", caller) || allowed(id, "edit", caller)
      : allowed(id, verb === "USE" ? "use" : "edit", caller);
  app.post(objectRoute + "/decide-batch", (req, res) => {
    res.json(objectDecisions(req.body, decision => {
      if ("save" in decision) return ["PANEL", "PROJECTION"].includes(decision.save);
      checkDefinition(req, decision);
      const caller = req.get("tk")!;
      return (decision.verb !== "VIEW" || decision.target.kind === "PANEL") &&
        (decision.ownerFacts.ownerId === caller || fixtureAccess(decision.target.id, decision.verb, caller));
    }));
  });
  app.post(objectRoute + "/read-ranges", (req, res) => {
    expect(req.get("X-Ontomato-Query-Service-Token")).toBe("governance");
    const { kind, verbs } = req.body as { kind: "PANEL" | "PROJECTION"; verbs: ("USE" | "VIEW" | "EDIT")[] };
    const caller = req.get("tk")!;
    const collection = kind === "PANEL" ? records.panels : records.projections;
    res.json({ ranges: Object.fromEntries(verbs.map(verb => [verb, {
      fixed: verb !== "EDIT", authorId: caller, all: false,
      objectIds: [...collection.values()].filter(row => row.ownerId !== caller
        && fixtureAccess(row.id, verb, caller)).map(row => row.id),
    }])) });
  });
  app.post(objectRoute + "/first-publication", (req, res) => {
    checkDefinition(req, req.body, "DRAFT");
    res.json({ granted: true });
  });
  app.post(objectRoute + "/retire", (req, res) => {
    checkDefinition(req, req.body);
    deregistered.push(req.body.target.id);
    grants.delete(req.body.target.id);
    res.sendStatus(204);
  });
  app.get("/java/platform/applications/panel-uses/by-panel", (req, res) => {
    expect(req.get("X-Ontomato-Query-Service-Token")).toBe("governance");
    expect(req.query.domainId).toBe("domain");
    const panelId = String(req.query.panelId);
    res.json({ success: true, data: { entries: locations.get(panelId) ?? [], frames: frames.get(panelId) ?? [] } });
  });
  const toStorageRecord = (kind: "PANEL" | "PROJECTION", row: CurrentProductRow) => ({
    domainId: row.domainId ?? "domain",
    kind,
    id: row.id,
    ownerId: row.ownerId ?? "alice",
    name: typeof row.definition.name === "string" ? row.definition.name : "",
    status: "ACTIVE",
    revision: row.revision,
    storageVersion: String(row.revision),
    definition: row.definition,
    createdAt: row.createdAt.toISOString(),
    updatedAt: row.updatedAt.toISOString(),
  });
  const computeUsedBy = (kind: "PANEL" | "PROJECTION", id: string, caller: string | undefined, excludePanelId?: string) => {
    const targetKind = kind === "PANEL" ? "panel" : "projection";
    const matchingPanels = [...records.panels.values()]
      .filter(row => row.id !== excludePanelId
        && storedPanelTargets(row.id, row.definition).some(t => t.kind === targetKind && t.id === id));
    const panels: Array<{ domainId: string; id: string; name: string; builtin: boolean }> = [];
    let hiddenPanels = 0;
    for (const row of matchingPanels) {
      const visible = caller === undefined || caller === row.ownerId || allowed(row.id, "use", caller);
      if (visible) {
        panels.push({ domainId: row.domainId ?? "domain", id: row.id, name: String(row.definition.name ?? row.id), builtin: false });
      } else {
        hiddenPanels++;
      }
    }
    const applications: Array<{ applicationId: string; names: Record<string, string>; entryId: string; path: string }> = [];
    const appFrames: Array<{ id: string; names: Record<string, string> }> = [];
    if (kind === "PANEL") {
      for (const entry of locations.get(id) ?? []) {
        applications.push({ applicationId: entry.applicationId, names: entry.names, entryId: entry.useId, path: entry.path });
      }
      for (const frame of frames.get(id) ?? []) {
        appFrames.push({ id: frame.applicationId, names: frame.names });
      }
    }
    return {
      applications,
      frames: appFrames,
      panels,
      projections: [],
      objectDetails: [],
      components: [],
      agents: [],
      hiddenCounts: { panels: hiddenPanels, projections: 0, components: 0, agents: 0 },
    };
  };
  app.post("/java/internal/product-storage/get", (req, res) => {
    const { domainId, kind, ids } = req.body as { domainId: string; kind: "PANEL" | "PROJECTION"; ids: string[] };
    const table: Table = kind === "PANEL" ? "panels" : "projections";
    const items = ids.flatMap(id => {
      const row = records[table].get(id);
      return row && row.domainId === domainId ? [toStorageRecord(kind, row)] : [];
    });
    res.json({ items, unchangedIds: [] });
  });
  app.post("/java/internal/product-storage/revisions", (req, res) => {
    const { domainId, targets } = req.body as { domainId: string; targets: Array<{ kind: "PANEL" | "PROJECTION"; id: string }> };
    const items = targets.flatMap(({ kind, id }) => {
      const table: Table = kind === "PANEL" ? "panels" : "projections";
      const row = records[table].get(id);
      if (!row || row.domainId !== domainId) return [];
      const { definition: _def, ...revisionItem } = toStorageRecord(kind, row);
      return [revisionItem];
    });
    res.json({ items });
  });
  app.post("/java/internal/product-storage/list", (req, res) => {
    const { domainId, kind, ownerIds, ids } = req.body as {
      domainId?: string; kind: "PANEL" | "PROJECTION" | "OBJECT_DETAIL" | "COMPONENT"; ownerIds?: string[]; ids?: string[];
    };
    if (kind !== "PANEL" && kind !== "PROJECTION") {
      res.json({ items: [], total: 0 });
      return;
    }
    const table: Table = kind === "PANEL" ? "panels" : "projections";
    const items = [...records[table].values()]
      .filter(row => (!domainId || row.domainId === domainId)
        && (!ownerIds || ownerIds.includes(row.ownerId ?? ""))
        && (!ids || ids.includes(row.id)))
      .map(row => toStorageRecord(kind, row));
    res.json({ items, total: items.length });
  });
  app.post("/java/internal/product-storage/references/used-by", (req, res) => {
    const { targetKind, targetId, filterByViewer } = req.body as {
      targetKind: "PANEL" | "PROJECTION"; targetId: string; filterByViewer?: boolean;
    };
    res.json(computeUsedBy(targetKind, targetId, filterByViewer ? req.get("tk") : undefined, targetKind === "PANEL" ? targetId : undefined));
  });
  app.post("/java/internal/product-storage/upsert", (req, res) => {
    const { domainId, kind, id, ownerId, definition, expectedRevision } = req.body as {
      domainId: string; kind: "PANEL" | "PROJECTION"; id: string; ownerId: string; definition: Record<string, unknown>; expectedRevision?: number | null;
    };
    const table: Table = kind === "PANEL" ? "panels" : "projections";
    const otherTable: Table = kind === "PANEL" ? "projections" : "panels";
    if (records[otherTable].has(id) || (expectedRevision === 0 && records[table].has(id))) {
      res.status(409).json({ code: "ID_CONFLICT", message: "ID already exists" });
      return;
    }
    const existing = records[table].get(id);
    if (expectedRevision !== null && expectedRevision !== undefined && (existing?.revision ?? 0) !== expectedRevision) {
      res.status(409).json({ code: "REVISION_CONFLICT", message: "Revision mismatch" });
      return;
    }
    const timestamp = new Date("2026-11-20T00:00:00Z");
    const row: CurrentProductRow = existing
      ? { ...existing, definition, revision: existing.revision + 1, updatedAt: timestamp }
      : { id, ownerId, domainId, definition, revision: 1, createdAt: timestamp, updatedAt: timestamp };
    records[table].set(id, row);
    res.json({ created: !existing, record: toStorageRecord(kind, row) });
  });
  app.post("/java/internal/product-storage/delete", (req, res) => {
    const { kind, id, expectedRevision } = req.body as {
      kind: "PANEL" | "PROJECTION"; id: string; expectedRevision?: number | null;
    };
    const table: Table = kind === "PANEL" ? "panels" : "projections";
    const existing = records[table].get(id);
    if (!existing) {
      res.status(404).json({ code: "OBJECT_NOT_FOUND", message: "Not found" });
      return;
    }
    if (expectedRevision !== null && expectedRevision !== undefined && existing.revision !== expectedRevision) {
      res.status(409).json({ code: "REVISION_CONFLICT", message: "Revision mismatch" });
      return;
    }
    const usedBy = computeUsedBy(kind, id, req.get("tk"), kind === "PANEL" ? id : undefined);
    if (usedBy.panels.length > 0 || usedBy.hiddenCounts.panels > 0 || usedBy.objectDetails.length > 0 || usedBy.applications.length > 0 || usedBy.frames.length > 0) {
      res.status(409).json({ code: "OBJECT_IN_USE", message: "Object in use", usedBy });
      return;
    }
    records[table].delete(id);
    deregistered.push(id);
    grants.delete(id);
    res.json({ deleted: [{ kind, id, revision: existing.revision }], retainedProjectionIdsWithoutEdit: [] });
  });
  app.use("/api", (req, _res, next) => {
    const caller = req.get("tk");
    Object.assign(req, { userId: caller, token: caller, domainId: "domain", locale: req.get("Accept-Language") ?? "en" });
    next();
  });
  app.use("/api/product-projections", productProjectionsRouter);
  app.use("/api/product-panels", productPanelsRouter);
  server = app.listen(0, "127.0.0.1");
  await new Promise<void>(resolve => server.once("listening", resolve));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  config.dataQuery.baseUrl = base + "/java";
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "governance");
});

afterAll(async () => {
  config.dataQuery.baseUrl = previousQueryUrl;
  vi.unstubAllEnvs();
  server.closeAllConnections();
  await new Promise<void>(resolve => server.close(() => resolve()));
  await rm(root, { recursive: true, force: true });
});

function seed(table: Table, id: string, ownerId: string, definition: Record<string, unknown>, extraGrants: Grant[] = []) {
  const timestamp = new Date("2026-11-20T00:00:00Z");
  records[table].set(id, {
    id, domainId: "domain", ownerId, definition, revision: 2, createdAt: timestamp, updatedAt: timestamp,
  });
  grants.set(id, [ownerGrant(ownerId, "use"), ownerGrant(ownerId, "edit"), ...extraGrants]);
}

beforeEach(() => {
  clearProductStorageCache();
  records = { panels: new Map(), projections: new Map() };
  grants = new Map();
  locations = new Map();
  frames = new Map();
  deregistered = [];
  db.query.mockReset().mockImplementation((sql: string) => {
    if (["BEGIN", "COMMIT", "ROLLBACK"].includes(sql) || sql.includes("pg_advisory_xact_lock"))
      return { rows: [] };
    if (sql.includes("user_preferences")
      || sql.includes("product_bound_entry_panel_dependencies")
      || sql.startsWith("SELECT panel_id,dependencies")
      || sql.startsWith("INSERT INTO product_panel_entry_dependencies")
      || sql.startsWith("DELETE FROM product_panel_entry_dependencies"))
      return { rows: [] };
    throw new Error(`Unexpected SQL: ${sql}`);
  });
});

function request(path: string, method = "GET", body?: unknown, caller = "alice", locale = "en") {
  return fetch(base + "/api/" + path, {
    method, headers: { tk: caller, "Content-Type": "application/json", "Accept-Language": locale }, body: JSON.stringify(body),
  });
}

const execFileAsync = promisify(execFile);

it("filters projections across the full catalog before paging by componentId and objectType, and exposes the same read via ontomato.mjs", async () => {
  const listScheduled = {
    name: "Scheduled tasks list", description: "All scheduled tasks", visibility: "domain",
    componentId: "@ontomato/sdk:ObjectList", inputs: {}, outputs: {}, config: {},
    data: { rows: { source: { type: { kind: "PlatformObjectType", id: TRIGGER } }, read: "list", params: {} } },
  };
  const listStudentA = {
    name: "Student directory A", description: "Active students", visibility: "domain",
    componentId: "@ontomato/sdk:ObjectList", inputs: {}, outputs: {}, config: {},
    data: { rows: { source: { type: { kind: "ObjectType", id: "Student" } }, read: "query", params: {} } },
  };
  const listStudentB = {
    name: "Student directory B", description: "Archived students", visibility: "domain",
    componentId: "@ontomato/sdk:ObjectList", inputs: {}, outputs: {}, config: {},
    data: { rows: { source: { type: { kind: "ObjectType", id: "Student" } }, read: "query", params: {} } },
  };
  const formStudent = {
    name: "Student form", description: "Edit student record", visibility: "domain",
    componentId: "@ontomato/sdk:ObjectForm",
    inputs: { target: { kind: "object", objectType: "Student" } },
    outputs: {}, config: {},
    data: { form: { source: { object: { input: "target" } }, read: "form", params: {} } },
  };
  const runScheduled = {
    name: "Run schedule button", description: "Execute schedule now", visibility: "domain",
    componentId: "@ontomato/sdk:OperationButton", inputs: {}, outputs: {}, config: {}, data: {},
    operations: { run: { operation: { kind: "PlatformOperation", id: "triggers.runNow" } } },
  };
  const chatOnly = {
    name: "Ask assistant", description: "Conversation entry", visibility: "domain",
    componentId: "@ontomato/sdk:ConversationEntry", inputs: {}, outputs: {}, config: {}, data: {},
    conversationEntry: { target: { kind: "page-default" } },
  };
  seed("projections", "p-sched-list", "alice", listScheduled);
  seed("projections", "p-stu-list-a", "alice", listStudentA);
  seed("projections", "p-stu-list-b", "alice", listStudentB);
  seed("projections", "p-stu-form", "alice", formStudent);
  seed("projections", "p-sched-run", "alice", runScheduled);
  seed("projections", "p-chat", "alice", chatOnly);

  const list = async (query: string) => productProjectionListResponseSchema.parse(
    await (await request("product-projections?" + query)).json(),
  );

  // Single filter: componentId
  const listsOnly = await list("componentId=" + encodeURIComponent("@ontomato/sdk:ObjectList") + "&sort=name");
  expect(listsOnly.total).toBe(3);
  expect(listsOnly.items.map(item => item.id)).toEqual(["p-sched-list", "p-stu-list-a", "p-stu-list-b"]);
  expect(listsOnly.items[0]?.objectTypes).toEqual([TRIGGER]);
  expect(listsOnly.items[1]?.objectTypes).toEqual(["Student"]);

  // Single filter: objectType (platform type matched via data source AND PlatformOperation owner)
  const scheduled = await list("objectType=" + encodeURIComponent(TRIGGER) + "&sort=name");
  expect(scheduled.total).toBe(2);
  expect(scheduled.items.map(item => item.id)).toEqual(["p-sched-run", "p-sched-list"]);

  // Single filter: objectType (customer class matched via type source AND input port)
  const students = await list("objectType=Student&sort=name");
  expect(students.total).toBe(3);
  expect(students.items.map(item => item.id)).toEqual(["p-stu-list-a", "p-stu-list-b", "p-stu-form"]);

  // Combined componentId + objectType with pagination (filters full set before paging)
  const page1 = await list("componentId=" + encodeURIComponent("@ontomato/sdk:ObjectList") + "&objectType=Student&sort=name&limit=1");
  expect(page1.total).toBe(2);
  expect(page1.items.map(item => item.id)).toEqual(["p-stu-list-a"]);
  expect(page1.nextCursor).toEqual(expect.any(String));
  const page2 = await list(
    "componentId=" + encodeURIComponent("@ontomato/sdk:ObjectList")
    + "&objectType=Student&sort=name&limit=1&cursor=" + encodeURIComponent(page1.nextCursor!),
  );
  expect(page2.total).toBe(2);
  expect(page2.items.map(item => item.id)).toEqual(["p-stu-list-b"]);
  expect(page2.nextCursor).toBeNull();

  // Blank filter values fall back to unfiltered full catalog; non-matching returns empty
  expect((await list("componentId=&objectType=")).total).toBe(6);
  const none = await list("componentId=" + encodeURIComponent("@ontomato/sdk:ConversationEntry") + "&objectType=Student");
  expect(none).toEqual({ items: [], total: 0, nextCursor: null });

  // Boundary check: panel catalog rejects projection-only filters
  expect((await request("product-panels?componentId=" + encodeURIComponent("@ontomato/sdk:ObjectList"))).status).toBe(400);
  expect((await request("product-panels?objectType=Student")).status).toBe(400);

  // Skill CLI uses the same owner read with identical filter params
  const cliPath = join(process.cwd(), "../../skills/en/ontoplato-panel-builder/scripts/ontomato.mjs");
  const { stdout } = await execFileAsync(process.execPath, [
    cliPath, "panel", "projections",
    "--component", "@ontomato/sdk:ObjectList",
    "--object-type", "Student",
    "--sort", "name",
    "--limit", "1",
  ], {
    env: { ...process.env, ONTOMATO_URL: base, ONTOMATO_TK: "alice" },
  });
  const cliResult = productProjectionListResponseSchema.parse(JSON.parse(stdout));
  expect(cliResult.total).toBe(2);
  expect(cliResult.items.map(item => item.id)).toEqual(["p-stu-list-a"]);
  expect(cliResult.nextCursor).toEqual(expect.any(String));
});

it("lists only use grants across mine/shared/all and follows a stable cursor through tied names", async () => {
  seed("projections", "a", "alice", projectionDefinition);
  seed("projections", "b", "bob", { ...projectionDefinition, name: "METRICS" }, [ownerGrant("alice", "use")]);
  seed("projections", "c", "bob", projectionDefinition);
  seed("projections", "d", "alice", { ...projectionDefinition, name: "Unrelated", description: "Other" });
  grants.set("c", [ownerGrant("alice", "edit")]);
  const list = async (query: string) => productProjectionListResponseSchema.parse(
    await (await request("product-projections?" + query)).json(),
  );
  expect((await list("scope=mine&q=sales")).items.map(item => item.id)).toEqual(["a"]);
  expect((await list("scope=shared")).items.map(item => [item.id, item.editable])).toEqual([["b", false]]);
  const first = await list("scope=all&sort=name&limit=1&q=sales");
  expect(first.items.map(item => item.id)).toEqual(["a"]);
  expect(first.total).toBe(2);
  const second = await list("scope=all&sort=name&limit=1&q=sales&cursor=" + first.nextCursor);
  expect(second.items.map(item => item.id)).toEqual(["b"]);
  expect(second.total).toBe(2);
  expect(second.nextCursor).toBeNull();

  seed("panels", "panel", "alice", panelDefinition());
  const panels = await request("product-panels?scope=mine");
  const panelList = productPanelListResponseSchema.parse(await panels.json());
  expect(panelList.items.map(item => item.id)).toEqual(["panel"]);
  expect(panelList.total).toBe(1);
});

it("rejects delete and lists only the projection's readable using panels, counting the others", async () => {
  seed("projections", "metric", "alice", projectionDefinition);
  seed("panels", "visible", "alice", panelDefinition("metric"));
  seed("panels", "hidden", "bob", { ...panelDefinition("metric"), name: "Private panel" });
  const path = "product-projections/metric";
  expect((await request(path + "/used-by")).status).toBe(404);
  const denied = await request(path + "?revision=2", "DELETE");
  expect(denied.status).toBe(409);
  expect(productProjectionInUseErrorSchema.parse(await denied.json()).details).toEqual({
    panels: [{ id: "visible", name: "Overview" }], hiddenCount: 1,
  });
  expect(deregistered).toEqual([]);
});

it("localizes entries using a panel, falling back to English, and returns the same uses on deletion refusal", async () => {
  seed("panels", "panel", "alice", panelDefinition());
  const local = { applicationId: "app-a", path: "/applications/app-a/home", useId: "entry-a" };
  const fallback = { applicationId: "app-b", path: "/applications/app-b/home", useId: "entry-b" };
  locations.set("panel", [
    { ...local, names: { en: "App A", "zh-CN": "应用甲" } },
    { ...fallback, names: { en: "App B" } },
  ]);
  const path = "product-panels/panel";
  const used = await (await request(path + "/used-by", "GET", undefined, "alice", "zh-CN")).json();
  expect(used).toEqual({
    panels: [], hiddenCount: 0, classNames: [], applicationFrames: [],
    applicationEntries: [
      { applicationId: local.applicationId, path: local.path, entryId: local.useId, applicationName: "应用甲" },
      { applicationId: fallback.applicationId, path: fallback.path, entryId: fallback.useId, applicationName: "App B" },
    ],
  });
  const denied = await request(path + "?revision=2", "DELETE", undefined, "alice", "zh-CN");
  expect(denied.status).toBe(409);
  expect(productPanelInUseErrorSchema.parse(await denied.json()).details).toEqual(used);
  expect(deregistered).toEqual([]);
});

it("refuses to delete a panel another application frames its entries with, naming that application", async () => {
  seed("panels", "frame", "alice", panelDefinition());
  frames.set("frame", [{ applicationId: "app-framed", names: { en: "Framed", "zh-CN": "带外框的应用" } }]);
  const path = "product-panels/frame";
  const used = await (await request(path + "/used-by", "GET", undefined, "alice", "zh-CN")).json();
  expect(used).toEqual({
    panels: [], hiddenCount: 0, classNames: [], applicationEntries: [],
    applicationFrames: [{ applicationId: "app-framed", applicationName: "带外框的应用" }],
  });
  const denied = await request(path + "?revision=2", "DELETE", undefined, "alice", "zh-CN");
  expect(denied.status).toBe(409);
  const refusal = productPanelInUseErrorSchema.parse(await denied.json());
  expect(refusal.details).toEqual(used);
  expect(refusal.error.message).toBe("面板仍被应用“带外框的应用”的外框使用，不能删除。");
  expect(records.panels.has("frame")).toBe(true);
});

it("requires edit and the current revision, and unregisters a chart projection and closes its author stream", async () => {
  seed("projections", "remove", "alice", chartDefinition, [ownerGrant("bob", "use")]);
  const path = "product-projections/remove";
  const forbidden = await request(path + "?revision=2", "DELETE", undefined, "bob");
  expect(forbidden.status).toBe(403);
  expect(await forbidden.json()).toMatchObject({ error: { code: "OBJECT_FORBIDDEN" } });
  const conflict = await request(path + "?revision=1", "DELETE");
  expect(conflict.status).toBe(409);
  expect(await conflict.json()).toMatchObject({ error: { code: "PRODUCT_CONFLICT" } });
  expect(deregistered).toEqual([]);

  const watch = () => request("product-panels/definition-stream", "POST", { targets: [{ kind: "projection", id: "remove" }] });
  const stream = await watch();
  const reader = stream.body!.getReader();
  expect(new TextDecoder().decode((await reader.read()).value)).toContain('"kind":"snapshot"');
  const deleted = await request(path + "?revision=2", "DELETE");
  expect(await deleted.json()).toEqual({ success: true });
  expect(records.projections.has("remove")).toBe(false);
  expect(deregistered).toEqual(["remove"]);
  expect(grants.has("remove")).toBe(false);
  expect((await reader.read()).done).toBe(true);
  expect((await watch()).status).toBe(404);
});

it("copies from use alone as a new private record owned by the copier and refuses an existing ID", async () => {
  seed("projections", "metric", "bob", projectionDefinition, [ownerGrant("alice", "use")]);
  seed("projections", "chart", "alice", chartDefinition);
  seed("panels", "panel", "bob", panelDefinition("metric"), [ownerGrant("alice", "use")]);
  const proposed = { id: "copy", name: "My copy" };
  const result = await request("product-projections/metric/copy", "POST", proposed);
  const { projection } = productProjectionResponseSchema.parse(await result.json());
  expect(projection).toMatchObject({ ...projectionDefinition, ...proposed, ownerId: "alice", visibility: "private", revision: 1 });
  expect(grants.has("copy")).toBe(false);
  expect((await request("product-projections/copy")).status).toBe(200);
  expect((await request("product-projections/copy", "GET", undefined, "bob")).status).toBe(403);
  const collision = await request("product-projections/metric/copy", "POST", proposed);
  expect(collision.status).toBe(409);
  expect(await collision.json()).toMatchObject({ error: { code: "PRODUCT_ID_CONFLICT" } });
  const chart = await request("product-projections/chart/copy", "POST", { id: "chart-copy", name: "Chart copy" });
  expect(await chart.json()).toMatchObject({ projection: { ...chartDefinition, name: "Chart copy", visibility: "private" } });

  const panelCopy = await request("product-panels/panel/copy", "POST", { id: "panel-copy", name: "Panel copy" });
  expect(productPanelResponseSchema.parse(await panelCopy.json()).panel).toMatchObject({
    manifest: panelDefinition("metric").manifest, ownerId: "alice", visibility: "private", revision: 1,
  });
});

it("saves MetricChart as an ordinary projection and validates its stored drawing", async () => {
  const path = "product-projections/saved-chart";
  const invalid = await request(path, "PUT", { ...chartDefinition, revision: 0, config: { chartFile: { series: [] } } });
  expect(invalid.status).toBe(400);
  const saved = await request(path, "PUT", { ...chartDefinition, revision: 0 });
  expect(await saved.json()).toMatchObject({ projection: chartDefinition });
  expect(saved.status).toBe(200);
});

import { afterEach, describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { clearGovernanceSessionCache } from "../../data-sync/governance-session";
import type { PanelOperationHost } from "../../product-panels/server-operations";
import { gewuOperations, invokeGeWu } from "../operations";
import { modelingMethods, reads, writes } from "../methods.mjs";

// The GeWu suite must never consult a development database for fixture membership.
vi.mock("../../../infrastructure/data-engine-postgres", () => ({ getDataEnginePool: () => ({ query: async () => ({ rows: [] }) }) }));

const actor = { owner: { domainId: "fixture", userId: "reader" }, credentials: {} };
const host = { initiator: actor, executor: actor } as PanelOperationHost;
const folder = new URL("../../../../../builtin-panels/governance/datagov-workbench/", import.meta.url);
const source = (name: string) => readFileSync(new URL(name, folder), "utf8");

afterEach(() => {
  clearGovernanceSessionCache();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe("native GeWu product bindings", () => {
  it("declares only registered GeWu operations and has no embedded browser transport", () => {
    const members = JSON.parse(source("projections.json"));
    const entries = members.flatMap(({ input }: { input: { operations: Record<string, unknown> } }) => Object.entries(input.operations));
    const operations = Object.fromEntries(entries);
    const catalog = JSON.parse(readFileSync(new URL("../../../../../data-engine-core/src/main/resources/productstorage/builtin-product-catalog.generated.json", import.meta.url), "utf8"));
    const builtinPanel = catalog.items.find((item: { id: string }) => item.id === "builtin-product-datagov-workbench");
    const builtinProjection = catalog.items.find((item: { id: string }) => item.id === "builtin-product-gewu-source-browser");
    expect(Object.keys(operations)).toHaveLength(entries.length);
    expect(operations.testSource).toBeUndefined();
    expect(source("panel.mjs")).not.toMatch(/fetch\s*\(|localStorage|datagov-session/);
    expect(source("panel.mjs")).toMatch(/usePanelOperation\('sources','gewu_deleteDatasources'/);
    expect(source("panel.mjs")).not.toMatch(/usePanelOperation\([^)]*gewu_sourceAction/);
    expect(source("panel.mjs")).toMatch(/searchContextResources:read\('searchContextResources'\)/);
    expect(builtinPanel?.definition?.content?.module).toContain("gewu_deleteDatasources");
    expect(builtinProjection?.definition?.operations?.gewu_getDatasourceDeletionImpact?.operation?.id).toBe("gewu.getDatasourceDeletionImpact");
    expect(builtinProjection?.definition?.operations?.gewu_deleteDatasources?.operation?.id).toBe("gewu.deleteDatasources");
    expect(source("panel.html")).not.toMatch(/iframe/i);
    const names = [...reads, ...writes];
    const methods = modelingMethods({ projectId: 7 }, vi.fn(), vi.fn());
    expect(Object.keys(methods).sort()).toEqual(names.sort());
    expect(gewuOperations.map(op => op.handlerRef).sort()).toEqual(names.map(n => "gewu." + n));
    for (const name of names) {
      expect(operations["gewu_" + name].operation.id).toBe("gewu." + name);
    }
  });

  it("searches context resources through the scoped project endpoint and never requests attributes or relationships", async () => {
    const calls: Array<{ path: string; body: Record<string, unknown> }> = [];
    const methods = modelingMethods({ projectId: 7 }, async (path, init = {}) => {
      calls.push({ path, body: JSON.parse(String(init.body)) });
      return calls.length === 1
        ? { resources: [{ type: "datasource", id: "3", resource_key: "datasource:3", label: "销售库" }], total: 2, page: 1, page_size: 100, has_more: true }
        : { resources: [{ type: "file", id: "f1", resource_key: "file:f1", label: "订单.csv" }], total: 2, page: 2, page_size: 100, has_more: false };
    });
    const result = await methods.searchContextResources!({ query: " 订单 " }) as { resources: Array<{ key: string }> };
    expect(result.resources.map((item: { key: string }) => item.key)).toEqual(["datasource:3", "file:f1"]);
    expect(calls).toHaveLength(2);
    for (const call of calls) {
      const url = new URL(call.path, "http://fixture.invalid");
      expect(url.pathname).toBe("/v1/ai/conversations/context-resources/search");
      expect(url.searchParams.get("project_id")).toBe("7");
      expect(call.body.project_id).toBe(7);
      expect(call.body.query).toBe("订单");
      expect(call.body.limit_per_type).toBe(20);
      expect(call.body.page_size).toBe(100);
      expect(call.body.resource_types).toEqual(["datasource", "ontology_object", "knowledge_object", "knowledge_term", "knowledge_rule", "knowledge_relation", "knowledge_flow", "source_material", "file", "artifact"]);
      expect(call.body.resource_types).not.toContain("ontology_attribute");
      expect(call.body.resource_types).not.toContain("ontology_relationship");
    }
    expect(calls.map(call => call.body.page)).toEqual([1, 2]);
    await expect(methods.searchContextResources!({ resource_types: ["ontology_attribute"] })).rejects.toThrow("INVALID_CONTEXT_RESOURCE_QUERY");
    await expect(methods.searchContextResources!({ project_id: 8 })).rejects.toThrow("INVALID_CONTEXT_RESOURCE_QUERY");
  });
  it("runs the context resource search through the scoped GeWu invocation", async () => {
    vi.stubEnv("DATAGOV_ASSERTION_SECRET", "unit-test-only");
    vi.stubEnv("DATAGOV_API_URL", "http://fixture.invalid");
    const requests: Array<{ url: URL; method: string; body: unknown }> = [];
    vi.stubGlobal("fetch", async (input: URL | string, options?: RequestInit) => {
      const url = new URL(input);
      if (url.pathname.endsWith("/platform/session")) return Response.json({ access_token: "mock-token", project_id: 7 });
      requests.push({ url, method: String(options?.method || "GET"), body: options?.body ? JSON.parse(String(options.body)) : undefined });
      if (url.pathname.endsWith("/v1/ai/conversations/context-resources/search")) {
        return Response.json({ data: { resources: [{ type: "datasource", id: "3", resource_key: "datasource:3", label: "销售库" }], total: 1 } });
      }
      throw Error("unexpected fetch: " + url.pathname);
    });
    const result = await invokeGeWu(host, "searchContextResources", { args: [{ query: "" }] });
    expect(result).toMatchObject({ project_id: 7, resources: [{ key: "datasource:3", label: "销售库" }], total: 1 });
    expect(requests).toHaveLength(1);
    expect(requests[0]!.url.pathname).toBe("/api/v1/ai/conversations/context-resources/search");
    expect(requests[0]!.url.searchParams.get("project_id")).toBe("7");
    expect(requests[0]!.method).toBe("POST");
    expect(requests[0]!.body).toMatchObject({ project_id: 7, query: "", module: "ontology_modeling" });
  });
  it("projects table counts without forwarding connection or source configuration", async () => {
    const methods = modelingMethods({ projectId: 7 }, async path => {
      if (path.includes("ontology/")) return [{ id: 12 }];
      if (path.includes("/tables")) return { tables: [{ table_name: "orders" }] };
      if (path.includes("/modeling-scope")) return {};
      return { sources: [{ id: 2, name: "sales", config: { unrelated: true } }] };
    }, vi.fn());
    expect(await methods.sourceOverview!()).toEqual({
      projectId: 7, ontologyId: 12, sources: [
        { name: "sales", sourceId: 2, tableCount: 1, tables: [{ name: "orders", schema: null }] },
      ],
    });
  });

  it("reads the DataGov column dialect, without forwarding samples or connection metadata", async () => {
    const column = { name: "id", type: "integer", display_name: "客户ID", primary_key: true, nullable: false, sample: 123 };
    const methods = modelingMethods({ projectId: 7 }, async () => ({ tables: [
      { table_name: "customer", schema_name: "a", columns: [column] },
      { table_name: "customer", schema_name: "b", columns: [{ ...column, primary_key: false }] },
    ] }));
    await expect(methods.tableSchema!(2, "customer")).rejects.toThrow("schema");
    await expect(methods.tableSchema!(2, "customer", "a")).resolves.toEqual({
      sourceId: 2, tableName: "customer", schema: "a", label: null,
      columns: [{ name: "id", type: "integer", label: "客户ID", primaryKey: true, nullable: false }],
    });
    await expect(methods.tableSchema!(2, "customer", "b")).resolves.toMatchObject({ columns: [{ primaryKey: false }] });
  });

  it("keeps controlled API evidence scoped to one table, without credentials or sample values", async () => {
    const methods = modelingMethods({projectId:7}, async (path) => {
      const q = new URL(path, "http://fixture.invalid").searchParams;
      expect(q.get("table_name")).toBe("t&1");
      expect(q.get("modeling_evidence")).toBe("true");
      return {tables:[{table_name:"t&1",primary_key:["rowid"],columns:[
        {name:"rowid",primary_key:false},{name:"link",source_type:"Relation",metadata:{raw:"private"}},
      ],api_evidence:{sampleRows:30,identitySource:"table_declared",sample_rows:["private"],
        observedFields:[{field:"rowid",present:30,distinct:30,example:"private"}],
        declaredLinks:[{field:"link",targetResource:"t2",raw:"private"}]}}]};
    });
    const value = await methods.tableSchema!(3,"t&1");
    expect(value).toMatchObject({apiEvidence:{identityFields:["rowid"],sampleRows:30,
      observedFields:[{field:"rowid",distinct:30}],declaredLinks:[{field:"link",targetResource:"t2"}]},
      columns:[{name:"rowid",primaryKey:true},{name:"link",sourceType:"Relation",primaryKey:false}]});
    expect(JSON.stringify(value)).not.toContain("private");
  });

  it("uses the executor's project and never forwards a cross-project draft", async () => {
    vi.stubEnv("DATAGOV_ASSERTION_SECRET", "unit-test-only");
    vi.stubEnv("DATAGOV_API_URL", "http://fixture.invalid");
    const call = vi.fn(async (url: URL | string) => Response.json(String(url).endsWith("/platform/session")
      ? { access_token: "mock", project_id: 7 } : { data: [] }));
    vi.stubGlobal("fetch", call);
    await invokeGeWu(host, "readVersions", { args: [1, { project_id: 99 }] });
    expect(new URL(call.mock.calls[2]![0]).searchParams.getAll("project_id")).toEqual(["7"]);
    await expect(invokeGeWu(host, "manualCanvasCommit", { args: [{ project_id: 99 }] })).rejects.toMatchObject({
      code: "GEWU_SCOPE_INVALID",
    });
    expect(call).toHaveBeenCalledTimes(3);
  });

  it("allows the agent only native structured writes for its own session", async () => {
    const agentRun = {sessionId:"local",runId:"test",toolCallId:"fixture"};
    const input = {args:[9,"local",{action:"batch_write",payload:{objects:[{class_name:"Order"}]}}]};
    for (const name of ["applyModelingDraft","saveModelingDraft","saveMapping","publishOntology","writeOntology"]) {
      const op = gewuOperations.find(o => o.handlerRef === "gewu."+name)!;
      if (op.effect !== "write" || !op.prepareCall) throw Error("missing guard");
      const prepare = (args: unknown[]) => op.prepareCall!(host,{target:null,input:{args}},{agentRun});
      if (name !== "writeOntology") {
        await expect(prepare(input.args)).rejects.toThrow();
        continue;
      }
      await expect(prepare(input.args)).resolves.toMatchObject({input});
      await expect(prepare([9,"other",input.args[2]])).rejects.toThrow();
      const batch = (object: object, extra = {}) =>
        prepare([9,"local",{action:"batch_write",payload:{objects:[object],...extra}}]);
      await expect(batch({}, {object_decisions:[{decision:"new_object"}]})).rejects.toThrow("core_object");
      await expect(batch({identity_rule:{identity_fields:["rowid"]}})).rejects.toThrow("source_key_fields");
      await expect(batch({attributes:[{value_path:"[*].key"}]})).rejects.toThrow("mapping_intent");
      await expect(batch({attributes:[{mapping_intent:{mapping_type:"json_extract",path:"[*].key"}}]})).rejects.toThrow("标量");
      await expect(batch({}, {relationships:[{relationship_definition:{description:"unsupported"}}]})).rejects.toThrow("decision_reason");
      await expect(batch({identity_rule:{primary_source_table:"sales",source_key_fields:["rowid"]},
        attributes:[{mapping_intent:{mapping_type:"json_extract",path:"$[0].key"}}]},
        {object_decisions:[{source_table:"sales",decision:"core_object"}]})).resolves.toBeDefined();
      for (const change of [
        {action:"publish",payload:{objects:[{}]}},
        {action:"batch_write",payload:{objects:[{}],current_user_id:1}},
        {action:"relationships",payload:{relationships:[{}],skip_predicate_contract:true}},
      ]) await expect(prepare([9,"local",change])).rejects.toThrow();
    }
  });

  it("prepares only bounded additive mappings with a frozen diagnostic revision", async () => {
    const op = gewuOperations.find(value => value.handlerRef === "gewu.writeOntology")!;
    if (op.effect !== "write" || !op.prepareCall) throw Error("missing native writer");
    const agentRun = { sessionId: "local", runId: "mapping-test", toolCallId: "mapping-fixture" };
    const definition = { id: "mapping_fixture", source: { datasource_id: 12, table_name: "orders", field_name: "status" },
      target: { class_name: "Order", attribute_name: "status" }, semantic_mapping: { mapping_type: "direct" } };
    const payload = { scope_hash: "fixture", expected_revision: "a".repeat(64), field_mappings: [definition] };
    const call = { target: null, input: { args: [9, "local", { action: "field_mappings", payload }] } };
    await expect(op.prepareCall(host, call, { agentRun })).resolves.toMatchObject(call);
    for (const changed of [
      { ...payload, expected_revision: "" }, { ...payload, user_confirmed: true },
      { ...payload, remove_mapping_keys: ["manual"] }, { ...payload, field_mappings: [definition, definition] },
    ]) await expect(op.prepareCall(host, { ...call, input: { args: [9, "local", { action: "field_mappings", payload: changed }] } },
      { agentRun })).rejects.toThrow();
  });

  it("prescans through native DataGov, and refuses ambiguous sources", async () => {
    const call = vi.fn(async (_path: string, _options?: {body?:string | FormData}) => ({success:true}));
    const methods = modelingMethods({projectId:7}, call);
    await expect(methods.modelingPrescan!([])).rejects.toThrow();
    await methods.modelingPrescan!([2,3,2]);
    expect(call).toHaveBeenCalledTimes(1);
    expect(call.mock.calls[0]![0]).toBe("/v1/ontology/modeling-prescan?project_id=7");
    expect(JSON.parse(String(call.mock.calls[0]![1]?.body))).toEqual({project_id:7,datasource_ids:[2,3]});
  });

  it("reads mapping diagnostics by safe ontology ID and requires one revision across pages", async () => {
    const calls: string[] = [];
    const methods = modelingMethods({ projectId: 7 }, async path => { calls.push(path); return {}; });
    for (const id of [9, "9", "009"]) {
      await methods.readMappings!(id);
      expect(calls.pop()).toBe("/v1/ontology/9/mapping-definitions?project_id=7");
    }
    for (const id of [0, -1, 1.5, true, "9/other", "9?project_id=8", "1e2", "9007199254740992"])
      await expect(methods.readMappings!(id)).rejects.toThrow();
    const revision = "a".repeat(64);
    await methods.readMappings!("9", { object_key: "Order", offset: 100, limit: 34, expected_revision: revision });
    const url = new URL(calls.pop()!, "http://fixture.invalid");
    expect(url.pathname).toBe("/v1/ontology/9/mapping-diagnostic");
    expect(url.searchParams.get("expected_revision")).toBe(revision);
    await expect(methods.readMappings!(9, { offset: 100 })).rejects.toThrow();
    await expect(methods.readMappings!(9, { expected_revision: "stale" })).rejects.toThrow();
  });

  it("reads deletion impact, forwards purge_files, sends one batch request, and verifies the refreshed catalog", async () => {
    const impact = {
      datasources: [{ id: 2, name: "orders" }, { id: 3, name: "customers" }],
      missing_datasource_ids: [], files: [], shared_file_ids: [], total_file_size: 0,
      counts: { uploaded_files: 0, field_mappings: 2 },
    };
    const calls: Array<[string, RequestInit | undefined]> = [];
    const request = vi.fn(async (path: string, options?: RequestInit) => {
      calls.push([path, options]);
      if (path.includes("/sources/deletion-impact?")) return impact;
      if (options?.method === "POST") return { deleted: 2 };
      if (path.includes("/sources?project_id=")) return [{ id: 4, name: "keep" }];
      throw Error("unexpected bridge path: " + path);
    });
    const methods = modelingMethods({ projectId: 7 }, request);
    const preview = await methods.getDatasourceDeletionImpact!([2, 3], false) as Record<string, unknown>;
    const keepOriginalPreview = await methods.getDatasourceDeletionImpact!([2, 3], true) as Record<string, unknown>;
    expect(preview.impact_fingerprint).toMatch(/^[a-f0-9]{64}$/);
    expect(preview.deletion_fingerprint).toMatch(/^[a-f0-9]{64}$/);
    expect(preview.deletion_fingerprint).not.toBe(keepOriginalPreview.deletion_fingerprint);
    expect(calls[0]![0]).toBe("/v1/data-access/sources/deletion-impact?project_id=7&datasource_ids=2%2C3");
    await expect(methods.deleteDatasources!({
      op: "delete", datasource_ids: [2, 3], purge_files: false, user_confirmed: true,
      deletion_fingerprint: preview.deletion_fingerprint,
    })).resolves.toMatchObject({ requested_datasource_ids: [2, 3], verified_deleted_ids: [2, 3], purge_files: false });
    const posts = calls.filter(([, options]) => options?.method === "POST");
    expect(posts).toHaveLength(1);
    expect(posts[0]![0]).toBe("/v1/data-access/sources/batch-delete?project_id=7");
    expect(JSON.parse(String(posts[0]![1]?.body))).toEqual({ datasource_ids: [2, 3], purge_files: false });
    expect(calls.filter(([path]) => path.includes("/sources?project_id=7"))).toHaveLength(1);
  });

  it("binds deletion fingerprints to the server project, exact IDs, and file option", async () => {
    const calls: string[] = [];
    const request = vi.fn(async (path: string) => { calls.push(path); return {
      datasources: [{ id: 2, name: "orders" }, { id: 3, name: "customers" }],
      missing_datasource_ids: [], files: [], shared_file_ids: [], total_file_size: 0, counts: {},
    }; });
    const projectSeven = modelingMethods({ projectId: 7 }, request);
    const projectEight = modelingMethods({ projectId: 8 }, request);
    const base = await projectSeven.getDatasourceDeletionImpact!([2, 3], false) as Record<string, unknown>;
    const otherProject = await projectEight.getDatasourceDeletionImpact!([2, 3], false) as Record<string, unknown>;
    const otherOrder = await projectSeven.getDatasourceDeletionImpact!([3, 2], false) as Record<string, unknown>;
    const purge = await projectSeven.getDatasourceDeletionImpact!([2, 3], true) as Record<string, unknown>;
    expect(new Set([base.deletion_fingerprint, otherProject.deletion_fingerprint, otherOrder.deletion_fingerprint, purge.deletion_fingerprint]).size).toBe(4);
    expect(calls.some(path => path.includes("project_id=7"))).toBe(true);
    expect(calls.some(path => path.includes("project_id=8"))).toBe(true);
  });

  it("keeps legacy sourceAction deletion compatible while honoring explicit purge_files values", async () => {
    const calls: Array<[string, RequestInit | undefined]> = [];
    const request = vi.fn(async (path: string, options?: RequestInit) => { calls.push([path, options]); return {}; });
    const methods = modelingMethods({ projectId: 7 }, request);
    await methods.sourceAction!("delete_datasource", { id: 9 });
    await methods.sourceAction!("delete_datasource", { id: 9, purge_files: false });
    await methods.sourceAction!("batch_delete_datasource", { ids: [9, 10], purge_files: false });
    await methods.sourceAction!("batch_delete_datasource", { datasource_ids: [10, 11] });
    expect(calls.map(([path, options]) => [path, options?.method, options?.body])).toEqual([
      ["/v1/data-access/sources/9?project_id=7&purge_files=true", "DELETE", undefined],
      ["/v1/data-access/sources/9?project_id=7&purge_files=false", "DELETE", undefined],
      ["/v1/data-access/sources/batch-delete?project_id=7", "POST", JSON.stringify({ datasource_ids: [9, 10], purge_files: false })],
      ["/v1/data-access/sources/batch-delete?project_id=7", "POST", JSON.stringify({ datasource_ids: [10, 11], purge_files: true })],
    ]);
  });

  it("marks ambiguous post-delete readback failures and residual sources as non-retryable", async () => {
    for (const readback of ["failure", "residual"] as const) {
      const posts: unknown[] = [];
      const request = vi.fn(async (path: string, options?: RequestInit) => {
        if (path.includes("/sources/deletion-impact?")) return {
          datasources: [{ id: 2, name: "orders" }], missing_datasource_ids: [], files: [], shared_file_ids: [],
          total_file_size: 0, counts: { uploaded_files: 0 },
        };
        if (options?.method === "POST") { posts.push(JSON.parse(String(options.body))); return { deleted: 1 }; }
        if (path.includes("/sources?project_id=")) {
          if (readback === "failure") throw Error("fixture readback unavailable");
          return [{ id: 2, name: "orders" }];
        }
        throw Error("unexpected bridge path: " + path);
      });
      const methods = modelingMethods({ projectId: 7 }, request);
      const impact = await methods.getDatasourceDeletionImpact!([2]) as Record<string, unknown>;
      await expect(methods.deleteDatasources!({
        op: "delete", datasource_ids: [2], purge_files: true, user_confirmed: true,
        deletion_fingerprint: impact.deletion_fingerprint,
      })).rejects.toThrow("请先手动刷新核对，不要重复删除");
      expect(posts).toHaveLength(1);
    }
  });

  it("preserves a human deletion receipt and refuses a stale pre-confirmation fingerprint", async () => {
    const { panelOperationStore } = await import("../../product-panels/operation-store");
    vi.stubEnv("DATAGOV_ASSERTION_SECRET", "unit-test-only");
    vi.stubEnv("DATAGOV_API_URL", "http://fixture.invalid");
    const op = gewuOperations.find(item => item.handlerRef === "gewu.deleteDatasources");
    if (!op || op.effect !== "write" || !op.prepareCall) throw Error("missing delete preparation guard");
    let impact = {
      datasources: [{ id: 9, name: "测试源" }], missing_datasource_ids: [], files: [], shared_file_ids: [],
      total_file_size: 0, counts: { uploaded_files: 0, field_mappings: 1 },
    };
    const posts: unknown[] = [];
    vi.stubGlobal("fetch", async (inputUrl: URL | string, options?: RequestInit) => {
      const url = new URL(inputUrl);
      if (url.pathname.endsWith("/platform/session")) return Response.json({ access_token: "mock", project_id: 7 });
      if (url.pathname.endsWith("/sources/deletion-impact")) return Response.json({ data: impact });
      if (options?.method === "POST") { posts.push(options.body); return Response.json({ data: { deleted: 1 } }); }
      throw Error("unexpected fetch: " + url.pathname);
    });
    const receipt = await invokeGeWu(host, "getDatasourceDeletionImpact", { args: [[9], false] }) as Record<string, unknown>;
    const call = { target: null, input: { args: [{ op: "delete", datasource_ids: [9], purge_files: false, user_confirmed: true,
      deletion_fingerprint: receipt.deletion_fingerprint }] } };
    await expect(op.prepareCall(host, call, {})).resolves.toEqual(call);
    impact = { ...impact, counts: { ...impact.counts, field_mappings: 2 } };
    await expect(op.prepareCall(host, call, {})).rejects.toMatchObject({ code: "GEWU_DATASOURCE_DELETE_IMPACT_CHANGED" });
    await expect(op.prepareCall(host, { ...call, input: { args: [{ ...call.input.args[0], deletion_fingerprint: undefined }] } }, {}))
      .rejects.toMatchObject({ code: "GEWU_DATASOURCE_DELETE_IMPACT_CHANGED" });

    // Simulate the second race window: the human receipt passes prepareCall, then the
    // impact changes before the platform dispatches the prepared operation.
    const refreshedReceipt = await invokeGeWu(host, "getDatasourceDeletionImpact", { args: [[9], false] }) as Record<string, unknown>;
    const refreshedCall = { target: null, input: { args: [{ op: "delete", datasource_ids: [9], purge_files: false,
      user_confirmed: true, deletion_fingerprint: refreshedReceipt.deletion_fingerprint }] } };
    const prepared = await op.prepareCall(host, refreshedCall, {});
    impact = { ...impact, counts: { ...impact.counts, field_mappings: 3 } };
    const intent = { operation: { handlerRef: "gewu.deleteDatasources" }, dispatched: true, invalidated: false,
      initiator: { domainId: "fixture", userId: "reader" }, source: { kind: "human" } };
    const get = vi.spyOn(panelOperationStore, "get").mockResolvedValue({ kind: "current", intent } as never);
    try {
      await expect(invokeGeWu(host, "deleteDatasources", prepared.input, "human-intent"))
        .rejects.toMatchObject({ code: "GEWU_DATASOURCE_DELETE_IMPACT_CHANGED" });
    } finally { get.mockRestore(); }
    expect(posts).toEqual([]);
  });

  it("does not let the legacy sourceAction deletion operation run in an Agent Run", async () => {
    const { panelOperationStore } = await import("../../product-panels/operation-store");
    const op = gewuOperations.find(item => item.handlerRef === "gewu.sourceAction");
    if (!op || op.effect !== "write" || !op.prepareCall) throw Error("missing legacy operation guard");
    const agentRun = { sessionId: "local", runId: "test", toolCallId: "legacy-delete" };
    await expect(op.prepareCall(host, { target: null, input: { args: ["batch_delete_datasource", { ids: [9, 10] }] } }, { agentRun }))
      .rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    const get = vi.spyOn(panelOperationStore, "get").mockResolvedValue({ kind: "current", intent: {
      source: { kind: "agent-page" },
    } as never } as never);
    try {
      await expect(invokeGeWu(host, "sourceAction", { args: ["batch_delete_datasource", { ids: [9, 10] }] }, "legacy-intent"))
        .rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    } finally { get.mockRestore(); }
  });

  it("accepts the page's single confirmed batch receipt once and dispatches one project-scoped write", async () => {
    const { panelOperationStore } = await import("../../product-panels/operation-store");
    vi.stubEnv("DATAGOV_ASSERTION_SECRET", "unit-test-only");
    vi.stubEnv("DATAGOV_API_URL", "http://fixture.invalid");
    const impact = {
      datasources: [{ id: 2, name: "订单源" }, { id: 3, name: "客户源" }], missing_datasource_ids: [],
      files: [], shared_file_ids: ["shared"], total_file_size: 2048,
      counts: { uploaded_files: 2, field_mappings: 4, field_mapping_review_candidates: 1, knowledge_sources: 2 },
    };
    const posts: Array<{ url: string; body: unknown }> = [];
    vi.stubGlobal("fetch", async (inputUrl: URL | string, options?: RequestInit) => {
      const url = new URL(inputUrl);
      if (url.pathname.endsWith("/platform/session")) return Response.json({ access_token: "mock", project_id: 7 });
      if (url.pathname.endsWith("/sources/deletion-impact")) return Response.json({ data: impact });
      if (url.pathname.endsWith("/sources/batch-delete") && options?.method === "POST") {
        posts.push({ url: String(url), body: JSON.parse(String(options.body)) });
        return Response.json({ data: { deleted: 2 } });
      }
      if (url.pathname.endsWith("/data-access/sources")) return Response.json({ data: [{ id: 4, name: "留存源" }] });
      throw Error("unexpected fetch: " + url.pathname);
    });
    const op = gewuOperations.find(item => item.handlerRef === "gewu.deleteDatasources");
    if (!op || op.effect !== "write" || !op.prepareCall) throw Error("missing delete preparation guard");
    const receipt = await invokeGeWu(host, "getDatasourceDeletionImpact", { args: [[2, 3], false] }) as Record<string, unknown>;
    const call = { target: null, input: { args: [{
      op: "delete", datasource_ids: [2, 3], purge_files: false, user_confirmed: true,
      deletion_fingerprint: receipt.deletion_fingerprint,
    }] } };
    const prepared = await op.prepareCall(host, call, {});
    const intent = {
      operation: { handlerRef: "gewu.deleteDatasources" }, dispatched: true, invalidated: false,
      initiator: { domainId: "fixture", userId: "reader" }, source: { kind: "human" },
    };
    const get = vi.spyOn(panelOperationStore, "get").mockResolvedValue({ kind: "current", intent } as never);
    try {
      await expect(invokeGeWu(host, "deleteDatasources", prepared.input, "human-intent"))
        .resolves.toMatchObject({ verified_deleted_ids: [2, 3], purge_files: false });
      expect(posts).toHaveLength(1);
      expect(new URL(posts[0]!.url).searchParams.get("project_id")).toBe("7");
      expect(posts[0]!.body).toEqual({ datasource_ids: [2, 3], purge_files: false });
    } finally { get.mockRestore(); }
  });

  it("uses one native write, honors platform confirmation and never touches draft or release endpoints", async () => {
    const { panelOperationStore } = await import("../../product-panels/operation-store");
    vi.stubEnv("DATAGOV_ASSERTION_SECRET", "unit-test-only");
    vi.stubEnv("DATAGOV_API_URL", "http://fixture.invalid");
    const source = {kind:"agent-page",autoMode:false,sessionId:"other",questionId:"ask",confirmedBy:"other"};
    const get = vi.spyOn(panelOperationStore,"get").mockImplementation(async()=>({kind:"current",intent:{dispatched:true,source}} as never));
    const calls:unknown[]=[];
    let target=9;
    vi.stubGlobal("fetch",async(url:URL,opts:RequestInit)=>{
      const path=new URL(url).pathname;
      if(path.endsWith("/platform/session")) return Response.json({access_token:"mock",project_id:7});
      expect(path).toBe("/api/v1/ontology/9/write-ontology");
      expect(new URL(url).searchParams.get("project_id")).toBe("7");
      const body=JSON.parse(String(opts.body));
      calls.push(body);
      return Response.json({data:{success:true,action:body.action,project_id:7,ontology_id:target,written:{entity_count:1}}});
    });
    const change = {action:"batch_write",payload:{objects:[{class_name:"Order"}]}};
    const write = () => invokeGeWu(host,"writeOntology",{args:[9,"local",change]},"intent");
    try {
      await expect(write()).rejects.toThrow();
      source.sessionId="local";
      await expect(write()).rejects.toThrow();
      source.confirmedBy="reader";
      expect(calls).toEqual([]);
      await expect(write()).resolves.toMatchObject({written:{entity_count:1}});
      expect(calls).toEqual([{...change,session_id:"local"}]);
      source.autoMode=true;
      source.confirmedBy="";
      await expect(write()).resolves.toMatchObject({success:true});
      target=42;
      await expect(write()).rejects.toMatchObject({code:"GEWU_WRITE_UNVERIFIED"});
    } finally { get.mockRestore() }
  });

  it("requires explicit, authorized consent for the published identity generation only", async () => {
    let permitted = false, status = "superseded";
    const posts: unknown[] = [];
    const methods = modelingMethods({ projectId: 7 }, async (path, options?: RequestInit) => {
      if (path.endsWith("/permission-snapshot")) return { project_permissions: { 7: permitted ? ["ontology.publish"] : [] } };
      if (path.includes("release-candidates")) return { candidates: [{ id: 2, status }] };
      if (options?.method === "POST") posts.push([path, JSON.parse(String(options.body))]);
      return { path };
    }, vi.fn());
    const consent = { confirmed: true, baseline_id: 1, candidate_id: 2, revision_hash: "a".repeat(64) };
    const accept = () => methods.acceptIdentityRebuild(1, consent);
    expect(await methods.previewIdentityRebuild(1, 2)).toMatchObject({ path: "/v1/ontology/1/identity-rebuild?project_id=7&candidate_id=2" });
    await expect(methods.acceptIdentityRebuild(1, { ...consent, confirmed: false })).rejects.toThrow();
    await expect(accept()).rejects.toThrow("没有发布权限");
    permitted = true;
    await expect(accept()).rejects.toThrow("所选版本已经变更");
    status = "published";
    await accept();
    expect(posts).toEqual([["/v1/ontology/1/identity-rebuild?project_id=7", consent]]);
  });

  it("only a matching human intent and an explicit check can remove a model, even in auto mode", async () => {
    const { panelOperationStore } = await import("../../product-panels/operation-store");
    vi.stubEnv("DATAGOV_ASSERTION_SECRET", "unit-test-only");
    vi.stubEnv("DATAGOV_API_URL", "http://fixture.invalid");
    const op = gewuOperations.find(o=>o.handlerRef==="gewu.deleteOntologyModel");
    if (!op || op.effect!=="write") throw Error("missing operation");
    const row = {project_id:7,id:9,version:"v0.3",status:"draft"};
    const impact = {project_id:7,ontology_id:9,found:true,status:"draft",explicit_counts:{},kept:{},
      cascade_counts:{domains:2,entities:1,attributes:2,relationships:0,field_mappings:2,ontology_versions:2}};
    let removed=false, active=9, key="Customer", forbidden=false;
    const writes:string[]=[];
    vi.stubGlobal("fetch",async(url:URL,opts:RequestInit)=>{
      const path=new URL(url).pathname;
      if(path.endsWith("/platform/session"))return Response.json({access_token:"mock",project_id:7});
      expect(new URL(url).searchParams.get("project_id")).toBe("7");
      if(opts.method==="DELETE"){
        writes.push(path);
        removed=true;
        return Response.json({data:{deleted:1,refresh_events:["refresh_ontology"]}});
      }
      expect(opts.method).toBe("GET");
      if(path==="/api/v1/ontology/")return Response.json({data:removed?[]:[{...row,id:active}]});
      if(path==="/api/v1/ontology/9/deletion-impact")return forbidden?Response.json({},{status:403}):Response.json({data:impact});
      expect(path).toBe("/api/v1/ontology/9");
      return Response.json({data:{...row,model_json:{classes:[{class_name:key}]}}});
    });
    const review=(args:unknown[])=>invokeGeWu(host,"reviewOntologyRemoval",{args});
    await expect(review([8,9])).rejects.toThrow();
    await expect(review([7,9,true])).rejects.toThrow();
    await expect(review([7,0])).rejects.toThrow();
    forbidden=true;
    await expect(review([7,9])).rejects.toThrow();
    forbidden=false;
    const {fingerprint}=await review([7,9]) as {fingerprint:string};
    const input={args:[7,9,fingerprint]};
    const details=await op.inspectImpact!.inspect(host,[{target:null,input}]);
    expect(op.labelKey).toBe("panels.gewu.removeModel");
    expect(details?.summary).toContain("不可撤销");
    expect(details?.summary).toContain("发布候选");
    expect(details?.summary).toContain("2 个本体版本");
    expect(details?.option?.checked).toBe(false);
    expect(details?.basis).toBe(fingerprint);
    const intent={source:{kind:"agent-page",autoMode:true},basis:fingerprint,dispatched:true,invalidated:false,
      confirmation:{kind:"impact",impact:details}};
    const get=vi.spyOn(panelOperationStore,"get").mockImplementation(async()=>({kind:"current",intent} as never));
    const submit=(confirmed=true)=>invokeGeWu(host,"deleteOntologyModel",input,"intent",fingerprint,confirmed);
    try{
      await expect(submit()).rejects.toThrow();
      intent.source.autoMode=false;
      await expect(submit()).rejects.toThrow();
      intent.source.kind="human";
      await expect(submit(false)).rejects.toThrow();
      intent.invalidated=true;
      await expect(submit()).rejects.toThrow();
      intent.invalidated=false;
      active=17;
      await expect(submit()).rejects.toThrow();
      active=9;
      key="Supplier";
      await expect(submit()).rejects.toThrow();
      key="Customer";
      impact.cascade_counts.ontology_versions++;
      await expect(submit()).rejects.toThrow();
      impact.cascade_counts.ontology_versions--;
      expect(writes).toEqual([]);
      await expect(submit()).resolves.toMatchObject({ontology_id:9,deleted:1});
      await expect(submit()).rejects.toThrow();
      expect(writes).toEqual(["/api/v1/ontology/9"]);
    }finally{get.mockRestore()}
  });

  it("separates explicit check refresh from publishing and scopes both to the same project", async () => {
    const post = vi.fn(async (_path: string, _options?: RequestInit) => ({}));
    const m = modelingMethods({projectId:7}, post, vi.fn());
    const body = {version:"v1.0",description:"fixture",request_id:"01945678-0000-4000-8000-000000000007"};
    const check = gewuOperations.find(o=>o.handlerRef==="gewu.startWorkbenchCheck");
    expect(check?.labelKey).toBe("panels.gewu.checkCurrent");
    expect(check?.effect === "write" ? check.inspectImpact : undefined).toBeUndefined();
    const publish = gewuOperations.find(o=>o.handlerRef==="gewu.publishCurrent");
    if (publish?.effect!=="write"||!publish.inspectImpact) throw Error("missing impact");
    expect(publish.labelKey).toBe("panels.gewu.publishCurrent");
    const publishDetails=await publish.inspectImpact.inspect(host,[{target:null,input:{args:[2,body]}}]);
    expect(publishDetails?.summary).toContain("v1.0");
    expect(publishDetails?.summary).toContain("本体 2");
    expect(post).not.toHaveBeenCalled();
    await m.startWorkbenchCheck(2,false);
    expect(post).toHaveBeenCalledTimes(1);
    expect(post.mock.calls[0][0]).toBe("/v1/ontology/2/workbench-checks?project_id=7&details=true&acknowledge_active_ai=false");
    await m.publishCurrent(2,body);
    expect(post.mock.calls[1][0]).toBe("/v1/ontology/2/publish-current?project_id=7");
    expect(JSON.parse(String(post.mock.calls[1][1]?.body))).toEqual(body);
  });

  it("refuses preview writes and limits native impact confirmation to high-risk writes", async () => {
    const preview = { ...host, executor: { ...actor, credentials: { executionKind: "preview" } } } as PanelOperationHost;
    await expect(invokeGeWu(preview, "publishOntology", { args: [1] })).rejects.toMatchObject({
      code: "GEWU_PREVIEW_READ_ONLY",
    });
    for (const name of [
      "applyAnalyticsSemantics", "applyApiSourceOnboarding", "applySourceChange", "approveSourceChange",
      "confirmAndPublishReleaseCandidate", "createCanvasCompositionDataset", "createSourceChangeSync", "deleteDatasources",
      "deleteOntologyModel", "publishAnalyticsSemantics", "publishCurrent", "publishOntology", "publishReleaseCandidate",
      "rollbackOntology", "sourceAction", "writeOntology", "materializeObjectComposition",
    ]) {
      const op = gewuOperations.find(o => o.handlerRef === "gewu." + name);
      expect(op?.effect === "write" && op.inspectImpact, name).toBeTruthy();
    }
    for (const name of [
      "acceptIdentityRebuild", "applyKnowledgeExtraction",
      "createAttribute", "createDomain", "createReleaseCandidate", "createSqlDataset",
      "importLocalFile", "lockTargets", "saveBusinessQuestion",
      "saveDatasource", "saveKnowledgeAsset", "saveLayout", "saveMapping", "saveModelingDraft",
      "saveQuestionValidation", "startQualityRun", "startWorkbenchCheck", "updateAttribute",
    ]) {
      const op = gewuOperations.find(o => o.handlerRef === "gewu." + name);
      expect(op?.effect === "write" && op.inspectImpact, name).toBeUndefined();
      expect(op?.effect === "write" && op.confirmationPolicy, name).toBe("metadata");
    }
  });

  it("keeps full knowledge definitions and evidence references for GeWu readback", async () => {
    const longDefinition = "字典口径正文：".repeat(40);
    const longSnippet = "原文依据：" + "口径说明".repeat(30);
    const methods = modelingMethods({ projectId: 7 }, async (path: string) => {
      expect(path).toContain("/v1/knowledge/terms?project_id=7");
      return { items: [{
        id: 12, term: "赢单金额", definition: longDefinition,
        evidences: [{ id: 3, evidence_type: "document", source_id: 44, snippet: longSnippet,
          artifact_uri: "document:44", locator: { chunk_index: 2 } }],
      }] };
    }, vi.fn());
    const snapshot = await methods.readKnowledge!({ kind: "term" }) as {
      terms: Array<{ definition: string; evidences: Array<{ snippet: string; locator: { chunk_index: number } }> }>
    };
    expect(snapshot.terms[0].definition).toBe(longDefinition);
    expect(snapshot.terms[0].evidences[0].snippet).toBe(longSnippet);
    expect(snapshot.terms[0].evidences[0].locator.chunk_index).toBe(2);
  });

  it("allows an agent-confirmed datasource registration without opening other native writes", async () => {
    const op = gewuOperations.find(o => o.handlerRef === "gewu.saveDatasource");
    if (!op || op.effect !== "write" || !op.prepareCall || !op.describeConfirmation) throw Error("missing datasource guard");
    expect(op.secretFields).toContain("/args/0/config/password");
    const agentRun = { sessionId: "local", runId: "test", toolCallId: "fixture-source" };
    const payload = { name: "mokua_test_admin", type: "postgresql", config: { host: "192.0.2.10", port: "5432", database: "mokua_test", username: "root", user: "root", password: "fixture-secret" } };
    const prepared = await op.prepareCall(host, { target: null, input: { args: [payload] } }, { agentRun });
    expect(prepared).toEqual({ target: null, input: { args: [payload] } });
    const described = await op.describeConfirmation(host, prepared);
    expect(described?.target).toContain("新增数据来源「mokua_test_admin」（postgresql）");
    expect(described?.summary).toContain("数据来源目录");
    expect(JSON.stringify(described)).not.toContain("fixture-secret");
    for (const args of [[], [null], [payload, 0], ["x"]]) {
      await expect(op.prepareCall(host, { target: null, input: { args } }, { agentRun })).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    }
    const blocked = gewuOperations.find(o => o.handlerRef === "gewu.saveMapping");
    if (blocked?.effect !== "write" || !blocked?.prepareCall) throw Error("missing write guard");
    await expect(blocked.prepareCall(host, { target: null, input: { args: [1, payload] } }, { agentRun })).rejects.toThrow();
  });

  it("offers only controlled datasource deletion after an impact ask and rechecks its basis before the single write", async () => {
    const { panelOperationStore } = await import("../../product-panels/operation-store");
    vi.stubEnv("DATAGOV_ASSERTION_SECRET", "unit-test-only");
    vi.stubEnv("DATAGOV_API_URL", "http://fixture.invalid");
    const op = gewuOperations.find(o => o.handlerRef === "gewu.deleteDatasources");
    if (!op || op.effect !== "write" || !op.prepareCall || !op.describeConfirmation) throw Error("missing controlled delete operation");
    expect(op.inspectImpact).toBeDefined();
    expect(op.inputSchema.safeParse({ args: [{ op: "delete", datasource_ids: [2], purge_files: false, user_confirmed: false }] }).success).toBe(true);
    expect(op.inputSchema.safeParse({ args: [{ op: "rename", datasource_ids: [2], purge_files: false, user_confirmed: false }] }).success).toBe(false);
    const agentRun = { sessionId: "local", runId: "test", toolCallId: "fixture-delete" };
    const input = { args: [{ op: "delete", datasource_ids: [2, 3], purge_files: false, user_confirmed: false }] };
    let impact: {
      datasources: Array<{ id: number; name: string }>;
      missing_datasource_ids: number[];
      files: unknown[];
      shared_file_ids: string[];
      total_file_size: number;
      counts: Record<string, number>;
    } = {
      datasources: [{ id: 2, name: "订单源" }, { id: 3, name: "客户源" }],
      missing_datasource_ids: [], files: [], shared_file_ids: ["shared"], total_file_size: 2048,
      counts: { uploaded_files: 2, field_mappings: 4, field_mapping_review_candidates: 1, knowledge_sources: 2 },
    };
    const posts: Array<{ url: string; body: unknown }> = [];
    vi.stubGlobal("fetch", async (inputUrl: URL | string, options?: RequestInit) => {
      const url = new URL(inputUrl);
      if (url.pathname.endsWith("/platform/session")) return Response.json({ access_token: "mock", project_id: 7 });
      if (url.pathname.endsWith("/sources/deletion-impact")) return Response.json({ data: impact });
      if (url.pathname.endsWith("/sources/batch-delete") && options?.method === "POST") {
        posts.push({ url: String(url), body: JSON.parse(String(options.body)) });
        return Response.json({ data: { deleted: 2 } });
      }
      if (url.pathname.endsWith("/data-access/sources")) return Response.json({ data: [{ id: 4, name: "留存源" }] });
      throw Error("unexpected fetch: " + url.pathname);
    });
    const prepared = await op.prepareCall(host, { target: null, input }, { agentRun });
    const preparedPayload = (prepared.input as { args: Array<Record<string, unknown>> }).args[0]!;
    expect(preparedPayload.user_confirmed).toBe(false);
    expect(preparedPayload.deletion_fingerprint).toMatch(/^[a-f0-9]{64}$/);
    const summary = await op.describeConfirmation(host, prepared);
    expect(summary?.target).toContain("订单源");
    expect(summary?.target).toContain("客户源");
    expect(summary?.summary).toContain("字段映射 4 条");
    expect(summary?.summary).toContain("上传原件 2 个");
    expect(summary?.summary).toContain("将保留上传原件");
    expect(summary?.summary).toContain("共享原件也始终保留");
    expect(posts).toEqual([]); // Showing the platform ask does not delete anything.
    await expect(op.prepareCall(host, { target: null, input: { args: [{
      op: "delete", datasource_ids: [2, 3], purge_files: false, user_confirmed: false,
      deletion_fingerprint: preparedPayload.deletion_fingerprint,
    }] } }, { agentRun })).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });

    impact = { ...impact, datasources: [{ id: 2, name: "订单源" }], missing_datasource_ids: [3] };
    await expect(op.prepareCall(host, { target: null, input }, { agentRun })).rejects.toMatchObject({
      code: "GEWU_DATASOURCE_DELETE_SCOPE_CHANGED",
    });
    expect(posts).toEqual([]);
    impact = {
      datasources: [{ id: 2, name: "订单源" }, { id: 3, name: "客户源" }],
      missing_datasource_ids: [], files: [], shared_file_ids: ["shared"], total_file_size: 2048,
      counts: { uploaded_files: 2, field_mappings: 4, field_mapping_review_candidates: 1, knowledge_sources: 2 },
    };

    let currentIntent: {
      operation: { handlerRef: string }; dispatched: boolean; invalidated: boolean;
      initiator: { domainId: string; userId: string };
      source: { kind: string; autoMode: boolean; sessionId: string; questionId: string | null; confirmedBy: string };
    } = {
      operation: { handlerRef: "gewu.deleteDatasources" }, dispatched: true, invalidated: false,
      initiator: { domainId: "fixture", userId: "reader" },
      source: { kind: "agent-page", autoMode: false, sessionId: "local", questionId: "ask-1", confirmedBy: "reader" },
    };
    const get = vi.spyOn(panelOperationStore, "get").mockImplementation(async () => ({ kind: "current", intent: currentIntent } as never));
    try {
      currentIntent.source.confirmedBy = "";
      await expect(invokeGeWu(host, "deleteDatasources", prepared.input, "intent")).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
      expect(posts).toEqual([]); // A pending or cancelled platform ask cannot reach the delete bridge.
      currentIntent.source.confirmedBy = "reader";
      currentIntent.initiator.userId = "different-reader";
      await expect(invokeGeWu(host, "deleteDatasources", prepared.input, "intent")).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
      expect(posts).toEqual([]);
      currentIntent.initiator.userId = "reader";
      const stale = { ...impact, counts: { ...impact.counts, field_mappings: 5 } };
      impact = stale;
      await expect(invokeGeWu(host, "deleteDatasources", prepared.input, "intent")).rejects.toMatchObject({
        code: "GEWU_DATASOURCE_DELETE_IMPACT_CHANGED",
      });
      expect(posts).toEqual([]);

      const refreshed = await op.prepareCall(host, { target: null, input }, { agentRun });
      const refreshedSummary = await op.describeConfirmation(host, refreshed);
      expect(refreshedSummary?.summary).toContain("字段映射 5 条");
      const changedOption = { args: [{ ...(refreshed.input as { args: Array<Record<string, unknown>> }).args[0], purge_files: true }] };
      await expect(invokeGeWu(host, "deleteDatasources", changedOption, "intent")).rejects.toMatchObject({
        code: "GEWU_DATASOURCE_DELETE_IMPACT_CHANGED",
      });
      expect(posts).toEqual([]);
      currentIntent = {
        ...currentIntent,
        source: { kind: "agent-page", autoMode: false, sessionId: "local", questionId: "ask-2", confirmedBy: "reader" },
      };
      await expect(invokeGeWu(host, "deleteDatasources", refreshed.input, "intent")).resolves.toMatchObject({
        requested_datasource_ids: [2, 3], verified_deleted_ids: [2, 3], purge_files: false,
      });
      expect(posts).toHaveLength(1);
      expect(new URL(posts[0]!.url).searchParams.get("project_id")).toBe("7");
      expect(posts[0]!.body).toEqual({ datasource_ids: [2, 3], purge_files: false });

      currentIntent = { ...currentIntent, source: { kind: "agent-page", autoMode: true, sessionId: "local", questionId: null, confirmedBy: "" } };
      await expect(invokeGeWu(host, "deleteDatasources", refreshed.input, "intent")).rejects.toMatchObject({ code: "GEWU_DATASOURCE_DELETE_CONFIRMATION_REQUIRED" });
      expect(posts).toHaveLength(1);
    } finally { get.mockRestore() }
  });

  it("allows confirmed knowledge asset writes and keeps their confirmation free of unrelated secrets", async () => {
    const op = gewuOperations.find(o => o.handlerRef === "gewu.saveKnowledgeAsset");
    if (!op || op.effect !== "write" || !op.prepareCall || !op.describeConfirmation) throw Error("missing knowledge guard");
    const agentRun = { sessionId: "local", runId: "test", toolCallId: "fixture-knowledge" };
    const payload = { kind: "term", name: "Lead", definition: "A qualified opportunity", aliases: ["prospect"] };
    const prepared = await op.prepareCall(host, { target: null, input: { args: [payload] } }, { agentRun });
    expect(prepared).toEqual({ target: null, input: { args: [payload] } });
    const described = await op.describeConfirmation(host, prepared);
    expect(described?.target).toContain("新增业务术语「Lead」");
    expect(described?.summary).toContain("知识资产");
    expect(JSON.stringify(described)).not.toContain("prospect");
    for (const args of [[], [null], ["x"], [payload, payload]]) {
      await expect(op.prepareCall(host, { target: null, input: { args } }, { agentRun })).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    }
    const blocked = gewuOperations.find(o => o.handlerRef === "gewu.saveMapping");
    if (blocked?.effect !== "write" || !blocked?.prepareCall) throw Error("missing write guard");
    await expect(blocked.prepareCall(host, { target: null, input: { args: [1, payload] } }, { agentRun })).rejects.toThrow();
  });
  it("allows confirmed business question and validation writes through native operations", async () => {
    const agentRun = { sessionId: "local", runId: "test", toolCallId: "fixture-questions" };
    const questionOp = gewuOperations.find(o => o.handlerRef === "gewu.saveBusinessQuestion");
    const validationOp = gewuOperations.find(o => o.handlerRef === "gewu.saveQuestionValidation");
    const deleteOp = gewuOperations.find(o => o.handlerRef === "gewu.deleteBusinessQuestion");
    if (!questionOp || questionOp.effect !== "write" || !questionOp.prepareCall || !questionOp.describeConfirmation) throw Error("missing question guard");
    if (!validationOp || validationOp.effect !== "write" || !validationOp.prepareCall || !validationOp.describeConfirmation) throw Error("missing validation guard");
    if (!deleteOp || deleteOp.effect !== "write" || !deleteOp.prepareCall) throw Error("missing delete guard");
    const question = { title: "Ticket distribution", question_text: "How are tickets distributed by responsible party?", notes: "Interview evidence" };
    const prepared = await questionOp.prepareCall(host, { target: null, input: { args: [question] } }, { agentRun });
    expect(prepared).toEqual({ target: null, input: { args: [question] } });
    const described = await questionOp.describeConfirmation(host, prepared);
    expect(described?.target).toContain("新增业务问题「Ticket distribution」");
    expect(JSON.stringify(described)).not.toContain("Interview evidence");
    const validation = { ontology_version_id: 12, validation_items: [{ question_id: "q_1", validation_status: "not_answerable", answerability_score: 0.2 }] };
    const preparedValidation = await validationOp.prepareCall(host, { target: null, input: { args: [validation] } }, { agentRun });
    const describedValidation = await validationOp.describeConfirmation(host, preparedValidation);
    expect(describedValidation?.target).toContain("保存业务问题验证结果（1 条）");
    expect(JSON.stringify(describedValidation)).not.toContain("q_1");
    const deletePrepared = await deleteOp.prepareCall(host, { target: null, input: { args: ["q_1"] } }, { agentRun });
    expect(deletePrepared).toEqual({ target: null, input: { args: ["q_1"] } });
    for (const args of [[], [null], [123], ["bad id"], ["q_1", "q_2"]]) {
      await expect(deleteOp.prepareCall(host, { target: null, input: { args } }, { agentRun })).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    }    for (const op of [questionOp, validationOp]) {
      for (const args of [[], [null], ["x"], [validation, validation]]) {
        await expect(op.prepareCall!(host, { target: null, input: { args } }, { agentRun })).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
      }
    }
  });

  it("allows confirmed analytics-semantics writes and native publish through governed operations", async () => {
    const agentRun = { sessionId: "local", runId: "test", toolCallId: "fixture-semantics" };
    const applyOp = gewuOperations.find(o => o.handlerRef === "gewu.applyAnalyticsSemantics");
    const publishOp = gewuOperations.find(o => o.handlerRef === "gewu.publishAnalyticsSemantics");
    if (!applyOp || applyOp.effect !== "write" || !applyOp.prepareCall || !applyOp.describeConfirmation) throw Error("missing semantics guard");
    if (!publishOp || publishOp.effect !== "write" || !publishOp.prepareCall || !publishOp.describeConfirmation) throw Error("missing semantics publish guard");
    const payload = { op: "upsert_assets", assets: [{ asset_type: "term", name: "Won", description: "Won deal term", aliases: ["closed"] }] };
    const prepared = await applyOp.prepareCall(host, { target: null, input: { args: [payload] } }, { agentRun });
    expect(prepared).toEqual({ target: null, input: { args: [payload] } });
    const described = await applyOp.describeConfirmation(host, prepared);
    expect(described?.target).toContain("保存问数语义（1 条）");
    expect(JSON.stringify(described)).not.toContain("closed");
    const preparedPublish = await publishOp.prepareCall(host, { target: null, input: { args: [] } }, { agentRun });
    expect(preparedPublish).toEqual({ target: null, input: { args: [] } });
    const describedPublish = await publishOp.describeConfirmation(host, preparedPublish);
    expect(describedPublish?.target).toContain("发布问数语义");
    expect(describedPublish?.summary).toContain("问数术语与规则");
    for (const args of [[], [null], ["x"], [payload, payload]]) {
      await expect(applyOp.prepareCall(host, { target: null, input: { args } }, { agentRun })).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    }
    await expect(publishOp.prepareCall(host, { target: null, input: { args: [payload] } }, { agentRun })).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    const deletePrepared = await applyOp.prepareCall(host, { target: null, input: { args: [{ op: "delete_assets", asset_ids: [1, 2] }] } }, { agentRun });
    const deleteImpact = await applyOp.inspectImpact!.inspect(host, [deletePrepared]);
    expect(deleteImpact?.summary).toContain("删除 2 条问数语义");
    expect(deleteImpact?.summary).toContain("不会在确认前产生副作用");
    const upsertPrepared = await applyOp.prepareCall(host, prepared, { agentRun });
    expect(await applyOp.inspectImpact!.inspect(host, [upsertPrepared])).toBeNull();
    const publishImpact = await publishOp.inspectImpact!.inspect(host, [preparedPublish]);
    expect(publishImpact?.summary).toContain("仅在本人在场确认后执行");
    for (const invalid of [
      { op: "delete_assets", asset_ids: [] },
      { op: "delete_assets", asset_ids: ["x"] },
      { op: "delete_assets", assets: [{ asset_type: "term", name: "wrong action" }] },
      { op: "upsert_assets", assets: [{ asset_type: "term" }] },
      { op: "upsert_assets", assets: [{ asset_type: "metric", name: "unsupported" }] },
      { op: "upsert_assets", assets: [{ asset_type: "term", name: "Ok", nested: { hidden: true } }] },
      { op: "remove_everything", asset_ids: [1] },
    ]) {
      await expect(applyOp.prepareCall(host, { target: null, input: { args: [invalid] } }, { agentRun }))
        .rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    }
  });

  it("allows confirmed data-quality start, identity and finding-status actions without treating sample reads as writes", async () => {
    const agentRun = { sessionId: "local", runId: "test", toolCallId: "fixture-quality" };
    const startOp = gewuOperations.find(o => o.handlerRef === "gewu.startQualityRun");
    const identityOp = gewuOperations.find(o => o.handlerRef === "gewu.configureQualityIdentity");
    const findingOp = gewuOperations.find(o => o.handlerRef === "gewu.updateQualityFindingStatus");
    if (!startOp || startOp.effect !== "write" || !startOp.prepareCall || !startOp.describeConfirmation) throw Error("missing quality start guard");
    if (!identityOp || identityOp.effect !== "write" || !identityOp.prepareCall || !identityOp.describeConfirmation) throw Error("missing quality identity guard");
    if (!findingOp || findingOp.effect !== "write" || !findingOp.prepareCall || !findingOp.describeConfirmation) throw Error("missing quality finding guard");
    const start = { datasource_id: 3, scan_scope: "sample" };
    const preparedStart = await startOp.prepareCall(host, { target: null, input: { args: [start] } }, { agentRun });
    const describedStart = await startOp.describeConfirmation(host, preparedStart);
    expect(describedStart?.target).toContain("启动数据来源 3 的质量评估");
    expect(describedStart?.summary).toContain("不读取全量行");
    const identity = { datasource_id: 3, table_name: "orders", field_names: ["id"], note: "confirmed by user" };
    const preparedIdentity = await identityOp.prepareCall(host, { target: null, input: { args: [identity] } }, { agentRun });
    const describedIdentity = await identityOp.describeConfirmation(host, preparedIdentity);
    expect(describedIdentity?.target).toContain("配置质量业务键（orders，1 个字段）");
    expect(JSON.stringify(describedIdentity)).not.toContain("confirmed by user");
    const findingArgs = ["qf_1", "acknowledged", "do not change data"];
    const preparedFinding = await findingOp.prepareCall(host, { target: null, input: { args: findingArgs } }, { agentRun });
    const describedFinding = await findingOp.describeConfirmation(host, preparedFinding);
    expect(describedFinding?.target).toContain("标记质量发现 qf_1 为 acknowledged");
    expect(JSON.stringify(describedFinding)).not.toContain("do not change data");
    for (const args of [[], [null], ["x"], [start, start]]) {
      await expect(startOp.prepareCall(host, { target: null, input: { args } }, { agentRun })).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    }
    await expect(findingOp.prepareCall(host, { target: null, input: { args: ["qf_1", "done"] } }, { agentRun })).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
  });

  it("allows governed knowledge-extraction candidate save/finalize writes only through the bounded operation contract", async () => {
    const op = gewuOperations.find(o => o.handlerRef === "gewu.applyKnowledgeExtraction");
    if (!op || op.effect !== "write" || !op.prepareCall || !op.describeConfirmation) throw Error("missing extraction guard");
    const agentRun = { sessionId: "local", runId: "test", toolCallId: "fixture-extraction" };
    const payload = { extracted_knowledge: { candidate_entities: [{ name: "Lead", evidence_refs: [{ source_id: 12, chunk_index: 1, snippet: "verbatim evidence" }] }] } };
    const prepared = await op.prepareCall(host, { target: null, input: { args: ["candidates", payload] } }, { agentRun });
    expect(prepared).toEqual({ target: null, input: { args: ["candidates", payload] } });
    const described = await op.describeConfirmation(host, prepared);
    expect(described?.target).toContain("保存知识候选与依据");
    expect(described?.summary).toContain("evidence 校验");
    expect(JSON.stringify(described)).not.toContain("verbatim evidence");
    for (const args of [[], ["candidates"], ["unknown", payload], ["candidates", null], ["candidates", payload, "extra"]]) {
      await expect(op.prepareCall(host, { target: null, input: { args } }, { agentRun })).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    }
  });

  it("allows confirmed native local-file onboarding without exposing file bytes in the confirmation", async () => {
    const op = gewuOperations.find(o => o.handlerRef === "gewu.importLocalFile");
    if (!op || op.effect !== "write" || !op.prepareCall || !op.describeConfirmation) throw Error("missing import guard");
    const agentRun = { sessionId: "local", runId: "test", toolCallId: "fixture-import" };
    const payload = { name: "orders.csv", base64: "aWQsbmFtZQoxLEEK" };
    const prepared = await op.prepareCall(host, { target: null, input: { args: [payload] } }, { agentRun });
    expect(prepared).toEqual({ target: null, input: { args: [payload] } });
    const described = await op.describeConfirmation(host, prepared);
    expect(described?.target).toContain("导入文件「orders.csv」为数据来源");
    expect(described?.summary).toContain("原生文件接入流水线");
    expect(JSON.stringify(described)).not.toContain(payload.base64);
    for (const args of [[], [null], ["x"], [{ name: "orders.csv" }], [{ name: "orders.csv", base64: "x", path: "/tmp/orders.csv" }], [payload, payload]]) {
      await expect(op.prepareCall(host, { target: null, input: { args } }, { agentRun })).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    }
    const suggestions = gewuOperations.find(o => o.handlerRef === "gewu.suggestTemplateLayout");
    expect(suggestions?.effect).toBe("read");
  });

  it("allows manifest-driven prepared-table imports only through the governed write contract", async () => {
    const op = gewuOperations.find(o => o.handlerRef === "gewu.importPreparedTables");
    if (!op || op.effect !== "write" || !op.prepareCall || !op.describeConfirmation) throw Error("missing prepared import guard");
    const agentRun = { sessionId: "local", runId: "test", toolCallId: "fixture-prepared" };
    const payload = { tables: [{ table_name: "orders", fileName: "orders.parquet", base64: "UEFSMS1maXh0dXJl" }] };
    const prepared = await op.prepareCall(host, { target: null, input: { args: [payload] } }, { agentRun });
    expect(prepared).toEqual({ target: null, input: { args: [payload] } });
    const described = await op.describeConfirmation(host, prepared);
    expect(described?.target).toContain("1 张整理后的数据表");
    expect(described?.summary).toContain("流式分批");
    expect(JSON.stringify(described)).not.toContain("UEFSMS1maXh0dXJl");
    for (const args of [[], [null], ["x"], [{ tables: [] }], [{ tables: payload.tables, extra: true }], [payload, payload]]) {
      await expect(op.prepareCall(host, { target: null, input: { args } }, { agentRun })).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    }
  });

  it("routes logical composition preview and save through the scoped native methods", async () => {
    const request = vi.fn(async (_path: string, _options?: {body?:string | FormData}) => ({success:true}));
    const methods = modelingMethods({ projectId: 7 }, request);
    const preview = { ontology_id: 9, composition_target: "Order", key_fields: ["id"] };
    await methods.previewObjectComposition(preview);
    expect(request.mock.calls[0]![0]).toBe("/v1/ontology/object-composition/preview?project_id=7");
    expect(JSON.parse(String(request.mock.calls[0]![1]?.body))).toEqual({ ...preview, project_id: 7 });
    const save = { ...preview, composition_plan: { target: "Order", sources: ["1::a", "2::b"] } };
    await methods.materializeObjectComposition({ ...save, project_id: 8 });
    expect(request.mock.calls[1]![0]).toBe("/v1/ontology/object-composition/materialize?project_id=7");
    expect(JSON.parse(String(request.mock.calls[1]![1]?.body)).project_id).toBe(7);
    const snapshot = { kind: "union", name: "orders" };
    await methods.previewCanvasCompositionDataset(snapshot);
    expect(request.mock.calls[2]![0]).toBe("/v1/data-access/canvas-composition-datasets/preview?project_id=7");
    expect(JSON.parse(String(request.mock.calls[2]![1]?.body))).toEqual(snapshot);
  });

  it("requires a preview fingerprint for persistent snapshots and validates composition write shapes", async () => {
    const agentRun = { sessionId: "local", runId: "test", toolCallId: "fixture-composition" };
    const logical = gewuOperations.find(o => o.handlerRef === "gewu.materializeObjectComposition")!;
    const snapshot = gewuOperations.find(o => o.handlerRef === "gewu.createCanvasCompositionDataset")!;
    expect(logical.effect).toBe("write");
    expect(snapshot.effect).toBe("write");
    if (logical.effect !== "write" || !logical.prepareCall || !logical.inspectImpact) throw Error("missing logical guard");
    if (snapshot.effect !== "write" || !snapshot.prepareCall || !snapshot.inspectImpact) throw Error("missing snapshot guard");
    const fingerprint = "b".repeat(64);
    const payload = { ontology_id: 9, composition_target: "Order", replace_existing_mappings: true, expected_preview_plan_digest: fingerprint };
    await expect(logical.prepareCall(host, { target: null, input: { args: [payload] } }, { agentRun })).resolves.toBeDefined();
    vi.stubEnv("DATAGOV_ASSERTION_SECRET", "unit-test-only");
    vi.stubEnv("DATAGOV_API_URL", "http://fixture.invalid");
    vi.stubGlobal("fetch", async (url: URL | string) => Response.json(String(url).endsWith("/platform/session")
      ? { access_token: "mock", project_id: 7 }
      : new URL(url).pathname.endsWith("/object-composition/preview")
        ? { data: { feedback: { preview_plan_digest: fingerprint, affected_mappings: ["old_order_map"] } } }
        : { data: [] }));
    const described = await logical.inspectImpact.inspect(host, [{ target: null, input: { args: [payload] } }]);
    expect(described?.summary).toContain("old_order_map");
    expect(described?.summary).toContain("不会创建持久化中间表数据源");
    for (const args of [[], [null], [payload, payload], ["x"], [{ ...payload, platform_approval: "forged" }]]) {
      await expect(logical.prepareCall(host, { target: null, input: { args } }, { agentRun }))
        .rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    }
    await expect(logical.inspectImpact.inspect(host, [{ target: null, input: { args: [
      { ...payload, expected_preview_plan_digest: "c".repeat(64) },
    ] } }])).rejects.toMatchObject({ code: "GEWU_COMPOSITION_PREVIEW_CHANGED" });
    const plan = { kind: "union", name: "members", key_fields: ["id"],
      sources: [{ datasource_id: 1, table_name: "a" }, { datasource_id: 2, table_name: "b" }],
      columns: [{ name: "id", inputs: [{ field: "a_id" }, { field: "b_id" }] }] };
    await expect(snapshot.prepareCall(host, { target: null, input: { args: [plan, fingerprint] } }, { agentRun }))
      .resolves.toBeDefined();
    const snapshotDescription = await snapshot.inspectImpact.inspect(host,
      [{ target: null, input: { args: [plan, fingerprint] } }]);
    expect(snapshotDescription?.summary).toContain("持久化合并快照");
    expect(snapshotDescription?.summary).toContain("2 个来源");
    for (const args of [[], [plan], [plan, "not-a-fingerprint"], [plan, fingerprint, plan], [null, fingerprint]]) {
      await expect(snapshot.prepareCall(host, { target: null, input: { args } }, { agentRun }))
        .rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
    }
  });

  it("only forwards a logical composition write with a matching person-confirmed intent", async () => {
    const { panelOperationStore } = await import("../../product-panels/operation-store");
    const fingerprint = "b".repeat(64);
    const payload = { ontology_id: 9, composition_target: "Order", expected_preview_plan_digest: fingerprint };
    const input = { args: [payload] };
    const intent = {
      operation: { handlerRef: "gewu.materializeObjectComposition" }, dispatched: true, invalidated: false,
      initiator: actor.owner, confirmation: { kind: "impact" }, call: { target: null, input },
      source: { kind: "agent-page", autoMode: true, questionId: "q", confirmedBy: "reader" },
    };
    const get = vi.spyOn(panelOperationStore, "get").mockImplementation(async () => ({ kind: "current", intent } as never));
    const writes: unknown[] = [];
    vi.stubEnv("DATAGOV_ASSERTION_SECRET", "unit-test-only");
    vi.stubEnv("DATAGOV_API_URL", "http://fixture.invalid");
    vi.stubGlobal("fetch", async (url: URL | string, init?: RequestInit) => {
      if (String(url).endsWith("/platform/session")) return Response.json({ access_token: "mock", project_id: 7 });
      if (!new URL(url).pathname.endsWith("/object-composition/materialize")) return Response.json({ data: [] });
      writes.push(JSON.parse(String(init?.body)));
      return Response.json({ data: { outcome: "applied" } });
    });
    try {
      await expect(invokeGeWu(host, "materializeObjectComposition", input, "intent")).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
      intent.source.autoMode = false;
      intent.source.confirmedBy = "other";
      await expect(invokeGeWu(host, "materializeObjectComposition", input, "intent")).rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
      intent.source.confirmedBy = "reader";
      await expect(invokeGeWu(host, "materializeObjectComposition", {args: [{...payload, replace_existing_mappings: true}]}, "intent"))
        .rejects.toMatchObject({ code: "GEWU_SCOPE_INVALID" });
      expect(writes).toHaveLength(0);
      await expect(invokeGeWu(host, "materializeObjectComposition", input, "intent")).resolves.toEqual({ outcome: "applied" });
      expect(writes).toEqual([{...payload, project_id: 7, platform_approval: expect.stringMatching(/^[a-f0-9]{64}\./)}]);
    } finally {
      get.mockRestore();
    }
  });

});

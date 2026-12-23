import { createHmac } from "node:crypto";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CANCEL_SYNC_RELEASE, CREATE_SYNC_RELEASE, DELETE_SYNC_BATCH, SYNC_BATCH, SYNC_MODEL, SYNC_TARGET, platformObjectTypes, platformReadResultShapes } from "@ontomato/contracts/platform-object-types";
import type { RegisteredDataReadContext, RegisteredDataReadRegistration } from "../../product-panels/registered-data-read";
import { panelServerOperationLabel, type PanelOperationHost } from "../../product-panels/server-operations";
import { clearGovernanceSessionCache, dataSyncDataReadRegistrations } from "../panel-reads";
import { dataSyncOperations } from "../operations";
import { syncReads, syncFeatures, syncActions, syncOperationId, syncResult } from "@ontomato/contracts/sync-features";

const registration = (typeId: string, method: string): RegisteredDataReadRegistration =>
  dataSyncDataReadRegistrations.find(read => read.typeId === typeId && read.method === method)!;

function context(overrides: Partial<RegisteredDataReadContext> = {}): RegisteredDataReadContext {
  return {
    owner: { domainId: "domain-1", userId: "user-1" },
    credentials: { token: "ticket-1", locale: "zh-CN" },
    selection: { kind: "platform", typeId: SYNC_BATCH, method: "list" },
    params: {},
    inputs: {},
    projection: {} as RegisteredDataReadContext["projection"],
    cache: { read: (_key, load) => load() },
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const SECRET = "unit-test-assertion-secret";
const resolved = { access_token: "governance-token", project_id: 7, role_code: "viewer", username: "plat_user" };

let fetchMock: ReturnType<typeof vi.fn>;

/** The two platform session exchanges: resolve the domain project, then confirm the reader's membership there. */
function mockSessions() {
  fetchMock
    .mockResolvedValueOnce(jsonResponse(resolved))
    .mockResolvedValueOnce(jsonResponse({ ...resolved, project_id: 7 }));
}

beforeEach(() => {
  fetchMock = vi.fn();
  vi.stubGlobal("fetch", fetchMock);
  process.env.DATAGOV_API_URL = "http://governance.example";
  process.env.DATAGOV_ASSERTION_SECRET = SECRET;
  clearGovernanceSessionCache();
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete process.env.DATAGOV_API_URL;
  delete process.env.DATAGOV_ASSERTION_SECRET;
});

describe("data-sync platform read registrations", () => {
  it("labels the native semantic publish operation for the panel UI", () => {
    const operation = dataSyncOperations.find(entry => entry.handlerRef === "sync.tools.publishSemantics");
    expect(operation).toBeDefined();
    for (const locale of ["zh-CN", "en", "zh-TW", "ja", "de", "fr", "ar"]) {
      expect(panelServerOperationLabel(operation!, locale).trim()).toBeTruthy();
    }
  });

  it("uses only the current domain's task MetricView, never raw records or a page count", async () => {
    const request = { active_count: 4, failed_count: 1, execution_active_count: 2, execution_failed_count: 3 };
    const ctx = context({ params: { request } });
    const read = registration(SYNC_BATCH, "taskCounts");
    const plan = await read.plan(ctx);
    expect(plan.reads[0]?.call).toEqual({ type: "platform:MetricView", name: "result",
      parameters: { primaryKey: "68bf215e-8cf7-3712-b700-279be641b94e", parameters: request } });
    for (const invalid of [{ ...request, active_count: -1 }, { ...request, primaryKey: "wrong" }, {}]) {
      await expect(read.plan(context({ params: { request: invalid } }))).rejects.toThrow();
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });
  it("registers every additional read and action under the declared owner, not as page RPCs", () => {
    for (const spec of syncReads) {
      const type = syncFeatures[spec.feature].type;
      expect(registration(type, spec.name)).toBeDefined();
      expect(platformObjectTypes[type]?.reads?.[spec.name]?.result).toEqual(syncResult(spec));
      expect(platformReadResultShapes.has(syncResult(spec))).toBe(true);
    }
    for (const spec of syncActions) {
      const owner = syncFeatures[spec.feature];
      const id = syncOperationId(spec);
      expect(platformObjectTypes[owner.type]?.operations).toContain(id);
      const ops = dataSyncOperations.filter(op => op.handlerRef === id);
      expect(ops).toHaveLength(1);
      expect(ops[0]).toMatchObject({ effect: "write", kind: "action", targetInput: owner.input, targetType: owner.type });
      expect(ops[0]?.inspectImpact).toBeDefined();
    }
  });
  it("uses project-bound dispatch reads and disallows scope overrides", async () => {
    mockSessions();
    const reader = registration(syncFeatures.api.type, "apiDispatches");
    const read = (query: Record<string, number>) => reader.plan(context({ params: { request: { query } } }));
    fetchMock.mockResolvedValueOnce(jsonResponse({ data: { items: [{ id: 12 }] } }));
    const good = await read({ limit: 50 });
    expect(await good.present([], context())).toEqual({ items: [{ id: 12 }] });
    expect(String(fetchMock.mock.calls[2]![0])).toContain("/api-sources/dispatches?project_id=7&limit=50");
    const bad = await read({ project_id: 11 });
    await expect(bad.present([], context())).rejects.toThrow();
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });
  it("declares the sync types and their reads on the platform type table", () => {
    expect(platformObjectTypes[SYNC_BATCH]?.reads).toMatchObject({
      list: { source: "type", result: "platform:SyncBatch/Runs" },
      record: { source: "object", result: "platform:SyncBatch/Detail" },
      progress: { source: "object", result: "platform:SyncBatch/Progress" },
    });
    expect(platformObjectTypes[SYNC_TARGET]?.reads?.list).toMatchObject({ source: "type", result: "platform:SyncTarget/List" });
  });

  it("keeps the owner's batch, progress and target payload fields readable", () => {
    const runs = platformReadResultShapes.get("platform:SyncBatch/Runs")!;
    expect(runs.schema.parse({ items: [{ id: 6, status: "partially_completed", target_summary: [] }], active_count: 1 }))
      .toMatchObject({ items: [{ id: 6, status: "partially_completed" }] });
    const detail = platformReadResultShapes.get("platform:SyncBatch/Detail")!;
    expect(detail.schema.parse({ id: 6, status: "completed", progress_stage: { key: "write" } })).toMatchObject({ id: 6 });
    const progress = platformReadResultShapes.get("platform:SyncBatch/Progress")!;
    expect(progress.schema.parse({ batch_id: 6, status: "partially_completed", progress_percent: 78, logs: [] }))
      .toMatchObject({ batch_id: 6, progress_percent: 78 });
    const targets = platformReadResultShapes.get("platform:SyncTarget/List")!;
    expect(targets.schema.parse({ items: [{ id: 1, name: "isolated target", target_type: "postgresql" }] }))
      .toMatchObject({ items: [{ id: 1 }] });
  });

  it("signs the reader's domain subject, resolves its governance project and lists only that project", async () => {
    mockSessions();
    fetchMock.mockResolvedValueOnce(jsonResponse({ code: 200, success: true, data: { items: [{ id: 6, status: "completed" }], active_count: 0 } }));
    const ctx = context({ params: { status: "failed", limit: 12 } });
    const plan = await registration(SYNC_BATCH, "list").plan(ctx);
    expect(plan.reads).toEqual([]);
    const value = await plan.present([], ctx);

    expect(value).toEqual({ items: [{ id: 6, status: "completed" }], active_count: 0 });
    expect(fetchMock).toHaveBeenCalledTimes(3);

    const [sessionUrl, sessionInit] = fetchMock.mock.calls[0]!;
    expect(String(sessionUrl)).toBe("http://governance.example/api/v1/platform/session");
    const firstBody = JSON.parse(String(sessionInit.body));
    expect(firstBody).toMatchObject({ project_id: null, domain_id: "domain-1" });
    const [payload, expires, signature] = String(firstBody.assertion).split(".");
    expect(createHmac("sha256", SECRET).update(`${payload}.${expires}`).digest("hex")).toBe(signature);
    expect(JSON.parse(Buffer.from(payload!, "base64url").toString("utf8"))).toMatchObject({
      sub: "domain-1:user-1", domainId: "domain-1", platformAdmin: false, domainAdmin: false,
    });
    expect(Number(expires)).toBeGreaterThan(Math.floor(Date.now() / 1000));
    expect(JSON.parse(String(fetchMock.mock.calls[1]![1].body))).toMatchObject({ project_id: 7 });

    const [url, init] = fetchMock.mock.calls[2]!;
    const parsed = new URL(String(url));
    expect(`${parsed.origin}${parsed.pathname}`).toBe("http://governance.example/api/v1/data-sync/runs");
    expect(Object.fromEntries(parsed.searchParams)).toEqual({
      project_id: "7",
      limit: "12",
      include_source_tables: "false",
      status: "failed",
    });
    expect(init).toMatchObject({ method: "GET", headers: expect.objectContaining({ Authorization: "Bearer governance-token" }) });
  });

  it("caps the list limit and ignores a non-numeric limit", async () => {
    mockSessions();
    fetchMock.mockResolvedValueOnce(jsonResponse({ code: 200, data: { items: [] } }));
    const ctx = context({ params: { limit: 500 } });
    const plan = await registration(SYNC_BATCH, "list").plan(ctx);
    await plan.present([], ctx);
    expect(new URL(String(fetchMock.mock.calls[2]![0])).searchParams.get("limit")).toBe("20");
  });

  it("reads one batch record and its progress by primary key, reusing the reader's session", async () => {
    mockSessions();
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ code: 200, success: true, data: { id: 6, status: "partially_completed", tasks: [] } }))
      .mockResolvedValueOnce(jsonResponse({ code: 200, success: true, data: { id: 6, progress_percent: 35 } }));
    const recordCtx = context({ selection: { kind: "platform", typeId: SYNC_BATCH, method: "record", primaryKey: "6" } });
    const record = await registration(SYNC_BATCH, "record").plan(recordCtx);
    expect(await record.present([], recordCtx)).toMatchObject({ id: 6, status: "partially_completed" });
    const progressCtx = context({ selection: { kind: "platform", typeId: SYNC_BATCH, method: "progress", primaryKey: "6" } });
    const progress = await registration(SYNC_BATCH, "progress").plan(progressCtx);
    expect(await progress.present([], progressCtx)).toMatchObject({ id: 6, progress_percent: 35 });
    expect(String(fetchMock.mock.calls[2]![0])).toBe("http://governance.example/api/v1/application/releases/6?project_id=7");
    expect(String(fetchMock.mock.calls[3]![0])).toBe("http://governance.example/api/v1/application/releases/6/progress?project_id=7");
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("refuses an object read without a numeric batch primary key before calling the backend", async () => {
    const ctx = context({ selection: { kind: "platform", typeId: SYNC_BATCH, method: "record", primaryKey: "../licenses" } });
    const plan = await registration(SYNC_BATCH, "record").plan(ctx);
    await expect(plan.present([], ctx)).rejects.toMatchObject({ status: 400, code: "SYNC_BATCH_REQUIRED" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("lists the project's publish targets", async () => {
    mockSessions();
    fetchMock.mockResolvedValueOnce(jsonResponse({ code: 200, success: true, data: { items: [{ id: 1, name: "isolated target" }] } }));
    const ctx = context({ selection: { kind: "platform", typeId: SYNC_TARGET, method: "list" } });
    const plan = await registration(SYNC_TARGET, "list").plan(ctx);
    expect(await plan.present([], ctx)).toEqual({ items: [{ id: 1, name: "isolated target" }] });
    expect(String(fetchMock.mock.calls[2]![0])).toBe("http://governance.example/api/v1/application/targets?project_id=7");
  });

  it("reads a target's structure preflight report and forwards the refresh flag", async () => {
    mockSessions();
    fetchMock.mockResolvedValueOnce(jsonResponse({ code: 200, success: true, data: { status: "ready", hint: "ok" } }));
    const ctx = context({
      selection: { kind: "platform", typeId: SYNC_TARGET, method: "structurePreflight", primaryKey: "1" },
      params: { refresh: true },
    });
    const plan = await registration(SYNC_TARGET, "structurePreflight").plan(ctx);
    expect(await plan.present([], ctx)).toEqual({ status: "ready", hint: "ok" });
    expect(String(fetchMock.mock.calls[2]![0]))
      .toBe("http://governance.example/api/v1/application/targets/1/structure-preflight?project_id=7&refresh=1");
    await expect((async () => {
      const invalid = context({ selection: { kind: "platform", typeId: SYNC_TARGET, method: "structurePreflight", primaryKey: "x" } });
      return (await registration(SYNC_TARGET, "structurePreflight").plan(invalid)).present([], invalid);
    })()).rejects.toMatchObject({ status: 400, code: "SYNC_TARGET_REQUIRED" });
  });

  it("runs the read-only release preflight for a requested scope", async () => {
    mockSessions();
    fetchMock.mockResolvedValueOnce(jsonResponse({ code: 200, success: true, data: { blockers: [], scope: { selected_classes: ["customer"] } } }));
    const request = { target_id: 1, selected_classes: ["customer"] };
    const ctx = context({
      selection: { kind: "platform", typeId: SYNC_BATCH, method: "preflight" },
      params: { request },
    });
    const plan = await registration(SYNC_BATCH, "preflight").plan(ctx);
    expect(await plan.present([], ctx)).toEqual({ blockers: [], scope: { selected_classes: ["customer"] } });
    expect(String(fetchMock.mock.calls[2]![0])).toBe("http://governance.example/api/v1/application/onn-sync-runs/preflight?project_id=7");
    expect(fetchMock.mock.calls[2]![1]).toMatchObject({ method: "POST", body: JSON.stringify(request) });
    const missing = context({ selection: { kind: "platform", typeId: SYNC_BATCH, method: "preflight" }, params: {} });
    await expect((async () => (await registration(SYNC_BATCH, "preflight").plan(missing)).present([], missing))())
      .rejects.toMatchObject({ status: 400, code: "SYNC_PREFLIGHT_REQUEST_REQUIRED" });
  });

  it("lists ontology models and one model's release candidates", async () => {
    mockSessions();
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ code: 200, message: "success", data: [{ id: 1, name: "gewu_demo", status: "draft" }] }))
      .mockResolvedValueOnce(jsonResponse({ code: 200, message: "ok", data: [] }));
    const modelsCtx = context({ selection: { kind: "platform", typeId: SYNC_MODEL, method: "list" } });
    const models = await registration(SYNC_MODEL, "list").plan(modelsCtx);
    expect(await models.present([], modelsCtx)).toEqual([{ id: 1, name: "gewu_demo", status: "draft" }]);
    expect(String(fetchMock.mock.calls[2]![0])).toBe("http://governance.example/api/v1/ontology/?project_id=7");
    const candidatesCtx = context({ selection: { kind: "platform", typeId: SYNC_MODEL, method: "releaseCandidates", primaryKey: "1" } });
    const candidates = await registration(SYNC_MODEL, "releaseCandidates").plan(candidatesCtx);
    expect(await candidates.present([], candidatesCtx)).toEqual([]);
    expect(String(fetchMock.mock.calls[3]![0])).toBe("http://governance.example/api/v1/ontology/1/release-candidates?project_id=7");
    expect(platformObjectTypes[SYNC_MODEL]?.reads?.list.result).toBe("platform:SyncModel/List");
  });

  it("reads a direct sync run execution", async () => {
    mockSessions();
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ code: 200, data: { id: 5, status: "running", steps: [] } }))
      .mockResolvedValueOnce(jsonResponse({ code: 200, data: { id: 6, status: "completed" } }));
    const executionCtx = context({ selection: { kind: "platform", typeId: SYNC_BATCH, method: "execution", primaryKey: "5" } });
    const execution = await registration(SYNC_BATCH, "execution").plan(executionCtx);
    expect(await execution.present([], executionCtx)).toEqual({ id: 5, status: "running", steps: [] });
    expect(String(fetchMock.mock.calls[2]![0])).toBe("http://governance.example/api/v1/application/onn-sync-runs/5?project_id=7");
    const secondRunCtx = context({ selection: { kind: "platform", typeId: SYNC_BATCH, method: "execution", primaryKey: "6" } });
    const secondRun = await registration(SYNC_BATCH, "execution").plan(secondRunCtx);
    expect(await secondRun.present([], secondRunCtx)).toEqual({ id: 6, status: "completed" });
    expect(String(fetchMock.mock.calls[3]![0])).toBe("http://governance.example/api/v1/application/onn-sync-runs/6?project_id=7");
  });

  it("requires an authenticated reader before contacting the governance backend", async () => {
    const ctx = context({ owner: { domainId: "", userId: "" } });
    const plan = await registration(SYNC_BATCH, "list").plan(ctx);
    await expect(plan.present([], ctx)).rejects.toMatchObject({ status: 401, code: "DATA_SYNC_SESSION_UNAVAILABLE" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("requires the platform assertion secret before contacting the governance backend", async () => {
    delete process.env.DATAGOV_ASSERTION_SECRET;
    const ctx = context();
    const plan = await registration(SYNC_BATCH, "list").plan(ctx);
    await expect(plan.present([], ctx)).rejects.toMatchObject({ status: 503, code: "DATA_SYNC_SESSION_UNCONFIGURED" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("requires an explicit governance backend URL instead of falling back to localhost", async () => {
    delete process.env.DATAGOV_API_URL;
    const ctx = context();
    const plan = await registration(SYNC_BATCH, "list").plan(ctx);
    await expect(plan.present([], ctx)).rejects.toMatchObject({ status: 503, code: "DATA_SYNC_SESSION_UNCONFIGURED" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("surfaces the governance backend's refusal status and message", async () => {
    mockSessions();
    fetchMock.mockResolvedValueOnce(jsonResponse({ code: 404, success: false, message: "Project with id 7 not found" }, 404));
    const ctx = context({ selection: { kind: "platform", typeId: SYNC_BATCH, method: "record", primaryKey: "6" } });
    const plan = await registration(SYNC_BATCH, "record").plan(ctx);
    await expect(plan.present([], ctx)).rejects.toMatchObject({ status: 404, code: "DATA_SYNC_NOT_FOUND", message: "Project with id 7 not found" });
  });

  it("refuses a rejected platform session instead of continuing anonymously", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ code: 401, message: "unauthorized" }, 401));
    const ctx = context();
    const plan = await registration(SYNC_BATCH, "list").plan(ctx);
    await expect(plan.present([], ctx)).rejects.toMatchObject({ status: 401, code: "DATA_SYNC_SESSION_REFUSED" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("refuses a reader whose domain resolves to no governance project", async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse({ ...resolved, project_id: null }));
    const ctx = context();
    const plan = await registration(SYNC_BATCH, "list").plan(ctx);
    await expect(plan.present([], ctx)).rejects.toMatchObject({ status: 409, code: "DATA_SYNC_PROJECT_UNRESOLVED" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});

describe("data-sync platform named operations", () => {
  const operation = dataSyncOperations.find(item => item.handlerRef === DELETE_SYNC_BATCH)!;
  const actor = { owner: { domainId: "domain-1", userId: "user-1" }, credentials: { token: "ticket-1", locale: "zh-CN" } };
  const host = {
    initiator: actor, executor: actor, locale: "zh-CN", requestWorkbench: vi.fn(), request: vi.fn(),
  } as unknown as PanelOperationHost & { initiator: typeof actor; executor: typeof actor };
  const target = { kind: "object", objectType: SYNC_BATCH, primaryKey: "6" };
  const useTarget = dataSyncOperations.find(item => item.handlerRef === "sync.targets.usePlatformTarget")!;
  const candidate = { candidate_key: "a".repeat(64), label: "供应链", target_type: "postgresql", database: "demo", schema: "public" };
  const platformTarget = { kind: "object", objectType: SYNC_TARGET, primaryKey: candidate.candidate_key } as const;
  const choice = { request: { query: { candidate_key: candidate.candidate_key } } };
  function offer(items = [candidate], manage = true) {
    fetchMock.mockResolvedValueOnce(jsonResponse({ project_permissions: { 7: manage ? ["release.target.manage"] : [] } }))
      .mockResolvedValueOnce(jsonResponse({ data: { items: items.map(item => ({ ...item, username: "private", host: "internal" })) } }));
  }
  const previewTarget = () => useTarget.inspectImpact!.inspect(host, [{ target: platformTarget, input: choice }]);
  const targetPosts = () => fetchMock.mock.calls.filter(([url]) => String(url).includes("/platform-auto"));

  it("projects only public choices and binds just the reviewed destination once per intent", async () => {
    mockSessions();
    offer();
    const plan = await registration(SYNC_TARGET, "platformTargets").plan(context({ params: { request: {} } }));
    expect(await plan.present([], context())).toEqual({ canManage: true, items: [candidate], protectedCount: 0 });
    offer();
    const impact = await previewTarget();
    expect(impact?.objects[0]?.label).toContain("供应链");
    expect(targetPosts()).toHaveLength(0);
    if (!("targetInput" in useTarget) || !useTarget.targetInput) throw Error("missing platform target");
    offer();
    const receipt = { id: 23, auto_created: true, last_test_status: "success", candidate_key: candidate.candidate_key };
    fetchMock.mockResolvedValueOnce(jsonResponse({ data: { ...receipt, config: { private: true } } }));
    const apply = () => useTarget.execute(host, platformTarget, choice, "same-choice", impact?.basis);
    const [first, second] = await Promise.all([apply(), apply()]);
    expect(first).toEqual(second);
    expect(first).toMatchObject({ kind: "success", data: receipt, affected: { objects: [{ primaryKey: "23" }] } });
    expect(JSON.stringify(first)).not.toContain("private");
    expect(targetPosts()).toHaveLength(1);
    expect(String(targetPosts()[0]![0])).toContain("/platform-auto?project_id=7&candidate_key=" + candidate.candidate_key);
    expect(targetPosts()[0]![1]).toMatchObject({ method: "POST" });
    expect(targetPosts()[0]![1].body).toBeUndefined();
  });

  it("rejects forged parameters, denied management, stale choices and execution without confirmation", async () => {
    mockSessions();
    if (!("targetInput" in useTarget) || !useTarget.targetInput) throw Error("missing platform target");
    for (const key of ["host", "project_id", "source_id", "password"]) {
      expect(useTarget.inputSchema.safeParse({ request: { query: { ...choice.request.query, [key]: "other" } } }).success).toBe(false);
    }
    offer([candidate], false);
    await expect(previewTarget()).rejects.toMatchObject({ status: 403 });
    offer();
    const impact = await previewTarget();
    offer([]);
    await expect(useTarget.execute(host, platformTarget, choice, "stale", impact?.basis)).rejects.toMatchObject({ status: 409 });
    offer();
    await expect(useTarget.execute(host, platformTarget, choice, "no-basis", undefined)).rejects.toMatchObject({ status: 409 });
    expect(targetPosts()).toHaveLength(0);
  });

  it("does not report success when the service returns an untested or different destination", async () => {
    mockSessions();
    if (!("targetInput" in useTarget) || !useTarget.targetInput) throw Error("missing platform target");
    offer();
    const impact = await previewTarget();
    for (const receipt of [{ available: false }, { id: 5, candidate_key: "b".repeat(64), last_test_status: "success", auto_created: false }]) {
      offer();
      fetchMock.mockResolvedValueOnce(jsonResponse({ data: receipt }));
      await expect(useTarget.execute(host, platformTarget, choice, "invalid", impact?.basis)).rejects.toMatchObject({ status: 502 });
    }
  });
  const certify = dataSyncOperations.find(item => item.handlerRef === "sync.api.certifyBinding")!;
  const binding = { kind: "object", objectType: syncFeatures.api.type, primaryKey: "3" } as const;
  const rows = ["销售机会", "销售拜访", "事务日志"].map((name, i) => ({
    id: i + 1, project_id: 7, datasource_id: 42, datasource_name: "火种", table_label: name,
    resource_name: "legacy", remote_resource_id: "table" + i,
  }));
  const bindings = (items = rows) => jsonResponse({ data: { items } });
  const selection = (ids?: number[]) => ({ request: { id: "3", body: ids ? { binding_ids: ids } : {} } });
  const review = (ids?: number[]) => certify.inspectImpact!.inspect(host, [{ target: binding, input: selection(ids) }]);
  const writes = () => fetchMock.mock.calls.filter(([url]) => String(url).includes("/certify"));

  it("names just the clicked table and makes no certification request during confirmation", async () => {
    mockSessions();
    fetchMock.mockResolvedValueOnce(bindings());
    const impact = await review();
    expect(impact?.total).toBe(1);
    expect(impact?.objects.map(row => row.label)).toEqual(["火种 · 事务日志"]);
    expect(impact?.summary).toContain("增量读取");
    expect(impact?.summary).not.toContain("#3");
    expect(writes()).toHaveLength(0);
    if (!("targetInput" in certify) || !certify.targetInput) throw new Error("missing binding target");
    fetchMock.mockResolvedValueOnce(bindings()).mockResolvedValueOnce(jsonResponse({ data: rows[2] }));
    const outcome = await certify.execute(host, binding, selection(), "single", impact?.basis);
    expect(writes()).toHaveLength(1);
    expect(outcome).toMatchObject({ data: { id: 3 } });
  });

  it("uses one confirmed selection, distinguishes unsupported from failed and coalesces concurrent dispatch", async () => {
    mockSessions();
    fetchMock.mockResolvedValueOnce(bindings());
    const ids = [3, 1, 2];
    const impact = await review(ids);
    expect(impact?.total).toBe(3);
    expect(impact?.objects.map(row => row.label)).toEqual(["火种 · 事务日志", "火种 · 销售机会", "火种 · 销售拜访"]);
    expect(writes()).toHaveLength(0);
    fetchMock.mockResolvedValueOnce(bindings())
      .mockResolvedValueOnce(jsonResponse({ data: { id: 3, capability_report: { incremental_certified: true } } }))
      .mockResolvedValueOnce(jsonResponse({ message: "table unavailable" }, 400))
      .mockResolvedValueOnce(jsonResponse({ data: { id: 2, capability_report: { incremental_certified: false } } }));
    if (!("targetInput" in certify) || !certify.targetInput) throw new Error("missing binding target");
    const executeSelection = () => certify.execute(host, binding, selection(ids), "multi", impact?.basis);
    const [result, retry] = await Promise.all([executeSelection(), executeSelection()]);
    expect(retry).toEqual(result);
    expect(result).toMatchObject({ data: { results: [
      { id: 3, certified: true }, { id: 1, error: "table unavailable" }, { id: 2, certified: false },
    ] }, affected: { objects: ids.map(id => ({ primaryKey: String(id) })) } });
    expect(writes().map(([url, init]) => [new URL(String(url)).pathname.split("/").at(-2), JSON.parse(init.body)]))
      .toEqual(ids.map(id => [String(id), { project_id: 7 }]));
  });

  it("rejects mismatched, duplicate, foreign, or changed binding scopes without a certification write", async () => {
    await expect(review([1, 3])).rejects.toThrow();
    await expect(review([3, 3])).rejects.toThrow();
    mockSessions();
    fetchMock.mockResolvedValueOnce(bindings(rows.map(row => ({ ...row, project_id: 9 }))));
    await expect(review([3])).rejects.toThrow();
    fetchMock.mockResolvedValueOnce(bindings());
    const impact = await review([3, 2]);
    if (!("targetInput" in certify) || !certify.targetInput) throw new Error("missing binding target");
    fetchMock.mockResolvedValueOnce(bindings()).mockResolvedValueOnce(bindings(rows.map(row => ({ ...row, remote_resource_id: "changed" }))));
    await expect(certify.execute(host, binding, selection([3, 1]), "different", impact?.basis)).rejects.toThrow();
    await expect(certify.execute(host, binding, selection([3, 2]), "stale", impact?.basis)).rejects.toThrow();
    expect(writes()).toHaveLength(0);
  });
  const inspect = operation.inspectImpact!.inspect as unknown as (
    host: PanelOperationHost, calls: readonly { target: typeof target }[],
  ) => Promise<{ summary: string; total: number; objects: { target: unknown; label: string }[] }>;
  const execute = operation.execute as unknown as (
    host: PanelOperationHost, selected: { kind: string; objectType: string; primaryKey: string }, input: Record<string, unknown>, intentId: string,
  ) => Promise<Record<string, unknown>>;

  it("is registered on the platform type and its declaration targets a sync batch", async () => {
    expect(platformObjectTypes[SYNC_BATCH]?.operations).toContain(DELETE_SYNC_BATCH);
    expect(operation).toMatchObject({
      handlerRef: DELETE_SYNC_BATCH,
      binding: { kind: "PlatformOperation", id: DELETE_SYNC_BATCH },
      kind: "action", effect: "write", batch: false, targetType: SYNC_BATCH, targetInput: "batch",
    });
    expect(operation.targetSchema.safeParse(target).success).toBe(true);
    expect(operation.targetSchema.safeParse({ ...target, objectType: SYNC_TARGET }).success).toBe(false);
    const { registeredPanelOperation } = await import("../../product-panels/server-operations");
    expect(registeredPanelOperation(DELETE_SYNC_BATCH)?.handler).toBe(operation);
  });

  it("describes the delete impact with the batch's current name", async () => {
    mockSessions();
    fetchMock.mockResolvedValueOnce(jsonResponse({ code: 200, success: true, data: { id: 6, name: "客户对象同步", status: "completed" } }));
    const impact = await inspect(host, [{ target }]);
    expect(impact).toMatchObject({
      summary: expect.stringContaining("客户对象同步"),
      total: 1,
      objects: [{ target: { objectType: SYNC_BATCH, primaryKey: "6" }, label: "客户对象同步" }],
    });
    expect(String(fetchMock.mock.calls[2]![0])).toBe("http://governance.example/api/v1/application/releases/6?project_id=7");
  });

  it("executes the delete through the reader's governance session and reports the removed record", async () => {
    mockSessions();
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ code: 200, success: true, data: { id: 6, batch_code: "B-FIXTURE-0003" } }))
      .mockResolvedValueOnce(jsonResponse({ code: 200, success: true, data: { id: 6, deleted: true } }));
    const outcome = await execute(host, target, {}, "intent-1");
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(fetchMock.mock.calls[3]![1]).toMatchObject({ method: "DELETE", headers: expect.objectContaining({ Authorization: "Bearer governance-token" }) });
    expect(String(fetchMock.mock.calls[3]![0])).toBe("http://governance.example/api/v1/application/releases/6?project_id=7");
    expect(outcome).toMatchObject({
      kind: "success",
      data: { id: 6 },
      message: expect.stringContaining("B-FIXTURE-0003"),
      affected: {
        objects: [{ objectType: SYNC_BATCH, primaryKey: "6" }],
        objectTypes: [SYNC_BATCH],
        removed: [{ objectType: SYNC_BATCH, primaryKey: "6" }],
      },
    });
  });

  it("refuses an invalid primary key without contacting the backend", async () => {
    await expect(execute(host, { ...target, primaryKey: "abc" }, {}, "intent-1"))
      .rejects.toMatchObject({ status: 400, code: "SYNC_BATCH_REQUIRED" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("blocks cross-target releases, stale resume, and unprivileged flow changes", async () => {
    const invoke = (id: string, primaryKey: string, request: object) => {
      const op = dataSyncOperations.find(item => item.handlerRef === id)!;
      const call = op.execute as unknown as (h: PanelOperationHost, t: object, i: object, intent: string) => Promise<unknown>;
      return call(host, { kind: "object", objectType: op.targetType, primaryKey }, { request }, id);
    };
    await expect(invoke(CREATE_SYNC_RELEASE, "1", { target_id: 2 })).rejects.toMatchObject({ code: "SYNC_TARGET_MISMATCH" });
    expect(fetchMock).not.toHaveBeenCalled();
    mockSessions();
    fetchMock.mockResolvedValueOnce(jsonResponse({ data: { id: 8, status: "completed", source_type: "data_sync" } }));
    await expect(invoke("sync.batches.resumeBatch", "8", { id: "8" })).rejects.toMatchObject({ code: "SYNC_BATCH_STALE" });
    fetchMock.mockResolvedValueOnce(jsonResponse({ current_user: { is_superuser: false } }));
    await expect(invoke("sync.flows.runFlow", "dag1", { id: "dag1", body: { dry_run: true } })).rejects.toMatchObject({ code: "SYNC_ADMIN_REQUIRED" });
    await expect(invoke("sync.api.dispatchPolicy", "8", { id: "9" })).rejects.toMatchObject({ code: "SYNC_SCOPE_INVALID" });
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("creates a release run through the selected target with the requested scope", async () => {
    const create = dataSyncOperations.find(item => item.handlerRef === CREATE_SYNC_RELEASE)!;
    const runExecute = create.execute as unknown as (
      host: PanelOperationHost, selected: { kind: string; objectType: string; primaryKey: string },
      input: Record<string, unknown>, intentId: string,
    ) => Promise<Record<string, unknown>>;
    const target = { kind: "object", objectType: SYNC_TARGET, primaryKey: "1" };
    const inspectCreate = create.inspectImpact!.inspect as unknown as (
      host: PanelOperationHost, calls: readonly { target: typeof target }[],
    ) => Promise<{ summary: string; total: number }>;
    expect(create).toMatchObject({ targetType: SYNC_TARGET, targetInput: "target", effect: "write" });
    expect(create.targetSchema.safeParse(target).success).toBe(true);
    expect(platformObjectTypes[SYNC_TARGET]?.operations).toContain(CREATE_SYNC_RELEASE);
    mockSessions();
    const request = { target_id: 1, selected_classes: ["customer"], sync_mode: "full" };
    fetchMock.mockResolvedValueOnce(jsonResponse({ code: 200, success: true, data: { id: 9, status: "queued", steps: [] } }));
    const outcome = await runExecute(host, target, { request }, "intent-create");
    expect(outcome).toMatchObject({ kind: "success", data: { id: 9, status: "queued" }, affected: { objectTypes: [SYNC_TARGET] } });
    expect(String(fetchMock.mock.calls[2]![0])).toBe("http://governance.example/api/v1/application/onn-sync-runs?project_id=7");
    expect(fetchMock.mock.calls[2]![1]).toMatchObject({ method: "POST", body: JSON.stringify(request) });
    const impact = await inspectCreate(host, [{ target }]);
    expect(impact.summary).toContain("同步");
    expect(impact.total).toBe(1);
  });

  it("cancels a direct synchronization run by its object target", async () => {
    const cancel = dataSyncOperations.find(item => item.handlerRef === CANCEL_SYNC_RELEASE)!;
    const runExecute = cancel.execute as unknown as (
      host: PanelOperationHost, selected: { kind: string; objectType: string; primaryKey: string },
      input: Record<string, unknown>, intentId: string,
    ) => Promise<Record<string, unknown>>;
    const runTarget = { kind: "object", objectType: SYNC_BATCH, primaryKey: "9" };
    expect(cancel).toMatchObject({ targetType: SYNC_BATCH, targetInput: "batchTarget", effect: "write" });
    expect(platformObjectTypes[SYNC_BATCH]?.operations).toContain(CANCEL_SYNC_RELEASE);
    mockSessions();
    fetchMock.mockResolvedValueOnce(jsonResponse({ code: 200, success: true, data: { id: 9, status: "cancelling" } }));
    const outcome = await runExecute(host, runTarget, {}, "intent-cancel");
    expect(outcome).toMatchObject({ kind: "success", data: { id: 9, status: "cancelling" }, affected: { objectTypes: [SYNC_BATCH] } });
    expect(String(fetchMock.mock.calls[2]![0])).toBe("http://governance.example/api/v1/application/onn-sync-runs/9/cancel?project_id=7");
    expect(fetchMock.mock.calls[2]![1]).toMatchObject({ method: "POST" });
  });
});

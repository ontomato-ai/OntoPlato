import { createHmac } from "node:crypto";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CANCEL_SYNC_RELEASE, CREATE_SYNC_RELEASE, DELETE_SYNC_BATCH, SYNC_BATCH, SYNC_MODEL, SYNC_TARGET, platformObjectTypes, platformReadResultShapes } from "@ontomato/contracts/platform-object-types";
import type { RegisteredDataReadContext, RegisteredDataReadRegistration } from "../../product-panels/registered-data-read";
import type { PanelOperationHost } from "../../product-panels/server-operations";
import { clearGovernanceSessionCache, dataSyncDataReadRegistrations } from "../panel-reads";
import { dataSyncOperations } from "../operations";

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
      sub: "domain-1:user-1", domainId: "domain-1", platformAdmin: false,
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

  it("reads a direct sync run execution and the semantic-domain status", async () => {
    mockSessions();
    fetchMock
      .mockResolvedValueOnce(jsonResponse({ code: 200, data: { id: 5, status: "running", steps: [] } }))
      .mockResolvedValueOnce(jsonResponse({ code: 200, success: true, data: { enabled: false, binding: null } }));
    const executionCtx = context({ selection: { kind: "platform", typeId: SYNC_BATCH, method: "execution", primaryKey: "5" } });
    const execution = await registration(SYNC_BATCH, "execution").plan(executionCtx);
    expect(await execution.present([], executionCtx)).toEqual({ id: 5, status: "running", steps: [] });
    expect(String(fetchMock.mock.calls[2]![0])).toBe("http://governance.example/api/v1/application/onn-sync-runs/5?project_id=7");
    const statusCtx = context({ selection: { kind: "platform", typeId: SYNC_TARGET, method: "smartqaDomainStatus" } });
    const status = await registration(SYNC_TARGET, "smartqaDomainStatus").plan(statusCtx);
    expect(await status.present([], statusCtx)).toEqual({ enabled: false, binding: null });
    expect(String(fetchMock.mock.calls[3]![0])).toBe("http://governance.example/api/v1/application/smartqa/domain-status?project_id=7");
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

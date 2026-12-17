import http from "node:http";
import type { Pool, PoolClient, QueryResult } from "pg";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createDomainAdminRouter } from "../src/domain-admin.js";
import type { DomainProvisioner } from "../src/domain-provisioner.js";
import type { PraxisDomainStore } from "../src/domain-store.js";
import {
  DomainNotConfiguredError,
  type DomainLookup,
  type DomainRuntime,
  type PraxisDomains,
} from "../src/domains.js";
import { Engine } from "../src/engine.js";
import { Ledger } from "../src/ledger.js";
import type { OntomatoProvider } from "../src/provider.js";
import {
  formatWorkflowTerminationReason,
  terminateWorkflowActiveRuns,
} from "../src/run-termination.js";
import { createApp } from "../src/server.js";
import type { RunTemplate } from "../src/types.js";
import type { WorkflowModel } from "../src/workflow-model.js";
import { MemoryWorkflowLedger } from "./support/memory-workflow-ledger.js";

const servers: http.Server[] = [];

afterEach(async () => {
  await Promise.all(
    servers.splice(0).map(
      (server) =>
        new Promise<void>((resolve, reject) => {
          server.close((error) => (error ? reject(error) : resolve()));
        }),
    ),
  );
});

describe("formatWorkflowTerminationReason", () => {
  it("renders zh and en messages for superseded, deactivated, and deleted causes", () => {
    expect(formatWorkflowTerminationReason("superseded", { newVersion: 3, locale: "zh-CN" }))
      .toBe("流程已发布新版本 v3，本实例已终止，请按新版重新发起");
    expect(formatWorkflowTerminationReason("superseded", { newVersion: 3, locale: "en-US" }))
      .toBe(
        "Workflow published new version v3; this run has been terminated. Please start a new run on the latest version.",
      );
    expect(formatWorkflowTerminationReason("deactivated", { locale: "zh" }))
      .toBe("流程已停用，本实例已终止");
    expect(formatWorkflowTerminationReason("deactivated", { locale: "en" }))
      .toBe("Workflow has been deactivated; this run has been terminated.");
    expect(formatWorkflowTerminationReason("deleted", { defaultLanguage: "zh-CN" }))
      .toBe("流程已删除，本实例已终止");
    expect(formatWorkflowTerminationReason("deleted", { defaultLanguage: "en" }))
      .toBe("Workflow has been deleted; this run has been terminated.");
    expect(() => formatWorkflowTerminationReason("superseded", { locale: "zh-CN" })).toThrow(
      /newVersion/,
    );
  });
});

describe("Ledger SQL queries for cancelRun and active workflow runs", () => {
  it("clears background leases, skips open steps, fails pending assignments, and writes event details", async () => {
    const queries: Array<{ sql: string; params: unknown[] | undefined }> = [];
    const client = {
      query: vi.fn(async (sql: string, params?: unknown[]) => {
        queries.push({ sql, params });
        if (sql.includes("SELECT status FROM") && sql.includes("_workflow_run")) {
          return { rowCount: 1, rows: [{ status: "waiting" }] } as unknown as QueryResult;
        }
        if (sql.includes("SELECT COALESCE(MAX(seq), 0)")) {
          return { rowCount: 1, rows: [{ seq: 2 }] } as unknown as QueryResult;
        }
        if (sql.trimStart().startsWith("SELECT")) {
          return { rowCount: 0, rows: [] } as unknown as QueryResult;
        }
        return { rowCount: 1, rows: [] } as unknown as QueryResult;
      }),
      release: vi.fn(),
    } as unknown as PoolClient;

    const pool = {
      connect: vi.fn(async () => client),
      query: vi.fn(async (sql: string, params?: unknown[]) => {
        queries.push({ sql, params });
        if (sql.includes("COUNT(*)::int AS count")) {
          return { rowCount: 1, rows: [{ count: 2 }] } as unknown as QueryResult;
        }
        if (sql.includes("SELECT id::text AS id")) {
          return { rowCount: 1, rows: [{ id: "run-1" }] } as unknown as QueryResult;
        }
        return { rowCount: 0, rows: [] } as unknown as QueryResult;
      }),
    } as unknown as Pool;

    const ledger = new Ledger(pool);
    vi.spyOn(ledger.registry, "schemaForRun").mockResolvedValue("ledger_demo");
    vi.spyOn(ledger.registry, "schemaForDomain").mockResolvedValue("ledger_demo");
    vi.spyOn(ledger, "getRun").mockResolvedValue({
      id: "run-1",
      templateRef: "workflow:wf-1",
      templateHash: "sha256:test",
      templateVersion: 2,
      schemaRef: null,
      status: "cancelled",
      error: "流程已发布新版本 v3，本实例已终止，请按新版重新发起",
      requester: "alice",
      executor: null,
      goalText: null,
      triggerRef: null,
      triggerKey: null,
      parentRunId: null,
      branchId: "main",
      actsOn: [],
      startedAt: null,
      endedAt: "2026-12-09T01:00:00.000Z",
      createdAt: "2026-12-09T00:00:00.000Z",
      updatedAt: "2026-12-09T01:00:00.000Z",
      model: null,
      runtimeInputs: {},
      nodes: [],
      transitions: [],
      workItems: [],
      steps: [],
      events: [],
    });

    await ledger.cancelRun("run-1", "流程已发布新版本 v3，本实例已终止，请按新版重新发起", {
      reasonCode: "workflow_version_superseded",
      supersededByVersion: 3,
    });

    const sqlTexts = queries.map((entry) => entry.sql);
    expect(
      sqlTexts.some(
        (sql) =>
          sql.includes('UPDATE "ledger_demo"."_workflow_run"')
          && sql.includes("background_credential = NULL")
          && sql.includes("background_lease = NULL"),
      ),
    ).toBe(true);
    expect(
      sqlTexts.some(
        (sql) =>
          sql.includes('UPDATE "ledger_demo"."_step_run"')
          && sql.includes("SET status = 'skipped'"),
      ),
    ).toBe(true);
    expect(
      sqlTexts.some(
        (sql) =>
          sql.includes('UPDATE "ledger_demo"."_assignment_request"')
          && sql.includes("SET status = 'failed'"),
      ),
    ).toBe(true);
    const eventInsert = queries.find((entry) => entry.sql.includes("INSERT INTO") && entry.sql.includes("_run_event"));
    expect(eventInsert?.params?.[2]).toBe("run.cancelled");
    expect(JSON.parse(String(eventInsert?.params?.[3]))).toEqual({
      reasonCode: "workflow_version_superseded",
      supersededByVersion: 3,
      reason: "流程已发布新版本 v3，本实例已终止，请按新版重新发起",
    });

    await expect(ledger.countActiveWorkflowRuns("demo", "wf-1")).resolves.toBe(2);
    await expect(
      ledger.listActiveWorkflowRunIds("demo", "wf-1", { supersededByVersion: 3 }),
    ).resolves.toEqual(["run-1"]);

    const countQuery = queries.find((entry) => entry.sql.includes("COUNT(*)::int AS count"));
    expect(countQuery?.params).toEqual(["workflow:wf-1"]);
    const activeIdsQuery = queries.find((entry) => entry.sql.includes("template_version < $2"));
    expect(activeIdsQuery?.params).toEqual(["workflow:wf-1", 3]);

    // Worker claims exclude terminal runs as an extra safeguard.
    await ledger.claimBackground("demo", "lease-1");
    await ledger.claimAgentAssignment("demo");
    expect(
      queries.some(
        (entry) =>
          entry.sql.includes("SELECT id, background_credential")
          && entry.sql.includes("status NOT IN ('completed','failed','cancelled')"),
      ),
    ).toBe(true);
    expect(
      queries.some(
        (entry) =>
          entry.sql.includes("_assignment_request")
          && entry.sql.includes("r.status NOT IN ('completed','failed','cancelled')"),
      ),
    ).toBe(true);
  });

  it("guards terminal run updates and skips their status events", async () => {
    const queries: Array<{ sql: string; params: unknown[] | undefined }> = [];
    const client = {
      query: vi.fn(async (sql: string, params?: unknown[]) => {
        queries.push({ sql, params });
        if (sql.includes('UPDATE "ledger_demo"."_workflow_run"')) {
          return { rowCount: 0, rows: [] } as unknown as QueryResult;
        }
        return { rowCount: 1, rows: [] } as unknown as QueryResult;
      }),
      release: vi.fn(),
    } as unknown as PoolClient;
    const pool = {
      connect: vi.fn(async () => client),
      query: vi.fn(async () => ({ rowCount: 0, rows: [] }) as unknown as QueryResult),
    } as unknown as Pool;
    const ledger = new Ledger(pool);
    vi.spyOn(ledger.registry, "schemaForRun").mockResolvedValue("ledger_demo");

    await ledger.setRunStatus("run-1", "completed");
    await ledger.failRun("run-1", "late failure");

    const updates = queries.filter(
      (entry) => entry.sql.includes('UPDATE "ledger_demo"."_workflow_run"'),
    );
    expect(updates).toHaveLength(2);
    for (const update of updates) {
      expect(update.sql).toContain("status NOT IN ('completed','failed','cancelled')");
    }
    expect(queries.some((entry) =>
      entry.sql.includes("INSERT INTO") && entry.sql.includes("_run_event"))).toBe(false);
  });
});

function makeTemplate(workflowId: string, version: number): RunTemplate {
  const model: WorkflowModel = {
    schema: "ontomato.workflow.v2",
    ref: `workflow:${workflowId}`,
    version,
    startNode: "approve",
    nodes: [
      {
        id: "approve",
        name: "Approval",
        kind: "task",
        performer: "human",
        capability: "action:approve",
        invocationMode: "manual",
        executionIdentity: "actor",
        startPolicy: "onEnter",
        authorization: { scope: "all" },
        input: {},
        actor: {
          eligible: { kind: "principal", id: "bob" },
          expansion: { kind: "none" },
          dispatch: "assign",
          multiplicity: "single",
          selector: { kind: "none" },
          timing: "onEnter",
        },
        completionPolicy: "singleImmediate",
        joinPolicy: "all",
      },
    ],
    transitions: [],
  };
  return {
    ref: model.ref,
    version,
    hash: `sha256:${workflowId}-v${version}`,
    model,
    steps: [
      {
        id: "approve",
        ordinal: 1,
        decider: "human",
        capability: "action:approve",
        assignee: "principal:bob",
        dependsOn: [],
      },
    ],
  };
}

function makeServiceTemplate(workflowId: string, version: number): RunTemplate {
  const model: WorkflowModel = {
    schema: "ontomato.workflow.v2",
    ref: `workflow:${workflowId}`,
    version,
    startNode: "service-step",
    nodes: [
      {
        id: "service-step",
        name: "Service step",
        kind: "task",
        performer: "service",
        capability: "action:service",
        actor: null,
        invocationMode: "manual",
        executionIdentity: "requester",
        startPolicy: "onEnter",
        completionPolicy: "singleImmediate",
        joinPolicy: "all",
        authorization: {},
        input: {},
      },
    ],
    transitions: [],
  };
  return {
    ref: model.ref,
    version,
    hash: `sha256:${workflowId}-v${version}`,
    model,
    steps: [
      {
        id: "service-step",
        ordinal: 1,
        decider: "fixed",
        capability: "action:service",
        executor: "requester",
        dependsOn: [],
      },
    ],
  };
}

async function createMemoryRun(
  ledger: MemoryWorkflowLedger,
  workflowId: string,
  version: number,
  requester: string,
): Promise<string> {
  const template = makeTemplate(workflowId, version);
  return await ledger.createRun(
    "univ_demo",
    {
      templateRef: template.ref,
      templateHash: template.hash,
      requester,
    },
    template,
  );
}

async function startHarness() {
  const ledger = new MemoryWorkflowLedger("univ_demo");
  const closedRegistrations: string[] = [];
  const execute = vi.fn(async (
    _ref: string,
    _input: Record<string, unknown>,
    _actor: string,
  ) => ({ ok: true }));

  const provider = {
    execute,
    whoami: vi.fn(async (credentials: Array<{ kind: "token" | "apiKey"; value: string }>) => {
      const credential = credentials[0];
      if (!credential) return null;
      const loginCode = credential.value.replace(/^tk-/, "");
      return { id: `user-${loginCode}`, loginCode, credential };
    }),
    closeRegistration: vi.fn(async (coordinate: { runId: string } | { mailboxItemId: string }) => {
      if ("runId" in coordinate) closedRegistrations.push(coordinate.runId);
    }),
    roleDirectory: vi.fn(async () => ({
      subjects: [
        { id: "user-alice", loginCode: "alice", displayName: "Alice", roleIds: [] },
        { id: "user-bob", loginCode: "bob", displayName: "Bob", roleIds: [] },
      ],
      roleIdsByCode: new Map(),
      singleSubject: null,
      degraded: false,
    })),
    stepCandidates: vi.fn(async () => ({
      workflowId: "wf-1",
      version: 2,
      stepNo: 1,
      roleCode: null,
      degraded: false,
      candidates: [{ id: "user-bob", loginCode: "bob", displayName: "Bob" }],
    })),
  } as unknown as OntomatoProvider;

  const engine = new Engine(ledger as unknown as Ledger, provider);
  const runtime = {
    domainId: "univ_demo",
    singleSubject: null,
    provider,
    engine,
    revision: 1,
  } as unknown as DomainRuntime;

  const domains: DomainLookup & Pick<PraxisDomains, "refreshDomain"> = {
    domainIds: ["univ_demo"],
    defaultDomainId: "univ_demo",
    get(domainId: string) {
      if (domainId === "univ_demo") return runtime;
      throw new DomainNotConfiguredError(`Domain ${domainId} is not configured`);
    },
    async refreshDomain() {},
    async forRun() {
      return "univ_demo";
    },
    async forStep() {
      return "univ_demo";
    },
    async resolve() {
      return runtime;
    },
  };

  const app = createApp(ledger as unknown as Ledger, domains, {
    requireCredential: true,
    adminToken: "secret-admin",
  });
  app.use(
    "/internal/domains",
    createDomainAdminRouter({
      adminToken: "secret-admin",
      store: {} as unknown as PraxisDomainStore,
      provisioner: {} as unknown as DomainProvisioner,
      domains: domains as unknown as PraxisDomains,
      ledger: ledger as unknown as Ledger,
      defaultLanguage: "zh-CN",
    }),
  );

  const server = app.listen(0, "127.0.0.1");
  servers.push(server);
  await new Promise<void>((resolve) => server.once("listening", resolve));
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("server did not listen");
  const base = `http://127.0.0.1:${address.port}`;

  return { base, ledger, engine, runtime, closedRegistrations, execute };
}

describe("Cancel and tick serialization", () => {
  it("waits for an in-flight tick and leaves one consistent terminal outcome", async () => {
    const { ledger, engine, runtime, execute } = await startHarness();
    const workflowId = "wf-service-cancel";
    const template = makeServiceTemplate(workflowId, 1);
    const runId = await ledger.createRun(
      "univ_demo",
      {
        templateRef: template.ref,
        templateHash: template.hash,
        requester: "alice",
      },
      template,
    );
    let entered!: () => void;
    let release!: () => void;
    const executing = new Promise<void>((resolve) => {
      entered = resolve;
    });
    const complete = new Promise<void>((resolve) => {
      release = resolve;
    });
    execute.mockImplementationOnce(async () => {
      entered();
      await complete;
      return { ok: true };
    });

    const tick = engine.tick(runId, {
      principal: "alice",
      credential: { kind: "token", value: "tk-alice" },
    });
    await executing;

    let cancellationSettled = false;
    const cancellation = terminateWorkflowActiveRuns(
      ledger as unknown as Ledger,
      runtime,
      workflowId,
      { cause: "deactivated", locale: "en-US" },
    ).then((result) => {
      cancellationSettled = true;
      return result;
    });
    await new Promise<void>((resolve) => setImmediate(resolve));
    expect(cancellationSettled).toBe(false);
    expect((await ledger.getRun(runId))?.status).toBe("running");

    release();
    const [ticked, cancelled] = await Promise.all([tick, cancellation]);
    expect(ticked.status).toBe("completed");
    expect(cancelled.terminatedCount).toBe(0);

    const final = await ledger.getRun(runId);
    expect(final?.status).toBe("completed");
    expect(final?.nodes[0]?.status).toBe("completed");
    expect(final?.workItems[0]?.status).toBe("completed");
    expect(final?.events.filter((event) => event.kind === "run.cancelled")).toHaveLength(0);
  });

  it("does not overwrite a cancelled run with later status updates", async () => {
    const ledger = new MemoryWorkflowLedger("univ_demo");
    const runId = await createMemoryRun(ledger, "wf-terminal", 1, "alice");
    await ledger.cancelRun(runId, "cancelled first");
    const terminal = await ledger.getRun(runId);

    await ledger.setRunStatus(runId, "completed");
    await ledger.setRunStatus(runId, "failed");

    expect(await ledger.getRun(runId)).toEqual(terminal);
  });
});

describe("Internal workflow active-run count, termination, inbox clearing, and requester visibility", () => {
  it("counts active runs, terminates only superseded runs via cancelRun, clears inbox, and exposes reason on GET /runs", async () => {
    const { base, ledger, engine, closedRegistrations } = await startHarness();

    const oldV2RunId = await createMemoryRun(ledger, "wf-1", 2, "alice");
    await engine.tick(oldV2RunId);

    const newV3RunId = await createMemoryRun(ledger, "wf-1", 3, "alice");
    await engine.tick(newV3RunId);

    const completedV2RunId = await createMemoryRun(ledger, "wf-1", 2, "alice");
    await ledger.setRunStatus(completedV2RunId, "completed");

    // Unauthorized request is rejected.
    const unauth = await fetch(
      `${base}/internal/domains/univ_demo/workflows/wf-1/active-runs/count`,
    );
    expect(unauth.status).toBe(401);

    // Unconfigured domain returns 0 without failing activation confirmation.
    const missingDomain = await fetch(
      `${base}/internal/domains/other_domain/workflows/wf-1/active-runs/count`,
      { headers: { "x-ontopraxis-admin-token": "secret-admin" } },
    );
    expect(missingDomain.status).toBe(200);
    await expect(missingDomain.json()).resolves.toEqual({
      domainId: "other_domain",
      workflowId: "wf-1",
      count: 0,
    });

    // Counts only non-terminal runs (oldV2RunId + newV3RunId = 2; completedV2RunId excluded).
    const countRes = await fetch(
      `${base}/internal/domains/univ_demo/workflows/wf-1/active-runs/count`,
      { headers: { "x-ontopraxis-admin-token": "secret-admin" } },
    );
    expect(countRes.status).toBe(200);
    await expect(countRes.json()).resolves.toEqual({
      domainId: "univ_demo",
      workflowId: "wf-1",
      count: 2,
    });

    // Before termination, bob's inbox has work items from both active runs.
    const inboxBefore = (await (
      await fetch(`${base}/inbox?assignee=bob`, {
        headers: { tk: "tk-bob", "x-ontomato-domain-id": "univ_demo" },
      })
    ).json()) as Array<{ runId: string }>;
    expect(inboxBefore.map((item) => item.runId)).toEqual(
      expect.arrayContaining([oldV2RunId, newV3RunId]),
    );

    // Terminate superseded runs for v3 (zh-CN).
    const terminateRes = await fetch(
      `${base}/internal/domains/univ_demo/workflows/wf-1/terminate-runs`,
      {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-ontopraxis-admin-token": "secret-admin",
        },
        body: JSON.stringify({ cause: "superseded", newVersion: 3, locale: "zh-CN" }),
      },
    );
    expect(terminateRes.status).toBe(200);
    const terminated = (await terminateRes.json()) as Record<string, unknown>;
    expect(terminated).toEqual({
      domainId: "univ_demo",
      workflowId: "wf-1",
      cause: "superseded",
      newVersion: 3,
      reason: "流程已发布新版本 v3，本实例已终止，请按新版重新发起",
      terminatedCount: 1,
      terminatedRunIds: [oldV2RunId],
    });
    expect(closedRegistrations).toEqual([oldV2RunId]);

    // Repeat call is idempotent.
    const secondCall = (await (
      await fetch(`${base}/internal/domains/univ_demo/workflows/wf-1/terminate-runs`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          "x-ontopraxis-admin-token": "secret-admin",
        },
        body: JSON.stringify({ cause: "superseded", newVersion: 3, locale: "zh-CN" }),
      })
    ).json()) as { terminatedCount: number };
    expect(secondCall.terminatedCount).toBe(0);

    // Old v2 run disappeared from bob's inbox while v3 run remains actionable.
    const inboxAfter = (await (
      await fetch(`${base}/inbox?assignee=bob`, {
        headers: { tk: "tk-bob", "x-ontomato-domain-id": "univ_demo" },
      })
    ).json()) as Array<{ runId: string }>;
    expect(inboxAfter.map((item) => item.runId)).toEqual([newV3RunId]);

    // Requester alice can see the cancelled status, version, endedAt, and termination reason on GET /runs.
    const runsList = (await (
      await fetch(`${base}/runs?workflowId=wf-1&requester=alice`, {
        headers: { tk: "tk-alice", "x-ontomato-domain-id": "univ_demo" },
      })
    ).json()) as Array<{
      id: string;
      templateRef: string;
      templateVersion: number | null;
      status: string;
      requester: string;
      error: string | null;
      endedAt: string | null;
    }>;
    const cancelledRow = runsList.find((row) => row.id === oldV2RunId);
    expect(cancelledRow).toMatchObject({
      id: oldV2RunId,
      templateRef: "workflow:wf-1",
      templateVersion: 2,
      status: "cancelled",
      requester: "alice",
      error: "流程已发布新版本 v3，本实例已终止，请按新版重新发起",
    });
    expect(cancelledRow?.endedAt).toBeTruthy();

    // Detail GET /runs/:id includes cancelled work items and structured run.cancelled event payload.
    const detail = (await (
      await fetch(`${base}/runs/${oldV2RunId}`, {
        headers: { tk: "tk-alice", "x-ontomato-domain-id": "univ_demo" },
      })
    ).json()) as {
      status: string;
      error: string | null;
      workItems: Array<{ status: string }>;
      events: Array<{ kind: string; payload: Record<string, unknown> }>;
    };
    expect(detail.status).toBe("cancelled");
    expect(detail.error).toBe("流程已发布新版本 v3，本实例已终止，请按新版重新发起");
    expect(detail.workItems.every((item) => item.status === "cancelled")).toBe(true);
    expect(detail.events.at(-1)).toMatchObject({
      kind: "run.cancelled",
      payload: {
        reason: "流程已发布新版本 v3，本实例已终止，请按新版重新发起",
        reasonCode: "workflow_version_superseded",
        supersededByVersion: 3,
      },
    });
  });

  it("terminates all active runs for deactivated and deleted workflows with localized reasons and tolerates closeRegistration errors", async () => {
    const firstHarness = await startHarness();
    const runA = await createMemoryRun(firstHarness.ledger, "wf-2", 1, "alice");
    await firstHarness.engine.tick(runA);

    const deactivated = (await (
      await fetch(
        `${firstHarness.base}/internal/domains/univ_demo/workflows/wf-2/terminate-runs`,
        {
          method: "POST",
          headers: {
            "content-type": "application/json",
            "x-ontopraxis-admin-token": "secret-admin",
          },
          body: JSON.stringify({ cause: "deactivated", locale: "zh-CN" }),
        },
      )
    ).json()) as Record<string, unknown>;
    expect(deactivated).toMatchObject({
      cause: "deactivated",
      reason: "流程已停用，本实例已终止",
      terminatedCount: 1,
      terminatedRunIds: [runA],
    });

    const runB = await createMemoryRun(firstHarness.ledger, "wf-2", 1, "alice");
    await firstHarness.engine.tick(runB);
    const deleted = (await (
      await fetch(
        `${firstHarness.base}/internal/domains/univ_demo/workflows/wf-2/terminate-runs`,
        {
          method: "POST",
          headers: {
            "content-type": "application/json",
            "x-ontopraxis-admin-token": "secret-admin",
          },
          body: JSON.stringify({ cause: "deleted", locale: "en-US" }),
        },
      )
    ).json()) as Record<string, unknown>;
    expect(deleted).toMatchObject({
      cause: "deleted",
      reason: "Workflow has been deleted; this run has been terminated.",
      terminatedCount: 1,
      terminatedRunIds: [runB],
    });

    // Transient closeRegistration error on first run does not prevent cancelling the second run.
    const flaky = await startHarness();
    const run1 = await createMemoryRun(flaky.ledger, "wf-3", 1, "alice");
    const run2 = await createMemoryRun(flaky.ledger, "wf-3", 1, "alice");
    await flaky.engine.tick(run1);
    await flaky.engine.tick(run2);
    vi.mocked(flaky.runtime.provider.closeRegistration).mockImplementation(async (coordinate) => {
      if ("runId" in coordinate && coordinate.runId === run1) throw new Error("network blip");
      if ("runId" in coordinate) flaky.closedRegistrations.push(coordinate.runId);
    });
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      const result = (await (
        await fetch(`${flaky.base}/internal/domains/univ_demo/workflows/wf-3/terminate-runs`, {
          method: "POST",
          headers: {
            "content-type": "application/json",
            "x-ontopraxis-admin-token": "secret-admin",
          },
          body: JSON.stringify({ cause: "deactivated", locale: "en" }),
        })
      ).json()) as { terminatedCount: number };
      expect(result.terminatedCount).toBe(2);
      expect(flaky.closedRegistrations).toEqual([run2]);
    } finally {
      warn.mockRestore();
    }
  });
});

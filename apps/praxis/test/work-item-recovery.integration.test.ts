import crypto from "node:crypto";
import { spawnSync } from "node:child_process";
import type { Server } from "node:http";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { createPool } from "../src/db.js";
import type { DomainLookup } from "../src/domains.js";
import { Engine } from "../src/engine.js";
import { Ledger } from "../src/ledger.js";
import { createApp } from "../src/server.js";
import type { OntomatoProvider } from "../src/provider.js";
import type { RunRecord, RunTemplate, WorkItemRecord, WorkflowStepExecution } from "../src/types.js";

// Only an explicitly supplied test database may host this isolated ledger.
const url = process.env.TEST_DATABASE_URL;
const domain = `recovery_${crypto.randomUUID().replaceAll("-", "")}`;
const schema = `ledger_${domain}`;
const pool = url ? createPool(url) : null;
const ledger = pool ? new Ledger(pool) : null;
const decision = { decider: "alice", verdict: "approve" as const, comment: "accept original work" };
const alice = { principal: "alice", credential: { kind: "token" as const, value: "alice" } };
const template: RunTemplate = {
  ref: "workflow:recovery-test",
  hash: "sha256:recovery-test",
  version: 1,
  steps: [],
  model: {
    schema: "ontomato.workflow.v2",
    ref: "workflow:recovery-test",
    version: 1,
    startNode: "team-accept",
    transitions: [],
    nodes: [{
      kind: "task",
      id: "team-accept",
      name: "Team acceptance",
      capability: "action:accept-work",
      performer: "human",
      actor: {
        expansion: { kind: "items", source: "items" },
        multiplicity: "perUnit",
        eligible: { kind: "itemOwner" },
        dispatch: "preset",
        selector: { kind: "none" },
        timing: "onEnter",
      },
      invocationMode: "manual",
      executionIdentity: "actor",
      startPolicy: "onEnter",
      completionPolicy: "all",
      authorization: {},
      input: {},
      caseScoped: true,
    }],
  },
};

describe.skipIf(!pool || !ledger)("interrupted human WorkItem recovery over HTTP + PostgreSQL", () => {
  let server: Server;
  let base: string;
  let engine: Engine;
  let runId: string;
  let item: WorkItemRecord;
  const records = new Map<string, { id: string; actor: string }>();
  const execute = vi.fn(async (
    _ref: string,
    _input: Record<string, unknown>,
    actor: string,
    execution?: WorkflowStepExecution,
  ) => {
    if (!execution?.workItemId) throw new Error("Missing original WorkItem coordinate");
    // A repeat-safe Action uses the original WorkItem as its stable business-write key.
    const key = execution.workItemId;
    if (!records.has(key)) records.set(key, { id: key, actor });
    return records.get(key)!;
  });
  const registerCaller = vi.fn(async () => {});

  beforeAll(async () => {
    const migration = spawnSync(process.execPath, ["scripts/migrate.mjs", "--domain", domain], {
      env: { ...process.env, DATABASE_URL: url! },
      encoding: "utf8",
    });
    if (migration.status !== 0) throw new Error(`${migration.stdout}${migration.stderr}`);
    const provider = {
      execute,
      registerCaller,
      async closeRegistration() {},
      async whoami(presented: Array<{ kind: "token"; value: string }>) {
        const credential = presented.find((candidate) => ["alice", "bob"].includes(candidate.value));
        return credential ? { id: credential.value, loginCode: credential.value, credential } : null;
      },
      async runCredential() { return alice; },
      async workflowExecutionCredential() { return alice; },
    };
    engine = new Engine(ledger!, provider as unknown as OntomatoProvider);
    const runtime = { domainId: domain, singleSubject: null, provider, engine };
    const domains = {
      domainIds: [domain],
      defaultDomainId: domain,
      get: () => runtime,
      forRun: async () => domain,
      forStep: async () => domain,
      resolve: async () => runtime,
    } as unknown as DomainLookup;
    server = createApp(ledger!, domains).listen(0, "127.0.0.1");
    await new Promise<void>((resolve) => server.once("listening", resolve));
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("HTTP server did not start");
    base = `http://127.0.0.1:${address.port}`;
  });

  beforeEach(async () => {
    records.clear();
    execute.mockClear();
    registerCaller.mockClear();
    runId = await ledger!.createRun(domain, {
      templateRef: template.ref,
      templateHash: template.hash,
      requester: "dispatcher",
      runtimeInputs: { items: [{ id: "row-alice", owner: "alice" }, { id: "row-bob", owner: "bob" }] },
    }, template);
    const run = await engine.tick(runId, alice);
    expect(run.status, JSON.stringify(run.nodes.map((node) => node.error))).toBe("waiting");
    item = run.workItems.find((candidate) => candidate.actor === "alice")!;
    expect(item).toBeDefined();
  });

  afterAll(async () => {
    if (server) {
      server.closeAllConnections();
      await new Promise<void>((resolve, reject) => server.close((error) => error ? reject(error) : resolve()));
    }
    await pool!.query("DELETE FROM control.step_index WHERE domain_id = $1", [domain]);
    await pool!.query("DELETE FROM control.run_index WHERE domain_id = $1", [domain]);
    await pool!.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
    await pool!.query("DELETE FROM control.schema_migration WHERE schema_name = $1", [schema]);
    await pool!.query("DELETE FROM control.ledger_domain WHERE domain_id = $1", [domain]);
    await pool!.end();
  });

  async function post(body: Record<string, unknown>, token: string | null = "alice", target = item.id) {
    return fetch(`${base}/runs/${runId}/work-items/${target}/decide`, {
      method: "POST",
      headers: { "content-type": "application/json", ...(token ? { tk: token } : {}) },
      body: JSON.stringify(body),
    });
  }

  async function interrupt() {
    await ledger!.withRunLock(runId, async () => {
      await ledger!.recordWorkItemDecision(runId, item.id, "alice", "approve", decision.comment);
      expect(await ledger!.beginWorkItem(runId, item.id, ["submitted"])).toBe(true);
    });
  }

  const retry = { ...decision, retryInterrupted: true };

  it("recovers the original item and decision while preserving a completed peer in an all node", async () => {
    const bob = (await ledger!.getRun(runId))!.workItems.find((candidate) => candidate.actor === "bob")!;
    expect((await post({ ...decision, decider: "bob" }, "bob", bob.id)).status).toBe(200);
    const completedPeer = (await ledger!.getRun(runId))!.workItems.find((candidate) => candidate.id === bob.id)!;
    await interrupt();
    // A normal tick must not automatically repeat an Action whose outcome is unknown.
    expect((await engine.tick(runId, alice)).workItems.find((candidate) => candidate.id === item.id)?.status)
      .toBe("running");
    const response = await post(retry);
    expect(response.status).toBe(200);
    const run = await response.json() as RunRecord;
    expect(run.status).toBe("completed");
    expect(run.workItems).toHaveLength(2);
    expect(run.workItems.find((candidate) => candidate.id === bob.id)).toEqual(completedPeer);
    expect(run.workItems.find((candidate) => candidate.id === item.id)).toMatchObject({
      status: "completed", actor: "alice", decision, attempt: 2,
    });
    expect(run.events.filter((event) => event.kind === "work-item.decided")).toHaveLength(2);
    expect(run.events.filter((event) => event.kind === "work-item.retry-requested")).toHaveLength(1);
    expect(records.size).toBe(2);
    expect(registerCaller).toHaveBeenLastCalledWith({ runId, workItemId: item.id }, alice.credential);
  });

  it("does not repeat execution for concurrent or completed retries, including a lost Action receipt", async () => {
    await interrupt();
    records.set(item.id, { id: item.id, actor: "alice" });
    const replies = await Promise.all([post(retry), post(retry)]);
    expect(replies.map((response) => response.status)).toEqual([200, 200]);
    expect(execute).toHaveBeenCalledTimes(1);
    expect(records.size).toBe(1);
    const before = (await ledger!.getRun(runId))!;
    const registrations = registerCaller.mock.calls.length;
    expect((await post(retry)).status).toBe(200);
    const after = (await ledger!.getRun(runId))!;
    expect(after).toEqual(before);
    expect(registerCaller).toHaveBeenCalledTimes(registrations);
    expect(execute).toHaveBeenCalledTimes(1);
  });

  it("requires the original verified actor and exact saved decision, with no mutation on refusal", async () => {
    await interrupt();
    const before = await ledger!.getRun(runId);
    const requests: Array<[Record<string, unknown>, string | null, number]> = [
      [retry, null, 401],
      [retry, "bob", 403],
      [{ ...retry, decider: "bob" }, "bob", 403],
      [{ ...retry, verdict: "reject" }, "alice", 400],
      [{ ...retry, comment: "changed" }, "alice", 400],
      [decision, "alice", 400],
    ];
    for (const [body, token, status] of requests) expect((await post(body, token)).status).toBe(status);
    expect(await ledger!.getRun(runId)).toEqual(before);
    expect(execute).not.toHaveBeenCalled();
    expect(registerCaller).not.toHaveBeenCalled();
  });

  it("waits for an active execution instead of treating it as an interrupted attempt", async () => {
    let entered!: () => void;
    let release!: () => void;
    const executing = new Promise<void>((resolve) => { entered = resolve; });
    const complete = new Promise<void>((resolve) => { release = resolve; });
    execute.mockImplementationOnce(async () => {
      entered();
      await complete;
      return { id: item.id, actor: "alice" };
    });
    const original = post(decision);
    await executing;
    const repeated = post(retry);
    try {
      const deadline = Date.now() + 5000;
      let waiting = false;
      while (!waiting && Date.now() < deadline) {
        const locks = await pool!.query(
          `SELECT EXISTS (SELECT 1 FROM pg_locks
            WHERE locktype = 'advisory' AND NOT granted
              AND objid = (hashtextextended($1,2) & 4294967295)::oid
              AND classid = ((hashtextextended($1,2) >> 32) & 4294967295)::oid
              AND objsubid = 1) AS waiting`,
          [runId],
        );
        waiting = locks.rows[0].waiting;
      }
      expect(waiting).toBe(true);
      expect(execute).toHaveBeenCalledTimes(1);
    } finally {
      release();
      await Promise.all([original, repeated]);
    }
    expect((await original).status).toBe(200);
    expect((await repeated).status).toBe(200);
    const run = (await ledger!.getRun(runId))!;
    expect(run.workItems.find((candidate) => candidate.id === item.id)).toMatchObject({ status: "completed", attempt: 1 });
    expect(run.events.filter((event) => event.kind === "work-item.retry-requested")).toHaveLength(0);
    expect(execute).toHaveBeenCalledTimes(1);
  });

  it("resumes an already submitted decision without rewriting its audit history", async () => {
    await ledger!.recordWorkItemDecision(runId, item.id, "alice", "approve", decision.comment);
    expect((await post(retry)).status).toBe(200);
    const run = (await ledger!.getRun(runId))!;
    expect(run.workItems.find((candidate) => candidate.id === item.id)).toMatchObject({ status: "completed", attempt: 1 });
    expect(run.events.filter((event) => event.kind === "work-item.decided")).toHaveLength(1);
    expect(run.events.filter((event) => event.kind === "work-item.retry-requested")).toHaveLength(0);
  });

  it("does not revive cancelled runs or closed nodes", async () => {
    await interrupt();
    await ledger!.setNodeStatus(runId, item.nodeInstanceId, "completed");
    const closed = await ledger!.getRun(runId);
    expect((await post(retry)).status).toBe(400);
    expect(await ledger!.getRun(runId)).toEqual(closed);
    await ledger!.cancelRun(runId, "test cancellation");
    const cancelled = await ledger!.getRun(runId);
    expect((await post(retry)).status).toBe(400);
    expect(await ledger!.getRun(runId)).toEqual(cancelled);
    expect(execute).not.toHaveBeenCalled();
  });
});

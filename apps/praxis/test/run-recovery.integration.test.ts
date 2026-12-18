import crypto from "node:crypto";
import { spawnSync } from "node:child_process";
import type { Server } from "node:http";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { BackgroundWorker } from "../src/background-worker.js";
import { createPool } from "../src/db.js";
import type { DomainLookup } from "../src/domains.js";
import { Engine } from "../src/engine.js";
import { Ledger } from "../src/ledger.js";
import type { OntomatoProvider } from "../src/provider.js";
import { createApp } from "../src/server.js";
import type { RunTemplate, WorkflowDefinition } from "../src/types.js";
import type { WorkflowModel } from "../src/workflow-model.js";

const url = process.env.TEST_DATABASE_URL;
const domain = `run_recovery_${crypto.randomUUID().replaceAll("-", "")}`;
const schema = `ledger_${domain}`;
const secret = "test-background-secret-key-for-run-recovery";
const workflowId = "run-recovery-workflow";
const caseWorkflowId = "run-recovery-case-workflow";
const pool = url ? createPool(url) : null;
const ledger = pool ? new Ledger(pool) : null;

const alice = {
  id: "user-alice",
  loginCode: "alice",
  credential: { kind: "token" as const, value: "alice-token" },
};
const actor = { principal: "alice", credential: alice.credential };

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

const targetModel: WorkflowModel = {
  schema: "ontomato.workflow.v2",
  ref: `workflow:${workflowId}`,
  version: 1,
  startNode: "service",
  transitions: [],
  nodes: [{
    kind: "task",
    id: "service",
    name: "Service",
    capability: "action:service",
    performer: "service",
    actor: null,
    invocationMode: "manual",
    executionIdentity: "requester",
    startPolicy: "onEnter",
    completionPolicy: "singleImmediate",
    joinPolicy: "all",
    authorization: {},
    input: {},
  }],
};

const caseModel: WorkflowModel = {
  schema: "ontomato.workflow.v2",
  ref: `workflow:${caseWorkflowId}`,
  version: 1,
  startNode: "case-service",
  transitions: [],
  nodes: [{
    kind: "task",
    id: "case-service",
    name: "Case service",
    capability: "action:case-service",
    performer: "service",
    actor: null,
    invocationMode: "manual",
    executionIdentity: "requester",
    startPolicy: "onEnter",
    completionPolicy: "singleImmediate",
    joinPolicy: "all",
    authorization: {},
    input: {},
    caseScoped: true,
  }],
};

const targetTemplate: RunTemplate = {
  ref: `workflow:${workflowId}`,
  version: 1,
  hash: "sha256:target-test",
  steps: [],
  model: targetModel,
};

const caseTemplate: RunTemplate = {
  ref: `workflow:${caseWorkflowId}`,
  version: 1,
  hash: "sha256:case-test",
  steps: [],
  model: caseModel,
};

const targetWorkflow: WorkflowDefinition = {
  id: workflowId,
  version: 1,
  definition: targetModel,
};

describe.skipIf(!pool || !ledger)("Run recovery over HTTP + PostgreSQL", () => {
  let server: Server;
  let base: string;
  let engine: Engine;
  let worker: BackgroundWorker;
  let registerCalls = 0;
  let onRegisterCaller: (() => Promise<void>) | null = null;
  let blockExecution = false;
  let executeEntered = deferred();
  let executeRelease = deferred();
  let executionRunId: string | null = null;
  let observedCase: Awaited<ReturnType<Ledger["getCase"]>> = null;

  const provider = {
    async whoami(presented: Array<{ kind: "token"; value: string }>) {
      const credential = presented.find((candidate) => candidate.value === alice.credential.value);
      return credential ? { ...alice, credential } : null;
    },
    async workflow(id: string) {
      if (id !== workflowId) throw new Error(`Workflow not found: ${id}`);
      return targetWorkflow;
    },
    async authorizeStart() {},
    async describe(ref: string) {
      return { ref, approvalMode: "auto", deterministic: true };
    },
    async registerCaller() {
      registerCalls += 1;
      await onRegisterCaller?.();
    },
    async closeRegistration() {},
    async execute() {
      observedCase = executionRunId ? await ledger!.getCase(executionRunId) : null;
      if (blockExecution) {
        executeEntered.resolve();
        await executeRelease.promise;
      }
      return { ok: true };
    },
    async runCredential() {
      return actor;
    },
    async workflowExecutionCredential() {
      return actor;
    },
  };

  beforeAll(async () => {
    const migration = spawnSync(
      process.execPath,
      ["scripts/migrate.mjs", "--domain", domain],
      {
        cwd: process.cwd(),
        env: {
          ...process.env,
          DATABASE_URL: url!,
          ONTOPRAXIS_READER_ROLE: "",
          ONTOPRAXIS_READER_PASSWORD: "",
        },
        encoding: "utf8",
      },
    );
    if (migration.status !== 0) {
      throw new Error(`${migration.stdout ?? ""}${migration.stderr ?? ""}`);
    }
    engine = new Engine(ledger!, provider as unknown as OntomatoProvider);
    worker = new BackgroundWorker(ledger!, engine, domain, secret);
    const runtime = {
      domainId: domain,
      singleSubject: null,
      provider,
      engine,
      backgroundWorker: worker,
    };
    const domains = {
      domainIds: [domain],
      defaultDomainId: domain,
      get: () => runtime,
      forRun: async () => domain,
      forStep: async () => domain,
      resolve: async () => runtime,
    } as unknown as DomainLookup;
    server = createApp(ledger!, domains, {
      backgroundSecret: secret,
      adminToken: "test-admin-token",
    }).listen(0, "127.0.0.1");
    await new Promise<void>((resolve) => server.once("listening", resolve));
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("HTTP server did not start");
    base = `http://127.0.0.1:${address.port}`;
  });

  beforeEach(async () => {
    await pool!.query(`TRUNCATE "${schema}"."_workflow_run" CASCADE`);
    await pool!.query("DELETE FROM control.step_index WHERE domain_id = $1", [domain]);
    await pool!.query("DELETE FROM control.run_index WHERE domain_id = $1", [domain]);
    registerCalls = 0;
    onRegisterCaller = null;
    blockExecution = false;
    executeEntered = deferred();
    executeRelease = deferred();
    executionRunId = null;
    observedCase = null;
  });

  afterAll(async () => {
    if (server) {
      server.closeAllConnections?.();
      await new Promise<void>((resolve, reject) =>
        server.close((error) => (error ? reject(error) : resolve())),
      );
    }
    await pool!.query("DELETE FROM control.step_index WHERE domain_id = $1", [domain]);
    await pool!.query("DELETE FROM control.run_index WHERE domain_id = $1", [domain]);
    await pool!.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
    await pool!.query("DELETE FROM control.schema_migration WHERE schema_name = $1", [schema]);
    await pool!.query("DELETE FROM control.ledger_domain WHERE domain_id = $1", [domain]);
    await pool!.end();
  });

  function startRequest(packageId: string): Promise<Response> {
    return fetch(`${base}/runs`, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        tk: alice.credential.value,
      },
      body: JSON.stringify({
        workflowId,
        requester: alice.loginCode,
        actsOn: [{ targetClass: "stage_task", targetId: packageId }],
        auto: false,
      }),
    });
  }

  async function waitForStartLock(lockKey: string): Promise<void> {
    const deadline = Date.now() + 5000;
    while (Date.now() < deadline) {
      const result = await pool!.query(
        `SELECT EXISTS (
           SELECT 1 FROM pg_locks
            WHERE locktype = 'advisory' AND NOT granted
              AND objid = (hashtextextended($1,2) & 4294967295)::oid
              AND classid = ((hashtextextended($1,2) >> 32) & 4294967295)::oid
              AND objsubid = 1
         ) AS waiting`,
        [lockKey],
      );
      if (result.rows[0]?.waiting) return;
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
    throw new Error(`Timed out waiting for Run start lock ${lockKey}`);
  }

  it("serialises concurrent starts and returns the committed Run to the retry", async () => {
    const packageId = "package-concurrent";
    const enteredFirstAdmission = deferred();
    onRegisterCaller = async () => {
      if (registerCalls !== 1) return;
      enteredFirstAdmission.resolve();
      await executeRelease.promise;
    };

    const first = startRequest(packageId);
    await enteredFirstAdmission.promise;
    const second = startRequest(packageId);
    const lockKey = JSON.stringify([
      "run-start",
      domain,
      workflowId,
      "stage_task",
      packageId,
    ]);
    await waitForStartLock(lockKey);
    executeRelease.resolve();

    const [firstResponse, secondResponse] = await Promise.all([first, second]);
    expect(firstResponse.status).toBe(201);
    expect(secondResponse.status).toBe(200);
    const firstRun = await firstResponse.json() as { id: string };
    const secondRun = await secondResponse.json() as { id: string };
    expect(secondRun.id).toBe(firstRun.id);
    expect(registerCalls).toBe(1);

    const rows = await ledger!.listRuns(domain, {
      workflowId,
      targetClass: "stage_task",
      targetId: packageId,
    });
    expect(rows.map((row) => row.id)).toEqual([firstRun.id]);
  });

  it("returns 409 instead of guessing when several Runs already bind the target", async () => {
    const packageId = "package-existing-duplicates";
    for (let index = 0; index < 2; index += 1) {
      await ledger!.createRun(
        domain,
        {
          templateRef: targetTemplate.ref,
          templateHash: targetTemplate.hash,
          requester: alice.loginCode,
          actsOn: [{ targetClass: "stage_task", targetId: packageId }],
        },
        targetTemplate,
      );
    }

    const response = await startRequest(packageId);
    expect(response.status).toBe(409);
    await expect(response.json()).resolves.toEqual({
      error: "Multiple runs already exist for this workflow and business target; resolve them before retrying",
    });
    expect(registerCalls).toBe(0);
    const rows = await ledger!.listRuns(domain, {
      workflowId,
      targetClass: "stage_task",
      targetId: packageId,
    });
    expect(rows).toHaveLength(2);
  });

  it("requeues a waiting Run after an earlier background pass has finished", async () => {
    const runId = await ledger!.createRun(
      domain,
      {
        templateRef: caseTemplate.ref,
        templateHash: caseTemplate.hash,
        requester: alice.loginCode,
      },
      caseTemplate,
    );
    await ledger!.scheduleBackground(runId, "first-credential");
    const firstLease = crypto.randomUUID();
    await expect(ledger!.claimBackground(domain, firstLease)).resolves.toEqual({
      id: runId,
      credential: "first-credential",
    });
    await ledger!.setRunStatus(runId, "waiting");
    await ledger!.finishBackground(runId, firstLease);

    await ledger!.scheduleBackground(runId, "second-credential");
    const queued = await pool!.query(
      `SELECT background_state, background_credential, background_lease
         FROM "${schema}"."_workflow_run" WHERE id = $1`,
      [runId],
    );
    expect(queued.rows[0]).toEqual({
      background_state: "queued",
      background_credential: "second-credential",
      background_lease: null,
    });

    const secondLease = crypto.randomUUID();
    await expect(ledger!.claimBackground(domain, secondLease)).resolves.toEqual({
      id: runId,
      credential: "second-credential",
    });
    await ledger!.finishBackground(runId, secondLease);
  });

  it("commits Case writes before handing continuation to the background Worker", async () => {
    const runId = await ledger!.createRun(
      domain,
      {
        templateRef: caseTemplate.ref,
        templateHash: caseTemplate.hash,
        requester: alice.loginCode,
      },
      caseTemplate,
    );
    executionRunId = runId;
    blockExecution = true;
    const payload = {
      request_id: "request-1",
      opp_id: "opportunity-1",
    };

    const responsePromise = fetch(`${base}/runs/${runId}/case/submit`, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        tk: alice.credential.value,
      },
      body: JSON.stringify({ payload }),
    });
    await executeEntered.promise;
    const earlyResponse = await Promise.race([
      responsePromise,
      new Promise<null>((resolve) => setTimeout(() => resolve(null), 1000)),
    ]);
    executeRelease.resolve();
    const response = earlyResponse ?? await responsePromise;
    expect(earlyResponse).not.toBeNull();
    expect(response.status).toBe(200);
    await expect(response.json()).resolves.toMatchObject({
      runId,
      status: "open",
      payload,
    });
    expect(observedCase?.payload).toMatchObject(payload);

    await vi.waitFor(
      async () => {
        expect((await ledger!.getRun(runId))?.status).toBe("completed");
      },
      { timeout: 5000 },
    );
    const queue = await pool!.query(
      `SELECT background_state, background_credential, background_lease,
              background_lease_until
         FROM "${schema}"."_workflow_run" WHERE id = $1`,
      [runId],
    );
    expect(queue.rows[0]).toEqual({
      background_state: "finished",
      background_credential: null,
      background_lease: null,
      background_lease_until: null,
    });
    const run = (await ledger!.getRun(runId))!;
    expect(run.events.some((event) => event.kind === "case.submitted")).toBe(true);
    expect(
      run.events.some(
        (event) =>
          event.kind === "run.status"
          && (event.payload as { status?: string } | null)?.status === "completed",
      ),
    ).toBe(true);
  });
});

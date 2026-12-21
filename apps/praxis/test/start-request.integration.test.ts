import crypto from "node:crypto";
import { spawnSync } from "node:child_process";
import type { Server } from "node:http";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { createPool } from "../src/db.js";
import type { DomainLookup, DomainRuntime } from "../src/domains.js";
import { Ledger } from "../src/ledger.js";
import { createApp } from "../src/server.js";
import type { RunRecord, WorkflowDefinition } from "../src/types.js";

const url = process.env.TEST_DATABASE_URL;
const domain = `request_${crypto.randomUUID().replaceAll("-", "")}`;
const schema = `ledger_${domain}`;
const workflowId = "consultation";
const target = { targetClass: "account", targetId: "account-1" };
const pool = url ? createPool(url) : null;
const ledger = pool ? new Ledger(pool) : null;

describe.skipIf(!ledger)("request-based Run admission over HTTP and PostgreSQL", () => {
  let server: Server;
  let base: string;
  let version = 33;
  const definition: WorkflowDefinition["definition"] = {
    schema: "ontomato.workflow.v2",
    ref: `workflow:${workflowId}`,
    version: 33,
    startNode: "entry",
    transitions: [],
    nodes: [{
      kind: "task",
      id: "entry",
      name: "Read request",
      capability: "action:read-request",
      performer: "service",
      actor: null,
      invocationMode: "automatic",
      executionIdentity: "requester",
      startPolicy: "onEnter",
      completionPolicy: "singleImmediate",
      authorization: {},
      input: {},
      caseScoped: true,
    }],
  };

  beforeAll(async () => {
    const migration = spawnSync(process.execPath, ["scripts/migrate.mjs", "--domain", domain], {
      env: { ...process.env, DATABASE_URL: url!, ONTOPRAXIS_READER_ROLE: "" },
      encoding: "utf8",
    });
    if (migration.status !== 0) throw new Error(`${migration.stdout}${migration.stderr}`);
    const runtime = {
      domainId: domain,
      singleSubject: null,
      provider: {
        async whoami(presented: Array<{ kind: "token"; value: string }>) {
          const credential = presented.find(({ value }) => ["alice", "bob"].includes(value));
          return credential ? { id: credential.value, loginCode: credential.value, credential } : null;
        },
        async workflow() {
          return { id: workflowId, version, runClassName: "workflow_case", definition };
        },
        async describe(ref: string) {
          return { ref, approvalMode: "auto" as const };
        },
        async authorizeStart() {},
        async registerCaller() {},
      },
    } as unknown as DomainRuntime;
    const lookup: DomainLookup = {
      domainIds: [domain],
      defaultDomainId: domain,
      forRun: async () => domain,
      forStep: async () => domain,
      get: () => runtime,
      resolve: async () => runtime,
    };
    server = createApp(ledger!, lookup).listen(0, "127.0.0.1");
    await new Promise<void>((resolve) => server.once("listening", resolve));
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("Missing server address");
    base = `http://127.0.0.1:${address.port}`;
  });

  afterAll(async () => {
    if (server) {
      await new Promise<void>((resolve) => {
        server.close(() => resolve());
        server.closeAllConnections();
      });
    }
    await pool!.query("DELETE FROM control.step_index WHERE domain_id = $1", [domain]);
    await pool!.query("DELETE FROM control.run_index WHERE domain_id = $1", [domain]);
    await pool!.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
    await pool!.query("DELETE FROM control.schema_migration WHERE schema_name = $1", [schema]);
    await pool!.query("DELETE FROM control.ledger_domain WHERE domain_id = $1", [domain]);
    await pool!.end();
  });

  async function start(requestId: string, options: { legacy?: boolean; requester?: string; targetId?: string } = {}) {
    const requester = options.requester ?? "alice";
    const response = await fetch(`${base}/runs`, {
      method: "POST",
      headers: { tk: requester, "content-type": "application/json" },
      body: JSON.stringify({
        workflowId, requester, auto: false,
        actsOn: [{ ...target, targetId: options.targetId ?? target.targetId }],
        inputs: { entry: { request_id: requestId } },
        ...(options.legacy ? {} : { requestId }),
      }),
      signal: AbortSignal.timeout(4_000),
    });
    return { status: response.status, run: await response.json() as RunRecord };
  }

  it("preserves a failed legacy Run, admits distinct requests, and reuses the exact request on retry", async () => {
    const legacy = await start("old-request", { legacy: true });
    expect(legacy.status, JSON.stringify(legacy.run)).toBe(201);
    // A prior client wrote the new request number into the wrong Case. It is not a start identity.
    await ledger!.writeCase(legacy.run.id, "alice", { request_id: "new-request" }, "submit");
    await ledger!.failRun(legacy.run.id, "Previous attempt failed");
    const oldCase = await ledger!.getCase(legacy.run.id);
    const before = await ledger!.getRun(legacy.run.id);
    version = 34;

    // Losing the first HTTP response and retrying cannot make a second Run for this request.
    const pair = await Promise.all([start("new-request"), start("new-request")]);
    expect(pair.map(({ status }) => status).sort()).toEqual([200, 201]);
    expect(pair[0]!.run.id).toBe(pair[1]!.run.id);
    expect(pair[0]!.run.templateVersion).toBe(34);
    expect(pair[0]!.run.id).not.toBe(legacy.run.id);
    expect((await ledger!.getCase(pair[0]!.run.id))?.payload).toEqual({});

    const distinct = await start("another-request");
    expect(distinct.status).toBe(201);
    expect(distinct.run.id).not.toBe(pair[0]!.run.id);
    expect(distinct.run.templateVersion).toBe(34);
    const differentTarget = await start("new-request", { targetId: "account-2" });
    expect(differentTarget.status).toBe(201);
    expect(differentTarget.run.id).not.toBe(pair[0]!.run.id);
    expect((await start("new-request", { requester: "bob" })).status).toBe(409);

    const retryOld = await start("old-request");
    expect(retryOld.status).toBe(200);
    expect(retryOld.run).toMatchObject({ id: legacy.run.id, status: "failed", templateVersion: 33 });
    expect(await ledger!.getCase(legacy.run.id)).toEqual(oldCase);
    expect(await ledger!.getRun(legacy.run.id)).toEqual(before);
    const runs = await ledger!.listRuns(domain, { workflowId, ...target });
    expect(new Set(runs.map(({ id }) => id))).toEqual(
      new Set([legacy.run.id, pair[0]!.run.id, distinct.run.id]),
    );
  });
});

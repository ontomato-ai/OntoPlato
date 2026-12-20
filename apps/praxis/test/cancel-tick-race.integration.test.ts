import "dotenv/config";
import crypto from "node:crypto";
import { spawnSync } from "node:child_process";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { createPool } from "../src/db.js";
import { Engine } from "../src/engine.js";
import { Ledger } from "../src/ledger.js";
import type { OntomatoProvider } from "../src/provider.js";
import { terminateWorkflowActiveRuns } from "../src/run-termination.js";
import type { RunTemplate, WorkflowStepExecution } from "../src/types.js";
import type { WorkflowModel } from "../src/workflow-model.js";

const url = process.env.TEST_DATABASE_URL;
const domain = `cancel_race_${crypto.randomUUID().replaceAll("-", "")}`;
const schema = `ledger_${domain}`;
const pool = url ? createPool(url) : null;
const ledger = pool ? new Ledger(pool) : null;
const workflowId = "cancel-tick-race";

const alice = {
  principal: "alice",
  credential: { kind: "token" as const, value: "alice-token" },
};

let entered: (() => void) | null = null;
let release: Promise<void> | null = null;

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

const template: RunTemplate = {
  ref: `workflow:${workflowId}`,
  hash: "sha256:cancel-tick-race",
  version: 1,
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
  model: {
    schema: "ontomato.workflow.v2",
    ref: `workflow:${workflowId}`,
    version: 1,
    startNode: "service-step",
    transitions: [],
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
  } satisfies WorkflowModel,
};

const provider = {
  async execute(
    _ref: string,
    _input: Record<string, unknown>,
    _actor: string,
    _execution?: WorkflowStepExecution,
  ) {
    if (entered && release) {
      entered();
      await release;
    }
    return { ok: true };
  },
  async closeRegistration() {},
  async runCredential() {
    return alice;
  },
  async workflowExecutionCredential(): Promise<typeof alice> {
    throw new Error("No workflow execution credential configured for this test");
  },
} as unknown as OntomatoProvider;

const engine = ledger ? new Engine(ledger, provider) : null;
const runtime = { domainId: domain, provider };

describe.skipIf(!pool || !ledger || !engine)(
  "workflow cancellation and tick serialization over PostgreSQL",
  () => {
    beforeAll(() => {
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
    });

    beforeEach(() => {
      entered = null;
      release = null;
    });

    afterAll(async () => {
      await pool!.query("DELETE FROM control.step_index WHERE domain_id = $1", [domain]);
      await pool!.query("DELETE FROM control.run_index WHERE domain_id = $1", [domain]);
      await pool!.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
      await pool!.query("DELETE FROM control.schema_migration WHERE schema_name = $1", [schema]);
      await pool!.query("DELETE FROM control.ledger_domain WHERE domain_id = $1", [domain]);
      await pool!.end();
    });

    async function createRun(): Promise<string> {
      return await ledger!.createRun(
        domain,
        {
          templateRef: template.ref,
          templateHash: template.hash,
          requester: "alice",
        },
        template,
      );
    }

    async function waitForAdvisoryWaiter(runId: string): Promise<void> {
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
          [runId],
        );
        if (result.rows[0]?.waiting) return;
        await new Promise((resolve) => setTimeout(resolve, 10));
      }
      throw new Error(`Timed out waiting for cancellation lock on ${runId}`);
    }

    it("waits for an in-flight tick and leaves one consistent terminal outcome", async () => {
      const runId = await createRun();
      const started = deferred();
      const finished = deferred();
      entered = started.resolve;
      release = finished.promise;

      const tick = engine!.tick(runId, alice);
      await started.promise;

      const cancellation = terminateWorkflowActiveRuns(ledger!, runtime, workflowId, {
        cause: "deactivated",
        locale: "en-US",
      });
      await waitForAdvisoryWaiter(runId);
      expect((await ledger!.getRun(runId))?.status).toBe("running");

      finished.resolve();
      const [ticked, terminated] = await Promise.all([tick, cancellation]);
      expect(ticked.status).toBe("completed");
      expect(terminated.terminatedCount).toBe(0);

      const final = (await ledger!.getRun(runId))!;
      expect(final.status).toBe("completed");
      expect(final.nodes[0]?.status).toBe("completed");
      expect(final.workItems[0]?.status).toBe("completed");
      expect(final.events.filter((event) => event.kind === "run.cancelled")).toHaveLength(0);
    });

    it.each(["completed", "failed", "cancelled"] as const)(
      "does not overwrite a terminal %s run or append late run events",
      async (terminal) => {
        const runId = await createRun();
        if (terminal === "cancelled") await ledger!.cancelRun(runId, "cancelled first");
        else await ledger!.setRunStatus(runId, terminal);
        const before = (await ledger!.getRun(runId))!;

        await ledger!.setRunStatus(runId, terminal === "failed" ? "completed" : "failed");
        await ledger!.failRun(runId, "late failure");
        await ledger!.cancelRun(runId, "late cancellation");

        const after = (await ledger!.getRun(runId))!;
        expect(after.status).toBe(terminal);
        expect(after.error).toBe(before.error);
        expect(after.events).toHaveLength(before.events.length);
      },
    );
  },
);

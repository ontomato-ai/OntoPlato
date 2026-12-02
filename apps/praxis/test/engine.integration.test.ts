import "dotenv/config";
import { spawnSync } from "node:child_process";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { assertEligible, type RoleDirectory } from "../src/assignment.js";
import { loadConfig } from "../src/config.js";
import { createPool } from "../src/db.js";
import { createDomainAdminRouter } from "../src/domain-admin.js";
import { DomainProvisioner } from "../src/domain-provisioner.js";
import { PraxisDomainStore } from "../src/domain-store.js";
import { PraxisDomains } from "../src/domains.js";
import { Engine } from "../src/engine.js";
import { Ledger } from "../src/ledger.js";
import { createApp } from "../src/server.js";
import type { RunTemplate } from "../src/types.js";

// Tests must never truncate the development ledger.
const url = process.env.TEST_DATABASE_URL ?? process.env.DATABASE_URL;
const domain = process.env.TEST_DOMAIN_ID ?? "test-domain";
const schema = `ledger_${domain.replace(/[^A-Za-z0-9_]/g, "_")}`;
const secondDomain = "test-domain-b";
const secondSchema = `ledger_${secondDomain.replace(/[^A-Za-z0-9_]/g, "_")}`;
const dynamicDomain = "test-dynamic-domain";
const dynamicSchema = `ledger_${dynamicDomain.replace(/[^A-Za-z0-9_]/g, "_")}`;
const pool = url ? createPool(url) : null;
const ledger = pool ? new Ledger(pool) : null;
const executed: Array<{ ref: string; input: Record<string, unknown>; as: string }> = [];
const engine = ledger
  ? new Engine(ledger, {
      async execute(ref, input, as) {
        executed.push({ ref, input, as });
        return { ok: true, ref };
      },
    })
  : null;

const template: RunTemplate = {
  version: 1,
  ref: "workflow:test",
  hash: "sha256:test",
  schemaRef: "schema:1",
  steps: [
    {
      id: "s1",
      ordinal: 1,
      decider: "fixed",
      capability: "action:a1",
      executor: "requester",
      dependsOn: [],
      input: { title: "x" },
    },
    {
      id: "s2",
      ordinal: 2,
      decider: "human",
      capability: "action:a2",
      assignee: "role:DEPT_LEADER",
      dependsOn: ["s1"],
    },
    {
      id: "s3",
      ordinal: 3,
      decider: "fixed",
      capability: "action:a3",
      dependsOn: ["s2"],
    },
  ],
};

const aliceCred = { principal: "alice", credential: { kind: "token" as const, value: "tk-alice" } };
const bobCred = { principal: "bob", credential: { kind: "token" as const, value: "tk-bob" } };

describe.skipIf(!pool || !ledger || !engine)("ledger + engine", () => {
  beforeAll(() => {
    for (const target of [domain, secondDomain]) {
      const migration = spawnSync(
        process.execPath,
        ["scripts/migrate.mjs", "--domain", target],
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
        throw new Error(
          `Could not migrate ${target}:\n${migration.stdout ?? ""}${migration.stderr ?? ""}`,
        );
      }
    }
  });

  beforeEach(async () => {
    executed.length = 0;
    // The base table, not the read-only view.
    await pool!.query(`TRUNCATE "${schema}"."_workflow_run" CASCADE`);
    await pool!.query(`TRUNCATE "${secondSchema}"."_workflow_run" CASCADE`);
    await pool!.query("DELETE FROM control.step_index");
    await pool!.query("DELETE FROM control.run_index");
  });

  afterAll(async () => {
    await pool!.end();
  });

  it("runs fixed steps, waits for a human, then completes", async () => {
    const runId = await ledger!.createRun(
      domain,
      {
        templateRef: template.ref,
        templateHash: template.hash,
        schemaRef: "schema:1",
        requester: "alice",
        actsOn: [{ targetClass: "leave_request", targetId: "lr-1" }],
      },
      template,
    );

    let run = await engine!.tick(runId, aliceCred);
    expect(run.status).toBe("waiting");
    expect(run.steps.map((step) => step.status)).toEqual(["done", "waiting", "blocked"]);
    expect(executed.map((call) => call.ref)).toEqual(["action:a1"]);
    expect(executed[0]?.as).toBe("alice");
    expect(run.startedAt).not.toBeNull();

    const waiting = run.steps.find((step) => step.decider === "human")!;
    await ledger!.decide(waiting.id, "bob", "approve", "ok");
    run = await engine!.tick(runId, bobCred);

    // s3 is a fixed step owned by requester alice; Bob's approval executes s2 and pauses s3 for alice.
    expect(run.status).toBe("waiting");
    expect(run.steps.map((step) => step.status)).toEqual(["done", "done", "waiting"]);
    expect(run.steps[2]?.assignedTo).toBe("alice");
    expect(executed.map((call) => call.ref)).toEqual(["action:a1", "action:a2"]);
    expect(executed[1]?.input).toMatchObject({ decision: "approved", comment: "ok" });
    expect(executed[1]?.as).toBe("bob");
    expect(run.events.filter((event) => event.kind === "step.approved")).toHaveLength(1);

    // Alice resumes with her own credential and s3 completes.
    run = await engine!.tick(runId, aliceCred);
    expect(run.status).toBe("completed");
    expect(run.steps.map((step) => step.status)).toEqual(["done", "done", "done"]);
    expect(executed.map((call) => call.ref)).toEqual(["action:a1", "action:a2", "action:a3"]);
    expect(executed[2]?.as).toBe("alice");
    expect(run.endedAt).not.toBeNull();
  });

  it("stores actsOn as a reference property", async () => {
    const runId = await ledger!.createRun(
      domain,
      {
        templateRef: template.ref,
        templateHash: template.hash,
        requester: "alice",
        actsOn: [
          { targetClass: "leave_request", targetId: "lr-1" },
          { targetClass: "employee", targetId: "e-1" },
        ],
      },
      template,
    );
    const run = await ledger!.getRun(runId);
    expect(run?.actsOn).toEqual([
      { targetClass: "leave_request", targetId: "lr-1" },
      { targetClass: "employee", targetId: "e-1" },
    ]);

    const found = await ledger!.listRuns(domain, { targetClass: "leave_request", targetId: "lr-1" });
    expect(found.map((item) => item.id)).toContain(runId);
  });

  it("creates a Case when a non-temporary workflow contains case-scoped steps", async () => {
    const runId = await ledger!.createRun(
      domain,
      {
        templateRef: template.ref,
        templateHash: template.hash,
        requester: "alice",
        actsOn: [{ targetClass: "leave_request", targetId: "lr-1" }],
      },
      {
        ...template,
        steps: template.steps.map((step) =>
          step.id === "s2" ? { ...step, caseScoped: true } : step,
        ),
      },
    );

    const found = await ledger!.getCase(runId);
    expect(found).toMatchObject({
      runId,
      requester: "alice",
      status: "open",
    });
  });

  it("lets an eligible role-pool member decide a case-scoped human step", async () => {
    const caseTemplate: RunTemplate = {
      ...template,
      steps: template.steps.map((step) =>
        step.id === "s2" ? { ...step, caseScoped: true } : step,
      ),
    };
    const runId = await ledger!.createRun(
      domain,
      {
        templateRef: caseTemplate.ref,
        templateHash: caseTemplate.hash,
        requester: "alice",
        actsOn: [{ targetClass: "leave_request", targetId: "lr-1" }],
      },
      caseTemplate,
    );

    let run = await engine!.tick(runId, aliceCred);
    const waiting = run.steps.find((step) => step.decider === "human")!;
    expect(waiting.assignedTo).toBeNull();
    await ledger!.decide(waiting.id, "bob", "approve", "ok");

    run = await engine!.tick(runId, bobCred);
    expect(run.status).toBe("waiting");
    run = await engine!.tick(runId, aliceCred);
    expect(run.status).toBe("completed");
    expect(executed.find((call) => call.ref === "action:a2")?.as).toBe("bob");
  });

  it("binds an unbound Run from the target returned by a creating Action", async () => {
    const creatingEngine = new Engine(ledger!, {
      async execute() {
        return {
          targetClass: "tech_gwdj_apply",
          run_id: "tga-created",
        };
      },
    });
    const runId = await ledger!.createRun(
      domain,
      {
        templateRef: template.ref,
        templateHash: template.hash,
        requester: "alice",
      },
      template,
    );

    const run = await creatingEngine.tick(runId, aliceCred);
    expect(run.actsOn).toEqual([
      { targetClass: "tech_gwdj_apply", targetId: "tga-created" },
    ]);
  });

  it("enforces trigger idempotency in the ledger, not in the application", async () => {
    const base = {
      templateRef: template.ref,
      templateHash: template.hash,
      requester: "alice",
      triggerRef: "trigger:t1",
      triggerKey: "trigger:t1:lr-1",
    };
    await ledger!.createRun(domain, base, template);
    await expect(ledger!.createRun(domain, base, template)).rejects.toThrow(
      /duplicate key|unique/i,
    );
  });

  it("records a rejection as a failed step and run", async () => {
    const runId = await ledger!.createRun(
      domain,
      { templateRef: template.ref, templateHash: template.hash, requester: "alice" },
      template,
    );
    let run = await engine!.tick(runId, aliceCred);
    const waiting = run.steps.find((step) => step.decider === "human")!;
    await ledger!.decide(waiting.id, "bob", "reject", "not allowed");
    run = await engine!.tick(runId, bobCred);

    expect(run.status).toBe("failed");
    expect(run.error).toMatch(/Rejected by bob/);
    expect(run.steps.find((step) => step.stepRef === "s2")?.status).toBe("failed");
    // The rejection is still written to the business object through the approve action.
    expect(executed.map((call) => call.ref)).toEqual(["action:a1", "action:a2"]);
    expect(executed[1]?.input).toMatchObject({ decision: "rejected" });
    expect(executed[1]?.as).toBe("bob");
  });

  it("keeps domains isolated in their own schema", async () => {
    const runId = await ledger!.createRun(
      domain,
      { templateRef: template.ref, templateHash: template.hash, requester: "alice" },
      template,
    );
    // A run from another domain is not visible through this domain's list.
    const other = await ledger!.listRuns("some-other-domain", {}).catch(() => []);
    expect(other.map((item) => item.id)).not.toContain(runId);
  });

  it("serves two domain ledgers from one process without leaking across a request", async () => {
    const runA = await ledger!.createRun(
      domain,
      { templateRef: "workflow:a", templateHash: "sha256:a", requester: "alice" },
      template,
    );
    const runB = await ledger!.createRun(
      secondDomain,
      { templateRef: "workflow:b", templateHash: "sha256:b", requester: "bob" },
      template,
    );
    const config = loadConfig({
      DATABASE_URL: url!,
    });
    const domains = new PraxisDomains(ledger!, config, {
      initial: [
        {
          domainId: domain,
          singleSubject: null,
          readerRole: null,
          readerPassword: null,
        },
        {
          domainId: secondDomain,
          singleSubject: null,
          readerRole: null,
          readerPassword: null,
        },
      ],
    });
    const server = createApp(ledger!, domains, { requireCredential: false }).listen(
      0,
      "127.0.0.1",
    );
    await new Promise<void>((resolve) => server.once("listening", resolve));
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("server did not listen");
    const base = `http://127.0.0.1:${address.port}`;
    try {
      const list = async (domainId: string) => {
        const response = await fetch(`${base}/runs`, {
          headers: { "x-ontomato-domain-id": domainId },
        });
        expect(response.status).toBe(200);
        return (await response.json()) as Array<{ id: string }>;
      };

      await expect(list(domain)).resolves.toEqual([
        expect.objectContaining({ id: runA }),
      ]);
      await expect(list(secondDomain)).resolves.toEqual([
        expect.objectContaining({ id: runB }),
      ]);

      const crossDomain = await fetch(`${base}/runs/${runB}`, {
        headers: { "x-ontomato-domain-id": domain },
      });
      expect(crossDomain.status).toBe(403);

      const indexed = await fetch(`${base}/runs/${runB}`);
      expect(indexed.status).toBe(200);
      await expect(indexed.json()).resolves.toMatchObject({
        id: runB,
        requester: "bob",
      });
    } finally {
      await new Promise<void>((resolve, reject) =>
        server.close((error) => (error ? reject(error) : resolve())),
      );
    }
  });

  it("provisions and unregisters a domain through the live admin API", async () => {
    const secretKey = "0123456789abcdef";
    const store = new PraxisDomainStore(pool!, secretKey);
    const provisioner = new DomainProvisioner(pool!, store);
    const domains = new PraxisDomains(ledger!, loadConfig({ DATABASE_URL: url! }), {
      store,
    });
    await domains.initialize();
    const app = createApp(ledger!, domains, { requireCredential: false });
    app.use(
      "/internal/domains",
      createDomainAdminRouter({
        adminToken: "admin-token",
        store,
        provisioner,
        domains,
      }),
    );
    const server = app.listen(0, "127.0.0.1");
    await new Promise<void>((resolve) => server.once("listening", resolve));
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("server did not listen");
    const base = `http://127.0.0.1:${address.port}`;
    try {
      const provisioned = await fetch(`${base}/internal/domains/${dynamicDomain}`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          "x-ontopraxis-admin-token": "admin-token",
        },
        body: JSON.stringify({}),
      });
      expect(provisioned.status).toBe(200);
      await expect(provisioned.json()).resolves.toMatchObject({
        domainId: dynamicDomain,
        status: "active",
        schemaName: "ledger_test_dynamic_domain",
        readerRole: "ontopraxis_reader_test_dynamic_domain",
      });

      await pool!.query(`TRUNCATE "${dynamicSchema}"."_workflow_run" CASCADE`);
      const runId = await ledger!.createRun(
        dynamicDomain,
        {
          templateRef: "workflow:dynamic",
          templateHash: "sha256:dynamic",
          requester: "dynamic-user",
        },
        template,
      );
      const listed = await fetch(`${base}/runs`, {
        headers: { "x-ontomato-domain-id": dynamicDomain },
      });
      expect(listed.status).toBe(200);
      await expect(listed.json()).resolves.toEqual([
        expect.objectContaining({ id: runId }),
      ]);

      const deleted = await fetch(`${base}/internal/domains/${dynamicDomain}`, {
        method: "DELETE",
        headers: { "x-ontopraxis-admin-token": "admin-token" },
      });
      expect(deleted.status).toBe(200);
      await expect(deleted.json()).resolves.toMatchObject({
        domainId: dynamicDomain,
        status: "deleted",
        schemaName: dynamicSchema,
        readerRole: "ontopraxis_reader_test_dynamic_domain",
      });
      const health = await fetch(`${base}/health`);
      await expect(health.json()).resolves.toMatchObject({
        domains: expect.not.arrayContaining([dynamicDomain]),
      });

      // Verify schema, control rows, and dedicated reader role are physically removed.
      const schemaCount = await pool!.query(
        "SELECT 1 FROM information_schema.schemata WHERE schema_name = $1",
        [dynamicSchema],
      );
      expect(schemaCount.rowCount).toBe(0);
      const roleCount = await pool!.query(
        "SELECT 1 FROM pg_roles WHERE rolname = $1",
        ["ontopraxis_reader_test_dynamic_domain"],
      );
      expect(roleCount.rowCount).toBe(0);
      const praxisRowCount = await pool!.query(
        "SELECT 1 FROM control.praxis_domain WHERE domain_id = $1",
        [dynamicDomain],
      );
      expect(praxisRowCount.rowCount).toBe(0);
      const ledgerRowCount = await pool!.query(
        "SELECT 1 FROM control.ledger_domain WHERE domain_id = $1",
        [dynamicDomain],
      );
      expect(ledgerRowCount.rowCount).toBe(0);
      const migrationRowCount = await pool!.query(
        "SELECT 1 FROM control.schema_migration WHERE schema_name = $1",
        [dynamicSchema],
      );
      expect(migrationRowCount.rowCount).toBe(0);
      const runIndexCount = await pool!.query(
        "SELECT 1 FROM control.run_index WHERE domain_id = $1",
        [dynamicDomain],
      );
      expect(runIndexCount.rowCount).toBe(0);
      const stepIndexCount = await pool!.query(
        "SELECT 1 FROM control.step_index WHERE domain_id = $1",
        [dynamicDomain],
      );
      expect(stepIndexCount.rowCount).toBe(0);

      // Repeating DELETE on an already deleted domain is idempotent.
      const deletedAgain = await fetch(`${base}/internal/domains/${dynamicDomain}`, {
        method: "DELETE",
        headers: { "x-ontopraxis-admin-token": "admin-token" },
      });
      expect(deletedAgain.status).toBe(200);

      // Existing sibling test domains remain intact.
      const siblingSchemas = await pool!.query(
        "SELECT schema_name FROM information_schema.schemata WHERE schema_name = ANY($1::text[]) ORDER BY schema_name",
        [[schema, secondSchema]],
      );
      expect(siblingSchemas.rows.map((row) => row.schema_name)).toEqual(
        [schema, secondSchema].sort(),
      );
    } finally {
      await new Promise<void>((resolve, reject) =>
        server.close((error) => (error ? reject(error) : resolve())),
      );
    }
  });

  it("stores the pinned principal apart from the declared assignee", async () => {
    const pinned: RunTemplate = {
      ...template,
      steps: template.steps.map((step) =>
        step.id === "s2" ? { ...step, assignedTo: "bob" } : step,
      ),
    };
    const runId = await ledger!.createRun(
      domain,
      { templateRef: template.ref, templateHash: template.hash, requester: "alice" },
      pinned,
    );
    const run = await engine!.tick(runId, aliceCred);
    const waiting = run.steps.find((step) => step.decider === "human")!;
    // The definition still says role:DEPT_LEADER; only the pin names a person.
    expect(waiting.assignee).toBe("role:DEPT_LEADER");
    expect(waiting.assignedTo).toBe("bob");
  });

  it("refuses a decision from anyone but the pinned principal", async () => {
    const pinned: RunTemplate = {
      ...template,
      steps: template.steps.map((step) =>
        step.id === "s2" ? { ...step, assignedTo: "bob" } : step,
      ),
    };
    const runId = await ledger!.createRun(
      domain,
      { templateRef: template.ref, templateHash: template.hash, requester: "alice" },
      pinned,
    );
    const run = await engine!.tick(runId, aliceCred);
    const waiting = run.steps.find((step) => step.decider === "human")!;

    // Carol holds DEPT_LEADER too, so she would pass a role check — the pin is what stops her.
    const directory: RoleDirectory = {
      subjects: [
        { id: "u-b", loginCode: "bob", displayName: "Bob", roleIds: ["r-leader"] },
        { id: "u-c", loginCode: "carol", displayName: "Carol", roleIds: ["r-leader"] },
      ],
      roleIdsByCode: new Map([["DEPT_LEADER", new Set(["r-leader"])]]),
      singleSubject: null,
    };
    const verifyAs = (decider: string) => (subject: {
      stepRef: string;
      assignee: string | null;
      assignedTo: string | null;
      requester: string;
    }) => {
      const check = assertEligible(subject, decider, { requester: subject.requester, directory });
      return { ok: check.ok, reason: check.reason, mode: check.mode };
    };

    await expect(
      ledger!.decide(waiting.id, "carol", "approve", null, verifyAs("carol")),
    ).rejects.toThrow(/Not eligible to decide: Step s2 is assigned to bob/);

    // The refusal must not leave a decision row behind or unblock the step, but it must be
    // findable afterwards: an attempt by the wrong person is what an auditor asks about.
    const after = await ledger!.getRun(runId);
    expect(after?.steps.find((step) => step.stepRef === "s2")?.status).toBe("waiting");
    expect(after?.steps.find((step) => step.stepRef === "s2")?.decision).toBeNull();
    const refusals = (after?.events ?? []).filter((event) => event.kind === "step.refused");
    expect(refusals).toHaveLength(1);
    expect(refusals[0]?.payload).toMatchObject({
      decider: "carol",
      reason: "Step s2 is assigned to bob",
      mode: "assigned",
    });

    await ledger!.decide(waiting.id, "bob", "approve", null, verifyAs("bob"));
    await engine!.tick(runId, bobCred);
    const final = await engine!.tick(runId, aliceCred);
    expect(final.status).toBe("completed");
    // The refused attempt is still in the record next to the real decision.
    expect(final.events.some((event) => event.kind === "step.refused")).toBe(true);
    expect(final.events.some((event) => event.kind === "step.approved")).toBe(true);
  });

  it("pins and clears an assignment, recording both", async () => {
    const runId = await ledger!.createRun(
      domain,
      { templateRef: template.ref, templateHash: template.hash, requester: "alice" },
      template,
    );
    let run = await engine!.tick(runId, aliceCred);
    const waiting = run.steps.find((step) => step.decider === "human")!;
    expect(waiting.assignedTo).toBeNull();

    await ledger!.assignStep(waiting.id, "dept_leader2", "supervisor");
    run = (await ledger!.getRun(runId))!;
    expect(run.steps.find((step) => step.stepRef === "s2")?.assignedTo).toBe("dept_leader2");

    // Clearing returns the step to its declared pool rather than freezing the last pick.
    await ledger!.assignStep(waiting.id, null, "supervisor");
    run = (await ledger!.getRun(runId))!;
    expect(run.steps.find((step) => step.stepRef === "s2")?.assignedTo).toBeNull();

    const assignments = run.events.filter((event) => event.kind === "step.assigned");
    expect(assignments).toHaveLength(2);
    expect(assignments[1]?.payload).toMatchObject({ principal: null, assignedBy: "supervisor" });
  });

  it("cannot reassign a step that already executed", async () => {
    const runId = await ledger!.createRun(
      domain,
      { templateRef: template.ref, templateHash: template.hash, requester: "alice" },
      template,
    );
    const run = await engine!.tick(runId, aliceCred);
    const done = run.steps.find((step) => step.stepRef === "s1")!;
    await expect(ledger!.assignStep(done.id, "bob", "supervisor")).rejects.toThrow(
      /no longer waiting/,
    );
  });

  it("exposes one step with its run's requester", async () => {
    const runId = await ledger!.createRun(
      domain,
      { templateRef: template.ref, templateHash: template.hash, requester: "alice" },
      template,
    );
    const run = await engine!.tick(runId, aliceCred);
    const waiting = run.steps.find((step) => step.decider === "human")!;
    const step = await ledger!.getStep(waiting.id);
    expect(step).toMatchObject({
      stepRef: "s2",
      assignee: "role:DEPT_LEADER",
      assignedTo: null,
      runRequester: "alice",
    });
    expect(await ledger!.getStep("00000000-0000-0000-0000-000000000000")).toBeNull();
  });

  it("resolves a rule actor before waiting and records the policy event", async () => {
    const ruleTemplate: RunTemplate = {
      ...template,
      steps: template.steps.map((step) =>
        step.id === "s2"
          ? {
              ...step,
              actorPolicy: {
                mode: "rule",
                metricViewId: "metric-1",
                metricRevision: "rev-1",
                principalField: "actor",
              },
              invocationMode: "manual",
            }
          : step,
      ),
    };
    const ruleEngine = new Engine(ledger!, {
      async execute(ref, input, as) {
        executed.push({ ref, input, as });
        return { ok: true, ref };
      },
      async resolveRuleActor() {
        return { principal: "bob", reason: "rule selected bob" };
      },
    });
    const runId = await ledger!.createRun(
      domain,
      { templateRef: template.ref, templateHash: template.hash, requester: "alice" },
      ruleTemplate,
    );
    const run = await ruleEngine.tick(runId, aliceCred);
    expect(run.status).toBe("waiting");
    expect(run.steps.find((step) => step.stepRef === "s2")?.assignedTo).toBe("bob");
    expect(run.events).toContainEqual(
      expect.objectContaining({
        kind: "step.assigned",
        payload: { principal: "bob", assignedBy: "policy:rule:metric-1" },
      }),
    );
  });

  it("fails explicitly when automatic invocation is reserved but not implemented", async () => {
    const automaticTemplate: RunTemplate = {
      ...template,
      steps: template.steps.map((step) =>
        step.id === "s2" ? { ...step, invocationMode: "automatic" } : step,
      ),
    };
    const runId = await ledger!.createRun(
      domain,
      { templateRef: template.ref, templateHash: template.hash, requester: "alice" },
      automaticTemplate,
    );
    const run = await engine!.tick(runId, aliceCred);
    expect(run.status).toBe("failed");
    expect(run.steps.find((step) => step.stepRef === "s2")?.error).toMatch(
      /Automatic actor invocation is not implemented/,
    );
  });

  it("queues Agent actor selection and leaves the step in routing", async () => {
    const agentTemplate: RunTemplate = {
      ...template,
      steps: template.steps.map((step) =>
        step.id === "s2"
          ? {
              ...step,
              actorPolicy: {
                mode: "agent",
                agentId: "agent-1",
                executionPrincipalId: "u-admin",
                instruction: "choose the leader",
              },
              invocationMode: "manual",
            }
          : step,
      ),
    };
    const runId = await ledger!.createRun(
      domain,
      { templateRef: template.ref, templateHash: template.hash, requester: "alice" },
      agentTemplate,
    );
    const run = await engine!.tick(runId, aliceCred);
    expect(run.status).toBe("routing");
    expect(run.steps.find((step) => step.stepRef === "s2")?.status).toBe("routing");
    const request = await ledger!.claimAgentAssignment(domain);
    expect(request).toMatchObject({
      runId,
      stepId: run.steps.find((step) => step.stepRef === "s2")?.id,
      policy: {
        mode: "agent",
        agentId: "agent-1",
      },
    });
    await ledger!.failAgentAssignment(domain, request!.id, "test cleanup");
  });
});

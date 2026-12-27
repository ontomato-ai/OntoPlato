import { beforeAll, afterAll, expect, it } from "vitest";
import { once } from "node:events";
import pg from "pg";
import { migrate, runtimePool, domainNames } from "../src/database.js";
import { execute } from "../src/engine.js";
import { read, catalogue } from "../src/read.js";
import { Worker, type AgentAdapter, type Job } from "../src/worker.js";
import { http } from "../src/http.js";

const domain = "check_" + crypto.randomUUID().replaceAll("-", "").slice(0, 16);
const admin = new pg.Pool();
let pool: pg.Pool;
beforeAll(async () => {
  await migrate(domain, admin);
  await migrate(domain, admin);
  pool = runtimePool(domain);
});
afterAll(async () => {
  await pool?.end();
  const { schema, runtime, reader } = domainNames(domain);
  await admin.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
  await admin.query(`DROP ROLE IF EXISTS "${runtime}", "${reader}"`);
  await admin.end();
});

const owner = "owner";

it("edits one draft dependency, withdraws work and issues a fresh authorized round", async () => {
  const s = session();
  await s.create();
  const draft = await s.send("pm", "SavePlanDraft", { plan: { tasks: [A, { ...B, inputs: [] }] } });
  const edit = {
    draftId: draft.draftId,
    draftRevision: draft.draftRevision,
    edit: { kind: "setInput", key: "B", input: inputs[0] },
  };
  const saved = await s.send("pm", "SavePlanDraft", edit);
  await expect(s.send("pm", "SavePlanDraft", edit)).rejects.toMatchObject({ code: "STALE_DRAFT" });
  const candidate = await s.send("pm", "ProposePlan", {
    draftId: saved.draftId,
    draftRevision: saved.draftRevision,
  });
  await s.send(owner, "ApprovePlan", { planId: candidate.planId, contentDigest: candidate.contentDigest });
  expect(await s.assignments("bea")).toHaveLength(0);
  const original = await s.start("alex");
  const withdrawn = await s.send("pm", "WithdrawAssignment", { ...original, reason: "Unavailable" });
  await s.send(owner, "PauseProject", { reason: "Re-evaluating resources" });
  await s.send(owner, "ResumeProject", {});
  expect(await s.assignments("alex")).toHaveLength(0);
  await s.send("pm", "DelegateWork", { workId: withdrawn.workId, actor: "chris", reason: "Cover" });
  const [reassigned] = await s.assignments("chris");
  expect(reassigned.round).toBe(original.round + 1);
  await expect(s.submit("alex", original, "stale")).rejects.toMatchObject({ code: "STALE_ASSIGNMENT" });
});

it("fences expired workers and recovers a remote submission with its original operation key", async () => {
  const s = session();
  await s.create();
  await s.runtime("alex", "gateway");
  await s.activate();
  const seen: string[] = [];
  const adapter: AgentAdapter = {
    async submit(job) {
      seen.push(job.operationKey);
      if (seen.length === 1) {
        await pool.query("UPDATE outbox SET lease_until=now()-interval '1 second' WHERE execution_id=$1", [
          job.executionId,
        ]);
        return {
          state: "succeeded",
          result: { kind: "work", item: "report", contentRef: "expired-worker", digest: "old" },
        };
      }
      return { state: "running", ref: "remote-job" };
    },
    async status(ref) {
      if (ref !== "remote-job") throw new Error("Unrelated external run");
      return {
        state: "succeeded",
        result: { kind: "work", item: "report", contentRef: "recovered", digest: "new" },
      };
    },
  };
  const worker = new Worker(pool, domain, new Map([["gateway", adapter]]));
  await worker.once();
  expect(await s.rows("pm", "ReviewQueue")).toHaveLength(0);
  await worker.once();
  expect(seen).toHaveLength(2);
  expect(seen[0]).toBe(seen[1]);
  await pool.query(
    "UPDATE outbox SET next_attempt_at=now() WHERE execution_id IN (SELECT id FROM execution WHERE project_id=$1)",
    [s.id],
  );
  const replacement = new Worker(pool, domain, new Map([["gateway", adapter]]));
  await replacement.once();
  const items = await s.rows("pm", "ReviewQueue");
  expect(items.map((i) => i.content_ref)).toEqual(["recovered"]);
});

it("propagates a corrected business fact across previously accepted inputs", async () => {
  const s = session();
  await s.create();
  await s.activate({ tasks: [{ ...A, inputs: [{ slot: "permit", evidenceKey: "license" }] }, B] });
  const evidence = { sourceId: "gallery", evidenceKey: "license", occurredAt: "2026-01-02T00:00:00Z" };
  await s.send(owner, "RecordObservation", { ...evidence, sourceVersion: 1, verdict: "satisfied" });
  const d = await s.submit("alex", await s.start("alex"), "d1");
  await s.send("pm", "AcceptWork", { revisionId: d.revisionId });
  const b = await s.start("bea");
  await s.send(owner, "RecordObservation", { ...evidence, sourceVersion: 2, verdict: "unsatisfied" });
  expect(await s.assignments("bea")).toHaveLength(0);
  await expect(s.submit("bea", b, "delivery", "result")).rejects.toMatchObject({ code: "STALE_ASSIGNMENT" });
});

it("coordinates two projects with different revisions and records a partial conflict", async () => {
  const first = session();
  const second = session();
  await first.create();
  await second.create();
  const { programId } = await first.send(owner, "JoinProgram", { title: "Shared projects" });
  await second.send(owner, "JoinProgram", { title: "Shared projects", programId });
  const decision = await first.send(owner, "CoordinateProjects", {
    reason: "Venue allocation",
    items: [
      { projectId: first.id, expectedRevision: await first.revision(), instruction: "Keep slot" },
      { projectId: second.id, expectedRevision: await second.revision(), instruction: "Change slot" },
    ],
  });
  await second.activate();
  const applied = await first.send(owner, "ApplyCoordination", {
    itemId: decision.items[0].itemId,
    resolution: "Confirmed",
  });
  const conflict = await second.send(owner, "ApplyCoordination", {
    itemId: decision.items[1].itemId,
    resolution: "Replanned",
  });
  expect(applied.status).toBe("applied");
  expect(conflict.status).toBe("conflict");
  expect(await second.rows(owner, "CoordinationQueue")).toHaveLength(1);
});

it("tracks the same external reservation only once and requires explicit settlement", async () => {
  const s = session();
  await s.create();
  await s.activate({ tasks: [A] });
  const ref = await s.start("alex");
  const payload = {
    ...ref,
    source: "seats",
    resource: "bus",
    receipt: "booking-01",
    quantity: "1",
    unit: "seat",
    startsAt: "2027-01-01T08:00:00Z",
    endsAt: "2027-01-01T10:00:00Z",
  };
  const { reservationId } = await s.send(owner, "RecordReservation", payload);
  await expect(s.send(owner, "RecordReservation", payload)).rejects.toMatchObject({ code: "23505" });
  const d = await s.submit("alex", ref, "d1");
  await s.send("pm", "AcceptWork", { revisionId: d.revisionId });
  await expect(s.send(owner, "CloseProject", {})).rejects.toMatchObject({ code: "GOAL_NOT_CLOSABLE" });
  await s.send(owner, "SettleReservation", { reservationId, status: "consumed" });
  expect((await s.send(owner, "CloseProject", {})).complete).toBe(true);
});

it("separates periods and applies exact quantities, deduplication and reversals", async () => {
  const s = session();
  await s.create({ objective: "Shipment", kind: "periodic", targetQuantity: "200", unit: "pcs" });
  await s.send(owner, "DefinePeriod", {
    periodKey: "week1",
    startsAt: "2026-01-01T00:00:00Z",
    endsAt: "2026-01-08T00:00:00Z",
    evidenceKey: "receipt-week1",
  });
  const entry = { unit: "pcs", periodKey: "week1", sourceLineKey: "warehouse-a", quantity: "120" };
  const first = await s.send(owner, "RecordContribution", entry);
  await expect(s.send(owner, "RecordContribution", entry)).rejects.toMatchObject({ code: "23505" });
  await s.send(owner, "RecordContribution", { ...entry, sourceLineKey: "warehouse-b", quantity: "90" });
  const evaluate = () => s.send(owner, "EvaluateGoal", { periodKey: "week1" });
  expect((await evaluate()).verdict).toBe("unknown");
  await s.send(owner, "RecordObservation", {
    evidenceKey: "receipt-week1",
    occurredAt: "2026-01-03T00:00:00Z",
    verdict: "satisfied",
    sourceId: "warehouse",
    sourceVersion: 1,
  });
  expect((await evaluate()).verdict).toBe("satisfied");
  await s.send(owner, "RecordContribution", {
    ...entry,
    sourceLineKey: "return",
    quantity: "20",
    reversalOf: first.contributionId,
  });
  expect((await evaluate()).verdict).toBe("unsatisfied");
  await expect(s.send(owner, "EvaluateGoal", { periodKey: "week2" })).rejects.toMatchObject({
    code: "UNKNOWN_PERIOD",
  });
});

it("waits for positive evidence and withdraws active work on a corrected fact", async () => {
  const s = session();
  await s.create();
  await s.activate({ tasks: [{ ...A, inputs: [{ slot: "license", evidenceKey: "license" }] }] });
  const observe = (sourceVersion: number, verdict: string) =>
    s.send(owner, "RecordObservation", {
      sourceId: "rights",
      sourceVersion,
      evidenceKey: "license",
      occurredAt: "2026-01-01T00:00:00Z",
      verdict,
    });
  await observe(1, "unknown");
  expect(await s.assignments("alex")).toHaveLength(0);
  await observe(2, "satisfied");
  const a = await s.start("alex");
  await observe(3, "unsatisfied");
  await expect(s.submit("alex", a, "stale")).rejects.toMatchObject({ code: "STALE_ASSIGNMENT" });
});

it("races independent acceptance requests without assigning a successor twice", async () => {
  const s = session();
  await s.create();
  await s.activate();
  const d = await s.submit("alex", await s.start("alex"), "d1");
  const revision = await s.revision();
  const accept = () =>
    execute(
      pool,
      { domain, actor: "pm" },
      {
        schemaVersion: 1,
        projectId: s.id,
        commandName: "AcceptWork",
        commandId: crypto.randomUUID(),
        payload: { revisionId: d.revisionId },
        expectedRevision: revision,
      },
    );
  const outcomes = await Promise.allSettled([accept(), accept()]);
  expect(outcomes.filter((o) => o.status === "fulfilled")).toHaveLength(1);
  expect(await s.assignments("bea")).toHaveLength(1);
});
const inputs = [{ slot: "requirements", from: "A", item: "report" }];
const A = { key: "A", title: "Research", assignee: "alex", reviewer: "pm", outputs: ["report"] };
const B = { key: "B", title: "Proposal", assignee: "bea", reviewer: "review", inputs };
const C = { key: "C", title: "Technical review", assignee: "chris", reviewer: "pm", inputs };
const people = [
  { actor: "alex", role: "worker" },
  { actor: "bea", role: "worker" },
  { actor: "chris", role: "worker" },
  { actor: "pm", role: "pm" },
  { actor: "review", role: "reviewer" },
  { actor: "observer", role: "observer" },
  { actor: "coord", role: "coordinator" },
];

function session() {
  let projectId: string;
  const identity = (actor: string) => ({ domain, actor });
  async function revision() {
    return (await pool.query("SELECT rev FROM project WHERE id=$1", [projectId])).rows[0].rev as number;
  }
  async function send(actor: string, commandName: string, payload: object) {
    const expectedRevision = projectId ? await revision() : undefined;
    const result = await execute(pool, identity(actor), {
      schemaVersion: 1,
      commandName,
      commandId: crypto.randomUUID(),
      projectId,
      expectedRevision,
      payload,
    });
    projectId = result.projectId;
    return result;
  }
  async function create(goal: object = { objective: "Deliver proposal" }) {
    return send(owner, "CreateProject", {
      projectKey: crypto.randomUUID(),
      title: "Sales",
      goal,
      members: people,
    });
  }
  async function draft(plan: object) {
    const candidate = await send("pm", "SavePlanDraft", { plan });
    return send("pm", "ProposePlan", { draftId: candidate.draftId, draftRevision: candidate.draftRevision });
  }
  async function activate(plan: object = { tasks: [A, B] }) {
    const candidate = await draft(plan);
    return send(owner, "ApprovePlan", { planId: candidate.planId, contentDigest: candidate.contentDigest });
  }
  const rows = async (actor: string, reader: string) =>
    (await read(pool, identity(actor), projectId, reader)).rows;
  const assignments = (actor: string) => rows(actor, "MyAssignments");
  async function start(actor: string) {
    const a = (await assignments(actor))[0]!;
    const ref = { assignmentId: a.id, round: a.round };
    await send(actor, "StartWork", ref);
    return ref;
  }
  async function submit(actor: string, ref: object, contentRef: string, item = "report") {
    return send(actor, "SubmitDeliverable", { ...ref, item, contentRef, digest: contentRef });
  }
  const runtime = (actor: string, adapter: string) =>
    send(owner, "SetRuntimeBinding", { actor, adapter, agentRef: actor });
  return {
    create,
    send,
    draft,
    activate,
    assignments,
    start,
    submit,
    rows,
    revision,
    runtime,
    get id() {
      return projectId;
    },
  };
}

it("[standalone] runs planning, delegation, timeout, coordination, replanning and goal checks without Paperclip", async () => {
  const s = session();
  await s.create({ objective: "Signed", evidenceKey: "signature" });
  await s.activate();
  const worker = new Worker(pool, domain, new Map());
  await pool.query(
    "UPDATE timer SET due_at=now()-interval '1 minute' WHERE assignment_id IN (SELECT id FROM assignment WHERE project_id=$1)",
    [s.id],
  );
  await worker.due();
  const issue = (await s.rows(owner, "CoordinationQueue"))[0]!;
  await s.send("pm", "EscalateIssue", {
    issueId: issue.id,
    target: "coord",
    reason: "Resolve scheduling conflict",
  });
  await s.send("coord", "ResolveIssue", { issueId: issue.id, resolution: "New time" });
  const first = await s.start("alex");
  const d1 = await s.submit("alex", first, "d1");
  await s.send("pm", "RequestRework", { revisionId: d1.revisionId, reason: "missing budget" });
  expect(await s.assignments("bea")).toHaveLength(0);
  const d2 = await s.submit("alex", first, "d2");
  await s.send("pm", "AcceptWork", { revisionId: d2.revisionId });
  const oldB = await s.start("bea");
  await s.activate({
    tasks: [A, C, { ...B, inputs: [...inputs, { slot: "technical", from: "C" }] }],
    changes: [
      { key: "A", action: "inherit", reason: "unchanged" },
      { key: "B", action: "replace", reason: "review first" },
    ],
  });
  await expect(s.submit("bea", oldB, "late", "result")).rejects.toMatchObject({ code: "STALE_ASSIGNMENT" });
  expect(await s.assignments("bea")).toHaveLength(0);
  const c = await s.submit("chris", await s.start("chris"), "ok", "result");
  await s.send("pm", "AcceptWork", { revisionId: c.revisionId });
  const nextB = (await s.assignments("bea"))[0]!;
  expect(nextB.inputs).toHaveLength(2);
  expect(nextB.inputs).toContainEqual(expect.objectContaining({ revisionId: d2.revisionId }));
  const proposal = await s.submit("bea", await s.start("bea"), "file", "result");
  await s.send("review", "AcceptWork", { revisionId: proposal.revisionId });
  await expect(s.send(owner, "CloseProject", {})).rejects.toMatchObject({ code: "GOAL_NOT_CLOSABLE" });
  await s.send(owner, "RecordObservation", {
    evidenceKey: "signature",
    sourceId: "crm",
    sourceVersion: 1,
    occurredAt: new Date().toISOString(),
    verdict: "satisfied",
  });
  expect((await s.send(owner, "CloseProject", {})).verdict).toBe("satisfied");
  expect((await pool.query("SELECT id FROM execution WHERE project_id=$1", [s.id])).rowCount).toBe(0);
});

it("[switch] switches the PM runtime and resumes from persisted state without duplicating a handoff", async () => {
  const s = session();
  await s.create();
  await s.runtime("pm", "hermes");
  await s.activate();
  const a = await s.start("alex");
  const d1 = await s.submit("alex", a, "d1");
  await s.send("pm", "RequestRework", { revisionId: d1.revisionId, reason: "incomplete" });
  const d2 = await s.submit("alex", a, "d2");
  const approval = await s.send("pm", "AcceptWork", { revisionId: d2.revisionId });
  const [b] = await s.assignments("bea");
  await s.runtime("pm", "ontoplato");
  const old = (
    await pool.query("SELECT * FROM execution WHERE project_id=$1 AND context->>'revisionId'=$2", [
      s.id,
      d2.revisionId,
    ])
  ).rows[0];
  const restarted = runtimePool(domain);
  try {
    const late = {
      schemaVersion: 1,
      commandName: "ReceiveResult",
      projectId: s.id,
      payload: {
        executionId: old.id,
        result: { kind: "review", revisionId: d2.revisionId, outcome: "rework", reason: "late" },
      },
    };
    for (const disposition of ["historical", "duplicate"]) {
      const result = await execute(
        restarted,
        { actor: "worker", system: true, domain },
        { ...late, commandId: crypto.randomUUID() },
      );
      expect(result.disposition).toBe(disposition);
    }
    const after = await read(restarted, { actor: "bea", domain }, s.id, "MyAssignments");
    expect(after.activePlanId).toBeTruthy();
    expect(after.rows).toHaveLength(1);
    expect(after.rows[0].id).toBe(b.id);
    expect(after.rows[0].inputs[0].acceptanceId).toBe(approval.decisionId);
    await s.send(owner, "RequestPlan", { pm: "pm", instruction: "Re-evaluate" });
    const jobs: Job[] = [];
    const replacement: AgentAdapter = {
      async submit(job) {
        jobs.push(job);
        return { state: "succeeded", result: { kind: "plan", plan: job.context.activePlan } };
      },
      async status() {
        throw new Error("Unexpected status lookup");
      },
    };
    const worker = new Worker(restarted, domain, new Map([["ontoplato", replacement]]));
    for (let i = 0; i < 10 && (await worker.once()); i++) {
      if (jobs.length) break;
    }
    expect(jobs[0]?.context.basePlanId).toBe(after.activePlanId);
    expect(jobs[0]?.context.progress).toContainEqual(
      expect.objectContaining({
        work_key: "B",
        assignment_id: b.id,
        inputs: [expect.objectContaining({ revisionId: d2.revisionId, acceptanceId: approval.decisionId })],
      }),
    );
    expect(jobs[0]?.context.recentDecisions).toContainEqual(
      expect.objectContaining({ id: approval.decisionId }),
    );
    expect((await s.rows(owner, "PlanImpact"))[0].status).toBe("draft");
    expect((await s.assignments("bea")).map((row) => row.id)).toEqual([b.id]);
  } finally {
    await restarted.end();
  }
});

it("[mixed] orchestrates mixed adapters with a rejected draft and binds the exact approved input", async () => {
  const s = session();
  await s.create();
  const jobs: Job[] = [];
  const adapters = new Map<string, AgentAdapter>();
  for (const [actor, name] of [
    ["pm", "hermes"],
    ["alex", "ontoplato"],
    ["bea", "openclaw"],
    ["review", "paperclip"],
  ] as const) {
    await s.runtime(actor, name);
    adapters.set(name, {
      async submit(job) {
        if (job.actor !== actor) throw new Error("Wrong routing");
        jobs.push(job);
        if (job.kind === "plan")
          return {
            state: "succeeded",
            result: { kind: "plan", plan: { tasks: [{ ...A, automaticReworkLimit: 1 }, B] } },
          };
        if (job.kind === "review")
          return {
            state: "succeeded",
            result: {
              kind: "review",
              revisionId: job.context.revisionId,
              outcome: job.context.contentRef === "d1" ? "rework" : "accepted",
              reason: "reviewed",
            },
          };
        return {
          state: "succeeded",
          result: {
            kind: "work",
            item: actor === "alex" ? "report" : "result",
            contentRef: actor === "alex" ? (job.context.rework ? "d2" : "d1") : "proposal",
            digest: "file",
          },
        };
      },
      async status() {
        throw new Error("Unexpected poll");
      },
    });
  }
  const worker = new Worker(pool, domain, adapters);
  async function drain() {
    for (let i = 0; i < 30; i++) {
      if (!(await worker.once())) return;
    }
    throw new Error("Unexpected work loop");
  }
  await s.send(owner, "RequestPlan", { pm: "pm", instruction: "Build proposal" });
  await drain();
  const draft = (await s.rows(owner, "PlanImpact"))[0]!;
  const candidate = await s.send("pm", "ProposePlan", {
    draftId: draft.id,
    draftRevision: draft.draft_revision,
  });
  await s.send(owner, "ApprovePlan", { planId: candidate.planId, contentDigest: candidate.contentDigest });
  await worker.once();
  await worker.once();
  expect(jobs.some((j) => j.actor === "bea")).toBe(false);
  const [a] = await s.assignments("alex");
  expect(a.status).toBe("in_progress");
  await drain();
  const d2 = (
    await pool.query(
      `SELECT id AS "revisionId" FROM deliverable_revision WHERE assignment_id=$1 AND content_ref='d2'`,
      [a.id],
    )
  ).rows[0];
  const deliveries = jobs.filter((j) => j.actor === "bea");
  expect(deliveries).toHaveLength(1);
  expect(deliveries[0]!.context.inputs).toMatchObject([{ revisionId: d2.revisionId, contentRef: "d2" }]);
  expect(jobs.some((j) => j.actor === "review" && j.kind === "review")).toBe(true);
  expect((await s.send(owner, "CloseProject", {})).complete).toBe(true);
});

it("serializes competing approvals and replays one receipt after commit", async () => {
  const s = session();
  await s.create();
  await s.activate();
  const d = await s.submit("alex", await s.start("alex"), "report");
  const cmd = {
    schemaVersion: 1,
    projectId: s.id,
    commandName: "AcceptWork",
    commandId: crypto.randomUUID(),
    payload: { revisionId: d.revisionId },
    expectedRevision: await s.revision(),
  };
  const act = (command: object) => execute(pool, { domain, actor: "pm" }, command);
  const receipts = await Promise.all([act(cmd), act(cmd)]);
  expect(receipts[0].decisionId).toBe(receipts[1].decisionId);
  await expect(act({ ...cmd, commandId: crypto.randomUUID() })).rejects.toMatchObject({
    code: "STALE_REVISION",
  });
  await expect(act({ ...cmd, payload: { ...cmd.payload, reason: "changed" } })).rejects.toMatchObject({
    code: "COMMAND_CONFLICT",
  });
  expect(await s.assignments("bea")).toHaveLength(1);
  await s.send(owner, "RevokeDecision", { acceptanceId: receipts[0].decisionId, reason: "stale" });
  expect(await s.assignments("bea")).toHaveLength(0);
});

it("rejects cyclic plans, observer writes and access after revocation", async () => {
  const s = session();
  await s.create();
  await expect(s.draft({ tasks: [{ ...A, inputs: [{ from: "B", slot: "b" }] }, B] })).rejects.toMatchObject({
    code: "DEPENDENCY_CYCLE",
  });
  await s.activate();
  const a = await s.start("alex");
  await expect(s.submit("observer", a, "bad")).rejects.toMatchObject({ code: "FORBIDDEN" });
  const binding = (
    await pool.query("SELECT id FROM role_binding WHERE project_id=$1 AND actor_id='alex'", [s.id])
  ).rows[0];
  await s.send(owner, "RevokeRole", { bindingId: binding.id });
  await expect(s.assignments("alex")).rejects.toMatchObject({ code: "FORBIDDEN" });
});

it("publishes joinable read-only objects and protects the command API", async () => {
  const reader = new pg.Pool({
    user: domainNames(domain).reader,
    password: process.env.TAXIS_READER_PASSWORD,
  });
  try {
    const manifest = await catalogue(pool);
    for (const def of manifest.classDefs) {
      expect(def.attrs.find((a) => a.primaryKey)?.type).toBe("varchar");
      expect(def.attrs.every((a) => Boolean(a.type))).toBe(true);
    }
    for (const edge of Object.values(manifest.relationshipDefs)) {
      await reader.query(
        `SELECT 1 FROM ${edge.fromClass} f JOIN ${edge.toClass} t ON f.${edge.fromField}=t.id LIMIT 1`,
      );
    }
    await expect(reader.query("SELECT * FROM assignment")).rejects.toMatchObject({ code: "42501" });
    await expect(reader.query("DELETE FROM taxis_work_v1")).rejects.toMatchObject({ code: "42501" });
  } finally {
    await reader.end();
  }
  const key = crypto.randomUUID();
  const app = http(pool, domain, key);
  const server = app.listen(0, "127.0.0.1");
  await once(server, "listening");
  try {
    const address = server.address();
    if (!address || typeof address === "string") throw new Error("Missing listener");
    const base = "http://127.0.0.1:" + address.port + "/v1";
    const headers = {
      "x-taxis-domain": domain,
      "x-taxis-actor": owner,
      authorization: "Bearer " + key,
      "content-type": "application/json",
    };
    expect((await fetch(base + "/catalogue")).status).toBe(401);
    expect(
      (await fetch(base + "/catalogue", { headers: { ...headers, "x-taxis-domain": "another" } })).status,
    ).toBe(403);
    const result = await fetch(base + "/commands", {
      headers,
      method: "POST",
      body: JSON.stringify({
        schemaVersion: 1,
        commandId: crypto.randomUUID(),
        commandName: "CreateProject",
        payload: { title: "Test", projectKey: crypto.randomUUID(), goal: { objective: "HTTP" } },
      }),
    });
    expect(result.status).toBe(200);
    const saved = (await result.json()) as { projectId: string };
    expect((await fetch(base + "/projects/" + saved.projectId + "/GoalProgress", { headers })).status).toBe(
      200,
    );
  } finally {
    server.close();
  }
});

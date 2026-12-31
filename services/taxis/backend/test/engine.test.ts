import { beforeAll, afterAll, expect, it } from "vitest";
import { once } from "node:events";
import pg from "pg";
import { manageResources, projectResources, parseProfiles, resolveProfile } from "../src/resources.js";
import { migrate, runtimePool, domainNames } from "../src/database.js";
import { execute } from "../src/engine.js";
import { projectContext } from "../src/context.js";
import { read, catalogue } from "../src/read.js";
import { httpAdapters, Worker, type AgentAdapter, type Job } from "../src/worker.js";
import { http } from "../src/http.js";
import { readDrafts } from "../src/drafts.js";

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

it("[project-lifecycle] previews pause, resume, close and termination without writes, then returns concrete lifecycle receipts", async () => {
  const s = session();
  await s.create();
  await s.activate({ tasks: [A, B] });

  const lifecycle = (intent: string, projectRevision: number, reason?: string) =>
    projectContext(pool, { domain, actor: owner }, {
      op: "lifecycle",
      projectId: s.id,
      projectRevision,
      intent,
      ...(reason ? { parameters: { reason } } : {}),
    });

  await expect(
    projectContext(pool, { domain, actor: "pm" }, {
      op: "lifecycle",
      projectId: s.id,
      projectRevision: await s.revision(),
      intent: "pause_project",
      parameters: { reason: "Not the owner" },
    }),
  ).rejects.toMatchObject({ code: "FORBIDDEN", status: 403 });
  await expect(lifecycle("pause_project", (await s.revision()) - 1, "Stale")).rejects.toMatchObject({
    code: "STALE_REVISION",
  });
  const before = await s.revision();
  const pause = await lifecycle("pause_project", before, "盘点资源");
  expect(pause).toMatchObject({
    state: "awaiting_confirmation",
    ready: true,
    canConfirm: true,
    impact: { plannedWork: 1, revokeAssignments: 1 },
  });
  expect(await s.revision()).toBe(before);
  const paused = await s.send(owner, "PauseProject", { reason: "盘点资源" });
  expect(paused).toMatchObject({ status: "paused", activeAssignments: 1, continuingExecutions: 0 });
  expect((await lifecycle("close_project", paused.revision)).blockers).toContainEqual(
    expect.objectContaining({ kind: "project_not_active" }),
  );
  expect(await lifecycle("resume_project", paused.revision)).toMatchObject({ ready: true, canConfirm: true });
  expect(await s.send(owner, "ResumeProject", {})).toMatchObject({ status: "active", resumePendingWork: 1 });

  const a = await s.start("alex");
  const delivered = await s.submit("alex", a, "completed");
  await s.send("pm", "AcceptWork", { revisionId: delivered.revisionId });
  const b = await s.start("bea");
  const { reservationId } = await s.send(owner, "RecordReservation", {
    ...b,
    source: "equipment",
    resource: "meter",
    receipt: "meter-01",
    quantity: "1",
    unit: "set",
    startsAt: "2027-01-01T08:00:00Z",
    endsAt: "2027-01-02T08:00:00Z",
  });
  const blocker = await s.send("bea", "ReportBlocker", { ...b, reason: "Waiting for site permit" });

  const close = await lifecycle("close_project", await s.revision());
  expect(close).toMatchObject({ ready: false, canConfirm: false, state: "needs_input" });
  expect(close.blockers).toEqual(
    expect.arrayContaining([
      expect.objectContaining({ kind: "incomplete_work" }),
      expect.objectContaining({ kind: "open_issue" }),
      expect.objectContaining({ kind: "unsettled_reservation" }),
    ]),
  );
  await expect(s.send(owner, "CloseProject", {})).rejects.toMatchObject({ code: "GOAL_NOT_CLOSABLE" });

  const blocked = await lifecycle("terminate_project", await s.revision(), "试点取消");
  expect(blocked).toMatchObject({ ready: false, canConfirm: false, state: "needs_input" });
  expect(blocked.blockers).toEqual(
    expect.arrayContaining([
      expect.objectContaining({ kind: "open_issue", count: 1 }),
      expect.objectContaining({ kind: "unsettled_reservation", count: 1 }),
    ]),
  );
  expect(blocked.impact).toMatchObject({
    totalWork: 2,
    completedWork: 1,
    openWork: 1,
    revokeAssignments: 1,
    cancelWork: 1,
    deliverables: 1,
  });
  expect((await pool.query("SELECT status FROM project WHERE id=$1", [s.id])).rows[0].status).toBe("active");

  await s.send(owner, "SettleReservation", { reservationId, status: "released" });
  await s.send(owner, "ResolveIssue", { issueId: blocker.issueId, resolution: "Permit arranged" });
  const withoutReason = await lifecycle("terminate_project", await s.revision());
  expect(withoutReason).toMatchObject({
    ready: true,
    canConfirm: false,
    state: "needs_input",
    steps: [{ key: "terminate", action: "TerminateProject", state: "needs_input" }],
  });
  const ready = await lifecycle("terminate_project", await s.revision(), "试点取消");
  expect(ready).toMatchObject({
    ready: true,
    canConfirm: true,
    state: "awaiting_confirmation",
    steps: [{ key: "terminate", action: "TerminateProject", state: "ready" }],
  });
  const terminated = await s.send(owner, "TerminateProject", { reason: "试点取消" });
  expect(terminated).toMatchObject({
    status: "terminated",
    revokedAssignments: 1,
    cancelledWork: 1,
    completedWork: 1,
    cancellationRequests: 0,
    verificationIssues: 0,
  });
  await expect(s.send(owner, "TerminateProject", { reason: "Again" })).rejects.toMatchObject({
    code: "PROJECT_ENDED",
  });
  const retained = await pool.query(
    `SELECT w.work_key,w.status,a.status AS assignment_status FROM work w
     LEFT JOIN LATERAL (SELECT status FROM assignment WHERE work_id=w.id ORDER BY round DESC LIMIT 1) a ON true
     WHERE w.project_id=$1 ORDER BY w.work_key`,
    [s.id],
  );
  expect(retained.rows).toEqual([
    { work_key: "A", status: "fulfilled", assignment_status: "closed" },
    { work_key: "B", status: "cancelled", assignment_status: "revoked" },
  ]);
  expect((await lifecycle("terminate_project", await s.revision(), "Again")).state).toBe("invalid_state");

  const evidence = session();
  await evidence.create({ objective: "Approved pilot", evidenceKey: "approval" });
  await evidence.activate({ tasks: [A] });
  const report = await evidence.start("alex");
  const revision = await evidence.submit("alex", report, "final");
  await evidence.send("pm", "AcceptWork", { revisionId: revision.revisionId });
  const missing = await projectContext(pool, { domain, actor: owner }, {
    op: "lifecycle",
    projectId: evidence.id,
    projectRevision: await evidence.revision(),
    intent: "close_project",
  });
  expect(missing).toMatchObject({ ready: false, canConfirm: false, state: "needs_input" });
  expect(missing.blockers).toEqual(
    expect.arrayContaining([expect.objectContaining({ kind: "goal_evidence_missing" })]),
  );
  await expect(evidence.send(owner, "CloseProject", {})).rejects.toMatchObject({ code: "GOAL_NOT_CLOSABLE" });
  await evidence.send(owner, "RecordObservation", {
    evidenceKey: "approval",
    sourceId: "pilot-approval",
    sourceVersion: 1,
    occurredAt: new Date().toISOString(),
    verdict: "satisfied",
  });
  expect(
    await projectContext(pool, { domain, actor: owner }, {
      op: "lifecycle",
      projectId: evidence.id,
      projectRevision: await evidence.revision(),
      intent: "close_project",
    }),
  ).toMatchObject({ ready: true, canConfirm: true, state: "awaiting_confirmation" });
  expect(await evidence.send(owner, "CloseProject", {})).toMatchObject({
    status: "closed",
    complete: true,
    verdict: "satisfied",
  });
});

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

function session(profiles?: import("../src/resources.js").Profiles) {
  let projectId: string;
  const identity = (actor: string) => ({ domain, actor });
  async function revision() {
    return (await pool.query("SELECT rev FROM project WHERE id=$1", [projectId])).rows[0].rev as number;
  }
  async function send(actor: string, commandName: string, payload: object) {
    const expectedRevision = projectId ? await revision() : undefined;
    const result = await execute(
      pool,
      identity(actor),
      {
        schemaVersion: 1,
        commandName,
        commandId: crypto.randomUUID(),
        projectId,
        expectedRevision,
        payload,
      },
      profiles,
    );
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

it("[assisted-draft] keeps suggestions private through rework and hands off only the accepted edit", async () => {
  const profiles = parseProfiles("");
  const s = session(profiles);
  await s.create();
  const profile = {
    protocol: "ontoplato" as const,
    actor: "alex",
    projectIds: [s.id],
    platformDomain: "site",
    url: "https://example.invalid",
    token: "private",
    agents: { writer: { providerId: "ontology", agentId: "writer" } },
  };
  profiles.configured.assistant = profile;
  profiles.configured.colleague = { ...profile, actor: "bea" };
  await s.activate({ tasks: [{ ...A, criteria: "Cite sources", automaticReworkLimit: 1 }, B] });
  const ref = await s.start("alex");
  const query = { purpose: "draft", projectId: s.id, ...ref };
  const options = (actor = "alex") => readDrafts(pool, profiles, { domain, actor }, query);
  const request = { ...ref, item: "report", adapter: "assistant", agentRef: "writer" };
  expect((await options()).resources.map((r) => r.adapter)).toEqual(["assistant"]);
  await expect(options(owner)).rejects.toMatchObject({ code: "FORBIDDEN" });
  await expect(s.send("pm", "RequestDraft", request)).rejects.toMatchObject({ code: "FORBIDDEN" });
  await expect(s.send("alex", "RequestDraft", { ...request, adapter: "colleague" })).rejects.toMatchObject({
    code: "RESOURCE_NOT_GRANTED",
  });
  await expect(s.send("alex", "RequestDraft", { ...request, slots: ["other"] })).rejects.toMatchObject({
    code: "INVALID_DRAFT_INPUT",
  });
  const worker = new Worker(
    pool,
    domain,
    new Map<string, AgentAdapter>([
      [
        "assistant",
        {
          async submit(job) {
            expect(job.kind).toBe("draft");
            expect(job.context).not.toHaveProperty("organization");
            expect(job.context).not.toHaveProperty("goal");
            return { state: "succeeded", result: { kind: "draft", content: "Suggestion" } };
          },
          async status() {
            throw Error("Unexpected poll");
          },
        },
      ],
    ]),
  );
  const first = await s.send("alex", "RequestDraft", request);
  await expect(s.send("alex", "RequestDraft", request)).rejects.toMatchObject({ code: "DRAFT_PENDING" });
  const confirm = (draftId: string, content: string) =>
    s.send("alex", "SubmitDeliverable", { ...ref, item: "report", draftId, content });
  await expect(confirm(first.draftId, "early")).rejects.toMatchObject({ code: "INVALID_DRAFT" });
  await worker.once();
  expect((await options()).drafts).toMatchObject([{ id: first.draftId, content: "Suggestion" }]);
  await expect(options("pm")).rejects.toMatchObject({ code: "FORBIDDEN" });
  expect(await s.rows(owner, "ExecutionQueue")).toEqual([]);
  expect(await s.rows("alex", "MyDeliverables")).toEqual([]);
  expect(await s.rows("pm", "ReviewQueue")).toEqual([]);
  expect(await s.assignments("bea")).toEqual([]);
  profile.projectIds = [];
  expect((await options()).drafts).toEqual([]);
  await expect(confirm(first.draftId, "withdrawn")).rejects.toMatchObject({ code: "RESOURCE_NOT_GRANTED" });
  profile.projectIds = [s.id];
  const d1 = await confirm(first.draftId, "First edit");
  expect(await s.rows("pm", "ReviewQueue")).toMatchObject([{ content: "First edit", submitted_by: "alex" }]);
  await s.send("pm", "RequestRework", { revisionId: d1.revisionId, reason: "Missing totals" });
  expect((await options()).outputs).toEqual([{ item: "report", rework: "Missing totals" }]);
  await expect(confirm(first.draftId, "stale")).rejects.toMatchObject({ code: "INVALID_DRAFT" });
  expect(await s.assignments("bea")).toEqual([]);
  const second = await s.send("alex", "RequestDraft", request);
  await worker.once();
  const d2 = await confirm(second.draftId, "Second edit");
  expect(d2.revisionNo).toBe(2);
  expect(await s.assignments("bea")).toEqual([]);
  await s.send("pm", "AcceptWork", { revisionId: d2.revisionId });
  await expect(s.send("pm", "AcceptWork", { revisionId: d2.revisionId })).rejects.toThrow();
  expect(await s.assignments("bea")).toMatchObject([
    { inputs: [{ content: "Second edit", revisionId: d2.revisionId }] },
  ]);
  const next = await s.start("bea");
  const suggestion = await s.send("bea", "RequestDraft", {
    ...next,
    adapter: "colleague",
    agentRef: "writer",
    slots: ["requirements"],
  });
  const context = (await pool.query("SELECT context FROM execution WHERE id=$1", [suggestion.draftId]))
    .rows[0].context;
  expect(context.inputs).toEqual([{ slot: "requirements", content: "Second edit" }]);
  await s.submit("bea", next, "manual", "result");
  const late = await execute(
    pool,
    { domain, actor: "worker", system: true },
    {
      schemaVersion: 1,
      commandId: crypto.randomUUID(),
      commandName: "ReceiveResult",
      projectId: s.id,
      payload: { executionId: suggestion.draftId, result: { kind: "draft", content: "Late suggestion" } },
    },
    profiles,
  );
  expect(late.disposition).toBe("historical");
  expect(await s.rows("review", "ReviewQueue")).toMatchObject([{ content_ref: "manual" }]);
});

it("prevents a queued suggestion switching to a gateway or following a reassignment", async () => {
  const profiles = parseProfiles("");
  const s = session(profiles);
  await s.create();
  const profile = {
    protocol: "ontoplato" as const,
    actor: "alex",
    projectIds: [s.id],
    platformDomain: "site",
    token: "private",
    url: "https://example.invalid",
    agents: { writer: { providerId: "ontology", agentId: "writer" } },
  };
  profiles.configured.writer = profile;
  await s.activate();
  const ref = await s.start("alex");
  const request = { ...ref, item: "report", adapter: "writer", agentRef: "writer" };
  const first = await s.send("alex", "RequestDraft", request);
  profiles.configured.writer = { url: "https://example.invalid", token: "gateway" };
  const registry = httpAdapters("");
  registry.profiles = profiles;
  await new Worker(pool, domain, registry).once();
  const failed = await pool.query("SELECT status,last_error FROM outbox WHERE execution_id=$1", [
    first.draftId,
  ]);
  expect(failed.rows).toEqual([{ status: "failed", last_error: "EXECUTOR_KIND_MISMATCH" }]);
  await expect(
    s.send(owner, "RetryExecution", { executionId: first.draftId, reason: "retry", confirmedNoEffect: true }),
  ).rejects.toMatchObject({ code: "INVALID_EXECUTION" });
  profiles.configured.writer = profile;
  const second = await s.send("alex", "RequestDraft", request);
  await s.send("pm", "ReassignWork", { ...ref, actor: "bea", reason: "Cover" });
  await expect(
    readDrafts(pool, profiles, { actor: "alex", domain }, { purpose: "draft", projectId: s.id, ...ref }),
  ).rejects.toMatchObject({ code: "STALE_ASSIGNMENT" });
  const late = await execute(
    pool,
    { domain, actor: "worker", system: true },
    {
      schemaVersion: 1,
      commandId: crypto.randomUUID(),
      commandName: "ReceiveResult",
      projectId: s.id,
      payload: { executionId: second.draftId, result: { kind: "draft", content: "Late suggestion" } },
    },
    profiles,
  );
  expect(late.disposition).toBe("historical");
  expect(await s.rows("pm", "ReviewQueue")).toEqual([]);
});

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
    await expect(reader.query("SELECT * FROM execution_resource")).rejects.toMatchObject({ code: "42501" });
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
      (
        await fetch(base + "/admin/executors", {
          headers,
          method: "POST",
          body: JSON.stringify({ op: "list" }),
        })
      ).status,
    ).toBe(403);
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

function automationWorker(name: string, respond: (job: Job) => object) {
  const jobs: Job[] = [];
  const adapter: AgentAdapter = {
    async submit(job) {
      jobs.push(job);
      return { state: "succeeded", result: await respond(job) };
    },
    async status() {
      throw new Error("Unexpected poll");
    },
  };
  const worker = new Worker(pool, domain, new Map([[name, adapter]]));
  async function drain() {
    for (let i = 0; i < 40; i++) if (!(await worker.once())) return;
    throw new Error("Unbounded agent loop");
  }
  return { drain, jobs, worker };
}

const policy = { enabled: true, pm: "pm", instruction: "Deliver proposal" };

it("[autonomy] selects eligible workers, clarifies, resumes, corrects and delivers only the approved body", async () => {
  const s = session();
  await s.create();
  for (const actor of ["pm", "alex", "bea", "review"]) await s.runtime(actor, "auto");
  await s.send(owner, "SetMemberProfile", { actor: "chris", skills: ["research"], loadPercent: 80 });
  await s.send(owner, "SetMemberProfile", { actor: "alex", skills: ["research"], loadPercent: 10 });
  await s.send(owner, "SetMemberProfile", { actor: "bea", skills: ["sales"] });
  const { drain, jobs } = automationWorker("auto", (job) => {
    const c = job.context;
    if (job.kind === "plan")
      return {
        kind: "plan",
        plan: {
          tasks: [
            {
              ...A,
              assignee: undefined,
              requiredSkills: ["research"],
              criteria: "Must include budget",
              automaticReworkLimit: 1,
            },
            B,
          ],
        },
      };
    if (job.kind === "message")
      return {
        kind: "message",
        messageId: c.messageId,
        message: job.actor === "alex" ? "Net amount" : "Include budget",
        needsReply: job.actor === "review" && (c.thread as unknown[]).length === 1,
      };
    if (job.kind === "review")
      return {
        kind: "review",
        revisionId: c.revisionId,
        outcome: c.content === "D1" ? "rework" : "accepted",
        reason: "Check budget",
      };
    if (job.actor === "alex") {
      if (!c.rework && !c.conversation)
        return { kind: "work", ask: { topic: "question", recipient: "review", message: "Net or gross?" } };
      return { kind: "work", item: "report", content: c.rework ? "D2" : "D1" };
    }
    return { kind: "work", content: "Final" };
  });
  await s.send(owner, "SetAutonomy", { ...policy, initialTaskLimit: 2 });
  await drain();
  expect(jobs[0]?.context.organization).toContainEqual(
    expect.objectContaining({ actor: "chris", loadPercent: 80 }),
  );
  expect(jobs.filter((j) => j.kind === "message").map((j) => j.actor)).toEqual(["review", "alex"]);
  expect(jobs.find((j) => j.kind === "work" && j.context.conversation)?.context.conversation).toHaveLength(3);
  const writing = jobs.filter((j) => j.actor === "bea" && j.kind === "work");
  expect(writing).toHaveLength(1);
  expect(writing[0]?.context.inputs).toMatchObject([
    {
      slot: "requirements",
      content: "D2",
      digest: expect.stringMatching(/^[a-f0-9]{64}$/),
      acceptanceId: expect.any(String),
    },
  ]);
  expect(await s.rows("alex", "Messages")).toHaveLength(3);
  expect(await s.rows("observer", "Messages")).toHaveLength(0);
  await expect(s.rows("observer", "ExecutionQueue")).rejects.toMatchObject({ code: "FORBIDDEN" });
  expect((await s.rows("alex", "MyDeliverables")).map((d) => d.content)).toEqual(["D2", "D1"]);
  expect((await s.rows(owner, "GoalProgress"))[0]?.verdict).toBe("satisfied");
  expect((await s.send(owner, "CloseProject", {})).complete).toBe(true);
});

it("[steering] reacts to a blocked assignment, inherits work and defers a change to acceptance criteria", async () => {
  const s = session();
  await s.create();
  await s.runtime("pm", "autopm");
  let cycle = 0;
  const { drain, jobs } = automationWorker("autopm", (job) => {
    if (job.kind === "steer")
      return {
        kind: "steer",
        reason: "New constraint",
        decision: { action: "replan", instruction: "Add independent check" },
      };
    cycle++;
    if (cycle === 1) return { kind: "plan", plan: { tasks: [A] } };
    if (cycle === 2)
      return {
        kind: "plan",
        plan: { tasks: [A, C], changes: [{ key: "A", action: "inherit", reason: "same" }] },
      };
    return {
      kind: "plan",
      plan: {
        tasks: [A, { ...C, ruleVersion: "2" }],
        changes: [
          { key: "A", action: "inherit", reason: "same" },
          { key: "C", action: "replace", reason: "new rule" },
        ],
      },
    };
  });
  await s.send(owner, "SetAutonomy", { ...policy, initialTaskLimit: 1, additionalTaskLimit: 2 });
  await drain();
  const a = await s.start("alex");
  await s.send("alex", "ReportBlocker", { ...a, reason: "Missing technical review" });
  await drain();
  expect(jobs[1]?.context.issues).toMatchObject([{ reason: "Missing technical review" }]);
  expect((await s.rows(owner, "WorkReadiness")).map((row) => row.work_key)).toEqual(["A", "C"]);
  expect((await s.assignments("alex"))[0].id).toBe(a.assignmentId);
  await s.send("alex", "RecordFeedback", { ...a, message: "Client changed acceptance rules" });
  await drain();
  const versions = await s.rows(owner, "PlanImpact");
  expect(versions.map((v) => v.status)).toEqual(["proposed", "active", "superseded"]);
  const candidate = { planId: versions[0].id, contentDigest: versions[0].content_digest };
  await expect(s.send("pm", "ApprovePlan", candidate)).rejects.toMatchObject({ code: "FORBIDDEN" });
  await expect(s.send("pm", "ReassignWork", { ...a, actor: "chris", reason: "swap" })).rejects.toMatchObject({
    code: "OWNER_REQUIRED",
  });
  await s.send(owner, "ApprovePlan", candidate);
  expect((await s.rows(owner, "PlanImpact"))[0].status).toBe("active");
});

it("[limits] fences old autonomy grants, waits for owner approval and enforces a finite wake-up budget", async () => {
  const s = session();
  await s.create();
  await s.runtime("pm", "control");
  const { drain, jobs, worker } = automationWorker("control", (job) =>
    job.kind === "plan"
      ? { kind: "plan", plan: { tasks: [A] } }
      : { kind: "steer", reason: "Wait for budget", decision: { action: "wait", afterSeconds: 60 } },
  );
  await s.send(owner, "SetAutonomy", { ...policy, initialTaskLimit: 5 });
  await s.send(owner, "SetAutonomy", { ...policy, enabled: false });
  await drain();
  expect(jobs).toHaveLength(0);
  await s.send(owner, "SetAutonomy", { ...policy, decisionLimit: 2 });
  await drain();
  const [plan] = await s.rows(owner, "PlanImpact");
  expect(plan.status).toBe("proposed");
  expect(await s.assignments("alex")).toHaveLength(0);
  await s.send(owner, "ApprovePlan", { planId: plan.id, contentDigest: plan.content_digest });
  await pool.query("UPDATE timer SET due_at=now() WHERE assignment_id=$1", [
    (await s.assignments("alex"))[0].id,
  ]);
  await worker.due();
  await drain();
  expect(jobs.at(-1)?.context.signals).toContainEqual(expect.objectContaining({ type: "FollowUpDue" }));
  expect((await s.rows(owner, "Autonomy"))[0]?.follow_up_at).toBeTruthy();
  await pool.query("UPDATE autonomy SET follow_up_at=now() WHERE project_id=$1", [s.id]);
  await worker.due();
  await drain();
  expect(jobs).toHaveLength(2);
  expect((await s.rows(owner, "CoordinationQueue")).some((i) => i.reason.startsWith("autonomy_limit:"))).toBe(
    true,
  );
});

it("[staffing] blocks unqualified delegation, serializes concurrent replies and invalidates a withdrawn thread", async () => {
  const s = session();
  await s.create();
  await expect(s.draft({ tasks: [{ ...A, requiredSkills: ["design"] }] })).rejects.toMatchObject({
    code: "UNKNOWN_ASSIGNEE",
  });
  await s.send(owner, "SetMemberProfile", { actor: "alex", skills: ["design"] });
  await s.activate({ tasks: [{ ...A, requiredSkills: ["design"] }] });
  const a = await s.start("alex");
  const q = await s.send("alex", "AskMember", {
    ...a,
    topic: "assistance",
    recipient: "bea",
    message: "Scope?",
  });
  const reply = { messageId: q.messageId, message: "Local", needsReply: true };
  await expect(s.send("chris", "ReplyMessage", reply)).rejects.toMatchObject({ code: "MESSAGE_NOT_PENDING" });
  const results = await Promise.allSettled([
    s.send("bea", "ReplyMessage", reply),
    s.send("bea", "ReplyMessage", reply),
  ]);
  expect(results.filter((r) => r.status === "fulfilled")).toHaveLength(1);
  const next = (await s.rows("alex", "Messages")).at(-1);
  await s.send("pm", "WithdrawAssignment", { ...a, reason: "Suspended" });
  await expect(s.send("alex", "ReplyMessage", { messageId: next.id, message: "ok" })).rejects.toMatchObject({
    code: "STALE_ASSIGNMENT",
  });
  await expect(
    s.send(owner, "DelegateWork", {
      workId: (await s.rows(owner, "WorkReadiness"))[0].work_id,
      actor: "bea",
      reason: "try",
    }),
  ).rejects.toMatchObject({ code: "REASSIGNMENT_BLOCKED" });
});

it("[handover] routes qualified reassignment, stops an in-flight run and leaves one owner escalation", async () => {
  const s = session();
  await s.create();
  for (const actor of ["chris", "alex"])
    await s.send(owner, "SetMemberProfile", { actor, skills: ["analysis"] });
  await s.runtime("pm", "routing");
  await s.runtime("alex", "routing");
  const cancelled: string[] = [];
  const adapter: AgentAdapter = {
    async submit(job) {
      if (job.kind === "plan")
        return {
          state: "succeeded",
          result: { kind: "plan", plan: { tasks: [{ ...A, requiredSkills: ["analysis"] }] } },
        };
      if (job.kind === "work") return { state: "running", ref: "work-13" };
      const [work] = job.context.progress as { assignment_id: string; round: number; actor_id: string }[];
      const decision =
        work?.actor_id === "alex"
          ? { action: "reassign", actor: "chris", assignmentId: work.assignment_id, round: work.round }
          : { action: "escalate" };
      return { state: "succeeded", result: { kind: "steer", reason: "Specialist needed", decision } };
    },
    async status() {
      return { state: "running", ref: "work-13" };
    },
    async cancel(ref) {
      cancelled.push(ref);
      return "cancelled";
    },
  };
  const worker = new Worker(pool, domain, new Map([["routing", adapter]]));
  await s.send(owner, "SetAutonomy", { ...policy, initialTaskLimit: 1, allowReassign: true });
  for (let n = 0; n < 8 && (await worker.once()); n++) {}
  const a = await s.start("alex");
  await s.send("alex", "ReportBlocker", { ...a, reason: "Unavailable" });
  for (let n = 0; n < 8 && (await worker.once()); n++) {}
  await worker.due();
  expect(cancelled).toEqual(["work-13"]);
  expect(await s.assignments("alex")).toHaveLength(0);
  expect((await s.assignments("chris"))[0]?.round).toBe(a.round + 1);
  expect((await s.rows(owner, "ExecutionQueue")).filter((e) => e.kind === "steer")).toHaveLength(2);
  expect(
    (await s.rows(owner, "CoordinationQueue")).filter((i) => i.reason.startsWith("owner_decision:")),
  ).toHaveLength(1);
});

it("[recovery] holds uncertain admissions and tolerates a failed poll after many healthy polls", async () => {
  const s = session();
  await s.create();
  await s.runtime("alex", "nonreplay");
  await s.activate({ tasks: [A] });
  let submissions = 0;
  let polls = 0;
  const adapter: AgentAdapter = {
    replaySafe: false,
    async submit() {
      submissions++;
      if (submissions === 1) throw new Error("Lost admission receipt");
      return { state: "running", ref: "run-4" };
    },
    async status() {
      polls++;
      if (polls === 6) throw new Error("Transient transport failure");
      if (polls < 7) return { state: "running", ref: "run-4" };
      return { state: "succeeded", result: { kind: "work", item: "report", content: "Recovered" } };
    },
  };
  const worker = new Worker(pool, domain, new Map([["nonreplay", adapter]]));
  await worker.once();
  const [execution] = await s.rows(owner, "ExecutionQueue");
  expect(execution.status).toBe("unknown");
  const retry = { executionId: execution.id, reason: "Verified no prior run" };
  await expect(s.send(owner, "RetryExecution", retry)).rejects.toMatchObject({
    code: "VERIFY_EXTERNAL_EFFECT",
  });
  await s.send(owner, "RetryExecution", { ...retry, confirmedNoEffect: true });
  for (let n = 0; n < 9; n++) {
    await pool.query("UPDATE outbox SET next_attempt_at=now() WHERE execution_id=$1", [execution.id]);
    await worker.once();
  }
  expect(submissions).toBe(2);
  expect(polls).toBe(7);
  expect((await s.rows("pm", "ReviewQueue"))[0].content).toBe("Recovered");
});

it("[effect-hold] prevents a lost mail receipt from triggering a second delivery after replanning", async () => {
  const s = session();
  await s.create();
  await s.runtime("alex", "mail");
  await s.runtime("chris", "mail");
  const mail = { ...A, title: "Send the approved quote" };
  const sent: string[] = [];
  const adapter: AgentAdapter = {
    replaySafe: false,
    async submit(job) {
      sent.push(job.operationKey);
      throw new Error("Message accepted, receipt lost");
    },
    async status() {
      throw new Error("No receipt");
    },
  };
  const worker = () => new Worker(pool, domain, new Map([["mail", adapter]]));
  await s.activate({ tasks: [mail] });
  await worker().once();
  const [assignment] = await s.assignments("alex");
  const [run] = await s.rows(owner, "ExecutionQueue");
  expect(run.status).toBe("unknown");
  await s.activate({
    tasks: [
      { ...mail, assignee: "chris" },
      { ...B, inputs: [] },
    ],
    changes: [{ key: "A", action: "replace", reason: "Cover absence" }],
  });
  await worker().once();
  expect(sent).toHaveLength(1);
  expect(await s.assignments("chris")).toHaveLength(0);
  expect(await s.assignments("bea")).toHaveLength(1);
  const [review] = await s.rows("coord", "EffectReviews");
  expect(review).toMatchObject({
    title: mail.title,
    assignment_id: assignment.id,
    execution_id: run.id,
    owner_id: owner,
    round: 1,
  });
  expect(review.review_due_at.getTime()).toBeGreaterThan(Date.now());
  await expect(s.rows("observer", "EffectReviews")).rejects.toMatchObject({ code: "FORBIDDEN" });
  await expect(
    s.send(owner, "ResolveIssue", { issueId: review.id, resolution: "Ignore" }),
  ).rejects.toMatchObject({ code: "VERIFY_EXTERNAL_EFFECT" });
  await s.send("pm", "EscalateIssue", { issueId: review.id, target: "coord", reason: "Check the mail log" });
  expect(await s.rows(owner, "EffectReviews")).toMatchObject([{ id: review.id, owner_id: "coord" }]);
  const late = await execute(
    pool,
    { actor: "worker", system: true, domain },
    {
      schemaVersion: 1,
      commandId: crypto.randomUUID(),
      projectId: s.id,
      commandName: "ReceiveResult",
      payload: { executionId: run.id, result: { kind: "work", item: "report", content: "Accepted" } },
    },
  );
  expect(late).toMatchObject({ disposition: "historical" });
  expect(await s.rows(owner, "EffectReviews")).toHaveLength(1);
  expect(await s.rows("pm", "ReviewQueue")).toHaveLength(0);
});

it("stops replay, reassignment and a renamed operation while its effect is uncertain", async () => {
  const s = session();
  await s.create();
  await s.runtime("alex", "mail");
  await s.runtime("chris", "mail");
  const mail = { ...A, effectKey: "quote-42-v3" };
  const other = { ...mail, key: "send-again", assignee: "chris" };
  await expect(s.draft({ tasks: [mail, other] })).rejects.toMatchObject({ code: "DUPLICATE_EFFECT_KEY" });
  await s.activate({ tasks: [mail] });
  const calls: string[] = [];
  const adapter: AgentAdapter = {
    async submit(job) {
      calls.push(job.operationKey);
      throw Error("Receipt lost");
    },
    async status() {
      throw Error("No ref");
    },
  };
  const worker = new Worker(pool, domain, new Map([["mail", adapter]]));
  await worker.once();
  const [run] = await s.rows(owner, "ExecutionQueue");
  const [original] = await s.assignments("alex");
  await expect(
    s.send(owner, "RetryExecution", { executionId: run.id, reason: "Repeat", confirmedNoEffect: true }),
  ).rejects.toMatchObject({ code: "VERIFY_EXTERNAL_EFFECT" });
  await expect(
    s.send(owner, "ReassignWork", {
      assignmentId: original.id,
      round: original.round,
      actor: "chris",
      reason: "Cover",
    }),
  ).rejects.toMatchObject({ code: "REASSIGNMENT_BLOCKED" });
  await s.activate({
    tasks: [other],
    changes: [{ key: "A", action: "withdraw", reason: "Move to new node" }],
  });
  await worker.once();
  expect(calls).toHaveLength(1);
  expect(await s.assignments("chris")).toHaveLength(0);
  expect(await s.rows(owner, "EffectReviews")).toMatchObject([{ effect_key: mail.effectKey }]);
  expect(await s.rows(owner, "WorkReadiness")).toMatchObject([
    { work_key: other.key, reasons: ["verify_external_effect"] },
  ]);
  const [review] = await s.rows(owner, "EffectReviews");
  await s.send(owner, "ResolveIssue", {
    issueId: review.id,
    resolution: "Provider confirms original request expired",
    effect: { outcome: "not_occurred", evidenceRef: "provider-log-24" },
  });
  await s.send(owner, "SetMemberProfile", { actor: "chris", skills: ["sales"] });
  expect(await s.rows(owner, "WorkReadiness")).toMatchObject([{ reasons: ["effect_retry_requires_owner"] }]);
  expect(await s.assignments("chris")).toHaveLength(0);
  const [{ work_id: workId }] = await s.rows(owner, "WorkReadiness");
  await expect(
    s.send("pm", "DelegateWork", { workId, actor: "chris", reason: "Cover" }),
  ).rejects.toMatchObject({ code: "REASSIGNMENT_BLOCKED" });
  await s.send(owner, "DelegateWork", { workId, actor: "chris", reason: "Approved after verification" });
  await worker.once();
  expect(calls).toHaveLength(2);
  expect(await s.rows(owner, "EffectReviews")).toHaveLength(1);
});

it("keeps one review when cancellation races with a provider accepting the request", async () => {
  const s = session();
  await s.create();
  await s.runtime("alex", "mailer");
  await s.activate({ tasks: [{ ...A, effectKey: "welcome-42" }] });
  const [a] = await s.assignments("alex");
  const adapter: AgentAdapter = {
    async submit() {
      await s.send(owner, "WithdrawAssignment", { assignmentId: a.id, round: a.round, reason: "Cancel" });
      return { state: "running", ref: "remote-mail-42" };
    },
    async status() {
      throw Error("Unexpected poll");
    },
  };
  const worker = new Worker(pool, domain, new Map([["mailer", adapter]]));
  await worker.once();
  await pool.query(
    `UPDATE cancellation SET next_attempt_at=now()-interval '1 day'
     WHERE execution_id IN (SELECT id FROM execution WHERE project_id=$1)`,
    [s.id],
  );
  await worker.due();
  const [run] = await s.rows(owner, "ExecutionQueue");
  expect(run).toMatchObject({ status: "cancelled", external_ref: "remote-mail-42", outcome: "unsupported" });
  const reviews = await s.rows(owner, "EffectReviews");
  expect(reviews).toMatchObject([{ execution_id: run.id, effect_key: "welcome-42" }]);
  await expect(
    s.send(owner, "DelegateWork", { workId: reviews[0].work_id, actor: "bea", reason: "Continue" }),
  ).rejects.toMatchObject({ code: "REASSIGNMENT_BLOCKED" });
});

it("recovers a lost submission lease for a marked operation without resending it", async () => {
  const s = session();
  await s.create();
  await s.runtime("alex", "mail");
  await s.activate({ tasks: [{ ...A, effectKey: "quote-52" }] });
  let sent = 0;
  const adapter: AgentAdapter = {
    async submit(job) {
      sent++;
      await pool.query("UPDATE outbox SET lease_until=now()-interval '1 second' WHERE execution_id=$1", [
        job.executionId,
      ]);
      return { state: "succeeded", result: { kind: "work", item: "report", content: "Sent" } };
    },
    async status() {
      throw Error("No ref");
    },
  };
  const worker = () => new Worker(pool, domain, new Map([["mail", adapter]]));
  await worker().once();
  await worker().once();
  expect(sent).toBe(1);
  expect(await s.rows(owner, "EffectReviews")).toMatchObject([{ effect_key: "quote-52" }]);
  const assignment = await s.start("alex");
  await expect(s.submit("alex", assignment, "unverified")).rejects.toMatchObject({
    code: "VERIFY_EXTERNAL_EFFECT",
  });
  expect(await s.rows("pm", "ReviewQueue")).toHaveLength(0);
});

it("requires an owner decision with evidence before retrying a marked operation", async () => {
  for (const occurred of [true, false]) {
    const s = session();
    await s.create();
    await s.runtime("alex", "test-mail");
    await s.activate({ tasks: [{ ...A, effectKey: "quote-v4" }] });
    const attempts: string[] = [];
    const adapter: AgentAdapter = {
      async submit(job) {
        attempts.push(job.operationKey);
        if (attempts.length === 1) throw Error("No receipt");
        return { state: "succeeded", result: { kind: "work", item: "report", content: "Accepted" } };
      },
      async status() {
        throw Error("No ref");
      },
    };
    const worker = new Worker(pool, domain, new Map([["test-mail", adapter]]));
    await worker.once();
    const [hold] = await s.rows(owner, "EffectReviews");
    const resolution = {
      issueId: hold.id,
      resolution: "Provider audit log",
      effect: {
        outcome: occurred ? "occurred" : "not_occurred",
        evidenceRef: "audit-42",
      },
    };
    await expect(s.send("pm", "ResolveIssue", resolution)).rejects.toMatchObject({ code: "FORBIDDEN" });
    await expect(
      s.send(owner, "ResolveIssue", { ...resolution, effect: { outcome: resolution.effect.outcome } }),
    ).rejects.toThrow();
    await s.send(owner, "ResolveIssue", resolution);
    expect(await s.rows(owner, "EffectReviews")).toHaveLength(0);
    await expect(s.rows("pm", "EffectDecisions")).rejects.toMatchObject({ code: "FORBIDDEN" });
    expect(await s.rows(owner, "EffectDecisions")).toMatchObject([
      {
        id: hold.id,
        actor_id: owner,
        evidence_ref: resolution.effect.evidenceRef,
        effect_outcome: resolution.effect.outcome,
        execution_id: hold.execution_id,
        can_retry: occurred ? 0 : 1,
      },
    ]);
    await expect(s.send(owner, "ResolveIssue", resolution)).rejects.toMatchObject({ code: "ISSUE_NOT_OPEN" });
    const retry = {
      executionId: hold.execution_id,
      reason: "The original request can no longer run",
      confirmedNoEffect: true,
    };
    if (occurred) {
      await expect(s.send(owner, "RetryExecution", retry)).rejects.toMatchObject({
        code: "INVALID_EXECUTION",
      });
      const ref = await s.start("alex");
      await expect(
        s.send(owner, "ReassignWork", { ...ref, actor: "chris", reason: "Repeat" }),
      ).rejects.toMatchObject({ code: "REASSIGNMENT_BLOCKED" });
      await s.submit("alex", ref, "verified-original-receipt");
    } else {
      const tries = await Promise.allSettled([
        s.send(owner, "RetryExecution", retry),
        s.send(owner, "RetryExecution", retry),
      ]);
      expect(tries.filter((t) => t.status === "fulfilled")).toHaveLength(1);
    }
    await worker.once();
    expect(attempts).toHaveLength(occurred ? 1 : 2);
    expect(await s.rows(owner, "EffectDecisions")).toMatchObject([{ id: hold.id, can_retry: 0 }]);
    expect(await s.rows("pm", "ReviewQueue")).toHaveLength(1);
  }
});

it("withdraws retry eligibility after revocation even with an earlier no-effect decision", async () => {
  const s = session();
  await s.create();
  await s.runtime("alex", "mail");
  await s.activate({ tasks: [{ ...A, effectKey: "quote-77" }] });
  let attempts = 0;
  const mailer: AgentAdapter = {
    async submit() {
      attempts++;
      throw Error("Receipt lost");
    },
    async status() {
      throw Error("No ref");
    },
  };
  const worker = new Worker(pool, domain, new Map([["mail", mailer]]));
  await worker.once();
  const [review] = await s.rows(owner, "EffectReviews");
  await s.send(owner, "ResolveIssue", {
    issueId: review.id,
    resolution: "Expired",
    effect: { outcome: "not_occurred", evidenceRef: "audit-77" },
  });
  expect(await s.rows(owner, "EffectDecisions")).toMatchObject([{ can_retry: 1 }]);
  await s.send(owner, "SetRuntimeBinding", { actor: "alex", mode: "manual" });
  expect(await s.rows(owner, "EffectDecisions")).toMatchObject([{ can_retry: 0 }]);
  await expect(
    s.send(owner, "RetryExecution", {
      executionId: review.execution_id,
      confirmedNoEffect: true,
      reason: "Retry",
    }),
  ).rejects.toMatchObject({ code: "INVALID_EXECUTION" });
  await worker.once();
  expect(attempts).toBe(1);
});

it("[unblock] resumes exactly the suspended run after coordination and waits for external goal evidence", async () => {
  const s = session();
  await s.create({ objective: "Signed", evidenceKey: "signature" });
  await s.runtime("pm", "unblock");
  await s.runtime("alex", "unblock");
  const { drain, jobs } = automationWorker("unblock", (job) => {
    if (job.kind === "plan") return { kind: "plan", plan: { tasks: [A] } };
    if (job.kind === "steer") return { kind: "steer", reason: "Waiting", decision: { action: "wait" } };
    if (job.kind === "review")
      return { kind: "review", revisionId: job.context.revisionId, outcome: "accepted", reason: "OK" };
    if (!job.context.resolution) return { kind: "work", blocker: "Confirm scope" };
    return { kind: "work", item: "report", content: "Final scope" };
  });
  await s.send(owner, "SetAutonomy", { ...policy, initialTaskLimit: 1 });
  await drain();
  const [issue] = await s.rows(owner, "CoordinationQueue");
  await s.send(owner, "ResolveIssue", { issueId: issue.id, resolution: "Include all sites" });
  await drain();
  const work = jobs.filter((j) => j.kind === "work");
  expect(work).toHaveLength(2);
  expect(work[1]?.context).toMatchObject({
    assignmentId: work[0]?.context.assignmentId,
    resolution: { answer: "Include all sites" },
  });
  expect((await s.rows(owner, "GoalProgress"))[0]?.verdict).toBe("unknown");
  await expect(s.send(owner, "CloseProject", {})).rejects.toMatchObject({ code: "GOAL_NOT_CLOSABLE" });
  await s.send(owner, "RecordObservation", {
    evidenceKey: "signature",
    sourceId: "sales",
    sourceVersion: 1,
    verdict: "satisfied",
    occurredAt: new Date().toISOString(),
  });
  await drain();
  expect((await s.rows(owner, "GoalProgress"))[0]?.verdict).toBe("satisfied");
  await s.send(owner, "CloseProject", {});
});

it("pins node overrides for retries, keeps member defaults separate and supports explicit manual work", async () => {
  const s = session();
  await s.create();
  await s.runtime("alex", "default");
  const execution = { adapter: "special", agentRef: "specialist" };
  await s.activate({
    tasks: [
      { ...A, execution },
      { ...A, key: "manual", execution: { mode: "manual" } },
      { ...A, key: "inherit" },
    ],
  });
  const routes = async () =>
    (
      await pool.query(
        `SELECT w.work_key,r.adapter,r.agent_ref FROM execution e
    JOIN runtime_binding r ON e.runtime_id=r.id JOIN assignment a ON a.id=e.assignment_id JOIN work w ON w.id=a.work_id
    WHERE e.project_id=$1 ORDER BY w.work_key`,
        [s.id],
      )
    ).rows;
  expect(await routes()).toEqual([
    { work_key: "A", adapter: "special", agent_ref: "specialist" },
    { work_key: "inherit", adapter: "default", agent_ref: "alex" },
  ]);
  await s.send(owner, "SetRuntimeBinding", { actor: "alex", mode: "manual" });
  const profile = await pool.query(
    "SELECT adapter FROM taxis_member_profile_v1 WHERE project_id=$1 AND actor_id='alex'",
    [s.id],
  );
  expect(profile.rows).toEqual([{ adapter: null }]);
  const failed = await pool.query(
    `UPDATE execution SET status='failed' WHERE project_id=$1 AND
    runtime_id IN (SELECT id FROM runtime_binding WHERE adapter='special') RETURNING id`,
    [s.id],
  );
  await s.send(owner, "RetryExecution", {
    executionId: failed.rows[0].id,
    confirmedNoEffect: true,
    reason: "retry",
  });
  expect((await routes()).filter((r) => r.adapter === "special")).toHaveLength(2);
  const prior = [
    { key: "manual", action: "withdraw", reason: "remove" },
    { key: "inherit", action: "withdraw", reason: "remove" },
  ];
  await expect(
    s.draft({ tasks: [A], changes: [...prior, { key: "A", action: "inherit", reason: "unchanged" }] }),
  ).rejects.toMatchObject({ code: "CONTRACT_CHANGED" });
});

it("limits registered resources to granted projects and eligible members, then enforces revocation at dispatch", async () => {
  const profiles = parseProfiles(
    JSON.stringify({
      remote: { url: "https://example.invalid", token: "do-not-project" },
      assistant: {
        protocol: "hermes",
        url: "https://example.invalid",
        token: "do-not-project",
        agents: { writer: { instructions: "private instructions" } },
      },
    }),
  );
  const s = session(profiles);
  const other = session(profiles);
  await s.create();
  await other.create();
  const target = { adapter: "remote", agentRef: "reporter" };
  const save = {
    op: "save",
    ...target,
    label: "Report writer",
    description: "Draft reports",
    enabled: true,
    projectIds: [s.id],
    revision: 0,
  };
  await manageResources(pool, profiles, "admin", save);
  const readOptions = (actor: string, projectId: string) =>
    projectResources(pool, profiles, { actor, domain }, { projectId });
  const options = await readOptions("pm", s.id);
  expect(options.resources.map((r) => r.label)).toEqual(["Report writer", "writer"]);
  expect(JSON.stringify(options)).not.toMatch(/private instructions|do-not-project|example.invalid/);
  expect((await readOptions(owner, other.id)).resources.map((r) => r.label)).toEqual(["writer"]);
  await expect(readOptions("observer", s.id)).rejects.toMatchObject({ code: "FORBIDDEN" });
  await expect(other.send(owner, "SetRuntimeBinding", { actor: "alex", ...target })).rejects.toMatchObject({
    code: "RESOURCE_NOT_GRANTED",
  });
  await expect(
    s.draft({ tasks: [{ ...A, execution: { ...target, agentRef: "missing" } }] }),
  ).rejects.toMatchObject({ code: "RESOURCE_UNAVAILABLE" });
  await s.activate({ tasks: [{ ...A, execution: target }] });
  await manageResources(pool, profiles, "admin", { ...save, enabled: false, revision: 1 });
  const [queued] = await s.rows(owner, "ExecutionQueue");
  await expect(
    execute(
      pool,
      { domain, actor: "taxis-worker", system: true },
      {
        commandName: "ReceiveResult",
        schemaVersion: 1,
        projectId: s.id,
        commandId: crypto.randomUUID(),
        payload: { executionId: queued.id, result: { kind: "work", item: "report", content: "Late result" } },
      },
      profiles,
    ),
  ).rejects.toMatchObject({ code: "RESOURCE_NOT_GRANTED" });
  await expect(manageResources(pool, profiles, "admin", { ...save, revision: 1 })).rejects.toMatchObject({
    code: "STALE_RESOURCE",
  });
  const worker = new Worker(pool, domain, httpAdapters(JSON.stringify(profiles.configured)));
  await pool.query(
    "UPDATE outbox SET next_attempt_at=now()-interval '1 year' WHERE execution_id IN (SELECT id FROM execution WHERE project_id=$1)",
    [s.id],
  );
  await worker.once();
  expect(await s.rows(owner, "ExecutionQueue")).toMatchObject([
    { status: "failed", last_error: "RESOURCE_NOT_GRANTED" },
  ]);
});

it("provides both built-ins without settings and isolates multiple external adapters of each type", async () => {
  const site = { domain, bridgeKey: crypto.randomUUID() };
  const profiles = parseProfiles("", site);
  const s = session(profiles);
  await s.create();
  const admin = (input: object) => manageResources(pool, profiles, owner, input);
  const list = async () =>
    (await admin({ op: "list" })) as { connections: { protocol: string; adapter: string }[] };
  for (const protocol of ["ontoplato", "praxis"]) {
    expect((await list()).connections.filter((r) => r.protocol === protocol)).toHaveLength(1);
    await expect(
      admin({ op: "createAdapter", protocol, label: "Extra", url: "https://example.org", token: "fixture" }),
    ).rejects.toMatchObject({ name: "ZodError" });
    await expect(
      admin({
        op: "updateAdapter",
        adapter: "builtin:" + protocol,
        label: "Rename",
        enabled: false,
        revision: 1,
      }),
    ).rejects.toMatchObject({ code: "ADAPTER_IMMUTABLE" });
  }
  for (const protocol of ["hermes", "gateway"]) {
    const targets = [];
    for (const name of ["north", "south"]) {
      const token = crypto.randomUUID();
      const url = "https://" + name + ".example.org";
      const { adapter } = (await admin({ op: "createAdapter", label: name, url, protocol, token })) as {
        adapter: string;
      };
      const target = { adapter, agentRef: "writer" };
      await admin({
        op: "save",
        ...target,
        label: "Writer",
        enabled: true,
        revision: 0,
        description: "",
        projectIds: [s.id],
        ...(protocol === "hermes" && { definition: { instructions: "Review the work" } }),
      });
      expect(await resolveProfile(pool, profiles, target, s.id, "alex")).toMatchObject({
        protocol,
        token,
        url,
      });
      const saved = (await pool.query("SELECT * FROM execution_adapter WHERE adapter=$1", [adapter])).rows[0];
      expect(JSON.stringify(saved)).not.toContain(token);
      expect(JSON.stringify(await list())).not.toContain(token);
      targets.push(target);
    }
    const [north, south] = targets;
    const disable = {
      op: "updateAdapter",
      adapter: north!.adapter,
      label: "North",
      enabled: false,
      revision: 1,
    };
    await admin(disable);
    await expect(admin(disable)).rejects.toMatchObject({ code: "STALE_ADAPTER" });
    await expect(resolveProfile(pool, profiles, north!, s.id, "alex")).rejects.toMatchObject({
      code: "ADAPTER_UNAVAILABLE",
    });
    const directory = await projectResources(pool, profiles, { actor: owner, domain }, { projectId: s.id });
    const live = directory.resources.filter((r) => r.protocol === protocol);
    expect(live).toMatchObject([{ adapter: south!.adapter, adapterLabel: "south" }]);
    const rotated = crypto.randomUUID();
    await admin({ ...disable, revision: 2, enabled: true, token: rotated });
    expect(await resolveProfile(pool, parseProfiles("", site), north!, s.id, "alex")).toMatchObject({
      token: rotated,
    });
    await expect(
      resolveProfile(
        pool,
        parseProfiles("", { ...site, bridgeKey: crypto.randomUUID() }),
        north!,
        s.id,
        "alex",
      ),
    ).rejects.toMatchObject({ code: "ADAPTER_CREDENTIAL_UNAVAILABLE" });
  }
});

const signedGoal = { objective: "Sign the contract", criterion: "evidence", evidenceKey: "signature" };
const agreement = { sourceId: "crm", evidenceKey: "signature", sourceVersion: 1, verdict: "satisfied" };
const timeFromNow = (milliseconds: number) => new Date(Date.now() + milliseconds).toISOString();
const reportTask = { ...A, reviewer: "review" };

async function finishReport(s: ReturnType<typeof session>) {
  const ref = await s.start("alex");
  const report = await s.submit("alex", ref, "proposal");
  await s.send("review", "AcceptWork", { revisionId: report.revisionId });
  return ref;
}

it("[goal-criteria] requires business evidence, preserves delivery defaults and distinguishes deadline policies", async () => {
  const s = session();
  await s.create({ objective: "Sign contract", criterion: "evidence" });
  await s.activate({ tasks: [reportTask] });
  await finishReport(s);
  expect(await s.send(owner, "EvaluateGoal", {})).toMatchObject({ complete: true, verdict: "unknown" });
  await expect(s.send(owner, "CloseProject", {})).rejects.toMatchObject({ code: "GOAL_NOT_CLOSABLE" });
  const dueAt = timeFromNow(-60000);
  const revise = (latePolicy: string) =>
    s.send(owner, "ReviseGoal", {
      goal: { ...signedGoal, kind: "deadline", dueAt, latePolicy },
      reason: "Set signature policy",
    });
  await revise("strict");
  await s.send(owner, "RecordObservation", { ...agreement, occurredAt: timeFromNow(-5000) });
  expect(await s.send(owner, "EvaluateGoal", {})).toMatchObject({
    complete: true,
    verdict: "unsatisfied",
    onTime: false,
  });
  await expect(s.send(owner, "CloseProject", {})).rejects.toMatchObject({ code: "GOAL_NOT_CLOSABLE" });
  await revise("record");
  expect(await s.send(owner, "CloseProject", {})).toMatchObject({ verdict: "satisfied", onTime: false });
});

it("[goal-period] credits only the actual period, including late reports, and preserves quantity reversals", async () => {
  const s = session();
  await s.create({ objective: "Ship", kind: "continuous", targetQuantity: "2", unit: "pcs" });
  const boundary = timeFromNow(-86400000);
  const prior = timeFromNow(-90000000);
  await s.send(owner, "DefinePeriod", {
    periodKey: "first",
    evidenceKey: "first-check",
    startsAt: timeFromNow(-172800000),
    endsAt: boundary,
  });
  await s.send(owner, "DefinePeriod", {
    periodKey: "second",
    evidenceKey: "second-check",
    startsAt: boundary,
    endsAt: timeFromNow(86400000),
  });
  const credit = { periodKey: "second", unit: "pcs", quantity: "2", sourceLineKey: "batch" };
  await expect(s.send(owner, "RecordContribution", { ...credit, occurredAt: prior })).rejects.toMatchObject({
    code: "OUTSIDE_PERIOD",
  });
  const added = await s.send(owner, "RecordContribution", { ...credit, occurredAt: boundary });
  const measure = async () => s.send(owner, "EvaluateGoal", { periodKey: "second" });
  await s.send(owner, "RecordObservation", { ...agreement, evidenceKey: "second-check", occurredAt: prior });
  expect((await measure()).verdict).toBe("unknown");
  await s.send(owner, "RecordObservation", {
    ...agreement,
    evidenceKey: "second-check",
    occurredAt: boundary,
    sourceVersion: 2,
  });
  expect((await measure()).verdict).toBe("satisfied");
  await s.send(owner, "RecordContribution", {
    ...credit,
    quantity: "1",
    sourceLineKey: "return",
    reversalOf: added.contributionId,
  });
  expect((await measure()).verdict).toBe("unsatisfied");
  await s.send(owner, "RecordObservation", { ...agreement, evidenceKey: "first-check", occurredAt: prior });
  await s.send(owner, "RecordContribution", {
    ...credit,
    periodKey: "first",
    occurredAt: prior,
    sourceLineKey: "late",
  });
  expect((await s.send(owner, "EvaluateGoal", { periodKey: "first" })).verdict).toBe("satisfied");
});

const waiting = { kind: "steer", reason: "Check for a signature", decision: { action: "wait" } };
async function supervised(name: string) {
  const s = session();
  await s.create(signedGoal);
  await s.activate({ tasks: [reportTask] });
  await s.runtime("pm", name);
  await s.send(owner, "SetAutonomy", { ...policy, additionalTaskLimit: 1 });
  return s;
}

it("[goal-wait] schedules a bounded review and hands repeated unproductive waits to the owner", async () => {
  const s = await supervised("bounds");
  const { worker, drain, jobs } = automationWorker("bounds", () => waiting);
  await drain();
  await finishReport(s);
  await drain();
  expect(jobs.at(-1)?.context.signals).toContainEqual(
    expect.objectContaining({ type: "GoalEvidenceMissing" }),
  );
  for (let i = 0; i < 2; i++) {
    const [state] = await s.rows(owner, "Autonomy");
    expect(state.follow_up_at).toBeTruthy();
    expect(state.review_reason).toBe(waiting.reason);
    expect(state.review_actor).toBe("pm");
    await pool.query("UPDATE autonomy SET follow_up_at=now() WHERE project_id=$1", [s.id]);
    await worker.due();
    await drain();
  }
  expect(
    (await s.rows(owner, "CoordinationQueue")).filter((r) => r.reason.startsWith("owner_decision:")),
  ).toHaveLength(1);
  expect((await s.rows(owner, "Autonomy"))[0]).toMatchObject({ review_actor: owner, follow_up_at: null });
  await s.send(owner, "SetAutonomy", { ...policy, enabled: false });
});

it("[goal-stale] fences queued steering and in-flight plans when evidence arrives under the same goal", async () => {
  for (const phase of ["queued", "steer", "plan"]) {
    const s = await supervised("race");
    const sign = () => s.send(owner, "RecordObservation", { ...agreement, occurredAt: timeFromNow(-1000) });
    const { drain, jobs } = automationWorker("race", async (job) => {
      if (job.kind === "steer" && jobs.length === 1) return waiting;
      if (phase === job.kind) await sign();
      if (job.kind === "steer")
        return {
          kind: "steer",
          reason: "No contract yet",
          decision: { action: "replan", instruction: "Investigate" },
        };
      return {
        kind: "plan",
        plan: { tasks: [reportTask, B], changes: [{ key: "A", action: "inherit", reason: "valid" }] },
      };
    });
    await drain();
    await finishReport(s);
    if (phase === "queued") await sign();
    await drain();
    expect(jobs.map((j) => j.kind)).toEqual(
      phase === "queued" ? ["steer"] : phase === "steer" ? ["steer", "steer"] : ["steer", "steer", "plan"],
    );
    expect(await s.rows(owner, "PlanImpact")).toHaveLength(1);
    expect(await s.assignments("bea")).toHaveLength(0);
    expect((await s.rows(owner, "GoalProgress"))[0].verdict).toBe("satisfied");
    expect((await s.rows(owner, "ExecutionQueue"))[0].status).toBe("cancelled");
    expect(await s.rows(owner, "CoordinationQueue")).toHaveLength(0);
    await s.send(owner, "CloseProject", {});
  }
});

it("[goal-unblocked] wakes on final settlement, follows up with a new assignment and rechecks expiring facts", async () => {
  const s = await supervised("follow");
  let expired = false;
  const { drain, jobs, worker } = automationWorker("follow", (job) => {
    if (expired && job.kind === "steer")
      return { kind: "steer", reason: "Recover signature", decision: { action: "investigate", task: B } };
    return waiting;
  });
  await drain();
  const ref = await s.start("alex");
  const r = await s.send(owner, "RecordReservation", {
    ...ref,
    source: "calendar",
    resource: "meeting",
    receipt: "reserved",
    startsAt: timeFromNow(-10000),
    endsAt: timeFromNow(10000),
    unit: "seat",
    quantity: "1",
  });
  const d = await s.submit("alex", ref, "file");
  await s.send("review", "AcceptWork", { revisionId: d.revisionId });
  await drain();
  await s.send(owner, "SettleReservation", { reservationId: r.reservationId, status: "released" });
  await drain();
  expect(jobs.at(-1)?.context.signals).toContainEqual(
    expect.objectContaining({ type: "GoalEvidenceMissing" }),
  );
  await s.send(owner, "RecordObservation", {
    ...agreement,
    occurredAt: timeFromNow(-5000),
    validUntil: timeFromNow(60000),
  });
  const [state] = await s.rows(owner, "Autonomy");
  expect(state.follow_up_at).toBeNull();
  expect(state.expiry_at).toBeTruthy();
  expired = true;
  await pool.query("UPDATE evidence SET valid_until=now() WHERE project_id=$1", [s.id]);
  await pool.query("UPDATE autonomy SET expiry_at=now() WHERE project_id=$1", [s.id]);
  await worker.due();
  await drain();
  expect((await s.rows(owner, "GoalProgress"))[0].verdict).toBe("unknown");
  expect(await s.assignments("alex")).toHaveLength(0);
  expect(await s.assignments("bea")).toHaveLength(1);
  expect((await s.rows(owner, "PlanImpact"))[0].status).toBe("active");
  await s.send(owner, "SetAutonomy", { ...policy, enabled: false });
});

it("[goal-followup] keeps unrelated revisions valid and holds investigations outside delegated scope", async () => {
  const s = session();
  await s.create(signedGoal);
  await s.activate({ tasks: [reportTask] });
  await finishReport(s);
  await s.runtime("pm", "review-only");
  await s.send(owner, "SetAutonomy", policy);
  await s.send(owner, "EvaluateGoal", {});
  const { drain, jobs } = automationWorker("review-only", () => ({
    kind: "steer",
    reason: "Verify signature",
    decision: { action: "investigate", task: B },
  }));
  await drain();
  expect(jobs).toHaveLength(1);
  expect((await s.rows(owner, "PlanImpact")).map((p) => p.status)).toEqual(["proposed", "active"]);
  expect(await s.assignments("bea")).toHaveLength(0);
  expect((await s.rows(owner, "Autonomy"))[0]).toMatchObject({
    review_actor: owner,
    review_condition: "approval",
  });
  const view = await pool.query(
    "SELECT criterion,review_actor,review_condition FROM taxis_goal_control_v1 WHERE project_id=$1",
    [s.id],
  );
  expect(view.rows).toEqual([{ criterion: "evidence", review_actor: owner, review_condition: "approval" }]);
  await s.send(owner, "SetAutonomy", { ...policy, enabled: false });
});

it("uses the threshold crossing for strict quantitative goals and rejects contradictory criteria", async () => {
  const s = session();
  await expect(
    s.create({ objective: "Ship", criterion: "delivery", evidenceKey: "invoice" }),
  ).rejects.toThrow();
  await expect(s.create({ objective: "Ship", criterion: "quantity" })).rejects.toThrow();
  await s.create({
    objective: "Ship",
    kind: "deadline",
    criterion: "quantity",
    targetQuantity: "5.5",
    unit: "kg",
    dueAt: timeFromNow(-60000),
    latePolicy: "strict",
  });
  const credit = { unit: "kg", quantity: "5.5", sourceLineKey: "first", occurredAt: timeFromNow(-120000) };
  const initial = await s.send(owner, "RecordContribution", credit);
  await s.send(owner, "RecordContribution", {
    ...credit,
    quantity: "1",
    sourceLineKey: "top-up",
    occurredAt: timeFromNow(-50000),
  });
  expect(await s.send(owner, "EvaluateGoal", {})).toMatchObject({ verdict: "satisfied", onTime: true });
  await s.send(owner, "RecordContribution", {
    ...credit,
    sourceLineKey: "undo",
    reversalOf: initial.contributionId,
    occurredAt: timeFromNow(-40000),
  });
  await s.send(owner, "RecordContribution", {
    ...credit,
    sourceLineKey: "replacement",
    occurredAt: timeFromNow(-30000),
  });
  expect(await s.send(owner, "EvaluateGoal", {})).toMatchObject({ verdict: "unsatisfied", onTime: false });
});

it("re-evaluates only the affected period on observation, expiry and correction", async () => {
  const s = session();
  await s.create({ objective: "Daily checks", kind: "periodic" });
  await s.send(owner, "DefinePeriod", {
    periodKey: "today",
    startsAt: timeFromNow(-600000),
    endsAt: timeFromNow(600000),
    evidenceKey: "signature",
  });
  await s.activate({ tasks: [reportTask] });
  await s.runtime("pm", "period-check");
  const { worker, drain } = automationWorker("period-check", () => waiting);
  await s.send(owner, "SetAutonomy", policy);
  await drain();
  await s.send(owner, "RecordObservation", {
    ...agreement,
    occurredAt: timeFromNow(-5000),
    validUntil: timeFromNow(60000),
  });
  await drain();
  expect((await s.rows(owner, "GoalProgress"))[0]).toMatchObject({
    period_key: "today",
    verdict: "satisfied",
  });
  await pool.query("UPDATE evidence SET valid_until=now() WHERE project_id=$1", [s.id]);
  await pool.query("UPDATE autonomy SET expiry_at=now() WHERE project_id=$1", [s.id]);
  await worker.due();
  await drain();
  expect((await s.rows(owner, "GoalProgress"))[0].verdict).toBe("unknown");
  await s.send(owner, "RecordObservation", {
    ...agreement,
    occurredAt: timeFromNow(-1000),
    sourceVersion: 2,
    verdict: "unsatisfied",
  });
  await drain();
  expect((await s.rows(owner, "GoalProgress"))[0].verdict).toBe("unsatisfied");
  await s.send(owner, "SetAutonomy", { ...policy, enabled: false });
});

// End-to-end verification of the assignment + eligibility features over HTTP.
//
// Everything here talks to a running Ontopraxis (default 127.0.0.1:18600) and, through it, to a
// live Ontomato domain. Nothing reaches into PostgreSQL directly: the point is to prove the
// contract a Skill would actually use.
import { api, DOMAIN } from "./e2e-client.mjs";

const OP = process.env.ONTOPRAXIS_BASE ?? "http://127.0.0.1:18600";
const results = [];

function record(name, ok, detail) {
  results.push({ name, ok, detail });
  const mark = ok ? "PASS" : "FAIL";
  console.log(`${mark}  ${name}${detail ? ` — ${detail}` : ""}`);
}

async function call(method, path, body) {
  const response = await fetch(`${OP}${path}`, {
    method,
    headers: {
      "content-type": "application/json",
      ...(DOMAIN ? { "x-ontomato-domain-id": DOMAIN } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await response.text();
  let json = null;
  try {
    json = JSON.parse(text);
  } catch {
    json = { raw: text.slice(0, 200) };
  }
  return { status: response.status, body: json };
}

const get = (path) => call("GET", path);
const post = (path, body) => call("POST", path, body);

/**
 * Read one business row by title through the platform's own DSL.
 *
 * `leader_comment` is deliberately not selected: the platform rejects a result set whose columns
 * do not match its source analysis whenever a selected column is NULL for the matched row
 * ("Result columns do not match source analysis"). Reading it separately after the decision keeps
 * the probe about the feature rather than about that quirk.
 */
async function findByTitle(title) {
  const dsl = {
    problem: "e2e lookup",
    answer: {
      steps: [
        {
          graph: {
            patterns: [
              {
                objects: [
                  {
                    idx: 0,
                    variable: "l",
                    class: "leave_request",
                    conditions: {
                      properties: {
                        operator: "logic",
                        or: [{ field: "title", operator: "=", value: title }],
                      },
                    },
                  },
                ],
              },
            ],
            pattern_logic: "and",
          },
          output: {
            to_user: true,
            fields: [
              { as: "id", variable: "l", field: "id" },
              { as: "current_node", variable: "l", field: "current_node" },
              { as: "status", variable: "l", field: "status" },
            ],
          },
        },
      ],
    },
  };
  const data = await api("/dsl/executeV1", dsl, "test");
  const rows = data?.[0]?.answer ?? data ?? [];
  return rows[0] ?? null;
}

async function readRow(id) {
  const dsl = {
    problem: "e2e row",
    answer: {
      steps: [
        {
          graph: {
            patterns: [
              {
                objects: [
                  {
                    idx: 0,
                    variable: "l",
                    class: "leave_request",
                    conditions: {
                      properties: {
                        operator: "logic",
                        or: [{ field: "id", operator: "=", value: id }],
                      },
                    },
                  },
                ],
              },
            ],
            pattern_logic: "and",
          },
          output: {
            to_user: true,
            fields: [
              { as: "id", variable: "l", field: "id" },
              { as: "current_node", variable: "l", field: "current_node" },
              { as: "status", variable: "l", field: "status" },
            ],
          },
        },
      ],
    },
  };
  const data = await api("/dsl/executeV1", dsl, "test");
  return (data?.[0]?.answer ?? data ?? [])[0] ?? null;
}

/**
 * Read the approval comment, which only exists once an approval has been written back.
 *
 * A NULL selected column makes the platform reject the whole query, so "the column is still null"
 * is reported as null here rather than as a failure.
 */
async function readComment(id) {
  const dsl = {
    problem: "e2e comment",
    answer: {
      steps: [
        {
          graph: {
            patterns: [
              {
                objects: [
                  {
                    idx: 0,
                    variable: "l",
                    class: "leave_request",
                    conditions: {
                      properties: {
                        operator: "logic",
                        or: [{ field: "id", operator: "=", value: id }],
                      },
                    },
                  },
                ],
              },
            ],
            pattern_logic: "and",
          },
          output: {
            to_user: true,
            fields: [{ as: "leader_comment", variable: "l", field: "leader_comment" }],
          },
        },
      ],
    },
  };
  try {
    const data = await api("/dsl/executeV1", dsl, "test");
    return ((data?.[0]?.answer ?? data ?? [])[0]?.leader_comment) ?? null;
  } catch (error) {
    if (/do not match source analysis/.test(error.message)) return null;
    throw error;
  }
}

const stamp = Date.now().toString().slice(-6);
const titleFor = (tag) => `E2E-${tag}-${stamp}`;

/** Create a run, tick it to the human step, bind the business row it produced. */
async function prepareRun(tag, { assignments } = {}) {
  const title = titleFor(tag);
  const created = await post("/runs", {
    workflowId: "wf-leave",
    requester: "rnd1",
    inputs: { s1: { title, dept: "研发部", days: "2", reason: `e2e ${tag}` } },
    ...(assignments ? { assignments } : {}),
    auto: false,
  });
  if (created.status !== 201) {
    throw new Error(`create ${tag} failed: ${created.status} ${JSON.stringify(created.body)}`);
  }
  const runId = created.body.id;
  const ticked = await post(`/runs/${runId}/tick`);
  if (ticked.status !== 200) {
    throw new Error(`tick ${tag} failed: ${ticked.status} ${JSON.stringify(ticked.body)}`);
  }
  const human = (ticked.body.steps ?? []).find((step) => step.decider === "human");
  const row = await findByTitle(title);
  if (row?.id) await post(`/runs/${runId}/acts-on`, { targetClass: "leave_request", targetId: row.id });
  const fresh = await get(`/runs/${runId}`);
  const step = (fresh.body.steps ?? []).find((item) => item.decider === "human");
  return { runId, title, businessId: row?.id ?? null, stepId: step?.id ?? human?.id, run: fresh.body };
}

// ---------------------------------------------------------------------------
// 1. Candidate resolution: the platform's governance data, read through Ontopraxis.
// ---------------------------------------------------------------------------
{
  const leader = await get("/subjects?role=DEPT_LEADER");
  const names = (leader.body.candidates ?? []).map((item) => item.principal);
  record(
    "role -> candidates",
    leader.status === 200 && names.includes("dept_leader1") && leader.body.degraded === false,
    `DEPT_LEADER => ${names.join(", ")}`,
  );

  const missing = await get("/subjects?role=NO_SUCH_ROLE_XYZ");
  record(
    "unknown role is empty, not degraded",
    missing.status === 200 &&
      (missing.body.candidates ?? []).length === 0 &&
      missing.body.degraded === false,
    `degraded=${missing.body.degraded}`,
  );
}

// ---------------------------------------------------------------------------
// 2. Pool vs pinned: the declared expression and the pin are different columns.
// ---------------------------------------------------------------------------
{
  const pool = await prepareRun("pool");
  const step = pool.run.steps.find((item) => item.decider === "human");
  record(
    "pool step keeps the declaration, no pin",
    step.assignee === "role:DEPT_LEADER" && step.assignedTo === null,
    `assignee=${step.assignee} assignedTo=${step.assignedTo}`,
  );

  const candidates = await get(`/steps/${pool.stepId}/candidates`);
  record(
    "step candidates match the role",
    candidates.status === 200 &&
      (candidates.body.candidates ?? []).some((item) => item.principal === "dept_leader1"),
    `${(candidates.body.candidates ?? []).map((i) => i.principal).join(", ")}`,
  );

  // A pool step is decidable by any member, and refused for a non-member.
  const outsider = await post(`/steps/${pool.stepId}/decide`, {
    decider: "rnd1",
    verdict: "approve",
    comment: "outsider",
  });
  record(
    "non-member cannot decide a pool step",
    outsider.status === 403 && /may decide/.test(outsider.body.error ?? ""),
    `${outsider.status} ${outsider.body.error ?? ""}`,
  );

  const after = await get(`/runs/${pool.runId}`);
  const refused = (after.body.events ?? []).filter((event) => event.kind === "step.refused");
  const target = after.body.steps.find((item) => item.decider === "human");
  record(
    "the refusal is recorded and the step is untouched",
    refused.length === 1 &&
      refused[0].payload.mode === "directory" &&
      target.status === "waiting" &&
      target.decision === null,
    `step.refused=${refused.length} mode=${refused[0]?.payload?.mode} status=${target.status}`,
  );

  // Any member may take it once it is a pool.
  const member = await post(`/steps/${pool.stepId}/decide`, {
    decider: "dept_leader1",
    verdict: "approve",
    comment: "池状审批通过",
  });
  const row = await readRow(pool.businessId);
  const comment = await readComment(pool.businessId);
  record(
    "pool step decided by a member completes and moves the business row",
    member.status === 200 &&
      member.body.status === "completed" &&
      row?.status === "已完成" &&
      comment === "池状审批通过",
    `run=${member.body.status} business=${row?.status}/${comment}`,
  );
}

// ---------------------------------------------------------------------------
// 3. Explicit assignment at creation, and its validation.
// ---------------------------------------------------------------------------
{
  const pinned = await prepareRun("pinned", { assignments: { s2: "dept_leader1" } });
  const step = pinned.run.steps.find((item) => item.decider === "human");
  record(
    "assignment at creation pins the step",
    step.assignedTo === "dept_leader1" && step.assignee === "role:DEPT_LEADER",
    `assignee=${step.assignee} assignedTo=${step.assignedTo}`,
  );

  const wrongPerson = await post("/runs", {
    workflowId: "wf-leave",
    requester: "rnd1",
    auto: false,
    assignments: { s2: "rnd1" },
  });
  record(
    "assigning a non-candidate is refused",
    wrongPerson.status === 403 && /not eligible/.test(wrongPerson.body.error ?? ""),
    `${wrongPerson.status}`,
  );

  const wrongStep = await post("/runs", {
    workflowId: "wf-leave",
    requester: "rnd1",
    auto: false,
    assignments: { s1: "dept_leader1" },
  });
  record(
    "assigning a non-human step is refused",
    wrongStep.status === 403 && /no human step/.test(wrongStep.body.error ?? ""),
    `${wrongStep.status}`,
  );

  const asRole = await post("/runs", {
    workflowId: "wf-leave",
    requester: "rnd1",
    auto: false,
    assignments: { s2: "role:DEPT_LEADER" },
  });
  record(
    "assigning a role instead of a person is refused",
    asRole.status === 403 && /must name a principal/.test(asRole.body.error ?? ""),
    `${asRole.status}`,
  );

  // The pin is what stops an otherwise eligible member.
  const other = await post(`/steps/${pinned.stepId}/decide`, {
    decider: "test",
    verdict: "approve",
    comment: "not the pinned one",
  });
  record(
    "an eligible member cannot take a pinned step",
    other.status === 403 && /assigned to dept_leader1/.test(other.body.error ?? ""),
    `${other.status} ${other.body.error ?? ""}`,
  );

  const owner = await post(`/steps/${pinned.stepId}/decide`, {
    decider: "dept_leader1",
    verdict: "approve",
    comment: "钉给本人",
  });
  const row = await readRow(pinned.businessId);
  const comment = await readComment(pinned.businessId);
  record(
    "the pinned principal decides and the row moves",
    owner.status === 200 &&
      owner.body.status === "completed" &&
      row?.status === "已完成" &&
      comment === "钉给本人",
    `run=${owner.body.status} business=${row?.status}/${comment}`,
  );
}

// ---------------------------------------------------------------------------
// 4. Reassignment: pin, clear, and refuse once executed.
// ---------------------------------------------------------------------------
{
  const target = await prepareRun("reassign");
  const before = await get(`/steps/${target.stepId}/candidates`);
  record(
    "candidates offered before assignment",
    before.status === 200 && (before.body.candidates ?? []).length > 0,
    `${(before.body.candidates ?? []).length} candidates`,
  );

  const refused = await post(`/steps/${target.stepId}/assign`, {
    principal: "rnd1",
    assignedBy: "e2e",
  });
  record(
    "assign endpoint refuses a non-candidate",
    refused.status === 400 && /may decide/.test(refused.body.error ?? ""),
    `${refused.status}`,
  );

  const assigned = await post(`/steps/${target.stepId}/assign`, {
    principal: "dept_leader1",
    assignedBy: "e2e",
  });
  record(
    "assign endpoint pins a candidate and logs it",
    assigned.status === 200 &&
      (assigned.body.steps ?? []).find((s) => s.decider === "human").assignedTo === "dept_leader1" &&
      (assigned.body.events ?? []).some(
        (event) => event.kind === "step.assigned" && event.payload.principal === "dept_leader1",
      ),
    `events=${(assigned.body.events ?? []).filter((e) => e.kind === "step.assigned").length}`,
  );

  const cleared = await post(`/steps/${target.stepId}/assign`, {
    principal: null,
    assignedBy: "e2e",
  });
  record(
    "clearing the pin restores the pool",
    cleared.status === 200 &&
      (cleared.body.steps ?? []).find((s) => s.decider === "human").assignedTo === null &&
      (cleared.body.events ?? []).filter((e) => e.kind === "step.assigned").length === 2,
    `assignedTo=${(cleared.body.steps ?? []).find((s) => s.decider === "human")?.assignedTo}`,
  );

  // Execute it, then try to move it: the answerability of an action already taken cannot change.
  await post(`/steps/${target.stepId}/decide`, {
    decider: "test",
    verdict: "approve",
    comment: "done before reassign",
  });
  const late = await post(`/steps/${target.stepId}/assign`, {
    principal: "dept_leader1",
    assignedBy: "e2e",
  });
  record(
    "an executed step cannot be reassigned",
    late.status === 400 && /no longer waiting/.test(late.body.error ?? ""),
    `${late.status} ${late.body.error ?? ""}`,
  );
}

// ---------------------------------------------------------------------------
// 5. Rejection: recorded on the ledger and written back to the business object.
// ---------------------------------------------------------------------------
{
  const target = await prepareRun("reject");
  const rejected = await post(`/steps/${target.stepId}/decide`, {
    decider: "dept_leader1",
    verdict: "reject",
    comment: "E2E 驳回",
  });
  const row = await readRow(target.businessId);
  record(
    "a rejection fails the run and writes back to the business row",
    rejected.status === 200 &&
      rejected.body.status === "failed" &&
      /Rejected by dept_leader1/.test(rejected.body.error ?? "") &&
      (row?.status === "已驳回" || row?.current_node === "结束"),
    `run=${rejected.body.status} business=${row?.status}/${row?.current_node}`,
  );
}

// ---------------------------------------------------------------------------
// 6. Reverse lookup by the reference property, and the inbox pool semantics.
// ---------------------------------------------------------------------------
{
  const target = await prepareRun("lookup");
  const found = await get(
    `/runs?targetClass=leave_request&targetId=${encodeURIComponent(target.businessId)}`,
  );
  record(
    "runs are found by reference property",
    found.status === 200 &&
      (found.body ?? []).some((run) => run.id === target.runId),
    `${(found.body ?? []).length} run(s)`,
  );

  const member = await get("/inbox?assignee=dept_leader1");
  const outsider = await get("/inbox?assignee=rnd1");
  const memberHasPool = (member.body ?? []).some((item) => item.runId === target.runId);
  const outsiderHas = (outsider.body ?? []).some((item) => item.runId === target.runId);
  record(
    "inbox shows a pool step to members only",
    member.status === 200 && memberHasPool && !outsiderHas,
    `dept_leader1=${memberHasPool} rnd1=${outsiderHas}`,
  );
}

// ---------------------------------------------------------------------------
// 7. An unbound run must say so instead of borrowing the ledger id.
// ---------------------------------------------------------------------------
{
  const title = titleFor("unbound");
  const created = await post("/runs", {
    workflowId: "wf-leave",
    requester: "rnd1",
    inputs: { s1: { title, dept: "研发部", days: "1", reason: "unbound" } },
    auto: false,
  });
  const runId = created.body.id;
  const ticked = await post(`/runs/${runId}/tick`);
  const step = (ticked.body.steps ?? []).find((item) => item.decider === "human");
  const decided = await post(`/steps/${step.id}/decide`, {
    decider: "dept_leader1",
    verdict: "approve",
    comment: "no business id bound",
  });
  const failure = (decided.body.events ?? [])
    .filter((event) => event.kind === "step.failed")
    .map((event) => event.payload.error)
    .pop();
  record(
    "an unbound approval reports the missing key, not a script error",
    decided.body.status === "failed" && /run_id/.test(failure ?? ""),
    failure ?? "no error recorded",
  );
}

// ---------------------------------------------------------------------------
const failed = results.filter((item) => !item.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
if (failed.length > 0) {
  console.log("failed:", failed.map((item) => item.name).join("; "));
  process.exitCode = 1;
}

import { requireThat, type Task } from "./contracts.js";
import { available, qualified, roster } from "./staffing.js";
import { verifyTarget } from "./resources.js";
import type { Project } from "./project.js";

interface Entry {
  id: string;
  work_id: string;
  contract_id: string;
  work_key: string;
  status: string;
  assignee: string;
  reviewer: string;
  spec: Task;
  held: boolean;
  previous_reasons: string[] | null;
}
interface BoundInput {
  slot: string;
  purpose: string;
  requirementId: string;
  revisionId?: string;
  acceptanceId?: string;
  evidenceId?: string;
  contentRef?: string;
  content?: string;
  digest?: string;
}
export async function revoke(p: Project, id: string, reason: string) {
  const ended = await p.db.query(
    `UPDATE assignment SET status='revoked'
    WHERE project_id=$1 AND id=$2 AND status NOT IN ('revoked','closed') RETURNING work_id`,
    [p.id, id],
  );
  requireThat(ended.rowCount, "STALE_ASSIGNMENT");
  await p.db.query("UPDATE work SET status='planned' WHERE id=$1", [ended.rows[0].work_id]);
  await p.db.query("UPDATE timer SET status='cancelled' WHERE assignment_id=$1 AND status='pending'", [id]);
  const external = await p.db.query(
    `SELECT e.id,e.kind FROM execution e JOIN outbox o ON e.id=o.execution_id
    WHERE e.assignment_id=$1 AND (e.status IN ('running','unknown') OR
      (e.status='queued' AND (e.submit_started_at IS NOT NULL OR o.status='leased' OR o.last_error='TRANSPORT_UNCERTAIN')))`,
    [id],
  );
  let verificationIssues = 0;
  for (const e of external.rows) {
    await p.db.query("INSERT INTO cancellation(execution_id) VALUES ($1) ON CONFLICT DO NOTHING", [e.id]);
    if (e.kind === "work") await p.verifyEffect(id, e.id);
    else await p.openIssue("verify_external_effect:" + e.id, id);
    verificationIssues++;
  }
  await p.db.query(
    `UPDATE execution SET status='cancelled',updated_at=now()
      WHERE assignment_id=$1 AND status IN ('queued','running','waiting_input','unknown')`,
    [id],
  );
  await p.db.query(
    `UPDATE outbox SET status='cancelled' WHERE execution_id IN
      (SELECT id FROM execution WHERE assignment_id=$1) AND status IN ('pending','leased')`,
    [id],
  );
  p.emit("AssignmentRevoked", { assignmentId: id, reason });
  return { cancellationRequests: external.rowCount ?? 0, verificationIssues };
}

async function resolveInputs(p: Project, entry: Entry) {
  const inputs: BoundInput[] = [];
  const reasons: string[] = [];
  const requirements = await p.db.query(
    `SELECT r.*,up.work_id AS producer_work_id,up.contract_id AS producer_contract_id
    FROM work_requirement r LEFT JOIN plan_work up ON up.id=r.producer_plan_work_id
    WHERE r.consumer_plan_work_id=$1 ORDER BY r.input_slot_key`,
    [entry.id],
  );
  for (const r of requirements.rows) {
    const input = { slot: r.input_slot_key, purpose: r.purpose, requirementId: r.id };
    if (r.evidence_key) {
      const latest = await p.db.query(
        `SELECT id,verdict, valid_until<=now() AS expired FROM evidence
        WHERE project_id=$1 AND evidence_key=$2 AND occurred_at<=now() ORDER BY source_version DESC LIMIT 1`,
        [p.id, r.evidence_key],
      );
      const fact = latest.rows[0];
      if (!fact || fact.expired || fact.verdict !== "satisfied") {
        reasons.push(r.input_slot_key + ":" + (fact?.expired ? "expired" : (fact?.verdict ?? "unknown")));
      } else inputs.push({ ...input, evidenceId: fact.id });
      continue;
    }
    const accepted = await p.db.query(
      `SELECT a.id AS acceptance_id,d.id AS revision_id,d.content_ref,d.content,d.digest
        FROM deliverable_revision d
        JOIN assignment s ON s.id=d.assignment_id
        JOIN acceptance a ON a.revision_id=d.id
        JOIN decision k ON k.id=a.id AND k.verdict='accepted'
        WHERE d.work_id=$1 AND d.item_key=$2 AND s.contract_id=$3 AND s.status<>'revoked'
          AND s.round=(SELECT max(round) FROM assignment WHERE work_id=d.work_id)
          AND decision_valid(a.id) AND inputs_valid(s.id) AND a.scope_key=$4
        ORDER BY d.revision_no DESC LIMIT 1`,
      [r.producer_work_id, r.item_key, r.producer_contract_id, r.purpose],
    );
    const row = accepted.rows[0];
    if (!row) reasons.push(r.input_slot_key + ":awaiting_acceptance");
    else
      inputs.push({
        ...input,
        revisionId: row.revision_id,
        acceptanceId: row.acceptance_id,
        contentRef: row.content_ref,
        content: row.content ?? undefined,
        digest: row.digest,
      });
  }
  return { inputs, reasons };
}

export async function liveInputs(p: Project, assignmentId: string) {
  const check = await p.db.query("SELECT inputs_valid($1) AS valid", [assignmentId]);
  return Boolean(check.rows[0].valid);
}

// Project commands and worker admission both hold the project lock. A changed
// assignee, node key, or adapter must not create a new route around an open review.
export async function effectHolds(p: Project) {
  const result = await p.db.query<{
    work_id: string;
    effect_key: string;
    execution_id: string;
    effect_outcome: "occurred" | "not_occurred" | null;
    has_ref: boolean;
    explicit: boolean;
  }>(
    `SELECT a.work_id,coalesce(c.spec->>'effectKey',w.work_key) AS effect_key,
       i.effect_execution_id AS execution_id,i.effect_outcome, e.external_ref IS NOT NULL AS has_ref,
       c.spec ? 'effectKey' AS explicit
     FROM issue i JOIN assignment a ON a.id=i.assignment_id
     JOIN execution e ON e.id=i.effect_execution_id
     JOIN work w ON w.id=a.work_id JOIN work_contract c ON c.id=a.contract_id
     WHERE i.project_id=$1 AND i.effect_execution_id IS NOT NULL
       AND (i.status='open' OR i.effect_outcome='occurred' OR
            (i.effect_outcome='not_occurred' AND NOT EXISTS (
               SELECT 1 FROM decision d JOIN decision confirmation
                 ON confirmation.project_id=d.project_id AND confirmation.subject_id=i.id
                   AND confirmation.kind='coordination' AND confirmation.verdict='not_occurred'
               WHERE d.project_id=i.project_id AND d.kind='execution'
                 AND d.subject_id=e.id AND d.verdict='retry' AND d.decided_at>=confirmation.decided_at)))
     ORDER BY i.status='open' DESC, i.effect_outcome='occurred' DESC, i.created_at`,
    [p.id],
  );
  return (workId: string, key: string) =>
    result.rows.find((h) => h.effect_key === key || (!h.effect_outcome && h.work_id === workId));
}

async function issue(p: Project, entry: Entry, actor: string, bindingId: string, inputs: BoundInput[]) {
  const target = entry.spec.execution;
  if (actor !== entry.assignee && target && "adapter" in target && p.profiles)
    await verifyTarget(p.db, p.profiles, target, p.id, actor, entry.spec);
  const result = await p.db.query(
    `INSERT INTO assignment(project_id,work_id,origin_plan_work_id,contract_id,actor_id,role_binding_id,round,accept_by,due_at)
      SELECT $1,$2,$3,$4,$5,$6,coalesce(max(round),0)+1,now()+make_interval(secs=>$7),$8
      FROM assignment WHERE work_id=$2 RETURNING id,round,accept_by,due_at`,
    [
      p.id,
      entry.work_id,
      entry.id,
      entry.contract_id,
      actor,
      bindingId,
      entry.spec.acceptWithinSeconds,
      entry.spec.dueAt,
    ],
  );
  const { id, round, accept_by, due_at } = result.rows[0];
  for (const i of inputs)
    await p.db.query(
      `INSERT INTO input_binding
    (assignment_id,requirement_id,slot_key,purpose,revision_id,acceptance_id,evidence_id)
    VALUES($1,$2,$3,$4,$5,$6,$7)`,
      [id, i.requirementId, i.slot, i.purpose, i.revisionId, i.acceptanceId, i.evidenceId],
    );
  await p.db.query("UPDATE work SET status='assigned' WHERE id=$1", [entry.work_id]);
  await p.db.query("INSERT INTO timer(assignment_id,purpose,due_at) VALUES ($1,'accept',$2)", [
    id,
    accept_by,
  ]);
  if (due_at)
    await p.db.query("INSERT INTO timer(assignment_id,purpose,due_at) VALUES ($1,'delivery',$2)", [
      id,
      due_at,
    ]);
  await p.db.query(
    "INSERT INTO notification(assignment_id,recipient_id,purpose) VALUES($1,$2,'assignment')",
    [id, actor],
  );
  const runtimeId = await p.workRuntime(id, actor, entry.spec);
  p.emit("AssignmentIssued", {
    assignmentId: id,
    workKey: entry.work_key,
    round,
    actor,
    runtimeId,
    source: target ? "node" : runtimeId ? "member" : "manual",
  });
  const execution = await p.queue(
    "work",
    actor,
    { assignmentId: id, round, contract: entry.spec, inputs },
    id,
    runtimeId ?? null,
  );
  if (entry.spec.workflow && !execution) await p.openIssue("workflow_runtime_unavailable", id);
}

export async function advance(p: Project, change?: { workId: string; actor: string }) {
  if (p.row.status !== "active") return;
  const candidates = await p.db.query<Entry>(
    `SELECT n.*,w.work_key,w.status,w.held,c.spec,r.reasons AS previous_reasons FROM plan_work n LEFT JOIN readiness r ON r.plan_work_id=n.id
    JOIN work w ON w.id=n.work_id JOIN work_contract c ON c.id=n.contract_id
    WHERE n.plan_version_id=$1 AND w.status='planned' ORDER BY w.work_key`,
    [p.row.active_plan_id],
  );
  if (change)
    requireThat(
      candidates.rows.some((t) => t.work_id === change.workId),
      "WORK_NOT_IN_PLAN",
    );
  const members = await roster(p);
  const holds = await effectHolds(p);
  for (const entry of candidates.rows) {
    const actor = change?.workId === entry.work_id ? change.actor : entry.assignee;
    const binding = await p.binding(actor, ["worker", "pm", "owner"]);
    const { inputs, reasons } = await resolveInputs(p, entry);
    const member = members.find((m) => m.actor === actor);
    const effectKey = entry.spec.effectKey ?? entry.work_key;
    const held = holds(entry.work_id, effectKey);
    // An unmarked legacy task may still be handed to a human for investigation.
    const automated = entry.spec.execution ? "adapter" in entry.spec.execution : member?.automated;
    if (held?.effect_outcome === "not_occurred") {
      if (change?.workId === entry.work_id && p.actor === p.row.owner_id) {
        await p.decision("execution", held.execution_id, "retry", "Owner authorized replacement assignment");
      } else reasons.push("effect_retry_requires_owner");
    } else if (
      held &&
      (held.effect_outcome || held.explicit || !held.has_ref || entry.spec.effectKey || automated)
    ) {
      reasons.push(held.effect_outcome ? "effect_already_occurred" : "verify_external_effect");
    }
    if (member && (!qualified(member, entry.spec) || !available(member)))
      reasons.push("assignee_unavailable");
    if (entry.held) reasons.push("withdrawn");
    if (!binding) reasons.push("no_assignee");
    if (!(await p.binding(entry.reviewer, ["pm", "owner", "reviewer"]))) reasons.push("no_reviewer");
    if (actor === entry.reviewer) reasons.push("self_review");
    const verdict =
      reasons.length === 0
        ? "satisfied"
        : reasons.every((r) => r.endsWith(":unknown"))
          ? "unknown"
          : "unsatisfied";
    await p.db.query(
      `INSERT INTO readiness(plan_work_id,verdict,reasons) VALUES($1,$2,$3)
      ON CONFLICT(plan_work_id) DO UPDATE SET verdict=$2,reasons=$3,evaluated_at=now()`,
      [entry.id, verdict, reasons],
    );
    const staffingProblem = reasons.find((reason) =>
      ["no_assignee", "no_reviewer", "assignee_unavailable"].includes(reason),
    );
    if (staffingProblem && !entry.previous_reasons?.includes(staffingProblem)) {
      p.emit("StaffingBlocked", { workKey: entry.work_key, actor, reason: staffingProblem });
    }
    if (change?.workId === entry.work_id) requireThat(binding && !reasons.length, "REASSIGNMENT_BLOCKED");
    if (binding && member && !reasons.length) {
      await issue(p, entry, actor, binding.id, inputs);
      member.assigned++;
    }
  }
}

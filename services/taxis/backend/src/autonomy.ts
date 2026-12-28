import { Refusal, requireThat, type Plan, type Policy, type Payload, type Result } from "./contracts.js";
import { activatePlan, propose, saveDraft } from "./planning.js";
import { advance, revoke } from "./dispatch.js";
import { current } from "./delivery.js";
import { ask } from "./messages.js";
import { evaluate } from "./coordination.js";
import { available, qualified, roster } from "./staffing.js";
import { Project, type Event } from "./project.js";

type Control = {
  policy_id: string;
  policy: Policy;
  remaining: number;
  added: number;
  pending: Event[];
};

export async function control(p: Project) {
  return (
    await p.db.query<Control>("SELECT * FROM autonomy WHERE project_id=$1 AND policy->>'enabled'='true'", [
      p.id,
    ])
  ).rows[0];
}

export async function configure(p: Project, policy: Policy) {
  await p.authorize("owner");
  if (policy.enabled) {
    requireThat(await p.binding(policy.pm, ["pm"]), "INVALID_PLANNER");
    const runtime = await p.db.query(
      "SELECT 1 FROM runtime_binding WHERE project_id=$1 AND actor_id=$2 AND retired_at IS NULL AND assignment_id IS NULL",
      [p.id, policy.pm],
    );
    requireThat(runtime.rowCount, "RUNTIME_UNAVAILABLE");
  }
  const saved = await p.db.query(
    `INSERT INTO autonomy(project_id,policy,remaining)
    VALUES($1,$2,$3) ON CONFLICT(project_id) DO UPDATE SET policy_id=gen_random_uuid(),
    policy=excluded.policy,remaining=excluded.remaining,pending='[]',added=0,risk_at=NULL,follow_up_at=NULL
    RETURNING policy_id`,
    [p.id, policy, policy.decisionLimit],
  );
  const policyId = saved.rows[0].policy_id;
  await p.decision("autonomy", policyId, policy.enabled ? "enabled" : "disabled", policy.instruction);
  p.emit("PolicyChanged", { policyId, policy });
  return { policyId };
}

async function context(p: Project) {
  const activePlan = (
    await p.db.query("SELECT specification FROM plan_version WHERE id=$1", [p.row.active_plan_id])
  ).rows[0]?.specification;
  const progress = await p.db.query(
    `SELECT w.work_key,w.status,a.id AS assignment_id,a.round,a.actor_id,a.status AS assignment_status,
    a.accept_by,a.due_at,r.reasons,
    coalesce((SELECT jsonb_agg(jsonb_build_object('slot',i.slot_key,'revisionId',i.revision_id,
    'acceptanceId',i.acceptance_id,'evidenceId',i.evidence_id) ORDER BY i.slot_key)
    FROM input_binding i WHERE i.assignment_id=a.id),'[]') AS inputs
    FROM work w JOIN plan_work n ON n.work_id=w.id LEFT JOIN assignment a ON a.work_id=w.id
    AND a.status NOT IN ('revoked','closed') LEFT JOIN readiness r ON r.plan_work_id=n.id
    WHERE n.plan_version_id=$1 ORDER BY w.work_key`,
    [p.row.active_plan_id],
  );
  const decisions = await p.db.query(
    `SELECT id,kind,subject_id,verdict,reason,decided_at FROM decision
    WHERE project_id=$1 ORDER BY decided_at DESC,id LIMIT 100`,
    [p.id],
  );
  const issues = await p.db.query(
    "SELECT id,assignment_id,owner_id,reason FROM issue WHERE project_id=$1 AND status='open'",
    [p.id],
  );
  const evidence = await p.db.query(
    `SELECT DISTINCT ON(evidence_key) id,evidence_key,verdict,valid_until,source_version
    FROM evidence WHERE project_id=$1 ORDER BY evidence_key,source_version DESC`,
    [p.id],
  );
  const communication = await p.db.query(
    `SELECT m.id,m.assignment_id,m.sender,m.recipient,m.topic,m.body,m.needs_reply,m.in_reply_to
    FROM work_message m JOIN assignment a ON a.id=m.assignment_id
    WHERE a.project_id=$1 AND $2 IN (m.sender,m.recipient) ORDER BY sent_at DESC LIMIT 30`,
    [p.id, p.actor],
  );
  return {
    basePlanId: p.row.active_plan_id,
    activePlan,
    progress: progress.rows,
    recentDecisions: decisions.rows,
    issues: issues.rows,
    evidence: evidence.rows,
    communication: communication.rows,
  };
}

export async function requestPlan(p: Project, data: Payload<"RequestPlan">) {
  await p.authorize("owner", "pm");
  requireThat(await p.binding(data.pm, ["owner", "pm"]), "INVALID_PLANNER");
  const planner = new Project(p.db, p.row, { domain: p.identity.domain, actor: data.pm });
  const executionId = await p.queue("plan", data.pm, {
    instruction: data.instruction,
    ...(await context(planner)),
  });
  requireThat(executionId, "RUNTIME_UNAVAILABLE");
  return { executionId };
}

export async function wake(p: Project) {
  const due = await p.db.query(
    `UPDATE autonomy SET risk_at=CASE WHEN risk_at<=now() THEN NULL ELSE risk_at END,
    follow_up_at=CASE WHEN follow_up_at<=now() THEN NULL ELSE follow_up_at END
    WHERE project_id=$1 AND (risk_at<=now() OR follow_up_at<=now()) RETURNING project_id`,
    [p.id],
  );
  if (due.rowCount) p.emit("FollowUpDue", { purpose: "goal_risk_or_scheduled_review" });
  return { skipped: !due.rowCount };
}

const triggers = new Set([
  "PolicyChanged",
  "GoalRevised",
  "EvidenceRecorded",
  "IssueOpened",
  "DecisionRevoked",
  "FeedbackRecorded",
  "ReworkLimitReached",
  "FollowUpDue",
  "MemberAnswered",
  "ProfileChanged",
  "RuntimeChanged",
  "RoleBindingChanged",
  "ProjectResumed",
  "ReplanRequested",
  "PlanRejected",
  "StaffingBlocked",
]);

export async function react(p: Project, failedPM = false) {
  const settings = await control(p);
  if (!settings || !["planning", "active", "paused"].includes(p.row.status)) return;
  const { policy, policy_id: policyId } = settings;
  // A rejected or escalated PM decision belongs in the owner's queue. Feeding it
  // back to the same PM would spin until the decision budget was exhausted.
  const signals = p.events.filter(
    (e) =>
      triggers.has(e.type) &&
      !(e.type === "IssueOpened" && (failedPM || String(e.detail.reason).startsWith("owner_decision:"))),
  );
  if (signals.some((e) => ["GoalRevised", "PolicyChanged"].includes(e.type))) {
    await p.db.query(
      `UPDATE autonomy SET risk_at=(SELECT due_at-make_interval(secs=>$2) FROM goal
      WHERE project_id=$1 AND active) WHERE project_id=$1`,
      [p.id, policy.riskWindowSeconds],
    );
  }
  const pm = new Project(p.db, p.row, { domain: p.identity.domain, actor: policy.pm });
  if (!(await pm.binding(pm.actor, ["pm"]))) {
    await p.openIssue("autonomy_pm_unavailable");
    return;
  }
  if (
    p.row.active_plan_id &&
    p.events.some((e) =>
      ["WorkFulfilled", "EvidenceRecorded", "IssueResolved", "GoalRevised", "ContributionRecorded"].includes(
        e.type,
      ),
    )
  ) {
    const goal = await p.db.query("SELECT kind FROM goal WHERE project_id=$1 AND active", [p.id]);
    if (["delivery", "deadline"].includes(goal.rows[0].kind)) {
      const evaluation = await evaluate(pm, "once");
      p.events.push(...pm.events);
      if (evaluation.complete && evaluation.verdict === "satisfied") {
        await p.db.query(
          "UPDATE autonomy SET pending='[]',follow_up_at=NULL,risk_at=NULL WHERE project_id=$1",
          [p.id],
        );
        return;
      }
      if (evaluation.complete) signals.push({ type: "GoalEvidenceMissing", detail: evaluation });
    }
  }
  const pending = [...settings.pending, ...signals].slice(-32);
  if (!pending.length) return;
  const busy = await p.db.query(
    `SELECT 1 FROM execution WHERE project_id=$1 AND context->>'policyId'=$2
    AND status IN ('queued','running') AND kind IN ('plan','steer')
    AND EXISTS(SELECT 1 FROM runtime_binding binding WHERE binding.id=execution.runtime_id AND retired_at IS NULL)`,
    [p.id, policyId],
  );
  if (p.row.status === "paused" || busy.rowCount) {
    await p.db.query("UPDATE autonomy SET pending=$2 WHERE project_id=$1", [p.id, JSON.stringify(pending)]);
    return;
  }
  if (!settings.remaining) {
    await p.openIssue("autonomy_limit:" + policyId);
    await p.db.query("UPDATE autonomy SET pending='[]',follow_up_at=NULL WHERE project_id=$1", [p.id]);
    return;
  }
  const replan = pending.findLast((e) => e.type === "ReplanRequested");
  const kind = !p.row.active_plan_id || replan ? "plan" : "steer";
  const executionId = await p.queue(kind, policy.pm, {
    ...(await context(pm)),
    policyId,
    policy,
    signals: pending,
    instruction: replan?.detail.instruction ?? policy.instruction,
    remaining: settings.remaining,
    additionalRemaining: policy.additionalTaskLimit - settings.added,
  });
  if (!executionId) {
    await p.openIssue("autonomy_runtime_unavailable");
    return;
  }
  await p.db.query("UPDATE autonomy SET remaining=remaining-1,pending='[]' WHERE project_id=$1", [p.id]);
}

export async function applyPlan(p: Project, plan: Payload<"SavePlanDraft">, settings?: Control) {
  const draft = await saveDraft(p, plan);
  if (!settings) return draft;
  await p.authorize("pm");
  const candidate = await propose(p, { draftId: draft.draftId, draftRevision: draft.draftRevision });
  const actual: Plan = (
    await p.db.query("SELECT specification FROM plan_version WHERE id=$1", [candidate.planId])
  ).rows[0].specification;
  const { policy, policy_id: policyId } = settings;
  const prior = new Set(actual.changes.map((c) => c.key));
  const added = actual.tasks.filter((t) => !prior.has(t.key)).length;
  // Only additive changes preserve the approved contracts, criteria and upstream dependencies.
  const safe = p.row.active_plan_id
    ? actual.changes.every((c) => c.action === "inherit") &&
      added > 0 &&
      settings.added + added <= policy.additionalTaskLimit
    : actual.tasks.length <= policy.initialTaskLimit;
  if (!safe || actual.tasks.some((t) => !prior.has(t.key) && (t.workflow || t.execution))) {
    await p.decision(
      "delegation",
      candidate.planId,
      "owner_required",
      "Plan exceeds delegated scope",
      policyId,
    );
    p.emit("OwnerApprovalRequired", candidate);
    return candidate;
  }
  if (p.row.active_plan_id)
    await p.db.query("UPDATE autonomy SET added=added+$2 WHERE project_id=$1", [p.id, added]);
  return activatePlan(p, candidate, policyId);
}

export async function reassign(p: Project, data: Payload<"ReassignWork">, automated = false) {
  const role = await p.authorize("owner", "pm");
  const settings = await control(p);
  const a = (
    await p.db.query("SELECT * FROM assignment WHERE project_id=$1 AND id=$2 AND round=$3", [
      p.id,
      data.assignmentId,
      data.round,
    ])
  ).rows[0];
  requireThat(a, "STALE_ASSIGNMENT");
  if (settings && (automated || role.role !== "owner")) {
    const active = await current(p, a.id, a.round);
    const member = (await roster(p)).find((m) => m.actor === data.actor);
    requireThat(
      p.actor === settings.policy.pm &&
        settings.policy.allowReassign &&
        !active.spec.workflow &&
        !active.spec.execution &&
        active.spec.requiredSkills?.length &&
        member &&
        member.actor !== a.actor_id &&
        qualified(member, active.spec) &&
        available(member) &&
        a.status !== "submitted",
      "OWNER_REQUIRED",
      403,
    );
  }
  if (a.status === "revoked") {
    const pending = await p.db.query(
      `SELECT w.id FROM work w WHERE w.id=$1 AND w.status='planned'
      AND NOT EXISTS(SELECT 1 FROM assignment WHERE work_id=w.id AND round>$2)`,
      [a.work_id, a.round],
    );
    requireThat(pending.rowCount, "STALE_ASSIGNMENT");
  } else await revoke(p, a.id, data.reason);
  await p.db.query("UPDATE work SET held=false WHERE id=$1", [a.work_id]);
  await p.decision("reassign", a.id, data.actor, data.reason);
  await advance(p, { workId: a.work_id, actor: data.actor });
  return { workId: a.work_id };
}

export async function steer(
  p: Project,
  r: Extract<Result, { kind: "steer" }>,
  executionId: string,
  settings: Control,
) {
  await p.authorize("pm");
  const d = r.decision;
  const { policy, policy_id: policyId } = settings;
  await p.decision("steering", executionId, d.action, r.reason, policyId);
  switch (d.action) {
    case "wait":
      if (d.afterSeconds)
        await p.db.query(
          "UPDATE autonomy SET follow_up_at=now()+make_interval(secs=>$2) WHERE project_id=$1",
          [p.id, d.afterSeconds],
        );
      return {};
    case "escalate":
      break;
    case "ask":
      if (policy.allowMessages) return ask(p, d);
      break;
    case "replan":
      p.emit("ReplanRequested", { instruction: d.instruction });
      return {};
    case "reassign":
      if (policy.allowReassign) {
        try {
          return await reassign(p, { ...d, reason: r.reason }, true);
        } catch (error) {
          if (!(error instanceof Refusal && error.code === "OWNER_REQUIRED")) throw error;
        }
      }
      break;
  }

  await p.decision("delegation", executionId, "owner_required", r.reason, policyId);
  return { issueId: await p.openIssue("owner_decision:" + executionId) };
}

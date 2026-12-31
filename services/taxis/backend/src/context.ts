import type pg from "pg";
import { z } from "zod";
import { measure } from "./coordination.js";
import { requireThat, type Identity } from "./contracts.js";
import { transaction } from "./database.js";
import { loadProject, type Project } from "./project.js";

const lifecycleIntent = z.enum(["terminate_project", "pause_project", "resume_project", "close_project"]);
const reason = z.string().trim().min(1).max(2000);
const request = z
  .object({
    op: z.literal("lifecycle"),
    projectId: z.string().uuid(),
    projectRevision: z.number().int().nonnegative(),
    intent: lifecycleIntent,
    parameters: z.object({ reason: reason.optional() }).strict().default({}),
  })
  .strict();

type LifecycleIntent = z.infer<typeof lifecycleIntent>;
type Blocker = {
  kind: string;
  count: number;
  next: string;
  section?: "goals" | "plan" | "tasks" | "review" | "coordination" | "decisions";
};

const actions: Record<LifecycleIntent, string> = {
  terminate_project: "TerminateProject",
  pause_project: "PauseProject",
  resume_project: "ResumeProject",
  close_project: "CloseProject",
};
const stepKeys: Record<LifecycleIntent, string> = {
  terminate_project: "terminate",
  pause_project: "pause",
  resume_project: "resume",
  close_project: "close",
};

async function invalidAcceptances(p: Project) {
  const result = await p.db.query(
    `SELECT count(DISTINCT a.id)::int AS count FROM assignment a
     JOIN plan_work n ON n.work_id=a.work_id
     JOIN deliverable_revision d ON d.assignment_id=a.id
     JOIN acceptance ac ON ac.revision_id=d.id
     JOIN decision k ON k.id=ac.id
     WHERE a.project_id=$1 AND n.plan_version_id=(SELECT active_plan_id FROM project WHERE id=$1)
       AND a.status='closed' AND k.verdict='accepted'
       AND (NOT decision_valid(ac.id) OR NOT inputs_valid(a.id))
       AND a.round=(SELECT max(round) FROM assignment WHERE work_id=a.work_id)`,
    [p.id],
  );
  return result.rows[0].count as number;
}

async function lifecycle(p: Project, data: z.output<typeof request>) {
  // Lifecycle impact can include reservations, effects and private management
  // facts. Only the project owner can inspect or confirm it.
  await p.authorize("owner");
  requireThat(data.projectRevision === p.row.rev, "STALE_REVISION");
  const counts = (
    await p.db.query(
      `SELECT
        (SELECT count(*)::int FROM work WHERE project_id=$1) AS total_work,
        (SELECT count(*)::int FROM work WHERE project_id=$1 AND status='fulfilled') AS completed_work,
        (SELECT count(*)::int FROM work WHERE project_id=$1 AND status NOT IN ('fulfilled','cancelled')) AS open_work,
        (SELECT count(*)::int FROM work WHERE project_id=$1 AND status='planned') AS planned_work,
        (SELECT count(*)::int FROM assignment WHERE project_id=$1 AND status NOT IN ('revoked','closed')) AS active_assignments,
        (SELECT count(*)::int FROM deliverable_revision d JOIN work w ON w.id=d.work_id WHERE w.project_id=$1) AS deliverables,
        (SELECT count(*)::int FROM decision WHERE project_id=$1) AS decisions,
        (SELECT count(*)::int FROM execution WHERE project_id=$1 AND kind<>'draft'
          AND status IN ('queued','running','waiting_input','unknown')) AS active_executions,
        (SELECT count(*)::int FROM execution e JOIN assignment a ON a.id=e.assignment_id
          WHERE e.project_id=$1 AND e.kind<>'draft' AND e.status IN ('queued','running','waiting_input','unknown')
            AND a.status NOT IN ('revoked','closed')) AS cancellable_executions,
        (SELECT count(*)::int FROM execution WHERE project_id=$1 AND kind<>'draft' AND status='unknown') AS unknown_executions,
        (SELECT count(*)::int FROM issue WHERE project_id=$1 AND status='open') AS open_issues,
        (SELECT count(*)::int FROM issue WHERE project_id=$1 AND status='open' AND effect_execution_id IS NULL) AS ordinary_open_issues,
        (SELECT count(*)::int FROM issue WHERE project_id=$1 AND status='open' AND effect_execution_id IS NOT NULL) AS open_effect_reviews,
        (SELECT count(*)::int FROM resource_reservation r JOIN assignment a ON a.id=r.assignment_id
          WHERE a.project_id=$1 AND r.status='confirmed') AS unsettled_reservations,
        (SELECT count(*)::int FROM coordination_item WHERE project_id=$1 AND status='pending') AS pending_coordination`,
      [p.id],
    )
  ).rows[0];
  const invalid = await invalidAcceptances(p);
  const goal = (await p.db.query("SELECT * FROM goal WHERE project_id=$1 AND active", [p.id])).rows[0];
  const periodic = Boolean(goal && ["periodic", "continuous"].includes(goal.kind));
  const health = goal && !periodic ? await measure(p, "once") : null;
  const blockers: Blocker[] = [];
  const after: Blocker[] = [];
  let stateValid = true;
  const intent = data.intent;
  const impact = {
    totalWork: counts.total_work as number,
    completedWork: counts.completed_work as number,
    openWork: counts.open_work as number,
    plannedWork: counts.planned_work as number,
    revokeAssignments: counts.active_assignments as number,
    cancelWork: counts.open_work as number,
    deliverables: counts.deliverables as number,
    decisions: counts.decisions as number,
    activeExecutions: counts.active_executions as number,
    cancellableExecutions: counts.cancellable_executions as number,
    unknownExecutions: counts.unknown_executions as number,
    openIssues: counts.open_issues as number,
    openEffectReviews: counts.open_effect_reviews as number,
    unsettledReservations: counts.unsettled_reservations as number,
    pendingCoordination: counts.pending_coordination as number,
    invalidAcceptances: invalid,
  };

  if (intent === "pause_project") {
    stateValid = p.row.status === "active";
    if (impact.activeExecutions > 0)
      after.push({
        kind: "continuing_executions",
        count: impact.activeExecutions,
        next: "monitor_execution",
        section: "plan",
      });
  }
  if (intent === "resume_project") stateValid = p.row.status === "paused";
  if (intent === "close_project") {
    stateValid = p.row.status === "active";
    if (!stateValid)
      blockers.push({
        kind: "project_not_active",
        count: 1,
        next: p.row.status === "paused" ? "ResumeProject" : "review_status",
      });
    if (!goal) blockers.push({ kind: "goal_missing", count: 1, next: "ReviseGoal", section: "goals" });
    if (periodic)
      blockers.push({ kind: "periodic_goal", count: 1, next: "evaluate_period", section: "goals" });
    if (impact.totalWork === 0)
      blockers.push({ kind: "no_work", count: 1, next: "SavePlanDraft", section: "plan" });
    if (impact.openWork > 0)
      blockers.push({ kind: "incomplete_work", count: impact.openWork, next: "complete_work", section: "plan" });
    if (invalid > 0)
      blockers.push({ kind: "invalid_acceptance", count: invalid, next: "review_inputs", section: "review" });
    if (impact.openIssues > 0)
      blockers.push({ kind: "open_issue", count: impact.openIssues, next: "ResolveIssue", section: "coordination" });
    if (impact.unsettledReservations > 0)
      blockers.push({
        kind: "unsettled_reservation",
        count: impact.unsettledReservations,
        next: "SettleReservation",
      });
    if (impact.pendingCoordination > 0)
      blockers.push({
        kind: "pending_coordination",
        count: impact.pendingCoordination,
        next: "ApplyCoordination",
      });
    if (health && ["evidence", "combined"].includes(health.goal.criterion) && (!health.fact || health.fact.expired))
      blockers.push({ kind: "goal_evidence_missing", count: 1, next: "RecordObservation", section: "goals" });
    else if (health && health.verdict !== "satisfied" && impact.openWork === 0 && invalid === 0)
      blockers.push({ kind: "goal_not_satisfied", count: 1, next: "review_goal", section: "goals" });
  }
  if (intent === "terminate_project") {
    stateValid = !["closed", "terminated"].includes(p.row.status);
    if (impact.openIssues - impact.openEffectReviews > 0)
      blockers.push({
        kind: "open_issue",
        count: impact.openIssues - impact.openEffectReviews,
        next: "ResolveIssue",
        section: "coordination",
      });
    if (impact.unsettledReservations > 0)
      blockers.push({
        kind: "unsettled_reservation",
        count: impact.unsettledReservations,
        next: "SettleReservation",
      });
    if (impact.pendingCoordination > 0)
      blockers.push({
        kind: "pending_coordination",
        count: impact.pendingCoordination,
        next: "ApplyCoordination",
      });
    if (impact.openEffectReviews > 0)
      after.push({
        kind: "external_effect_review",
        count: impact.openEffectReviews,
        next: "ResolveIssue",
        section: "coordination",
      });
    if (impact.cancellableExecutions > 0)
      after.push({
        kind: "execution_cancellation",
        count: impact.cancellableExecutions,
        next: "verify_execution_result",
        section: "plan",
      });
    if (impact.activeExecutions - impact.cancellableExecutions > 0)
      after.push({
        kind: "unmanaged_executions",
        count: impact.activeExecutions - impact.cancellableExecutions,
        next: "monitor_execution",
        section: "plan",
      });
  }

  const action = actions[intent];
  const reasonRequired = ["terminate_project", "pause_project"].includes(intent);
  const ready = stateValid && blockers.length === 0;
  const reasonPresent = Boolean(data.parameters.reason);
  const canConfirm = ready && (!reasonRequired || reasonPresent);
  const state = !stateValid
    ? "invalid_state"
    : blockers.length
      ? "needs_input"
      : canConfirm
        ? "awaiting_confirmation"
        : "needs_input";
  const clock = await p.db.query("SELECT clock_timestamp() AS at");
  return {
    projectId: p.id,
    projectRevision: p.row.rev,
    projectStatus: p.row.status,
    intent,
    action,
    generatedAt: clock.rows[0].at,
    state,
    ready,
    canConfirm,
    reasonRequired,
    reason: data.parameters.reason ?? null,
    impact,
    blockers,
    afterTermination: intent === "terminate_project" ? after : [],
    warnings: intent === "pause_project" ? after : [],
    steps: [
      {
        key: stepKeys[intent],
        action,
        state: !stateValid
          ? "invalid_state"
          : blockers.length
            ? "blocked"
            : reasonRequired && !reasonPresent
              ? "needs_input"
              : "ready",
      },
    ],
  };
}

export async function projectContext(pool: pg.Pool, identity: Identity, input: unknown) {
  const data = request.parse(input);
  return transaction(pool, async (db) => {
    await db.query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY");
    const p = await loadProject(db, data.projectId, identity, false);
    return lifecycle(p, data);
  });
}

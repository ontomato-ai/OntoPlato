import { digest } from "./contracts.js";
import type { Project } from "./project.js";

// Called under the project lock. Goal revisions, facts and work are decision inputs.
// Delivery of a message or a read-side evaluation alone must not invalidate a plan.
export async function managementState(p: Project) {
  const result = await p.db.query(
    `SELECT g.id AS goal_id, g.revision, g.due_at <= now() AS past_due,
      (SELECT jsonb_agg(f ORDER BY f.evidence_key) FROM (
        SELECT DISTINCT ON (evidence_key) id,evidence_key,verdict,valid_until,
          source_version,occurred_at,valid_until<=now() AS expired
        FROM evidence WHERE project_id=$1 ORDER BY evidence_key,source_version DESC
      ) f) AS evidence,
      (SELECT jsonb_agg(w ORDER BY w.id) FROM (
        SELECT w.id,w.status,w.held,a.id AS assignment_id,a.status AS assignment_status
        FROM plan_work n JOIN work w ON w.id=n.work_id
        LEFT JOIN assignment a ON a.work_id=w.id AND a.status NOT IN ('closed','revoked')
        WHERE n.plan_version_id=$2
      ) w) AS work,
      (SELECT jsonb_agg(ac.id ORDER BY ac.id) FROM acceptance ac JOIN decision k ON k.id=ac.id
         JOIN deliverable_revision d ON d.id=ac.revision_id JOIN plan_work n ON n.work_id=d.work_id
         WHERE n.plan_version_id=$2 AND k.verdict='accepted' AND decision_valid(ac.id)) AS approvals,
      (SELECT jsonb_agg(s ORDER BY s.period_key) FROM (
        SELECT period_key,count(*) AS entries,sum(quantity)::text AS total
        FROM goal_contribution WHERE goal_id=g.id GROUP BY period_key
      ) s) AS quantities,
      (SELECT jsonb_agg(t ORDER BY t.period_key) FROM goal_period t WHERE t.goal_id=g.id) AS periods,
      (SELECT jsonb_agg(id ORDER BY id) FROM issue WHERE project_id=$1 AND status='open') AS issues,
      (SELECT jsonb_agg(id ORDER BY id) FROM coordination_item WHERE project_id=$1 AND status='pending') AS coordination,
      (SELECT jsonb_agg(r.id ORDER BY r.id) FROM resource_reservation r JOIN assignment a ON r.assignment_id=a.id
        WHERE a.project_id=$1 AND r.status='confirmed') AS reservations
    FROM goal g WHERE g.project_id=$1 AND active`,
    [p.id, p.row.active_plan_id],
  );
  const state = result.rows[0];
  return {
    decisionBasis: digest({ plan: p.row.active_plan_id, ...state }),
    evidence: state.evidence ?? [],
    quantities: state.quantities ?? [],
    periods: state.periods ?? [],
    reservations: state.reservations ?? [],
    coordination: state.coordination ?? [],
  };
}

export async function obsoleteDecision(p: Project, context: Record<string, unknown>) {
  if (context.basePlanId !== p.row.active_plan_id) return true;
  // Plans queued before the migration lack a verifiable snapshot.
  if (!context.decisionBasis) return true;
  return context.decisionBasis !== (await managementState(p)).decisionBasis;
}

import { requireThat, type Payload } from "./contracts.js";
import { advance, revoke } from "./dispatch.js";
import type { Project } from "./project.js";

export async function observe(p: Project, data: Payload<"RecordObservation">) {
  await p.authorize("owner", "coordinator");
  requireThat(Date.parse(data.occurredAt) <= Date.now(), "FUTURE_OBSERVATION", 422);
  const saved = await p.db.query(
    `INSERT INTO evidence(project_id,evidence_key,source_id,source_version,verdict,occurred_at,valid_until)
    VALUES($1,$2,$3,$4,$5,$6,$7) RETURNING id`,
    [
      p.id,
      data.evidenceKey,
      data.sourceId,
      data.sourceVersion,
      data.verdict,
      data.occurredAt,
      data.validUntil,
    ],
  );
  const evidenceId = saved.rows[0].id;
  p.emit("EvidenceRecorded", { evidenceId });
  const consumers = await p.db.query(
    `SELECT a.id FROM assignment a WHERE a.project_id=$1
    AND a.status NOT IN ('revoked','closed') AND NOT inputs_valid(a.id)`,
    [p.id],
  );
  for (const a of consumers.rows) {
    await revoke(p, a.id, "Evidence superseded");
    await p.openIssue("invalidated_evidence", a.id);
  }
  await advance(p);
  return { evidenceId };
}

export async function measure(p: Project, period: string) {
  const goal = (await p.db.query("SELECT * FROM goal WHERE project_id=$1 AND active", [p.id])).rows[0];
  let startsAt: Date | undefined;
  if (["periodic", "continuous"].includes(goal.kind)) {
    const scope = (
      await p.db.query("SELECT * FROM goal_period WHERE goal_id=$1 AND period_key=$2", [goal.id, period])
    ).rows[0];
    requireThat(scope, "UNKNOWN_PERIOD");
    goal.evidence_key = scope.evidence_key;
    startsAt = scope.starts_at;
    goal.due_at = scope.ends_at;
  } else requireThat(period === "once", "INVALID_PERIOD");
  const works = await p.db.query(
    `SELECT w.status,c.spec,n.work_id FROM plan_work n JOIN work w ON w.id=n.work_id
   JOIN work_contract c ON c.id=n.contract_id WHERE n.plan_version_id=$1`,
    [p.row.active_plan_id],
  );
  const invalid = await p.db.query(
    `SELECT 1 FROM assignment a JOIN plan_work n ON n.work_id=a.work_id
    JOIN deliverable_revision d ON d.assignment_id=a.id JOIN acceptance ac ON ac.revision_id=d.id
    JOIN decision k ON k.id=ac.id
    WHERE n.plan_version_id=$1 AND a.status='closed' AND k.verdict='accepted'
      AND (NOT decision_valid(ac.id) OR NOT inputs_valid(a.id))
      AND a.round=(SELECT max(round) FROM assignment WHERE work_id=a.work_id) LIMIT 1`,
    [p.row.active_plan_id],
  );
  const open = await p.db.query("SELECT 1 FROM issue WHERE project_id=$1 AND status='open' LIMIT 1", [p.id]);
  const outstanding = await p.db.query(
    `SELECT 1 FROM resource_reservation r JOIN assignment a ON a.id=r.assignment_id
    WHERE a.project_id=$1 AND r.status='confirmed' UNION ALL SELECT 1 FROM coordination_item
    WHERE project_id=$1 AND status='pending' LIMIT 1`,
    [p.id],
  );
  const complete =
    works.rows.length > 0 &&
    works.rows.every((w) => w.status === "fulfilled") &&
    !invalid.rowCount &&
    !open.rowCount &&
    !outstanding.rowCount;
  const fact = goal.evidence_key
    ? (
        await p.db.query(
          `SELECT *,valid_until<=now() AS expired FROM evidence
           WHERE project_id=$1 AND evidence_key=$2
           AND ($3::timestamptz IS NULL OR (occurred_at >= $3 AND occurred_at < $4))
           ORDER BY source_version DESC LIMIT 1`,
          [p.id, goal.evidence_key, startsAt, goal.due_at],
        )
      ).rows[0]
    : null;
  let verdict = complete ? "satisfied" : "unsatisfied";
  let effectiveAt: Date | undefined;
  if (goal.criterion === "evidence" || goal.criterion === "combined") {
    verdict = !fact || fact.expired ? "unknown" : fact.verdict;
    effectiveAt = fact?.occurred_at;
  }
  if (goal.target_quantity) {
    // Use the last upward crossing. A later top-up must not turn timely delivery into a miss.
    const reached = await p.db.query(
      `WITH ledger AS (
        SELECT quantity, coalesce(occurred_at,created_at) AS at,
          sum(quantity) OVER (ORDER BY coalesce(occurred_at,created_at),created_at,id) AS running
        FROM goal_contribution WHERE goal_id=$1 AND period_key=$2
      )
      SELECT coalesce(sum(quantity),0)>=$3::numeric AS enough,
        max(at) FILTER (WHERE running >= $3 AND running - quantity < $3) AS reached_at
      FROM ledger`,
      [goal.id, period, goal.target_quantity],
    );
    const { enough, reached_at } = reached.rows[0];
    if (!enough) verdict = "unsatisfied";
    else if (goal.criterion === "quantity") verdict = "satisfied";
    if (reached_at && (!effectiveAt || reached_at > effectiveAt)) effectiveAt = reached_at;
  }
  if (goal.due_at && verdict === "satisfied" && goal.criterion === "delivery") {
    const delivery = await p.db.query(
      `SELECT max(k.decided_at) AS delivered_at FROM plan_work n
       JOIN assignment a ON a.work_id=n.work_id AND a.contract_id=n.contract_id
       JOIN deliverable_revision d ON d.assignment_id=a.id
       JOIN acceptance ac ON ac.revision_id=d.id JOIN decision k ON k.id=ac.id
       WHERE n.plan_version_id=$1 AND a.status='closed' AND k.verdict='accepted' AND decision_valid(ac.id)`,
      [p.row.active_plan_id],
    );
    effectiveAt = delivery.rows[0].delivered_at;
  }
  const onTime = goal.due_at && effectiveAt && verdict === "satisfied" ? effectiveAt <= goal.due_at : null;
  if (onTime === false && goal.late_policy === "strict") verdict = "unsatisfied";
  return { goal, verdict, fact, complete, onTime };
}

export async function evaluate(p: Project, period: string, closing = false) {
  await p.authorize(...(closing ? ["owner"] : ["owner", "pm", "coordinator"]));
  const { goal, verdict, fact, complete, onTime } = await measure(p, period);
  if (closing) {
    requireThat(
      complete && verdict === "satisfied" && !["periodic", "continuous"].includes(goal.kind),
      "GOAL_NOT_CLOSABLE",
    );
    await p.db.query("UPDATE project SET status='closed' WHERE id=$1", [p.id]);
    p.row.status = "closed";
    p.emit("ProjectClosed");
  }
  const decisionId = await p.decision("goal", goal.id, verdict, period);
  await p.db.query(
    "INSERT INTO goal_evaluation(goal_id,decision_id,period_key,verdict,on_time) VALUES($1,$2,$3,$4,$5)",
    [goal.id, decisionId, period, verdict, onTime],
  );
  if (fact)
    await p.db.query("INSERT INTO evidence_binding(decision_id,evidence_id) VALUES($1,$2)", [
      decisionId,
      fact.id,
    ]);
  p.emit("GoalEvaluated", { verdict, decisionId, period });
  return { verdict, onTime, complete, decisionId, ...(closing ? { status: "closed" } : {}) };
}

export async function checkDue(p: Project, timerId: string) {
  requireThat(p.identity.system, "SYSTEM_ONLY", 403);
  const timer = await p.db.query(
    `UPDATE timer t SET status='handled' FROM assignment a
      WHERE t.assignment_id=a.id AND t.id=$1 AND a.project_id=$2 AND t.status='pending'
      AND t.due_at<=clock_timestamp() RETURNING a.id,a.status,t.purpose`,
    [timerId, p.id],
  );
  if (!timer.rowCount) return { skipped: true };
  const a = timer.rows[0];
  if (["closed", "revoked"].includes(a.status) || (a.purpose === "accept" && a.status !== "issued"))
    return { skipped: true };
  const issueId = await p.openIssue("overdue:" + a.purpose, a.id);
  p.emit("FollowUpDue", { assignmentId: a.id, purpose: a.purpose });
  return { issueId };
}

export async function coordinate(p: Project, data: Payload<"EscalateIssue"> | Payload<"ResolveIssue">) {
  const { issueId } = data;
  await p.authorize("owner", "pm", "coordinator");
  const issue = (
    await p.db.query("SELECT * FROM issue WHERE project_id=$1 AND id=$2 AND status='open'", [p.id, issueId])
  ).rows[0];
  requireThat(issue, "ISSUE_NOT_OPEN");
  if ("target" in data) {
    const { target, reason } = data;
    requireThat(await p.binding(target, ["owner", "coordinator"]), "INVALID_COORDINATOR");
    await p.db.query("INSERT INTO escalation(issue_id,target_id,reason) VALUES($1,$2,$3)", [
      issueId,
      target,
      reason,
    ]);
    await p.db.query("UPDATE issue SET owner_id=$2 WHERE id=$1", [issueId, target]);
    p.emit("IssueEscalated", { issueId, target });
  } else {
    const { resolution: reason, effect } = data;
    requireThat(issue.owner_id === p.actor || p.actor === p.row.owner_id, "FORBIDDEN", 403);
    if (issue.effect_execution_id) {
      await p.authorize("owner");
      requireThat(effect, "VERIFY_EXTERNAL_EFFECT");
      const run = await p.db.query("SELECT status FROM execution WHERE id=$1", [issue.effect_execution_id]);
      requireThat(["unknown", "cancelled", "failed"].includes(run.rows[0].status), "EXECUTION_IN_PROGRESS");
      // Fence late receipts. A verified retry gets a fresh execution instead of polling the old run.
      await p.db.query(
        `UPDATE execution SET status=$2,updated_at=now()
         WHERE id=$1 AND status IN ('unknown','failed')`,
        [issue.effect_execution_id, effect.outcome === "occurred" ? "cancelled" : "failed"],
      );
    } else requireThat(!effect, "NOT_EFFECT_REVIEW", 422);
    const decisionId = await p.decision("coordination", issueId, effect?.outcome ?? "resolved", reason);
    await p.db.query(
      "UPDATE issue SET status='closed',resolution=$2,effect_outcome=$3,effect_evidence=$4 WHERE id=$1",
      [issueId, reason, effect?.outcome, effect?.evidenceRef],
    );
    if (issue.resume_execution_id) {
      const suspended = (
        await p.db.query(
          `SELECT e.context,a.actor_id FROM execution e
        JOIN assignment a ON a.id=e.assignment_id
        WHERE e.project_id=$1 AND e.id=$2 AND a.id=$3 AND e.kind='work'
          AND a.status='in_progress' AND inputs_valid(a.id)
          AND NOT EXISTS(SELECT 1 FROM execution pending WHERE pending.assignment_id=a.id
            AND pending.kind='work' AND pending.status IN ('queued','running','unknown'))`,
          [p.id, issue.resume_execution_id, issue.assignment_id],
        )
      ).rows[0];
      if (suspended)
        await p.queue(
          "work",
          suspended.actor_id,
          { ...suspended.context, resolution: { issueId, blocker: issue.reason, answer: reason } },
          issue.assignment_id,
        );
    }
    p.emit("IssueResolved", { issueId, decisionId });
  }
  return { issueId };
}

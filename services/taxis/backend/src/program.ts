import { requireThat, type Payload } from "./contracts.js";
import type { Project } from "./project.js";
import { current } from "./delivery.js";

export async function join(p: Project, data: Payload<"JoinProgram">) {
  const program = data.programId
    ? await p.db.query("SELECT id FROM program WHERE id=$1 AND owner_id=$2", [data.programId, p.actor])
    : await p.db.query("INSERT INTO program(title,owner_id) VALUES($1,$2) RETURNING id", [
        data.title,
        p.actor,
      ]);
  requireThat(program.rowCount, "UNKNOWN_PROGRAM", 404);
  const programId = program.rows[0].id;
  const joined = await p.db.query("UPDATE project SET program_id=$2 WHERE id=$1 AND program_id IS NULL", [
    p.id,
    programId,
  ]);
  requireThat(joined.rowCount, "ALREADY_IN_PROGRAM");
  p.emit("ProjectJoined", { programId });
  return { programId };
}

export async function coordinateProjects(p: Project, data: Payload<"CoordinateProjects">) {
  const ids = data.items.map((i) => i.projectId);
  requireThat(ids.includes(p.id) && new Set(ids).size === ids.length, "INVALID_PROJECT_SET", 422);
  const same = await p.db.query(
    `SELECT a.id,a.rev FROM project a JOIN program b ON b.id=a.program_id
    WHERE b.owner_id=$1 AND b.id=(SELECT program_id FROM project WHERE id=$2) AND a.id=ANY($3)
      AND a.status IN ('active','planning')`,
    [p.actor, p.id, ids],
  );
  requireThat(same.rowCount === ids.length, "INVALID_PROGRAM_MEMBERS", 403);
  const decisionId = await p.decision("coordination", p.id, "issued", data.reason);
  const items = [];
  for (const item of data.items) {
    const project = same.rows.find((row) => row.id === item.projectId);
    requireThat(project.rev === item.expectedRevision, "STALE_REVISION");
    const res = await p.db.query(
      `INSERT INTO coordination_item(decision_id,project_id,expected_revision,instruction)
      VALUES($1,$2,$3,$4) RETURNING id`,
      [
        decisionId,
        item.projectId,
        item.expectedRevision + (item.projectId === p.id ? 1 : 0),
        item.instruction,
      ],
    );
    items.push({ projectId: item.projectId, itemId: res.rows[0].id });
  }
  p.emit("CoordinationDecided", { decisionId });
  return { decisionId, items };
}
export async function apply(p: Project, data: Payload<"ApplyCoordination">) {
  const result = await p.db.query(
    `UPDATE coordination_item SET resolution=$3,
    status=CASE WHEN expected_revision=$4 THEN 'applied' ELSE 'conflict' END
    WHERE project_id=$1 AND id=$2 AND status='pending' RETURNING status,decision_id`,
    [p.id, data.itemId, data.resolution, p.row.rev],
  );
  requireThat(result.rowCount, "UNKNOWN_COORDINATION_ITEM");
  const item = result.rows[0];
  if (item.status === "conflict") await p.openIssue("coordination_conflict:" + data.itemId);
  p.emit("CoordinationUpdated", { itemId: data.itemId, status: item.status });
  return { status: item.status };
}

async function reference(p: Project, source: string, type: string, key: string) {
  const ref = await p.db.query(
    `INSERT INTO external_ref(source,object_type,object_id)
    VALUES($1,$2,$3) ON CONFLICT(source,object_type,object_id) DO UPDATE SET object_id=excluded.object_id RETURNING id`,
    [source, type, key],
  );
  return ref.rows[0].id;
}

export async function reserve(p: Project, data: Payload<"RecordReservation">) {
  await current(p, data.assignmentId, data.round);
  requireThat(Date.parse(data.endsAt) > Date.parse(data.startsAt), "INVALID_INTERVAL", 422);
  const resource = await reference(p, data.source, "resource", data.resource);
  const receipt = await reference(p, data.source, "reservation", data.receipt);
  const row = await p.db.query(
    `INSERT INTO resource_reservation
    (assignment_id,resource_ref_id,receipt_ref_id,quantity,unit,starts_at,ends_at,status)
    VALUES ($1,$2,$3,$4,$5,$6,$7,'confirmed') RETURNING id`,
    [data.assignmentId, resource, receipt, data.quantity, data.unit, data.startsAt, data.endsAt],
  );
  const reservationId = row.rows[0].id;
  p.emit("ReservationRecorded", { reservationId });
  return { reservationId };
}

export async function settle(p: Project, data: Payload<"SettleReservation">) {
  const res = await p.db.query(
    `UPDATE resource_reservation r SET status=$3 FROM assignment a
    WHERE r.id=$1 AND r.assignment_id=a.id AND a.project_id=$2 AND r.status='confirmed'`,
    [data.reservationId, p.id, data.status],
  );
  requireThat(res.rowCount, "UNKNOWN_RESERVATION");
  p.emit("ReservationSettled", data);
  return data;
}

export async function period(p: Project, data: Payload<"DefinePeriod">) {
  requireThat(Date.parse(data.endsAt) > Date.parse(data.startsAt), "INVALID_INTERVAL", 422);
  const row = await p.db.query(
    `INSERT INTO goal_period(goal_id,period_key,starts_at,ends_at,evidence_key)
    SELECT id,$2,$3,$4,$5 FROM goal WHERE project_id=$1 AND active AND kind IN ('periodic','continuous') RETURNING id`,
    [p.id, data.periodKey, data.startsAt, data.endsAt, data.evidenceKey],
  );
  requireThat(row.rowCount, "GOAL_NOT_PERIODIC");
  p.emit("PeriodDefined", { periodId: row.rows[0].id });
  return { periodId: row.rows[0].id };
}

export async function contribute(p: Project, data: Payload<"RecordContribution">) {
  const goal = (await p.db.query("SELECT * FROM goal WHERE project_id=$1 AND active", [p.id])).rows[0];
  requireThat(goal.unit === data.unit, "INCOMPATIBLE_UNIT", 422);
  if (data.occurredAt) requireThat(Date.parse(data.occurredAt) <= Date.now(), "FUTURE_OBSERVATION", 422);
  if (["periodic", "continuous"].includes(goal.kind)) {
    const period = await p.db.query(
      "SELECT $3::timestamptz >= starts_at AND $3::timestamptz < ends_at AS covered FROM goal_period WHERE goal_id=$1 AND period_key=$2",
      [goal.id, data.periodKey, data.occurredAt],
    );
    requireThat(period.rowCount, "UNKNOWN_PERIOD");
    // Legacy callers explicitly attribute a ledger line to a period without an event timestamp.
    if (data.occurredAt) requireThat(period.rows[0].covered, "OUTSIDE_PERIOD", 422);
  } else requireThat(data.periodKey === "once", "INVALID_PERIOD");
  if (data.reversalOf) {
    const valid = await p.db.query(
      `SELECT 1 FROM goal_contribution c WHERE c.id=$1 AND c.goal_id=$2 AND c.period_key=$3
      AND reversal_of_id IS NULL AND c.quantity+coalesce((SELECT sum(quantity) FROM goal_contribution WHERE reversal_of_id=c.id),0)>=$4::numeric`,
      [data.reversalOf, goal.id, data.periodKey, data.quantity],
    );
    requireThat(valid.rowCount, "INVALID_REVERSAL");
  }
  const res = await p.db.query(
    `INSERT INTO goal_contribution(goal_id,period_key,source_line_key,unit,quantity,reversal_of_id,occurred_at)
    VALUES($1,$2,$3,$4,$5,$6,$7) RETURNING id`,
    [
      goal.id,
      data.periodKey,
      data.sourceLineKey,
      data.unit,
      data.reversalOf ? "-" + data.quantity : data.quantity,
      data.reversalOf,
      data.occurredAt,
    ],
  );
  const contributionId = res.rows[0].id;
  p.emit("ContributionRecorded", { contributionId });
  return { contributionId };
}

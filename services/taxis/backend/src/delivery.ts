import { createHash } from "node:crypto";
import { requireThat, type Payload, type Task } from "./contracts.js";
import { advance, effectHolds, liveInputs, revoke } from "./dispatch.js";
import type { Project } from "./project.js";
import { requireAssistant } from "./resources.js";

export async function current(p: Project, assignmentId: string, round: number) {
  const record = await p.db.query(
    `SELECT a.*,c.spec,n.reviewer FROM assignment a
    JOIN work_contract c ON a.contract_id=c.id
    JOIN plan_work n ON n.work_id=a.work_id AND n.plan_version_id=$4
    JOIN role_binding r ON a.role_binding_id=r.id
    WHERE a.project_id=$1 AND a.id=$2 AND a.round=$3 AND a.status NOT IN ('closed','revoked')
      AND r.revoked_at IS NULL AND (r.valid_until IS NULL OR r.valid_until>now())`,
    [p.id, assignmentId, round, p.row.active_plan_id],
  );
  const a = record.rows[0];
  requireThat(a, "STALE_ASSIGNMENT");
  requireThat(await liveInputs(p, assignmentId), "INVALIDATED_INPUT");
  return a;
}
export async function acknowledge(p: Project, data: Payload<"StartWork">, start: boolean) {
  const a = await current(p, data.assignmentId, data.round);
  requireThat(a.actor_id === p.actor, "FORBIDDEN", 403);
  requireThat(a.status === "issued" || (start && a.status === "acknowledged"), "INVALID_STATE");
  await p.db.query("UPDATE assignment SET status=$2 WHERE id=$1", [
    a.id,
    start ? "in_progress" : "acknowledged",
  ]);
  await p.db.query(
    "UPDATE timer SET status='cancelled' WHERE assignment_id=$1 AND purpose='accept' AND status='pending'",
    [a.id],
  );
  if (start) await p.db.query("UPDATE work SET status='working' WHERE id=$1", [a.work_id]);
  p.emit(start ? "WorkStarted" : "AssignmentAcknowledged", data);
  return data;
}

export async function submit(p: Project, data: Payload<"SubmitDeliverable">, fromExecutor = false) {
  const a = await current(p, data.assignmentId, data.round);
  requireThat(a.actor_id === p.actor, "FORBIDDEN", 403);
  requireThat(["in_progress", "acknowledged"].includes(a.status), "INVALID_STATE");
  const spec: Task = a.spec;
  const hold = (await effectHolds(p))(a.work_id, spec.effectKey ?? spec.key);
  requireThat(!hold || hold.effect_outcome === "occurred", "VERIFY_EXTERNAL_EFFECT");
  requireThat(!spec.workflow || fromExecutor, "WORKFLOW_RECEIPT_REQUIRED", 403);
  requireThat(spec.outputs.includes(data.item), "UNKNOWN_OUTPUT", 422);
  const previous = await p.db.query(
    `SELECT k.verdict FROM deliverable_revision d
    LEFT JOIN acceptance ac ON ac.revision_id=d.id AND ac.invalidated_by_id IS NULL
    LEFT JOIN decision k ON k.id=ac.id WHERE d.assignment_id=$1 AND d.item_key=$2
    ORDER BY d.revision_no DESC LIMIT 1`,
    [a.id, data.item],
  );
  requireThat(!previous.rowCount || previous.rows[0].verdict === "rework", "ITEM_ALREADY_SUBMITTED");
  const draftId = "draftId" in data ? data.draftId : undefined;
  if (draftId) {
    const draft = await p.db.query(
      `SELECT b.adapter,b.agent_ref AS "agentRef" FROM execution e JOIN runtime_binding b ON b.id=e.runtime_id
       WHERE e.id=$1 AND e.project_id=$2 AND e.assignment_id=$3 AND b.draft_item=$4 AND b.actor_id=$5
       AND b.retired_at IS NULL AND e.kind='draft' AND e.status='succeeded'`,
      [draftId, p.id, a.id, data.item, p.actor],
    );
    requireThat(!fromExecutor && draft.rowCount && "content" in data && data.content.trim(), "INVALID_DRAFT");
    await requireAssistant(p, draft.rows[0]);
  }
  // A manual submission also supersedes any in-flight suggestion for this output.
  await p.db.query(
    "UPDATE runtime_binding SET retired_at=now() WHERE assignment_id=$1 AND draft_item=$2 AND retired_at IS NULL",
    [a.id, data.item],
  );
  const content = "content" in data ? data.content : undefined;
  const reference = "contentRef" in data ? data.contentRef : "taxis:" + crypto.randomUUID();
  const checksum = "digest" in data ? data.digest : createHash("sha256").update(data.content).digest("hex");
  const row = await p.db.query(
    `INSERT INTO deliverable_revision(work_id,assignment_id,item_key,revision_no,submitted_by,content_ref,digest,content,draft_execution_id)
    SELECT $1,$2,$3,coalesce(max(revision_no),0)+1,$4,$5,$6,$7,$8 FROM deliverable_revision
    WHERE work_id=$1 AND item_key=$3 RETURNING id,revision_no`,
    [a.work_id, a.id, data.item, p.actor, reference, checksum, content, draftId],
  );
  const revisionId = row.rows[0].id as string;
  const delivered = await p.db.query(
    `SELECT count(*)::int AS total FROM (
    SELECT DISTINCT ON (d.item_key) k.verdict FROM deliverable_revision d
    LEFT JOIN acceptance ac ON ac.revision_id=d.id AND ac.invalidated_by_id IS NULL
    LEFT JOIN decision k ON k.id=ac.id WHERE d.assignment_id=$1 ORDER BY d.item_key,d.revision_no DESC
    ) items WHERE verdict IS DISTINCT FROM 'rework'`,
    [a.id],
  );
  const complete = delivered.rows[0].total === spec.outputs.length;
  await p.db.query("UPDATE assignment SET status=$2 WHERE id=$1", [
    a.id,
    complete ? "submitted" : "in_progress",
  ]);
  await p.db.query("UPDATE work SET status=$2 WHERE id=$1", [a.work_id, complete ? "reviewing" : "working"]);
  p.emit("DeliverableSubmitted", { assignmentId: a.id, revisionId, item: data.item });
  await p.queue(
    "review",
    a.reviewer,
    {
      revisionId,
      round: a.round,
      item: data.item,
      contentRef: reference,
      content,
      digest: checksum,
      contract: spec,
      ruleVersion: spec.ruleVersion,
      purpose: spec.purpose,
    },
    a.id,
  );
  return { revisionId, revisionNo: row.rows[0].revision_no };
}

export async function review(p: Project, data: Payload<"AcceptWork">, approve: boolean) {
  await p.authorize("pm", "owner", "reviewer");
  const revision = (
    await p.db.query(
      `SELECT d.*,a.round FROM deliverable_revision d
    JOIN assignment a ON a.id=d.assignment_id WHERE a.project_id=$1 AND d.id=$2`,
      [p.id, data.revisionId],
    )
  ).rows[0];
  requireThat(revision, "UNKNOWN_REVISION", 404);
  const a = await current(p, revision.assignment_id, revision.round);
  requireThat(a.reviewer === p.actor && revision.submitted_by !== p.actor, "FORBIDDEN", 403);
  const previous = await p.db.query(
    `SELECT 1 FROM acceptance WHERE revision_id=$1
    UNION ALL SELECT 1 FROM deliverable_revision WHERE work_id=$2 AND item_key=$3 AND revision_no>$4`,
    [revision.id, a.work_id, revision.item_key, revision.revision_no],
  );
  requireThat(!previous.rowCount, "STALE_REVIEW");
  requireThat(data.purpose === a.spec.purpose, "WRONG_PURPOSE", 422);
  requireThat(!data.validUntil || Date.parse(data.validUntil) > Date.now(), "EXPIRED_ACCEPTANCE", 422);
  const decisionId = await p.decision(
    "acceptance",
    revision.id,
    approve ? "accepted" : "rework",
    data.reason,
    a.spec.ruleVersion,
  );
  await p.db.query("INSERT INTO acceptance(id,revision_id,scope_key,valid_until) VALUES($1,$2,$3,$4)", [
    decisionId,
    revision.id,
    data.purpose,
    data.validUntil,
  ]);
  for (const evidenceId of new Set(data.evidenceIds)) {
    const linked = await p.db.query(
      `INSERT INTO evidence_binding(decision_id,evidence_id)
      SELECT $1,id FROM evidence WHERE id=$2 AND project_id=$3 AND occurred_at<=now()
      AND (valid_until IS NULL OR valid_until>now()) AND verdict='satisfied'`,
      [decisionId, evidenceId, p.id],
    );
    requireThat(linked.rowCount, "INVALID_EVIDENCE", 422);
  }
  p.emit(approve ? "AcceptanceRecorded" : "ReworkRequested", {
    decisionId,
    revisionId: revision.id,
    assignmentId: a.id,
  });
  if (!approve) {
    await p.db.query("UPDATE assignment SET status='in_progress' WHERE id=$1", [a.id]);
    await p.db.query("UPDATE work SET status='working' WHERE id=$1", [a.work_id]);
    const attempts = await p.db.query(
      `SELECT count(*)::int AS n FROM deliverable_revision WHERE assignment_id=$1 AND item_key=$2`,
      [a.id, revision.item_key],
    );
    if (attempts.rows[0].n <= a.spec.automaticReworkLimit) {
      const inputs = await p.db.query(
        `SELECT i.slot_key AS slot,i.revision_id AS "revisionId",i.evidence_id AS "evidenceId",
        d.content_ref AS "contentRef",d.content,d.digest,i.acceptance_id AS "acceptanceId",i.purpose FROM input_binding i LEFT JOIN deliverable_revision d ON d.id=i.revision_id WHERE i.assignment_id=$1`,
        [a.id],
      );
      await p.queue(
        "work",
        a.actor_id,
        {
          assignmentId: a.id,
          round: a.round,
          contract: a.spec,
          inputs: inputs.rows,
          rework: {
            revisionId: revision.id,
            item: revision.item_key,
            reason: data.reason,
            content: revision.content,
            contentRef: revision.content_ref,
          },
        },
        a.id,
      );
    } else p.emit("ReworkLimitReached", { assignmentId: a.id, revisionId: revision.id, reason: data.reason });
    return { decisionId };
  }
  const accepted = await p.db.query(
    `SELECT count(DISTINCT d.item_key)::int AS total
    FROM deliverable_revision d JOIN acceptance ac ON d.id=ac.revision_id
    JOIN decision k ON ac.id=k.id WHERE d.assignment_id=$1 AND k.verdict='accepted'
    AND decision_valid(ac.id)`,
    [a.id],
  );
  if (accepted.rows[0].total === a.spec.outputs.length) {
    await p.db.query("UPDATE assignment SET status='closed' WHERE id=$1", [a.id]);
    await p.db.query("UPDATE timer SET status='cancelled' WHERE assignment_id=$1 AND status='pending'", [
      a.id,
    ]);
    await p.db.query("UPDATE work SET status='fulfilled' WHERE id=$1", [a.work_id]);
    p.emit("WorkFulfilled", { assignmentId: a.id });
  }
  await advance(p);
  return { decisionId };
}

export async function revokeDecision(p: Project, data: Payload<"RevokeDecision">) {
  await p.authorize("owner");
  const id = await p.decision("revocation", data.acceptanceId, "revoked", data.reason);
  const changed = await p.db.query(
    `UPDATE acceptance ac SET invalidated_by_id=$2 FROM decision k
    WHERE k.id=ac.id AND k.project_id=$1 AND k.verdict='accepted' AND ac.id=$3
      AND ac.invalidated_by_id IS NULL`,
    [p.id, id, data.acceptanceId],
  );
  requireThat(changed.rowCount, "INVALID_ACCEPTANCE");
  const affected = await p.db.query(
    `WITH RECURSIVE impact(id) AS (
    SELECT assignment_id FROM input_binding WHERE acceptance_id=$1
    UNION SELECT i.assignment_id FROM impact a JOIN deliverable_revision d ON d.assignment_id=a.id
      JOIN input_binding i ON i.revision_id=d.id)
    SELECT a.id,a.status FROM impact JOIN assignment a USING(id) WHERE a.project_id=$2`,
    [data.acceptanceId, p.id],
  );
  for (const a of affected.rows) {
    if (!["closed", "revoked"].includes(a.status)) await revoke(p, a.id, data.reason);
    await p.db.query(
      `UPDATE acceptance SET invalidated_by_id=$2 WHERE revision_id IN
      (SELECT id FROM deliverable_revision WHERE assignment_id=$1) AND invalidated_by_id IS NULL`,
      [a.id, id],
    );
    await p.openIssue("input_revoked", a.id);
  }
  await p.openIssue("acceptance_revoked:" + data.acceptanceId);
  p.emit("DecisionRevoked", { decisionId: id, acceptanceId: data.acceptanceId });
  return { decisionId: id };
}

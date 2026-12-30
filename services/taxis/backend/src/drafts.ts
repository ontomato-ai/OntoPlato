import type pg from "pg";
import { z } from "zod";
import { requireThat, type Identity, type Payload, type Task } from "./contracts.js";
import { transaction } from "./database.js";
import { current } from "./delivery.js";
import { effectHolds } from "./dispatch.js";
import { loadProject, type Project } from "./project.js";
import { assistants, requireAssistant, type Profiles } from "./resources.js";

const query = z
  .object({
    purpose: z.literal("draft"),
    projectId: z.string().uuid(),
    assignmentId: z.string().uuid(),
    round: z.number().int().positive(),
  })
  .strict();

async function materials(p: Project, assignmentId: string, round: number, forDraft = true) {
  const a = await current(p, assignmentId, round);
  requireThat(p.actor === a.actor_id, "FORBIDDEN", 403);
  requireThat(
    p.row.status === "active" &&
      (["in_progress", "acknowledged"].includes(a.status) || (!forDraft && a.status === "issued")),
    "INVALID_STATE",
  );
  const spec: Task = a.spec;
  if (forDraft) {
    const automated = await p.db.query("SELECT 1 FROM execution WHERE assignment_id=$1 AND kind='work'", [
      a.id,
    ]);
    requireThat(
      !automated.rowCount &&
        !spec.workflow &&
        !spec.effectKey &&
        !(await effectHolds(p))(a.work_id, spec.key),
      "MANUAL_WORK_REQUIRED",
      422,
    );
  }
  const latest = await p.db.query(
    `SELECT DISTINCT ON (d.item_key) d.item_key,k.verdict,k.reason,d.revision_no,
      CASE WHEN d.content IS NULL AND d.submitted_by=$3 THEN d.content_ref END AS ref,
      CASE WHEN d.content IS NULL AND d.submitted_by=$3 THEN d.digest END AS digest,
      CASE WHEN $2::boolean AND d.submitted_by=$3 THEN d.content END AS previous
     FROM deliverable_revision d
     LEFT JOIN acceptance ac ON ac.revision_id=d.id AND ac.invalidated_by_id IS NULL
     LEFT JOIN decision k ON k.id=ac.id WHERE d.assignment_id=$1 ORDER BY d.item_key,d.revision_no DESC`,
    [a.id, !forDraft, p.actor],
  );
  const outputs = spec.outputs.flatMap((item) => {
    const previous = latest.rows.find((row) => row.item_key === item);
    if (previous && previous.verdict !== "rework") return [];
    return [
      {
        item,
        rework: previous?.reason as string | undefined,
        ...(!forDraft && previous && { previous: previous.previous, revision: previous.revision_no }),
        ...(!forDraft && previous?.ref && { content_ref: previous.ref, digest: previous.digest }),
      },
    ];
  });
  // Only explicitly selected inline texts may enter an assistant's context.
  if (!forDraft) {
    const inputs = await p.db.query(
      `SELECT i.slot_key AS slot,n.title,d.item_key,d.revision_no,d.content,
       CASE WHEN d.content IS NULL THEN d.content_ref END AS content_ref,
       CASE WHEN d.content IS NULL THEN d.digest END AS digest,
       e.evidence_key,e.source_version,e.verdict,e.occurred_at
       FROM input_binding i LEFT JOIN deliverable_revision d ON d.id=i.revision_id
       LEFT JOIN assignment upstream ON upstream.id=d.assignment_id
       LEFT JOIN plan_work n ON n.id=upstream.origin_plan_work_id LEFT JOIN evidence e ON e.id=i.evidence_id
       WHERE i.assignment_id=$1 ORDER BY i.slot_key`,
      [a.id],
    );
    return { title: spec.title, criteria: spec.criteria, outputs, inputs: inputs.rows };
  }
  const inputs = await p.db.query<{ slot: string; content: string }>(
    `SELECT i.slot_key AS slot,d.content FROM input_binding i JOIN deliverable_revision d ON d.id=i.revision_id
     WHERE i.assignment_id=$1 AND d.content IS NOT NULL ORDER BY i.slot_key`,
    [a.id],
  );
  return { title: spec.title, criteria: spec.criteria, outputs, inputs: inputs.rows };
}

const deliveryQuery = query.extend({ purpose: z.literal("delivery") });
export async function readDelivery(pool: pg.Pool, identity: Identity, input: unknown) {
  const { projectId, assignmentId, round } = deliveryQuery.parse(input);
  return transaction(pool, async (db) => {
    await db.query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY");
    const p = await loadProject(db, projectId, identity, false);
    const preview = await materials(p, assignmentId, round, false);
    return { ...preview, revision: p.row.rev };
  });
}

export async function readDrafts(pool: pg.Pool, profiles: Profiles, identity: Identity, input: unknown) {
  const { projectId, assignmentId, round } = query.parse(input);
  return transaction(pool, async (db) => {
    await db.query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY");
    const p = await loadProject(db, projectId, identity, false, profiles);
    const preview = await materials(p, assignmentId, round);
    const resources = await assistants(db, profiles, p.id, p.actor);
    const result = await db.query(
      `SELECT e.id, b.draft_item AS item, b.adapter,b.agent_ref AS "agentRef", e.status,
        CASE WHEN e.status='succeeded' THEN e.result->>'content' END AS content
       FROM execution e JOIN runtime_binding b ON b.id=e.runtime_id
       WHERE e.project_id=$1 AND e.assignment_id=$2 AND e.kind='draft' AND b.actor_id=$3 AND b.retired_at IS NULL`,
      [p.id, assignmentId, p.actor],
    );
    const drafts = result.rows.filter(
      (row) =>
        resources.some((r) => r.adapter === row.adapter && r.agentRef === row.agentRef) &&
        preview.outputs.some((output) => output.item === row.item),
    );
    return { ...preview, resources, drafts, revision: p.row.rev };
  });
}

export async function requestDraft(p: Project, data: Payload<"RequestDraft">) {
  const { assignmentId, round, item, adapter, agentRef, slots, instruction } = data;
  const preview = await materials(p, assignmentId, round);
  const output = preview.outputs.find((o) => o.item === item);
  requireThat(output, "INVALID_DRAFT_ITEM", 422);
  await requireAssistant(p, { adapter, agentRef });
  const inputs = preview.inputs.filter((i) => slots.includes(i.slot));
  requireThat(inputs.length === slots.length, "INVALID_DRAFT_INPUT", 422);
  const context = {
    title: preview.title,
    criteria: preview.criteria,
    item: output.item,
    rework: output.rework,
    inputs,
    instruction,
  };
  requireThat(JSON.stringify(context).length <= 64000, "PAYLOAD_LIMIT", 413);
  const pending = await p.db.query(
    `SELECT 1 FROM runtime_binding b JOIN execution e ON e.runtime_id=b.id
     WHERE b.assignment_id=$1 AND b.draft_item=$2 AND b.retired_at IS NULL AND e.status IN ('queued','running')`,
    [assignmentId, item],
  );
  requireThat(!pending.rowCount, "DRAFT_PENDING");
  await p.db.query(
    "UPDATE runtime_binding SET retired_at=now() WHERE assignment_id=$1 AND draft_item=$2 AND retired_at IS NULL",
    [assignmentId, item],
  );
  const binding = await p.db.query(
    `INSERT INTO runtime_binding(project_id,actor_id,adapter,agent_ref,assignment_id,draft_item)
     VALUES($1,$2,$3,$4,$5,$6) RETURNING id`,
    [p.id, p.actor, adapter, agentRef, assignmentId, item],
  );
  const draftId = await p.enqueue("draft", p.actor, binding.rows[0].id, context, assignmentId);
  return { draftId };
}

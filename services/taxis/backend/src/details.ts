import type pg from "pg";
import { z } from "zod";
import { requireThat, type Identity } from "./contracts.js";
import { transaction } from "./database.js";
import { loadProject, type Project } from "./project.js";

const query = z
  .object({
    projectId: z.string().uuid(),
    kind: z.enum(["delivery", "review", "plan", "issue", "evidence"]),
    id: z.string().uuid(),
  })
  .strict();

async function revision(p: Project, id: string, review: boolean) {
  const {
    rows: [row],
  } = await p.db.query(
    `SELECT d.id, d.item_key, d.revision_no, d.submitted_at, d.submitted_by, d.content,
      CASE WHEN d.content IS NULL THEN d.content_ref END AS content_ref, d.digest,
      a.status, n.title, n.reviewer, c.spec->>'criteria' AS criteria, c.spec->>'purpose' AS purpose,
      k.reason, k.verdict, k.actor_id, k.decided_at, ac.valid_until,
      decision_valid(ac.id) AND inputs_valid(a.id) AS valid
    FROM deliverable_revision d JOIN assignment a ON a.id=d.assignment_id
    JOIN plan_work n ON n.id=a.origin_plan_work_id
    JOIN work_contract c ON c.id=a.contract_id
    LEFT JOIN acceptance ac ON ac.revision_id=d.id LEFT JOIN decision k ON k.id=ac.id
    WHERE a.project_id=$1 AND d.id=$2`,
    [p.id, id],
  );
  requireThat(row, "FORBIDDEN", 403);
  if (review) {
    requireThat(p.actor === row.reviewer && row.submitted_by !== p.actor, "FORBIDDEN", 403);
    await p.authorize("owner", "pm", "reviewer");
    requireThat(!row.verdict && !["revoked", "closed"].includes(row.status), "STALE_REVIEW");
    // Inline content and checksums for open reviews come from the governed review projection.
    delete row.content;
    delete row.digest;
  } else if (row.submitted_by !== p.actor) {
    if (row.verdict && row.reviewer === p.actor) await p.authorize("owner", "pm", "reviewer");
    else {
      requireThat(row.verdict === "accepted" && row.valid, "FORBIDDEN", 403);
      await p.authorize("owner");
    }
  }
  return row;
}

export async function details(pool: pg.Pool, identity: Identity, input: unknown) {
  const { projectId, kind, id } = query.parse(input);
  return transaction(pool, async (db) => {
    await db.query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY");
    const p = await loadProject(db, projectId, identity, false);
    if (kind === "evidence") {
      await p.authorize("owner", "pm", "coordinator");
      const result = await db.query("SELECT id,source_id FROM evidence WHERE project_id=$1 AND id=$2", [
        p.id,
        id,
      ]);
      requireThat(result.rows[0], "FORBIDDEN", 403);
      return result.rows[0];
    }
    if (kind === "plan") {
      await p.authorize("owner", "pm");
      const result = await db.query(
        `SELECT subject_id AS id, actor_id, verdict, reason, decided_at FROM decision
         WHERE project_id=$1 AND kind='plan' AND subject_id=$2`,
        [p.id, id],
      );
      requireThat(result.rows[0], "FORBIDDEN", 403);
      return result.rows[0];
    }
    if (kind === "issue") {
      const {
        rows: [issue],
      } = await db.query(
        `SELECT i.id,i.reason,i.resolution,i.status,i.owner_id,a.actor_id
        FROM issue i LEFT JOIN assignment a ON a.id=i.assignment_id
        WHERE i.project_id=$1 AND i.id=$2 AND i.effect_execution_id IS NULL`,
        [p.id, id],
      );
      requireThat(issue, "FORBIDDEN", 403);
      if (issue.actor_id !== p.actor) await p.authorize("owner", "pm", "coordinator");
      return issue;
    }
    return revision(p, id, kind === "review");
  });
}

import type pg from "pg";
import { z } from "zod";
import { digest, requireThat, type Identity } from "./contracts.js";
import { transaction } from "./database.js";
import { loadProject } from "./project.js";

const id = z.string().uuid();
const content = z
  .string()
  .trim()
  .min(1)
  .max(4000)
  .refine((v) => !v.includes("\0"));
const hint = z.string().trim().max(2000).optional();
const suggestion = z
  .object({
    command: z.enum([
      "BindRole",
      "SetRuntimeBinding",
      "SavePlanDraft",
      "ProposePlan",
      "ApprovePlan",
      "RejectPlan",
      "StartWork",
      "SubmitDeliverable",
      "AcceptWork",
      "RequestRework",
      "EvaluateGoal",
      "RecordObservation",
      "PauseProject",
      "ResumeProject",
      "TerminateProject",
      "CloseProject",
    ]),
    title: hint,
    assignee: hint,
    reviewer: hint,
    criteria: hint,
    reason: hint,
    role: hint,
  })
  .strict();
const turn = z
  .object({
    id,
    position: z.number().int().positive().max(2147483647),
    revision: z.number().int().nonnegative(),
    prompt: content,
    response: content,
    suggestion: suggestion.optional(),
  })
  .strict();
const request = z.discriminatedUnion("op", [
  z.object({ op: z.literal("list"), projectId: id }).strict(),
  z
    .object({
      op: z.literal("history"),
      projectId: id,
      threadId: id,
      before: z.number().int().positive().optional(),
    })
    .strict(),
  z.object({ op: z.literal("append"), projectId: id, threadId: id, turn }).strict(),
]);

export async function conversation(pool: pg.Pool, identity: Identity, input: unknown) {
  const data = request.parse(input);
  return transaction(pool, async (db) => {
    const p = await loadProject(db, data.projectId, identity, false);
    const owner = [p.id, p.actor];
    if (data.op === "list") {
      const list = await db.query(
        `SELECT t.thread_id AS id, left(t.prompt,48) AS title, latest.created_at AS "updatedAt"
        FROM conversation_turn t JOIN LATERAL (
          SELECT created_at FROM conversation_turn WHERE project_id=t.project_id AND actor_id=t.actor_id
          AND thread_id=t.thread_id ORDER BY position DESC LIMIT 1
        ) latest ON true WHERE t.project_id=$1 AND t.actor_id=$2 AND t.position=1
        ORDER BY latest.created_at DESC, t.thread_id`,
        owner,
      );
      return { threads: list.rows };
    }
    const scope = [...owner, data.threadId];
    if (data.op === "history") {
      const history = await db.query(
        `SELECT t.id,t.position,t.project_revision AS revision,t.prompt,t.response,t.suggestion,t.created_at AS "createdAt",
         r.command_id IS NOT NULL AS confirmed
         FROM conversation_turn t LEFT JOIN command_receipt r
           ON r.command_id=t.id AND r.project_id=t.project_id AND r.actor_id=t.actor_id
         WHERE t.project_id=$1 AND t.actor_id=$2 AND t.thread_id=$3 AND ($4::integer IS NULL OR t.position<$4)
         ORDER BY t.position DESC LIMIT 40`,
        [...scope, data.before],
      );
      return { turns: history.rows.reverse() };
    }
    // Serialize only this member's thread. A concurrent device must see the new turn before replying.
    await db.query("SELECT pg_advisory_xact_lock(hashtextextended($1,2))", [JSON.stringify(scope)]);
    const { position, id: turnId, revision, prompt, response, suggestion } = data.turn;
    const last = (
      await db.query(
        `SELECT position FROM conversation_turn WHERE project_id=$1 AND actor_id=$2 AND thread_id=$3
        ORDER BY position DESC LIMIT 1`,
        scope,
      )
    ).rows[0];
    if (position <= (last?.position ?? 0)) {
      const existing = (
        await db.query(
          `SELECT id,position,project_revision AS revision,prompt,response,suggestion FROM conversation_turn
          WHERE project_id=$1 AND actor_id=$2 AND thread_id=$3 AND position=$4`,
          [...scope, position],
        )
      ).rows[0];
      requireThat(
        existing && digest(existing) === digest({ ...data.turn, suggestion: suggestion ?? null }),
        "CONVERSATION_CHANGED",
      );
      return { id: turnId, position };
    }
    requireThat(position === (last?.position ?? 0) + 1, "CONVERSATION_CHANGED");
    requireThat(revision === p.row.rev, "STALE_REVISION");
    await db.query(
      `INSERT INTO conversation_turn(project_id,actor_id,thread_id,position,id,project_revision,prompt,response,suggestion)
       VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)`,
      [...scope, position, turnId, revision, prompt, response, suggestion],
    );
    return { id: turnId, position };
  });
}

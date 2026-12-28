import { requireThat, type Payload } from "./contracts.js";
import { current } from "./delivery.js";
import type { Project } from "./project.js";

const participants = ["owner", "pm", "worker", "reviewer", "coordinator"];

async function post(
  p: Project,
  assignmentId: string,
  recipient: string,
  topic: string,
  body: string,
  needsReply: boolean,
  resumeId?: string,
  parent?: string,
) {
  requireThat(recipient !== p.actor && (await p.binding(recipient, participants)), "INVALID_RECIPIENT");
  const saved = await p.db.query(
    `INSERT INTO work_message(assignment_id,in_reply_to,sender,recipient,topic,body,needs_reply,resume_execution_id)
    VALUES($1,$2,$3,$4,$5,$6,$7,$8) RETURNING id`,
    [assignmentId, parent, p.actor, recipient, topic, body, needsReply, resumeId],
  );
  const messageId = saved.rows[0].id;
  p.emit("MessageSent", { messageId, assignmentId, recipient, needsReply });
  const thread = await p.db.query(
    `WITH RECURSIVE chain AS (
    SELECT * FROM work_message WHERE id=$1
    UNION ALL SELECT m.* FROM work_message m JOIN chain c ON c.in_reply_to=m.id)
    SELECT id,sender,recipient,topic,body FROM chain ORDER BY sent_at`,
    [messageId],
  );
  if (needsReply) {
    // Stop two automated participants from generating unbounded conversations.
    if (thread.rows.length >= 10) await p.openIssue("conversation_limit:" + messageId, assignmentId);
    else {
      const work = (
        await p.db.query(
          `SELECT w.work_key,n.title,a.round FROM assignment a JOIN work w ON w.id=a.work_id
        JOIN plan_work n ON n.id=a.origin_plan_work_id WHERE a.id=$1 AND a.project_id=$2`,
          [assignmentId, p.id],
        )
      ).rows[0];
      await p.queue(
        "message",
        recipient,
        { messageId, assignmentId, work, thread: thread.rows },
        assignmentId,
      );
    }
  } else if (resumeId) {
    const source = (
      await p.db.query(
        `SELECT e.context,r.actor_id FROM execution e JOIN runtime_binding r ON r.id=e.runtime_id
      WHERE e.project_id=$1 AND e.assignment_id=$2 AND e.id=$3 AND e.kind='work'`,
        [p.id, assignmentId, resumeId],
      )
    ).rows[0];
    requireThat(source, "INVALID_RESUME");
    const previous = source.context.conversation ?? [];
    const conversation = [...previous, ...thread.rows];
    if (conversation.length > 24) await p.openIssue("conversation_limit:" + messageId, assignmentId);
    else await p.queue("work", source.actor_id, { ...source.context, conversation }, assignmentId);
  } else {
    p.emit("MemberAnswered", { messageId, assignmentId, recipient });
  }
  return { messageId };
}

export async function ask(p: Project, data: Payload<"AskMember">, resumeId?: string) {
  const a = await current(p, data.assignmentId, data.round);
  if (a.actor_id !== p.actor) await p.authorize("owner", "pm");
  if (p.actor !== p.row.owner_id) {
    const denied = await p.db.query(
      `SELECT 1 FROM autonomy WHERE project_id=$1 AND policy->>'enabled'='true'
      AND policy->>'allowMessages'='false' AND (policy->>'pm'=$2 OR $3)`,
      [p.id, p.actor, Boolean(resumeId)],
    );
    requireThat(!denied.rowCount, "OWNER_REQUIRED", 403);
  }
  return post(p, a.id, data.recipient, data.topic, data.message, true, resumeId);
}

export async function answer(p: Project, data: Payload<"ReplyMessage">) {
  await p.authorize(...participants);
  const row = (
    await p.db.query(
      `SELECT m.*,a.round FROM work_message m JOIN assignment a ON a.id=m.assignment_id
    WHERE m.id=$1 AND a.project_id=$2 AND m.recipient=$3 AND m.needs_reply
    AND NOT EXISTS(SELECT 1 FROM work_message n WHERE n.in_reply_to=m.id)`,
      [data.messageId, p.id, p.actor],
    )
  ).rows[0];
  requireThat(row, "MESSAGE_NOT_PENDING");
  await current(p, row.assignment_id, row.round);
  return post(
    p,
    row.assignment_id,
    row.sender,
    row.topic,
    data.message,
    data.needsReply,
    row.resume_execution_id,
    row.id,
  );
}

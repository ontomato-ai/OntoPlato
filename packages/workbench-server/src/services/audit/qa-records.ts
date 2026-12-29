import { randomUUID } from "node:crypto";
import { answerText, questionText } from "../../platform/agent-runtime/runtime";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { getPostgresPool, qualifiedTable as table } from "../../infrastructure/postgres";
import { createLogger } from "../../logging/logger";
import { assistantStore, type AssistantOwner } from "../assistant/store";

const logger = createLogger("qa-records");
const MAX_STORED_TEXT = 200_000;

/**
 * Keeps one operations-facing question and answer record per settled turn. This is an append-only compliance
 * projection: it never edits or deletes the live conversation, and a deleted conversation leaves its record here
 * until the configured retention cycle overwrites it.
 */
export async function recordSettledQaTurn(
  runId: string,
  owner: AssistantOwner,
  sessionId: string,
): Promise<boolean> {
  const turn = await assistantStore.turn(runId, owner);
  if (!turn.admitted) return false;
  let snapshot;
  try {
    snapshot = await new RuntimeClient(owner.domainId, undefined, owner.userId).run(runId);
  } catch (error) {
    const status = (error as { status?: number }).status;
    if (status === 404) return false;
    throw error;
  }
  if (snapshot.run.status === "running") return false;
  const question = questionText(snapshot.messages).slice(0, MAX_STORED_TEXT);
  const answer = answerText(snapshot).slice(0, MAX_STORED_TEXT);
  const modelName = snapshot.run.definition.modelId ?? null;
  const settledAt = snapshot.run.finishedAt ?? new Date().toISOString();
  await getPostgresPool().query(
    `INSERT INTO ${table("assistant_qa_records")}
       (id, run_id, session_id, domain_id, user_id, question, answer, status, stop_reason,
        error_message, model_name, created_at, settled_at)
     VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)
     ON CONFLICT (run_id) DO UPDATE SET
       question = EXCLUDED.question,
       answer = EXCLUDED.answer,
       status = EXCLUDED.status,
       stop_reason = EXCLUDED.stop_reason,
       error_message = EXCLUDED.error_message,
       model_name = EXCLUDED.model_name,
       settled_at = EXCLUDED.settled_at`,
    [
      randomUUID(),
      runId,
      sessionId,
      owner.domainId,
      owner.userId,
      question,
      answer,
      snapshot.run.status,
      snapshot.run.stopReason ?? null,
      snapshot.run.errorMessage ?? null,
      modelName,
      snapshot.run.createdAt,
      settledAt,
    ],
  );
  return true;
}

export async function recordSettledQaTurnSafely(
  runId: string,
  owner: AssistantOwner,
  sessionId: string,
): Promise<void> {
  try {
    await recordSettledQaTurn(runId, owner, sessionId);
  } catch (error) {
    logger.warn(
      `Question and answer record failed runId=${runId}`,
      error instanceof Error ? error : new Error(String(error)),
    );
  }
}

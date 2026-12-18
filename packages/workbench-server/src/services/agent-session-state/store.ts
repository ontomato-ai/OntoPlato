import { randomUUID } from "node:crypto";
import { AGENT_SESSION_STATE_MAX_BYTES, type AgentSessionState } from "@ontomato/contracts/agent-session-state";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { getPostgresPool as db, qualifiedTable as t } from "../../infrastructure/postgres";
import { HttpError } from "../../utils/errors";

/** The reader's conversation and the page's application; domain and owner are checked on the session row. */
export interface SessionStateScope { domainId: string; userId: string; sessionId: string; appId: string }

const missing = () => new HttpError(404, "Conversation not found", "NOT_FOUND");
const owned = `s.id=$1 AND s.domain_id=$2 AND s.owner_id=$3`;
const keys = (scope: SessionStateScope) => [scope.sessionId, scope.domainId, scope.userId, scope.appId];

async function ownsSession(scope: SessionStateScope) {
  return Boolean((await db().query(`SELECT 1 FROM ${t("assistant_sessions")} s WHERE ${owned}`, keys(scope).slice(0, 3))).rowCount);
}

export const agentSessionStateStore = {
  async read(scope: SessionStateScope): Promise<AgentSessionState> {
    const row = (await db().query<{ value: RuntimeJsonValue; revision: string | null }>(
      `SELECT st.value, st.revision FROM ${t("assistant_sessions")} s
       LEFT JOIN ${t("assistant_session_states")} st ON st.session_id=s.id AND st.app_id=$4
       WHERE ${owned}`, keys(scope))).rows[0];
    if (!row) throw missing();
    return row.revision ? { value: row.value, revision: row.revision } : { value: null, revision: null };
  },
  /** The revision check and the write are one statement, so concurrent writers on one revision cannot both win. */
  async write(scope: SessionStateScope, value: RuntimeJsonValue, expected: string | null): Promise<{ revision: string }> {
    const json = JSON.stringify(value);
    if (Buffer.byteLength(json) > AGENT_SESSION_STATE_MAX_BYTES)
      throw new HttpError(413, `Session state exceeds ${AGENT_SESSION_STATE_MAX_BYTES} bytes`, "SESSION_STATE_TOO_LARGE");
    const revision = randomUUID();
    let written;
    try {
      written = expected === null
        ? await db().query(`INSERT INTO ${t("assistant_session_states")} (session_id,app_id,revision,value)
            SELECT s.id,$4,$5,$6::jsonb FROM ${t("assistant_sessions")} s WHERE ${owned}
            ON CONFLICT (session_id,app_id) DO NOTHING`, [...keys(scope), revision, json])
        : await db().query(`UPDATE ${t("assistant_session_states")} st SET revision=$5,value=$6::jsonb,updated_at=now()
            FROM ${t("assistant_sessions")} s WHERE st.session_id=s.id AND st.app_id=$4 AND st.revision=$7 AND ${owned}`,
          [...keys(scope), revision, json, expected]);
    } catch (error) {
      // The conversation was deleted while this write was in flight: a late write never brings its state back.
      if ((error as { code?: string }).code === "23503") throw missing();
      throw error;
    }
    if (written.rowCount) return { revision };
    if (!await ownsSession(scope)) throw missing();
    throw new HttpError(412, "The session state changed; read it again before saving", "SESSION_STATE_CONFLICT");
  },
};

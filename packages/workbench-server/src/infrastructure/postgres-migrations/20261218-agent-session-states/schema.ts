import { qualifiedTable as t } from "../../postgres";
import type { QueryableClient } from "../helpers";

/**
 * A page's state for a conversation lives and dies with the conversation row; domain and owner come from it.
 * The value is `json`, not `jsonb`, so it reads back exactly as written (key order, any JSON string).
 */
export async function ensureAgentSessionStatesSchema(client: QueryableClient) {
  await client.query(`
    CREATE TABLE IF NOT EXISTS ${t("assistant_session_states")} (
      session_id uuid NOT NULL REFERENCES ${t("assistant_sessions")}(id) ON DELETE CASCADE,
      app_id text NOT NULL,
      revision uuid NOT NULL,
      value json NOT NULL,
      updated_at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (session_id, app_id)
    );
  `);
}

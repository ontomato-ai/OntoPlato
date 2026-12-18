import { qualifiedTable } from "../../postgres";
import type { QueryableClient } from "../helpers";

export async function ensurePersonalBoardsSchema(client: QueryableClient) {
  await client.query(`ALTER TABLE ${qualifiedTable("platform_home_preferences")}
    ADD COLUMN IF NOT EXISTS personal_boards jsonb NOT NULL
    DEFAULT '{"panelIds":[],"selectedPanelId":null}'::jsonb`);
  await client.query(`ALTER TABLE ${qualifiedTable("platform_home_preferences")} ADD COLUMN IF NOT EXISTS membership_id TEXT`);
  await client.query(`ALTER TABLE ${qualifiedTable("platform_application_usage")} ADD COLUMN IF NOT EXISTS membership_id TEXT`);
  await client.query(`ALTER TABLE ${qualifiedTable("platform_home_preferences")} ADD COLUMN IF NOT EXISTS membership_seq BIGINT`);
  await client.query(`ALTER TABLE ${qualifiedTable("platform_application_usage")} ADD COLUMN IF NOT EXISTS membership_seq BIGINT`);
  await client.query(`CREATE TABLE IF NOT EXISTS ${qualifiedTable("platform_home_removed_memberships")} (
    domain_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    removed_seq BIGINT NOT NULL,
    PRIMARY KEY (domain_id, user_id)
  )`);
}

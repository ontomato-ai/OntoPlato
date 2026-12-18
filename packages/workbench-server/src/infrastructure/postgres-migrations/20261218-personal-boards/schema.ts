import { qualifiedTable } from "../../postgres";
import type { QueryableClient } from "../helpers";

export async function ensurePersonalBoardsSchema(client: QueryableClient) {
  await client.query(`ALTER TABLE ${qualifiedTable("platform_home_preferences")}
    ADD COLUMN IF NOT EXISTS personal_boards jsonb NOT NULL
    DEFAULT '{"panelIds":[],"selectedPanelId":null}'::jsonb`);
}

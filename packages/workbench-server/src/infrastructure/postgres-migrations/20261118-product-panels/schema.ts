import { qualifiedTable as t } from "../../postgres";
import type { QueryableClient } from "../helpers";

export async function ensureProductPanelsSchema(client: QueryableClient) {
  await client.query(`CREATE TABLE IF NOT EXISTS ${t("product_panel_entry_dependencies")} (
    domain_id text NOT NULL, panel_id text NOT NULL, dependencies jsonb NOT NULL,
    PRIMARY KEY (domain_id, panel_id))`);
  await client.query(`CREATE INDEX IF NOT EXISTS product_panel_entry_dependencies_reverse
    ON ${t("product_panel_entry_dependencies")} USING gin (dependencies jsonb_path_ops)`);
  await client.query(`CREATE TABLE IF NOT EXISTS ${t("product_bound_entry_panel_dependencies")} (
    domain_id text NOT NULL, entry_id text NOT NULL, panel_id text NOT NULL,
    inputs jsonb NOT NULL, dependencies jsonb NOT NULL,
    PRIMARY KEY (domain_id, entry_id))`);
  await client.query(`CREATE INDEX IF NOT EXISTS product_bound_entry_panel_dependencies_reverse
    ON ${t("product_bound_entry_panel_dependencies")} USING gin (dependencies jsonb_path_ops)`);
}

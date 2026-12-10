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
  await client.query(`CREATE TABLE IF NOT EXISTS ${t("product_publication_outbox")} (domain_id text NOT NULL,bundle_id text,release_id text);
    ALTER TABLE ${t("product_publication_outbox")}
      DROP CONSTRAINT IF EXISTS product_publication_outbox_pkey,
      ALTER COLUMN bundle_id DROP NOT NULL,
      ALTER COLUMN release_id DROP NOT NULL,
      ADD COLUMN IF NOT EXISTS dependency_sequence bigint GENERATED ALWAYS AS IDENTITY,
      ADD COLUMN IF NOT EXISTS dependency_change jsonb;
    CREATE UNIQUE INDEX IF NOT EXISTS product_publication_outbox_bundle ON ${t("product_publication_outbox")} (domain_id,bundle_id);
    CREATE INDEX IF NOT EXISTS product_publication_outbox_dependencies ON ${t("product_publication_outbox")} (domain_id,dependency_sequence)
      WHERE dependency_change IS NOT NULL`);
}

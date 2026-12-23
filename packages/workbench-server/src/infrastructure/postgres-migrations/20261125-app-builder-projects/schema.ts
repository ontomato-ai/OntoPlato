import { qualifiedTable as t } from "../../postgres";
import type { QueryableClient } from "../helpers";

/**
 * Schema for application-scoped builder projects ("one project is one application").
 * - `app_builder_projects`: binds each domain application (or author/coauthor unpublished draft)
 *   to its single shared git workspace and tracks the last synchronized live fingerprint/commit.
 * - `app_builder_releases`: records each publish/rollback commit for an application.
 *
 * Legacy `app_builder_owned_resources` is no longer created on fresh installs; existing installs
 * migrate it one-way into Java `governed_product_object.owner_app_id` and drop it only after
 * every row is verified migrated or reconciled.
 */
export async function ensureAppBuilderProjectsSchema(client: QueryableClient) {
  await client.query(`
    CREATE TABLE IF NOT EXISTS ${t("app_builder_projects")} (
      domain_id text NOT NULL,
      app_id text NOT NULL,
      workspace_id uuid NOT NULL UNIQUE,
      created_by text NOT NULL,
      coauthor_ids jsonb NOT NULL DEFAULT '[]'::jsonb,
      draft_meta jsonb NULL,
      last_synced_fingerprint jsonb NULL,
      last_synced_commit text NULL,
      created_at timestamptz NOT NULL DEFAULT now(),
      updated_at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (domain_id, app_id)
    );
    ALTER TABLE ${t("app_builder_projects")}
      ADD COLUMN IF NOT EXISTS coauthor_ids jsonb NOT NULL DEFAULT '[]'::jsonb;
    CREATE INDEX IF NOT EXISTS app_builder_projects_creator_draft_idx
      ON ${t("app_builder_projects")} (domain_id, created_by)
      WHERE draft_meta IS NOT NULL;
    CREATE INDEX IF NOT EXISTS app_builder_projects_coauthors_draft_idx
      ON ${t("app_builder_projects")} USING gin (coauthor_ids)
      WHERE draft_meta IS NOT NULL;
    CREATE TABLE IF NOT EXISTS ${t("app_builder_releases")} (
      id uuid PRIMARY KEY,
      domain_id text NOT NULL,
      app_id text NOT NULL,
      commit_id text NOT NULL,
      hosted_release_id uuid NULL,
      published_by text NOT NULL,
      created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS app_builder_releases_app_idx
      ON ${t("app_builder_releases")} (domain_id, app_id, created_at DESC);
  `);
}

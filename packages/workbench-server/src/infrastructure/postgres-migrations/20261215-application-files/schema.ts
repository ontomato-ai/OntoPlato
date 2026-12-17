import { qualifiedTable as t } from "../../postgres";
import type { QueryableClient } from "../helpers";

/** Personal application data is independent of source releases and conversation retention. */
export async function ensureApplicationFilesSchema(client: QueryableClient) {
  await client.query(`
    CREATE TABLE IF NOT EXISTS ${t("application_file_spaces")} (
      domain_id text NOT NULL, app_id text NOT NULL, owner_id text NOT NULL,
      used_bytes bigint NOT NULL DEFAULT 0 CHECK (used_bytes >= 0),
      PRIMARY KEY (domain_id, app_id, owner_id)
    );
    CREATE TABLE IF NOT EXISTS ${t("application_files")} (
      domain_id text NOT NULL, app_id text NOT NULL, owner_id text NOT NULL,
      path text COLLATE "C" NOT NULL, revision uuid NOT NULL,
      mime text NOT NULL, size bigint NOT NULL CHECK (size >= 0), bytes bytea NOT NULL,
      updated_at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (domain_id, app_id, owner_id, path),
      FOREIGN KEY (domain_id, app_id, owner_id)
        REFERENCES ${t("application_file_spaces")} (domain_id, app_id, owner_id)
    );
    CREATE TABLE IF NOT EXISTS ${t("application_file_access")} (
      id uuid PRIMARY KEY, token_hash text UNIQUE NOT NULL,
      domain_id text NOT NULL, app_id text NOT NULL, owner_id text NOT NULL,
      prefix text NOT NULL, expires_at timestamptz NOT NULL,
      FOREIGN KEY (domain_id, app_id, owner_id)
        REFERENCES ${t("application_file_spaces")} (domain_id, app_id, owner_id)
    );
    CREATE INDEX IF NOT EXISTS application_file_access_expiry_idx
      ON ${t("application_file_access")} (expires_at);
  `);
}

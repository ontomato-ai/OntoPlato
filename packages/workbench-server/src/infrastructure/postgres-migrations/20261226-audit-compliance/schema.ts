import { qualifiedTable as t } from "../../postgres";
import type { QueryableClient } from "../helpers";

/**
 * Compliance records are independent of the live conversations and runtime history they describe: deleting a
 * conversation or expiring a run must not erase the operator's audit trail or its question and answer record.
 */
export async function ensureAuditComplianceSchema(client: QueryableClient) {
  await client.query(`
    CREATE TABLE IF NOT EXISTS ${t("audit_events")} (
      id uuid PRIMARY KEY,
      occurred_at timestamptz NOT NULL DEFAULT now(),
      category text NOT NULL,
      action text NOT NULL,
      outcome text NOT NULL DEFAULT 'success',
      source text NOT NULL DEFAULT 'workbench',
      user_id text,
      login_code text,
      user_name text,
      domain_id text,
      method text,
      path text,
      status_code integer,
      ip_address text,
      user_agent text,
      resource_type text,
      resource_id text,
      file_names jsonb NOT NULL DEFAULT '[]'::jsonb,
      details jsonb NOT NULL DEFAULT '{}'::jsonb,
      duration_ms integer
    );
    CREATE INDEX IF NOT EXISTS audit_events_occurred_idx
      ON ${t("audit_events")} (occurred_at DESC);
    CREATE INDEX IF NOT EXISTS audit_events_domain_occurred_idx
      ON ${t("audit_events")} (domain_id, occurred_at DESC);
    CREATE INDEX IF NOT EXISTS audit_events_category_occurred_idx
      ON ${t("audit_events")} (category, occurred_at DESC);
    CREATE INDEX IF NOT EXISTS audit_events_action_occurred_idx
      ON ${t("audit_events")} (action, occurred_at DESC);

    CREATE TABLE IF NOT EXISTS ${t("audit_archive_batches")} (
      id uuid PRIMARY KEY,
      domain_id text,
      created_at timestamptz NOT NULL DEFAULT now(),
      period_start timestamptz NOT NULL,
      period_end timestamptz NOT NULL,
      record_count integer NOT NULL CHECK (record_count >= 0),
      file_name text NOT NULL UNIQUE,
      size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
      sha256 text NOT NULL
    );
    CREATE INDEX IF NOT EXISTS audit_archive_batches_created_idx
      ON ${t("audit_archive_batches")} (created_at DESC);
    ALTER TABLE ${t("audit_archive_batches")} ADD COLUMN IF NOT EXISTS domain_id text;
    CREATE INDEX IF NOT EXISTS audit_archive_batches_domain_created_idx
      ON ${t("audit_archive_batches")} (domain_id, created_at DESC);

    CREATE TABLE IF NOT EXISTS ${t("assistant_qa_records")} (
      id uuid PRIMARY KEY,
      run_id uuid NOT NULL UNIQUE,
      session_id uuid NOT NULL,
      domain_id text NOT NULL,
      user_id text,
      question text NOT NULL DEFAULT '',
      answer text NOT NULL DEFAULT '',
      status text NOT NULL,
      stop_reason text,
      error_message text,
      model_name text,
      created_at timestamptz NOT NULL DEFAULT now(),
      settled_at timestamptz
    );
    CREATE INDEX IF NOT EXISTS assistant_qa_records_created_idx
      ON ${t("assistant_qa_records")} (created_at DESC);
    CREATE INDEX IF NOT EXISTS assistant_qa_records_domain_created_idx
      ON ${t("assistant_qa_records")} (domain_id, created_at DESC);

    CREATE TABLE IF NOT EXISTS ${t("compliance_retention_state")} (
      policy text PRIMARY KEY,
      last_run_at timestamptz,
      last_archived integer NOT NULL DEFAULT 0,
      last_deleted integer NOT NULL DEFAULT 0,
      last_error text,
      updated_at timestamptz NOT NULL DEFAULT now()
    );
  `);
}

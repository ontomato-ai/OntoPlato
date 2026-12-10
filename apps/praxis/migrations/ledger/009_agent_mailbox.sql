-- Pull-based Agent work. Mailbox items can be produced by triggers, workflows,
-- or other agents without requiring a Workflow Run of their own.

CREATE TABLE IF NOT EXISTS _agent_mailbox_item (
  id uuid PRIMARY KEY,
  idempotency_key text NOT NULL UNIQUE,
  agent_id text NOT NULL,
  instruction text NOT NULL,
  output_mode text NOT NULL DEFAULT 'text',
  timeout_ms integer NOT NULL DEFAULT 90000,
  source_kind text NOT NULL DEFAULT 'external',
  source_ref text,
  execute_as text,
  on_behalf_of text,
  input jsonb NOT NULL DEFAULT '{}'::jsonb,
  status text NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending','running','waiting_input','completed','failed','cancelled')),
  attempt integer NOT NULL DEFAULT 0,
  lease_until timestamptz,
  session_id text,
  agent_run_id text,
  question jsonb,
  result jsonb,
  error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz
);

CREATE INDEX IF NOT EXISTS agent_mailbox_pending
  ON _agent_mailbox_item (created_at)
  WHERE status = 'pending';

DROP VIEW IF EXISTS agent_mailbox_item;
CREATE VIEW agent_mailbox_item AS
SELECT id::text AS id,
       idempotency_key,
       agent_id,
       instruction,
       output_mode,
       timeout_ms,
       source_kind,
       source_ref,
       execute_as,
       on_behalf_of,
       input::text AS input,
       status,
       attempt,
       session_id,
       agent_run_id,
       question::text AS question,
       result::text AS result,
       error,
       created_at,
       updated_at,
       completed_at
  FROM _agent_mailbox_item;

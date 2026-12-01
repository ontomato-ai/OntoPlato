-- One Case per run: the temporary workflow's form and its step-to-step payload.
-- The clean view is read-only for Ontomato; writes go through the ledger methods.
CREATE TABLE IF NOT EXISTS _case (
  run_id uuid PRIMARY KEY REFERENCES _workflow_run(id) ON DELETE CASCADE,
  workflow_id text NOT NULL,
  form_schema jsonb NOT NULL DEFAULT '{}'::jsonb,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  status text NOT NULL DEFAULT 'open',
  current_step text,
  requester text NOT NULL,
  assignee text,
  acts_on_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS case_status ON _case (status);
CREATE INDEX IF NOT EXISTS case_assignee ON _case (assignee) WHERE status = 'open';

CREATE OR REPLACE VIEW workflow_case AS
SELECT run_id::text AS id,
       run_id::text AS run_id,
       workflow_id,
       form_schema::text AS form_schema,
       payload::text AS payload,
       status,
       current_step,
       requester,
       assignee,
       acts_on_refs::text AS acts_on_refs,
       created_at,
       updated_at
  FROM _case;

-- Step-level Case metadata: bindings and the case-scoped flag are part of the frozen run.
ALTER TABLE _step_run ADD COLUMN IF NOT EXISTS input_bindings jsonb NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE _step_run ADD COLUMN IF NOT EXISTS locked jsonb NOT NULL DEFAULT '[]'::jsonb;
ALTER TABLE _step_run ADD COLUMN IF NOT EXISTS case_scoped boolean NOT NULL DEFAULT false;

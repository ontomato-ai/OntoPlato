-- Agent-backed actor selection is asynchronous. The request outlives the HTTP tick that created it,
-- so a worker can retry/refuse without holding the workflow engine open.

ALTER TABLE _step_run DROP CONSTRAINT IF EXISTS step_run_invocation_mode_check;
ALTER TABLE _step_run
  ADD CONSTRAINT step_run_invocation_mode_check
  CHECK (invocation_mode IN ('manual', 'automatic'));

CREATE TABLE IF NOT EXISTS _assignment_request (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES _workflow_run(id) ON DELETE CASCADE,
  step_id uuid NOT NULL UNIQUE REFERENCES _step_run(id) ON DELETE CASCADE,
  policy jsonb NOT NULL,
  status text NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'running', 'completed', 'failed')),
  attempt integer NOT NULL DEFAULT 0,
  lease_until timestamptz,
  proposal jsonb,
  error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS assignment_request_pending
  ON _assignment_request (created_at)
  WHERE status = 'pending';

DROP VIEW IF EXISTS assignment_request;
CREATE VIEW assignment_request AS
SELECT id::text AS id,
       run_id::text AS run_id,
       step_id::text AS step_id,
       policy::text AS policy,
       status,
       attempt,
       proposal::text AS proposal,
       error,
       created_at,
       updated_at
  FROM _assignment_request;

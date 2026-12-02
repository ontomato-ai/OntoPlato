-- Actor policy is the routing rule for a step; invocation mode says whether the selected actor
-- is waited for manually or invoked automatically. Existing runs remain none/manual.

ALTER TABLE _step_run
  ADD COLUMN IF NOT EXISTS actor_policy jsonb NOT NULL DEFAULT '{"mode":"none"}'::jsonb;

ALTER TABLE _step_run
  ADD COLUMN IF NOT EXISTS invocation_mode text NOT NULL DEFAULT 'manual';

ALTER TABLE _step_run
  ADD CONSTRAINT step_run_invocation_mode_check
  CHECK (invocation_mode IN ('manual', 'automatic'));

DROP VIEW IF EXISTS step_run;

CREATE VIEW step_run AS
SELECT id::text AS id,
       run_id::text AS run_id,
       ordinal,
       step_ref,
       decider,
       status,
       capability_ref,
       capability_hash,
       executor,
       assignee,
       assigned_to,
       actor_policy::text AS actor_policy,
       invocation_mode,
       input::text AS input,
       input_hash,
       decision::text AS decision,
       output::text AS output,
       attempt,
       error,
       started_at,
       ended_at
  FROM _step_run;

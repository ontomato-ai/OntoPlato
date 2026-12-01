-- One domain's ledger, applied with search_path set to that domain's schema.
--
-- Physical tables carry a leading underscore; the clean names are read-only views shaped for
-- Ontomato: uuid becomes text (a class primary key must be varchar) and jsonb becomes text
-- (the ontology has no json type). Writes never go through the views.

CREATE TABLE IF NOT EXISTS _workflow_run (
  id uuid PRIMARY KEY,
  template_ref text NOT NULL,
  template_hash text NOT NULL,
  schema_ref text,
  status text NOT NULL,
  requester text NOT NULL,
  executor text,
  goal_text text,
  trigger_ref text,
  trigger_key text,
  parent_run_id uuid,
  branch_id text NOT NULL DEFAULT 'main',
  acts_on_class text,
  acts_on_id text,
  acts_on_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
  started_at timestamptz,
  ended_at timestamptz,
  error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- Trigger idempotency: the same trigger instance may fire many times, but only one run exists.
CREATE UNIQUE INDEX IF NOT EXISTS workflow_run_trigger_key
  ON _workflow_run (trigger_key)
  WHERE trigger_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS workflow_run_status_created
  ON _workflow_run (status, created_at DESC);
-- Reverse lookup "this object's process progress" by reference property.
CREATE INDEX IF NOT EXISTS workflow_run_acts_on
  ON _workflow_run (acts_on_class, acts_on_id, created_at DESC);

CREATE TABLE IF NOT EXISTS _step_run (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES _workflow_run(id) ON DELETE CASCADE,
  ordinal integer NOT NULL,
  step_ref text NOT NULL,
  decider text NOT NULL,
  status text NOT NULL,
  capability_ref text,
  capability_hash text,
  executor text,
  assignee text,
  input jsonb NOT NULL DEFAULT '{}'::jsonb,
  input_hash text,
  decision jsonb,
  output jsonb,
  attempt integer NOT NULL DEFAULT 0,
  error text,
  started_at timestamptz,
  ended_at timestamptz,
  UNIQUE (run_id, step_ref)
);

CREATE INDEX IF NOT EXISTS step_run_run_ordinal ON _step_run (run_id, ordinal);
CREATE INDEX IF NOT EXISTS step_run_status ON _step_run (status);
CREATE INDEX IF NOT EXISTS step_run_assignee ON _step_run (assignee) WHERE status = 'waiting';

CREATE TABLE IF NOT EXISTS _step_depends_on (
  step_id uuid NOT NULL REFERENCES _step_run(id) ON DELETE CASCADE,
  depends_on_step_id uuid NOT NULL REFERENCES _step_run(id) ON DELETE CASCADE,
  PRIMARY KEY (step_id, depends_on_step_id)
);

-- Append-only. seq is scoped to the run and assigned under the run's advisory lock.
CREATE TABLE IF NOT EXISTS _run_event (
  id bigserial PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES _workflow_run(id) ON DELETE CASCADE,
  step_id uuid,
  seq bigint NOT NULL,
  kind text NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (run_id, seq)
);

CREATE INDEX IF NOT EXISTS run_event_run_seq ON _run_event (run_id, seq);

CREATE TABLE IF NOT EXISTS _approval_decision (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES _workflow_run(id) ON DELETE CASCADE,
  step_id uuid NOT NULL REFERENCES _step_run(id) ON DELETE CASCADE,
  decider text NOT NULL,
  verdict text NOT NULL,
  comment text,
  at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS approval_decision_step ON _approval_decision (step_id, at);

CREATE TABLE IF NOT EXISTS _model_decision (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES _workflow_run(id) ON DELETE CASCADE,
  step_id uuid NOT NULL REFERENCES _step_run(id) ON DELETE CASCADE,
  model_ref text NOT NULL,
  harness_ref text,
  chosen_capability_ref text,
  rationale text,
  token_usage jsonb,
  at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS model_decision_step ON _model_decision (step_id, at);

CREATE TABLE IF NOT EXISTS _context_assembly (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES _workflow_run(id) ON DELETE CASCADE,
  step_id uuid,
  model_ref text NOT NULL,
  included_properties jsonb NOT NULL DEFAULT '[]'::jsonb,
  redacted_properties jsonb NOT NULL DEFAULT '[]'::jsonb,
  sensitivity_ceiling text,
  at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS context_assembly_run ON _context_assembly (run_id, at);

-- ---------------------------------------------------------------------------
-- Read-only projections. Ontomato routes classes to these names; the physical
-- table names never appear in an ontology.
-- ---------------------------------------------------------------------------

CREATE OR REPLACE VIEW workflow_run AS
SELECT id::text AS id,
       template_ref,
       template_hash,
       schema_ref,
       status,
       requester,
       executor,
       goal_text,
       trigger_ref,
       trigger_key,
       parent_run_id::text AS parent_run_id,
       branch_id,
       acts_on_class,
       acts_on_id,
       acts_on_refs::text AS acts_on_refs,
       started_at,
       ended_at,
       error,
       created_at,
       updated_at
  FROM _workflow_run;

CREATE OR REPLACE VIEW step_run AS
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
       input::text AS input,
       input_hash,
       decision::text AS decision,
       output::text AS output,
       attempt,
       error,
       started_at,
       ended_at
  FROM _step_run;

CREATE OR REPLACE VIEW approval_decision AS
SELECT id::text AS id,
       run_id::text AS run_id,
       step_id::text AS step_id,
       decider,
       verdict,
       comment,
       at
  FROM _approval_decision;

CREATE OR REPLACE VIEW model_decision AS
SELECT id::text AS id,
       run_id::text AS run_id,
       step_id::text AS step_id,
       model_ref,
       harness_ref,
       chosen_capability_ref,
       rationale,
       token_usage::text AS token_usage,
       at
  FROM _model_decision;

CREATE OR REPLACE VIEW context_assembly AS
SELECT id::text AS id,
       run_id::text AS run_id,
       step_id::text AS step_id,
       model_ref,
       included_properties::text AS included_properties,
       redacted_properties::text AS redacted_properties,
       sensitivity_ceiling,
       at
  FROM _context_assembly;

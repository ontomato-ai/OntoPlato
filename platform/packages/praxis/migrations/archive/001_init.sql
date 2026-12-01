-- Ontopraxis Run Ledger.
--
-- The ledger is Ontopraxis-owned state, not business data: these tables are created and
-- migrated by Ontopraxis itself, never through Ontomato's createClass path. Ontomato may
-- register them as classes for querying, but it does not own their DDL.
--
-- actsOn is a REFERENCE PROPERTY (class + id), not a graph edge. Ontomato has no
-- cross-datasource edges, and the ledger lives in its own database. Reverse lookup
-- ("what happened to this object") is an indexed filter on these columns, not edge traversal.

CREATE TABLE IF NOT EXISTS workflow_run (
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
  parent_run_id uuid REFERENCES workflow_run(id),
  branch_id text NOT NULL DEFAULT 'main',
  -- Reference property: the primary business object this run acts on.
  acts_on_class text,
  acts_on_id text,
  -- Additional references when a run acts on more than one object.
  acts_on_refs jsonb NOT NULL DEFAULT '[]'::jsonb,
  started_at timestamptz,
  ended_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

-- Trigger idempotency: the same trigger instance may fire many times, but only one run exists.
CREATE UNIQUE INDEX IF NOT EXISTS workflow_run_trigger_key
  ON workflow_run (trigger_key)
  WHERE trigger_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS workflow_run_status_created
  ON workflow_run (status, created_at DESC);
-- Reverse lookup "this object's process progress" by reference property.
CREATE INDEX IF NOT EXISTS workflow_run_acts_on
  ON workflow_run (acts_on_class, acts_on_id, created_at DESC);

CREATE TABLE IF NOT EXISTS step_run (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES workflow_run(id) ON DELETE CASCADE,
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
  output jsonb,
  attempt integer NOT NULL DEFAULT 0,
  error text,
  started_at timestamptz,
  ended_at timestamptz,
  UNIQUE (run_id, step_ref)
);

CREATE INDEX IF NOT EXISTS step_run_run_ordinal ON step_run (run_id, ordinal);
CREATE INDEX IF NOT EXISTS step_run_status ON step_run (status);
CREATE INDEX IF NOT EXISTS step_run_assignee ON step_run (assignee) WHERE status = 'waiting';

CREATE TABLE IF NOT EXISTS step_depends_on (
  step_id uuid NOT NULL REFERENCES step_run(id) ON DELETE CASCADE,
  depends_on_step_id uuid NOT NULL REFERENCES step_run(id) ON DELETE CASCADE,
  PRIMARY KEY (step_id, depends_on_step_id)
);

-- Append-only. seq is scoped to the run and assigned under the run's advisory lock.
CREATE TABLE IF NOT EXISTS run_event (
  id bigserial PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES workflow_run(id) ON DELETE CASCADE,
  step_id uuid,
  seq bigint NOT NULL,
  kind text NOT NULL,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (run_id, seq)
);

CREATE INDEX IF NOT EXISTS run_event_run_seq ON run_event (run_id, seq);

CREATE TABLE IF NOT EXISTS approval_decision (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES workflow_run(id) ON DELETE CASCADE,
  step_id uuid NOT NULL REFERENCES step_run(id) ON DELETE CASCADE,
  decider text NOT NULL,
  verdict text NOT NULL,
  comment text,
  at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS approval_decision_step ON approval_decision (step_id, at);

CREATE TABLE IF NOT EXISTS model_decision (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES workflow_run(id) ON DELETE CASCADE,
  step_id uuid NOT NULL REFERENCES step_run(id) ON DELETE CASCADE,
  model_ref text NOT NULL,
  harness_ref text,
  chosen_capability_ref text,
  rationale text,
  token_usage jsonb,
  at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS model_decision_step ON model_decision (step_id, at);

CREATE TABLE IF NOT EXISTS context_assembly (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES workflow_run(id) ON DELETE CASCADE,
  step_id uuid,
  model_ref text NOT NULL,
  included_properties jsonb NOT NULL DEFAULT '[]'::jsonb,
  redacted_properties jsonb NOT NULL DEFAULT '[]'::jsonb,
  sensitivity_ceiling text,
  at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS context_assembly_run ON context_assembly (run_id, at);

-- Canonical v2 execution state. A NodeInstance is one activation of a workflow
-- node; a WorkItem is one person's or service's concrete unit of work.

ALTER TABLE _workflow_run
  ADD COLUMN IF NOT EXISTS model jsonb,
  ADD COLUMN IF NOT EXISTS runtime_inputs jsonb NOT NULL DEFAULT '{}'::jsonb;

CREATE TABLE IF NOT EXISTS _node_instance (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES _workflow_run(id) ON DELETE CASCADE,
  node_id text NOT NULL,
  round integer NOT NULL DEFAULT 1,
  status text NOT NULL,
  capability_ref text NOT NULL,
  performer text NOT NULL,
  completion_policy jsonb NOT NULL DEFAULT '"singleImmediate"'::jsonb,
  join_policy text NOT NULL DEFAULT 'all',
  input jsonb NOT NULL DEFAULT '{}'::jsonb,
  output jsonb,
  outcome text,
  error text,
  started_at timestamptz,
  ended_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (run_id, node_id, round)
);

CREATE INDEX IF NOT EXISTS node_instance_run_status
  ON _node_instance (run_id, status, created_at);

CREATE TABLE IF NOT EXISTS _node_transition (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES _workflow_run(id) ON DELETE CASCADE,
  from_instance_id uuid NOT NULL REFERENCES _node_instance(id) ON DELETE CASCADE,
  from_node_id text NOT NULL,
  to_node_id text NOT NULL,
  outcome text NOT NULL,
  status text NOT NULL CHECK (status IN ('active', 'dead')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (from_instance_id, to_node_id, outcome)
);

CREATE INDEX IF NOT EXISTS node_transition_target
  ON _node_transition (run_id, to_node_id, status);

CREATE TABLE IF NOT EXISTS _work_item (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES _workflow_run(id) ON DELETE CASCADE,
  node_instance_id uuid NOT NULL REFERENCES _node_instance(id) ON DELETE CASCADE,
  work_key text NOT NULL,
  node_id text NOT NULL,
  status text NOT NULL,
  performer text NOT NULL,
  actor text,
  item_key text,
  outcome_key text,
  input jsonb NOT NULL DEFAULT '{}'::jsonb,
  decision jsonb,
  output jsonb,
  error text,
  attempt integer NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz,
  UNIQUE (node_instance_id, work_key)
);

CREATE INDEX IF NOT EXISTS work_item_run_status
  ON _work_item (run_id, status, created_at);
CREATE INDEX IF NOT EXISTS work_item_actor_status
  ON _work_item (actor, status, updated_at)
  WHERE actor IS NOT NULL;

CREATE TABLE IF NOT EXISTS _artifact (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES _workflow_run(id) ON DELETE CASCADE,
  node_instance_id uuid NOT NULL REFERENCES _node_instance(id) ON DELETE CASCADE,
  work_item_id uuid NOT NULL REFERENCES _work_item(id) ON DELETE CASCADE,
  artifact_key text NOT NULL,
  payload jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (work_item_id)
);

DROP VIEW IF EXISTS node_instance;
CREATE VIEW node_instance AS
SELECT id::text AS id,
       run_id::text AS run_id,
       node_id,
       round,
       status,
       capability_ref,
       performer,
       completion_policy::text AS completion_policy,
       join_policy,
       input::text AS input,
       output::text AS output,
       outcome,
       error,
       started_at,
       ended_at,
       created_at,
       updated_at
  FROM _node_instance;

DROP VIEW IF EXISTS work_item;
CREATE VIEW work_item AS
SELECT id::text AS id,
       run_id::text AS run_id,
       node_instance_id::text AS node_instance_id,
       work_key,
       node_id,
       status,
       performer,
       actor,
       item_key,
       outcome_key,
       input::text AS input,
       decision::text AS decision,
       output::text AS output,
       error,
       attempt,
       created_at,
       updated_at,
       completed_at
  FROM _work_item;

DROP VIEW IF EXISTS artifact;
CREATE VIEW artifact AS
SELECT id::text AS id,
       run_id::text AS run_id,
       node_instance_id::text AS node_instance_id,
       work_item_id::text AS work_item_id,
       artifact_key,
       payload::text AS payload,
       created_at
  FROM _artifact;

DROP VIEW IF EXISTS node_transition;
CREATE VIEW node_transition AS
SELECT id::text AS id,
       run_id::text AS run_id,
       from_instance_id::text AS from_instance_id,
       from_node_id,
       to_node_id,
       outcome,
       status,
       created_at
  FROM _node_transition;

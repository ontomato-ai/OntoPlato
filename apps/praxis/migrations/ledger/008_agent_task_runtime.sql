-- Durable Agent WorkItem execution. The API tick only queues this request;
-- the Agent worker owns the slow external call and writes its result back.

CREATE TABLE IF NOT EXISTS _agent_execution_request (
  id uuid PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES _workflow_run(id) ON DELETE CASCADE,
  node_instance_id uuid NOT NULL REFERENCES _node_instance(id) ON DELETE CASCADE,
  work_item_id uuid NOT NULL UNIQUE REFERENCES _work_item(id) ON DELETE CASCADE,
  agent_id text NOT NULL,
  instruction text NOT NULL,
  output_mode text NOT NULL DEFAULT 'text',
  timeout_ms integer NOT NULL DEFAULT 90000,
  status text NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'running', 'waiting_input', 'completed', 'failed')),
  attempt integer NOT NULL DEFAULT 0,
  lease_until timestamptz,
  session_id text,
  agent_run_id text,
  question jsonb,
  result jsonb,
  error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS agent_execution_request_pending
  ON _agent_execution_request (created_at)
  WHERE status = 'pending';

DROP VIEW IF EXISTS agent_execution_request;
CREATE VIEW agent_execution_request AS
SELECT id::text AS id,
       run_id::text AS run_id,
       node_instance_id::text AS node_instance_id,
       work_item_id::text AS work_item_id,
       agent_id,
       instruction,
       output_mode,
       timeout_ms,
       status,
       attempt,
       session_id,
       agent_run_id,
       question::text AS question,
       result::text AS result,
       error,
       created_at,
       updated_at
  FROM _agent_execution_request;

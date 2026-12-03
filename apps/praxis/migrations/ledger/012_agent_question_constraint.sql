-- Older ledgers can carry the original underscore-prefixed status constraint
-- next to the later waiting_input constraint. PostgreSQL enforces both, so
-- writes to waiting_input still fail until the obsolete constraint is removed.

ALTER TABLE _agent_execution_request
  DROP CONSTRAINT IF EXISTS _agent_execution_request_status_check;
ALTER TABLE _agent_execution_request
  DROP CONSTRAINT IF EXISTS agent_execution_request_status_check;
ALTER TABLE _agent_execution_request
  ADD CONSTRAINT agent_execution_request_status_check
  CHECK (status IN ('pending', 'running', 'waiting_input', 'completed', 'failed', 'cancelled'));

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

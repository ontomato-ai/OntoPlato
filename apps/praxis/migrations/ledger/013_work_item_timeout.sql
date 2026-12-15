-- Human WorkItems may carry an expiry. The engine closes an expired item with
-- the system outcome timed_out and continues along the node's timeout edge.

ALTER TABLE _work_item
  ADD COLUMN IF NOT EXISTS expires_at timestamptz;

CREATE INDEX IF NOT EXISTS work_item_expires_at
  ON _work_item (expires_at)
  WHERE expires_at IS NOT NULL;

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
       expires_at,
       created_at,
       updated_at,
       completed_at
  FROM _work_item;

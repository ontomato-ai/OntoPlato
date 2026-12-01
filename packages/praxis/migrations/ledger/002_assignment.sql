-- Assignment: the principal a human step is actually pinned to, as distinct from the expression
-- the definition declares.
--
-- Two columns, not one, because they answer different questions and only one of them is a
-- decision: `assignee` is what the workflow wrote (`role:DEPT_LEADER`, `requester`), while
-- `assigned_to` is who the assignment picked. A pool step has the first and not the second, and
-- that gap is meaningful — it is what lets a policy choose a member later without rewriting the
-- definition.

ALTER TABLE _step_run ADD COLUMN IF NOT EXISTS assigned_to text;

-- The inbox reads "steps waiting on me": either pinned to me, or a pool I am a candidate for.
CREATE INDEX IF NOT EXISTS step_run_assigned_to
  ON _step_run (assigned_to) WHERE status = 'waiting';

-- The view is rebuilt rather than replaced: CREATE OR REPLACE VIEW can only append columns, and
-- a reader of the ledger should see assigned_to next to assignee, where it belongs.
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
       input::text AS input,
       input_hash,
       decision::text AS decision,
       output::text AS output,
       attempt,
       error,
       started_at,
       ended_at
  FROM _step_run;

-- A human decision is recorded on the step, then the engine executes the capability with that
-- decision. Keeping the decision on step_run (rather than completing the step inside decide)
-- leaves one execution path: every side effect still goes through the engine and Action Invoker.

ALTER TABLE step_run ADD COLUMN IF NOT EXISTS decision jsonb;

CREATE INDEX IF NOT EXISTS step_run_decided
  ON step_run (run_id)
  WHERE decision IS NOT NULL;

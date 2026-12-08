-- Background execution belongs to the Run Ledger; no application-specific task table is needed.
ALTER TABLE _workflow_run ADD COLUMN background_state text;
ALTER TABLE _workflow_run ADD COLUMN background_credential text;
ALTER TABLE _workflow_run ADD COLUMN background_lease uuid;
ALTER TABLE _workflow_run ADD COLUMN background_lease_until timestamptz;
CREATE INDEX workflow_run_background_queue ON _workflow_run (created_at)
  WHERE background_state IN ('queued', 'running');

-- A rejected decision still needs the business action to record it, but the Run itself ends as
-- failed. The failure is sticky: settle() cannot recompute it away when every step is done.

ALTER TABLE workflow_run ADD COLUMN IF NOT EXISTS error text;

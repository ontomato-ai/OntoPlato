-- Only an issue opened by a suspended work run can resume that run.
ALTER TABLE issue ADD COLUMN resume_execution_id uuid UNIQUE REFERENCES execution;

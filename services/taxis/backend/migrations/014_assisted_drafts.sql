ALTER TABLE execution DROP CONSTRAINT execution_kind_check;
ALTER TABLE execution ADD CONSTRAINT execution_kind_check
  CHECK(kind IN ('plan','work','review','message','steer','draft'));

-- One automatic runtime per assignment, independent private drafts per output.
ALTER TABLE runtime_binding DROP CONSTRAINT runtime_binding_assignment_id_key;
ALTER TABLE runtime_binding ADD COLUMN draft_item text CHECK (draft_item IS NULL OR assignment_id IS NOT NULL);
CREATE UNIQUE INDEX assignment_runtime ON runtime_binding(assignment_id)
  WHERE draft_item IS NULL AND assignment_id IS NOT NULL;
CREATE UNIQUE INDEX current_draft ON runtime_binding(assignment_id,draft_item)
  WHERE draft_item IS NOT NULL AND retired_at IS NULL;
ALTER TABLE deliverable_revision ADD COLUMN draft_execution_id uuid UNIQUE REFERENCES execution;

CREATE OR REPLACE VIEW taxis_execution_v1 AS
SELECT id::varchar,project_id::varchar,assignment_id::varchar,kind,status,updated_at
FROM execution WHERE kind <> 'draft';

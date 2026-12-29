-- Keep the decision linked to the original execution even after withdrawal or a plan change.
ALTER TABLE execution ADD COLUMN submit_started_at timestamptz;
ALTER TABLE issue ADD COLUMN effect_execution_id uuid REFERENCES execution;
ALTER TABLE issue ADD COLUMN effect_outcome text CHECK (effect_outcome IN ('occurred','not_occurred'));
ALTER TABLE issue ADD COLUMN effect_evidence text;
ALTER TABLE issue ADD CONSTRAINT effect_decision CHECK (
  (effect_outcome IS NULL AND effect_evidence IS NULL) OR
  (effect_execution_id IS NOT NULL AND status='closed' AND effect_outcome IS NOT NULL AND effect_evidence IS NOT NULL)
);

-- Associate the original open item with the run. Keep unrelated coordination items intact.
WITH candidates AS (
  SELECT DISTINCT ON (e.id) i.id,e.id AS execution_id
  FROM issue i JOIN execution e ON e.assignment_id=i.assignment_id AND e.project_id=i.project_id
  WHERE i.status='open' AND e.kind='work' AND (
    (e.status='unknown' AND i.reason='execution_unknown:'||e.id) OR
    (e.status='cancelled' AND i.reason='verify_external_effect:'||e.id))
  ORDER BY e.id,i.created_at,i.id
)
UPDATE issue SET effect_execution_id=c.execution_id FROM candidates c WHERE issue.id=c.id;

DROP INDEX open_issue;
CREATE UNIQUE INDEX open_issue ON issue(project_id,assignment_id,reason)
  NULLS NOT DISTINCT WHERE status='open' AND effect_execution_id IS NULL;
CREATE UNIQUE INDEX pending_effect ON issue(effect_execution_id)
  WHERE status='open' AND effect_execution_id IS NOT NULL;
INSERT INTO issue(project_id,assignment_id,reason,owner_id,effect_execution_id,created_at)
SELECT e.project_id,e.assignment_id,'verify_external_effect:'||e.id,p.owner_id,e.id,e.updated_at
FROM execution e JOIN project p ON p.id=e.project_id
WHERE e.kind='work' AND e.status='unknown' AND e.assignment_id IS NOT NULL
  AND p.status IN ('active','paused')
ON CONFLICT DO NOTHING;

CREATE VIEW taxis_effect_review_v1 AS
SELECT i.id::varchar,i.project_id::varchar,i.assignment_id::varchar,
  i.effect_execution_id::varchar AS execution_id,a.work_id::varchar,
  coalesce(c.spec->>'effectKey',w.work_key) AS effect_key,n.title,a.round,
  i.owner_id,i.created_at,i.created_at+interval '24 hours' AS review_due_at
FROM issue i JOIN assignment a ON a.id=i.assignment_id
JOIN work w ON w.id=a.work_id JOIN work_contract c ON c.id=a.contract_id
JOIN plan_work n ON n.id=a.origin_plan_work_id
WHERE i.effect_execution_id IS NOT NULL AND i.status='open';

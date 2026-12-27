CREATE FUNCTION decision_valid(target uuid) RETURNS boolean LANGUAGE sql STABLE AS $$
  SELECT EXISTS (
    SELECT 1 FROM acceptance a WHERE a.id=target AND a.invalidated_by_id IS NULL
      AND (a.valid_until IS NULL OR a.valid_until>now())
      AND NOT EXISTS (
        SELECT 1 FROM evidence_binding eb JOIN evidence ev ON ev.id=eb.evidence_id
        WHERE eb.decision_id=a.id AND (ev.valid_until<=now() OR EXISTS (
          SELECT 1 FROM evidence newer WHERE newer.project_id=ev.project_id AND newer.evidence_key=ev.evidence_key
          AND newer.source_version>ev.source_version AND newer.verdict<>'satisfied'
        ))
      )
  )
$$;
REVOKE EXECUTE ON FUNCTION decision_valid(uuid) FROM PUBLIC;

-- Apply validity checks to the actual lineage, including already accepted intermediate outputs.
CREATE FUNCTION inputs_valid(target uuid) RETURNS boolean LANGUAGE sql STABLE AS $$
  WITH RECURSIVE lineage(id) AS (
    SELECT target
    UNION
    SELECT d.assignment_id FROM lineage l
      JOIN input_binding i ON i.assignment_id=l.id
      JOIN deliverable_revision d ON d.id=i.revision_id
  )
  SELECT NOT EXISTS (
    SELECT 1 FROM lineage l JOIN input_binding i ON i.assignment_id=l.id
      LEFT JOIN acceptance a ON i.acceptance_id=a.id
      LEFT JOIN evidence e ON i.evidence_id=e.id
    WHERE (a.id IS NOT NULL AND NOT decision_valid(a.id)) OR e.valid_until<=now()
      OR EXISTS (
        SELECT 1 FROM evidence n WHERE n.project_id=e.project_id AND n.evidence_key=e.evidence_key
          AND n.source_version>e.source_version AND n.occurred_at<=now() AND n.verdict<>'satisfied'
      )
  )
$$;
REVOKE EXECUTE ON FUNCTION inputs_valid(uuid) FROM PUBLIC;
CREATE INDEX consumer_acceptance ON input_binding(acceptance_id);
CREATE INDEX assignment_items ON deliverable_revision(assignment_id,item_key);
CREATE INDEX execution_assignment ON execution(assignment_id);
CREATE INDEX receipts_waiting ON outbox(lease_until) WHERE status='leased';

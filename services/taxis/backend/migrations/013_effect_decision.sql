-- Expose evidence separately from the shared coordination queue. Restrict this
-- projection to project owners. Eligibility is checked again by RetryExecution.
CREATE VIEW taxis_effect_decision_v1 AS
SELECT i.id::varchar,i.project_id::varchar,i.assignment_id::varchar,
       i.effect_execution_id::varchar AS execution_id,
       coalesce(c.spec->>'effectKey',w.work_key) AS effect_key,n.title,a.round,
       i.effect_outcome,i.effect_evidence AS evidence_ref,i.resolution,d.actor_id,d.decided_at,
       (i.effect_outcome='not_occurred' AND e.status='failed'
        AND a.status IN ('issued','acknowledged','in_progress') AND p.status='active'
        AND r.retired_at IS NULL AND b.revoked_at IS NULL
        AND (b.valid_until IS NULL OR b.valid_until>now()))::int AS can_retry
FROM issue i JOIN execution e ON e.id=i.effect_execution_id
JOIN project p ON p.id=i.project_id JOIN runtime_binding r ON r.id=e.runtime_id
JOIN assignment a ON a.id=i.assignment_id JOIN role_binding b ON b.id=a.role_binding_id
JOIN work w ON w.id=a.work_id JOIN work_contract c ON c.id=a.contract_id
JOIN plan_work n ON n.id=a.origin_plan_work_id
JOIN decision d ON d.project_id=i.project_id AND d.kind='coordination' AND d.subject_id=i.id
WHERE i.effect_outcome IS NOT NULL;

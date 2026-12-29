-- Preserve the interpretation of v1 goals when upgrading a populated domain.
ALTER TABLE goal
  ADD COLUMN criterion text CHECK (criterion IN ('delivery','evidence','quantity','combined')),
  ADD COLUMN late_policy text NOT NULL DEFAULT 'record' CHECK (late_policy IN ('record','strict'));
UPDATE goal SET criterion = CASE
  WHEN evidence_key IS NOT NULL OR kind IN ('periodic','continuous')
    THEN CASE WHEN target_quantity IS NULL THEN 'evidence' ELSE 'combined' END
  WHEN target_quantity IS NOT NULL THEN 'quantity'
  ELSE 'delivery' END;
ALTER TABLE goal ALTER COLUMN criterion SET NOT NULL;

ALTER TABLE goal_contribution ADD COLUMN occurred_at timestamptz;
ALTER TABLE autonomy
  ADD COLUMN expiry_at timestamptz,
  ADD COLUMN review_actor text,
  ADD COLUMN review_reason text,
  ADD COLUMN review_condition text,
  ADD COLUMN wait_basis text,
  ADD COLUMN wait_count integer NOT NULL DEFAULT 0;
CREATE INDEX autonomy_expiry ON autonomy(expiry_at) WHERE expiry_at IS NOT NULL;
CREATE INDEX evidence_expiry ON evidence(project_id,valid_until) WHERE valid_until IS NOT NULL;

-- Restore active waits without waking every project or spending its decision budget on upgrade.
WITH last_steer AS (
  SELECT DISTINCT ON (project_id) project_id,actor_id,reason,verdict,rule_version
  FROM decision WHERE kind='steering' ORDER BY project_id,decided_at DESC,id
)
UPDATE autonomy a SET review_actor=d.actor_id,review_reason=d.reason,review_condition='wait',
  follow_up_at=coalesce(a.follow_up_at,now()+interval '24 hours')
FROM last_steer d JOIN project p ON p.id=d.project_id
WHERE a.project_id=p.id AND p.status IN ('active','paused') AND a.policy->>'enabled'='true'
  AND d.rule_version=a.policy_id::text AND d.verdict='wait'
  AND NOT EXISTS (SELECT 1 FROM plan_version v WHERE v.project_id=p.id AND v.status='proposed')
  AND NOT EXISTS (SELECT 1 FROM execution e WHERE e.project_id=p.id AND e.kind IN ('plan','steer')
                  AND e.status IN ('queued','running'));

UPDATE autonomy a SET expiry_at=(
  SELECT min(at) FROM (
    SELECT valid_until AS at FROM evidence WHERE project_id=a.project_id AND valid_until>now()
    UNION ALL SELECT ac.valid_until FROM acceptance ac JOIN decision k ON k.id=ac.id
      WHERE k.project_id=a.project_id AND ac.valid_until>now() AND ac.invalidated_by_id IS NULL
    UNION ALL SELECT due_at FROM goal WHERE project_id=a.project_id AND active AND due_at>now()
  ) upcoming
) WHERE a.policy->>'enabled'='true';

-- A separate projection keeps installed goal and metric column contracts stable.
CREATE VIEW taxis_goal_control_v1 AS
SELECT g.id::varchar,g.project_id::varchar,g.criterion,g.evidence_key,
       g.target_quantity::varchar,g.unit,g.late_policy,a.review_actor,
       a.review_condition,a.review_reason,a.follow_up_at,a.risk_at,a.expiry_at
FROM goal g JOIN project p ON p.id=g.project_id
LEFT JOIN autonomy a ON a.project_id=g.project_id AND a.policy->>'enabled'='true'
  AND p.status IN ('planning','active','paused')
WHERE g.active;

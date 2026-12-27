CREATE VIEW taxis_project_v1 AS
SELECT id::varchar, project_key, title, owner_id, status, rev, active_plan_id::varchar, created_at FROM project;
CREATE VIEW taxis_goal_v1 AS
SELECT id::varchar, project_id::varchar, objective, kind, due_at, revision, active::int FROM goal;
CREATE VIEW taxis_project_member_v1 AS
SELECT id::varchar,project_id::varchar,actor_id,role,valid_until FROM role_binding
WHERE revoked_at IS NULL AND (valid_until IS NULL OR valid_until>now());
CREATE VIEW taxis_plan_version_v1 AS
SELECT id::varchar,project_id::varchar,plan_no,base_plan_id::varchar,base_revision,draft_revision,content_digest,
 proposer_id,status,effective_at FROM plan_version;
CREATE VIEW taxis_work_v1 AS
SELECT id::varchar,project_id::varchar,work_key,status FROM work;
CREATE VIEW taxis_plan_work_v1 AS
SELECT n.id::varchar,w.project_id::varchar,n.work_id::varchar,n.plan_version_id::varchar,
 n.parent_plan_work_id::varchar,n.title,n.assignee,n.reviewer FROM plan_work n JOIN work w ON w.id=n.work_id;
CREATE VIEW taxis_work_requirement_v1 AS
SELECT r.id::varchar,p.project_id::varchar,r.plan_version_id::varchar,r.consumer_plan_work_id::varchar,
 r.producer_plan_work_id::varchar,r.item_key,r.input_slot_key,r.purpose,r.evidence_key
FROM work_requirement r JOIN plan_version p ON p.id=r.plan_version_id;
CREATE VIEW taxis_assignment_v1 AS
SELECT id::varchar,project_id::varchar,work_id::varchar,origin_plan_work_id::varchar,
 role_binding_id::varchar,actor_id,round,status,issued_at,accept_by,due_at FROM assignment;
CREATE VIEW taxis_execution_v1 AS
SELECT id::varchar,project_id::varchar,assignment_id::varchar,kind,status,updated_at FROM execution;
CREATE VIEW taxis_deliverable_revision_v1 AS
SELECT d.id::varchar,w.project_id::varchar,d.work_id::varchar,d.assignment_id::varchar,d.item_key,
 d.revision_no,d.submitted_by,d.submitted_at FROM deliverable_revision d JOIN work w ON w.id=d.work_id;
CREATE VIEW taxis_decision_v1 AS
SELECT id::varchar,project_id::varchar,actor_id,subject_id::varchar,kind,verdict,rule_version,decided_at FROM decision;
CREATE VIEW taxis_acceptance_v1 AS
SELECT a.id::varchar,k.project_id::varchar,a.revision_id::varchar,a.scope_key,a.invalidated_by_id::varchar,a.valid_until
FROM acceptance a JOIN decision k ON k.id=a.id;
CREATE VIEW taxis_input_binding_v1 AS
SELECT i.id::varchar,a.project_id::varchar,i.assignment_id::varchar,i.requirement_id::varchar,i.slot_key,
 i.purpose,i.revision_id::varchar,i.acceptance_id::varchar,i.evidence_id::varchar,i.bound_at
FROM input_binding i JOIN assignment a ON a.id=i.assignment_id;
CREATE VIEW taxis_evidence_v1 AS
SELECT id::varchar,project_id::varchar,evidence_key,source_version,verdict,occurred_at,valid_until,observed_at FROM evidence;
CREATE VIEW taxis_evidence_binding_v1 AS
SELECT e.id::varchar,k.project_id::varchar,e.decision_id::varchar,e.evidence_id::varchar
FROM evidence_binding e JOIN decision k ON k.id=e.decision_id;
CREATE VIEW taxis_plan_change_item_v1 AS
SELECT c.id::varchar,p.project_id::varchar,c.plan_version_id::varchar,c.from_plan_work_id::varchar,
 c.to_plan_work_id::varchar,c.assignment_id::varchar,c.decision_id::varchar,c.disposition
FROM plan_change_item c JOIN plan_version p ON p.id=c.plan_version_id;
CREATE VIEW taxis_readiness_v1 AS
SELECT r.id::varchar,p.project_id::varchar,r.plan_work_id::varchar,r.verdict,
 array_to_string(r.reasons,',') AS reasons,r.evaluated_at FROM readiness r
 JOIN plan_work n ON n.id=r.plan_work_id JOIN plan_version p ON p.id=n.plan_version_id;
CREATE VIEW taxis_issue_v1 AS
SELECT id::varchar,project_id::varchar,assignment_id::varchar,owner_id,status,created_at FROM issue;
CREATE VIEW taxis_escalation_v1 AS
SELECT e.id::varchar,i.project_id::varchar,e.issue_id::varchar,e.target_id,e.created_at FROM escalation e JOIN issue i ON i.id=e.issue_id;
CREATE VIEW taxis_goal_evaluation_v1 AS
SELECT e.id::varchar,g.project_id::varchar,e.goal_id::varchar,e.decision_id::varchar,e.period_key,
 e.verdict,e.on_time::int,e.created_at FROM goal_evaluation e JOIN goal g ON g.id=e.goal_id;

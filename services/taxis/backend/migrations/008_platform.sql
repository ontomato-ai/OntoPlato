CREATE TABLE platform_event (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES project,
  trigger_id text NOT NULL,
  event_source text NOT NULL,
  event_id text NOT NULL,
  event_type text NOT NULL,
  subject text NOT NULL,
  workflow_id text NOT NULL,
  workflow_version integer NOT NULL,
  run_id uuid NOT NULL,
  decision_id text NOT NULL,
  evidence_id uuid NOT NULL REFERENCES evidence,
  UNIQUE(project_id, event_source, event_id),
  UNIQUE(project_id, run_id)
);
CREATE VIEW taxis_platform_event_v1 AS
SELECT id::varchar,project_id::varchar,trigger_id,event_source,event_id,event_type,subject,
       workflow_id,workflow_version,run_id::varchar,decision_id,evidence_id::varchar FROM platform_event;

-- Preview drafts without creating work or assignments. A draft revision has its
-- own node identifiers. Activation switches to the durable plan_work rows.
CREATE VIEW pending_plan_node AS
SELECT (v.id::text || ':' || v.draft_revision || ':' || node.ordinal)::varchar AS id,
       v.project_id::varchar,v.id::varchar AS plan_version_id,v.plan_no,v.status,
       node.task,node.task->>'key' AS work_key
FROM plan_version v
CROSS JOIN LATERAL jsonb_array_elements(v.specification->'tasks') WITH ORDINALITY AS node(task,ordinal)
WHERE v.status IN ('draft','proposed','rejected');

CREATE VIEW taxis_graph_v1 AS
SELECT n.id::varchar,w.project_id::varchar,n.plan_version_id::varchar,n.work_id::varchar,w.work_key,
       n.title,n.assignee,n.reviewer,CASE WHEN p.active_plan_id=n.plan_version_id THEN w.status ELSE v.status END AS status,
       v.plan_no,v.status AS plan_status,c.spec->>'criteria' AS criteria,
       (SELECT string_agg(coalesce(up.work_key,r.evidence_key) || ' → ' || r.input_slot_key, ', ' ORDER BY r.input_slot_key)
         FROM work_requirement r LEFT JOIN plan_work src ON src.id=r.producer_plan_work_id
         LEFT JOIN work up ON up.id=src.work_id WHERE r.consumer_plan_work_id=n.id) AS dependencies
FROM plan_work n JOIN work w ON n.work_id=w.id JOIN project p ON p.id=w.project_id
JOIN plan_version v ON v.id=n.plan_version_id JOIN work_contract c ON c.id=n.contract_id
UNION ALL
SELECT id,project_id,plan_version_id,NULL::varchar,work_key,
       task->>'title',task->>'assignee',task->>'reviewer',status,plan_no,status,task->>'criteria',
       (SELECT string_agg(coalesce(item->>'from',item->>'evidenceKey') || ' → ' || (item->>'slot'), ', ' ORDER BY item->>'slot')
        FROM jsonb_array_elements(task->'inputs') item)
FROM pending_plan_node;

CREATE VIEW taxis_graph_edge_v1 AS
SELECT id,project_id,plan_version_id,producer_plan_work_id,consumer_plan_work_id,input_slot_key
FROM taxis_work_requirement_v1 WHERE producer_plan_work_id IS NOT NULL
UNION ALL
SELECT (dst.id || ':' || edge.ordinal || ':' || src.id)::varchar,dst.project_id,dst.plan_version_id,
       src.id,dst.id,edge.item->>'slot'
FROM pending_plan_node dst
CROSS JOIN LATERAL jsonb_array_elements(dst.task->'inputs') WITH ORDINALITY AS edge(item,ordinal)
JOIN pending_plan_node src ON src.plan_version_id=dst.plan_version_id AND src.work_key=edge.item->>'from';

CREATE VIEW taxis_member_profile_v1 AS
SELECT m.id,m.project_id,m.actor_id,m.role,array_to_string(p.skills,', ') AS skills,
       p.capacity,p.load_percent,p.available::int,r.adapter,r.agent_ref
FROM taxis_project_member_v1 m LEFT JOIN member_profile p ON p.project_id=m.project_id::uuid AND p.actor_id=m.actor_id
LEFT JOIN runtime_binding r ON r.project_id=m.project_id::uuid AND r.actor_id=m.actor_id AND retired_at IS NULL;

CREATE VIEW taxis_review_v1 AS
SELECT d.id::varchar,a.project_id::varchar,a.id::varchar AS assignment_id,n.title,n.reviewer,
       d.item_key,d.revision_no,d.submitted_by,d.submitted_at,d.content,d.digest
FROM deliverable_revision d JOIN assignment a ON a.id=d.assignment_id JOIN plan_work n ON n.id=a.origin_plan_work_id
WHERE a.status NOT IN ('revoked','closed')
AND NOT EXISTS(SELECT 1 FROM acceptance ac WHERE ac.revision_id=d.id);

CREATE VIEW taxis_message_v1 AS
SELECT m.id::varchar,a.project_id::varchar,m.assignment_id::varchar,m.sender,m.recipient,m.topic,m.body,m.sent_at,
       (m.needs_reply AND a.status NOT IN ('closed','revoked') AND NOT EXISTS
         (SELECT 1 FROM work_message c WHERE c.in_reply_to=m.id))::int AS pending
FROM work_message m JOIN assignment a ON m.assignment_id=a.id;

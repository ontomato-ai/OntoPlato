CREATE TABLE program (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  title text NOT NULL,
  owner_id text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE project ADD COLUMN program_id uuid REFERENCES program;
CREATE INDEX program_projects ON project(program_id);
CREATE TABLE coordination_item (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  decision_id uuid NOT NULL REFERENCES decision,
  project_id uuid NOT NULL REFERENCES project,
  expected_revision integer NOT NULL,
  instruction text NOT NULL,
  status text NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','applied','conflict')),
  resolution text,
  UNIQUE(decision_id,project_id)
);
CREATE TABLE external_ref (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  source text NOT NULL,
  object_type text NOT NULL,
  object_id text NOT NULL,
  UNIQUE(source, object_type, object_id)
);
CREATE TABLE resource_reservation (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  assignment_id uuid NOT NULL REFERENCES assignment,
  resource_ref_id uuid NOT NULL REFERENCES external_ref,
  receipt_ref_id uuid UNIQUE NOT NULL REFERENCES external_ref,
  quantity numeric(20,4) NOT NULL CHECK(quantity>0),
  unit text NOT NULL,
  starts_at timestamptz NOT NULL,
  ends_at timestamptz NOT NULL CHECK(ends_at>starts_at),
  status text NOT NULL CHECK(status IN ('confirmed','released','consumed')),
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX resource_window ON resource_reservation(resource_ref_id,starts_at,ends_at);
CREATE TABLE goal_period (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  goal_id uuid NOT NULL REFERENCES goal,
  period_key text NOT NULL,
  starts_at timestamptz NOT NULL,
  ends_at timestamptz NOT NULL CHECK(ends_at>starts_at),
  evidence_key text NOT NULL,
  UNIQUE(goal_id,period_key), UNIQUE(goal_id,evidence_key)
);
CREATE TABLE goal_contribution (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  goal_id uuid NOT NULL REFERENCES goal,
  period_key text NOT NULL,
  source_line_key text NOT NULL,
  quantity numeric(20,4) NOT NULL CHECK(quantity<>0),
  unit text NOT NULL,
  reversal_of_id uuid REFERENCES goal_contribution,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(goal_id,source_line_key)
);
ALTER TABLE goal ADD COLUMN target_quantity numeric(20,4);
ALTER TABLE goal ADD COLUMN unit text;
ALTER TABLE goal ADD CHECK ((target_quantity IS NULL)=(unit IS NULL) AND target_quantity>0);
CREATE TABLE contract_item (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  contract_id uuid NOT NULL REFERENCES work_contract,
  direction text NOT NULL CHECK(direction IN ('input','output')),
  item_key text NOT NULL,
  purpose text NOT NULL,
  UNIQUE(contract_id,direction,item_key)
);
CREATE VIEW taxis_program_v1 AS SELECT id::varchar,title,owner_id FROM program;
CREATE VIEW taxis_coordination_item_v1 AS SELECT id::varchar,decision_id::varchar,project_id::varchar,expected_revision,status FROM coordination_item;
CREATE VIEW taxis_external_ref_v1 AS SELECT id::varchar,source,object_type FROM external_ref;
CREATE VIEW taxis_resource_reservation_v1 AS SELECT r.id::varchar,a.project_id::varchar,r.assignment_id::varchar,
 r.resource_ref_id::varchar,r.receipt_ref_id::varchar,r.quantity::varchar,r.unit,r.starts_at,r.ends_at,r.status
 FROM resource_reservation r JOIN assignment a ON a.id=r.assignment_id;
CREATE VIEW taxis_goal_period_v1 AS SELECT t.id::varchar,g.project_id::varchar,t.goal_id::varchar,t.period_key,t.starts_at,t.ends_at
 FROM goal_period t JOIN goal g ON g.id=t.goal_id;
CREATE VIEW taxis_goal_contribution_v1 AS SELECT c.id::varchar,g.project_id::varchar,c.goal_id::varchar,
 c.period_key,c.quantity::varchar,c.unit,c.reversal_of_id::varchar FROM goal_contribution c JOIN goal g ON g.id=c.goal_id;
CREATE VIEW taxis_contract_item_v1 AS SELECT i.id::varchar,w.project_id::varchar,i.contract_id::varchar,
 i.direction,i.item_key,i.purpose FROM contract_item i JOIN work_contract c ON c.id=i.contract_id JOIN work w ON w.id=c.work_id;
CREATE VIEW taxis_work_contract_v1 AS SELECT c.id::varchar,w.project_id::varchar,w.id::varchar AS work_id,
 c.spec->>'ruleVersion' AS rule_version FROM work_contract c JOIN work w ON w.id=c.work_id;
CREATE OR REPLACE VIEW taxis_project_v1 AS
 SELECT id::varchar, project_key,title,owner_id,status,rev,active_plan_id::varchar,created_at,program_id::varchar FROM project;
CREATE OR REPLACE VIEW taxis_plan_work_v1 AS
 SELECT n.id::varchar,w.project_id::varchar,n.work_id::varchar,n.plan_version_id::varchar,
 n.parent_plan_work_id::varchar,n.title,n.assignee,n.reviewer,n.contract_id::varchar
 FROM plan_work n JOIN work w ON w.id=n.work_id;
CREATE VIEW taxis_role_binding_v1 AS
 SELECT id::varchar,project_id::varchar,actor_id,role,valid_until,revoked_at FROM role_binding;

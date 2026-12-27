CREATE TABLE project (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_key text UNIQUE NOT NULL,
  title text NOT NULL,
  owner_id text NOT NULL,
  status text NOT NULL DEFAULT 'planning'
    CHECK(status IN ('planning','active','paused','closed','terminated')),
  rev integer NOT NULL DEFAULT 0,
  active_plan_id uuid,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE goal (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES project,
  objective text NOT NULL,
  kind text NOT NULL CHECK(kind IN ('delivery','deadline','periodic','continuous')),
  evidence_key text,
  due_at timestamptz,
  revision integer NOT NULL,
  active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,revision)
);
CREATE UNIQUE INDEX goal_current ON goal(project_id) WHERE active;

CREATE TABLE role_binding (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES project,
  actor_id text NOT NULL,
  role text NOT NULL CHECK(role IN ('owner','pm','worker','reviewer','observer','coordinator')),
  valid_until timestamptz,
  revoked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX active_member ON role_binding(project_id,actor_id,role) WHERE revoked_at IS NULL;
CREATE INDEX member_projects ON role_binding(actor_id,project_id) WHERE revoked_at IS NULL;

CREATE TABLE runtime_binding (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES project,
  actor_id text NOT NULL,
  adapter text NOT NULL,
  agent_ref text NOT NULL,
  retired_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX runtime_current ON runtime_binding(project_id,actor_id) WHERE retired_at IS NULL;

CREATE TABLE plan_version (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES project,
  plan_no integer NOT NULL,
  base_plan_id uuid REFERENCES plan_version,
  base_revision integer NOT NULL,
  draft_revision integer NOT NULL DEFAULT 1,
  specification jsonb NOT NULL,
  content_digest text NOT NULL,
  proposer_id text NOT NULL,
  status text NOT NULL DEFAULT 'draft'
    CHECK(status IN ('draft','proposed','active','superseded','rejected')),
  effective_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,plan_no), UNIQUE(project_id,id)
);
CREATE UNIQUE INDEX one_active_plan ON plan_version(project_id) WHERE status='active';
ALTER TABLE project ADD FOREIGN KEY (id,active_plan_id) REFERENCES plan_version(project_id,id);

CREATE TABLE work (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES project,
  work_key text NOT NULL,
  status text NOT NULL DEFAULT 'planned'
    CHECK(status IN ('planned','assigned','working','reviewing','fulfilled','cancelled')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,work_key)
);
CREATE TABLE work_contract (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  work_id uuid NOT NULL REFERENCES work,
  spec jsonb NOT NULL,
  digest text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(work_id,digest)
);
CREATE TABLE plan_work (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  plan_version_id uuid NOT NULL REFERENCES plan_version,
  work_id uuid NOT NULL REFERENCES work,
  parent_plan_work_id uuid,
  contract_id uuid NOT NULL REFERENCES work_contract,
  title text NOT NULL,
  assignee text NOT NULL,
  reviewer text NOT NULL,
  UNIQUE(plan_version_id,work_id), UNIQUE(plan_version_id,id),
  FOREIGN KEY (plan_version_id,parent_plan_work_id) REFERENCES plan_work(plan_version_id,id)
);
CREATE TABLE work_requirement (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  plan_version_id uuid NOT NULL REFERENCES plan_version,
  consumer_plan_work_id uuid NOT NULL,
  producer_plan_work_id uuid,
  evidence_key text,
  item_key text NOT NULL,
  input_slot_key text NOT NULL,
  purpose text NOT NULL,
  FOREIGN KEY (plan_version_id,consumer_plan_work_id) REFERENCES plan_work(plan_version_id,id),
  FOREIGN KEY (plan_version_id,producer_plan_work_id) REFERENCES plan_work(plan_version_id,id),
  CHECK(num_nonnulls(producer_plan_work_id,evidence_key)=1),
  UNIQUE(consumer_plan_work_id,input_slot_key)
);
CREATE INDEX requirement_source ON work_requirement(producer_plan_work_id);

CREATE TABLE assignment (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES project,
  work_id uuid NOT NULL REFERENCES work,
  origin_plan_work_id uuid NOT NULL REFERENCES plan_work,
  contract_id uuid NOT NULL REFERENCES work_contract,
  role_binding_id uuid NOT NULL REFERENCES role_binding,
  actor_id text NOT NULL,
  round integer NOT NULL,
  status text NOT NULL DEFAULT 'issued'
    CHECK(status IN ('issued','acknowledged','in_progress','submitted','closed','revoked')),
  issued_at timestamptz NOT NULL DEFAULT now(),
  accept_by timestamptz NOT NULL,
  due_at timestamptz,
  UNIQUE(work_id,round)
);
CREATE UNIQUE INDEX one_live_assignment ON assignment(work_id)
  WHERE status NOT IN ('revoked','closed');
CREATE INDEX my_work ON assignment(project_id,actor_id,status,due_at);

CREATE TABLE execution (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  assignment_id uuid REFERENCES assignment,
  project_id uuid NOT NULL REFERENCES project,
  runtime_id uuid REFERENCES runtime_binding,
  kind text NOT NULL CHECK(kind IN ('plan','work','review')),
  operation_key text NOT NULL UNIQUE,
  external_ref text,
  status text NOT NULL DEFAULT 'queued'
    CHECK(status IN ('queued','running','waiting_input','succeeded','cancelled','failed','unknown')),
  context jsonb NOT NULL,
  result jsonb,
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE deliverable_revision (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  work_id uuid NOT NULL REFERENCES work,
  assignment_id uuid NOT NULL REFERENCES assignment,
  item_key text NOT NULL,
  revision_no integer NOT NULL,
  submitted_by text NOT NULL,
  content_ref text NOT NULL,
  digest text NOT NULL,
  submitted_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(work_id,item_key,revision_no)
);

CREATE TABLE decision (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES project,
  kind text NOT NULL,
  actor_id text NOT NULL,
  subject_id uuid NOT NULL,
  verdict text NOT NULL,
  reason text NOT NULL,
  rule_version text NOT NULL,
  decided_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX subject_history ON decision(project_id,subject_id,decided_at);

CREATE TABLE acceptance (
  id uuid PRIMARY KEY REFERENCES decision(id),
  revision_id uuid NOT NULL REFERENCES deliverable_revision,
  scope_key text NOT NULL,
  invalidated_by_id uuid REFERENCES decision,
  valid_until timestamptz
);
CREATE UNIQUE INDEX one_review ON acceptance(revision_id) WHERE invalidated_by_id IS NULL;

CREATE TABLE evidence (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES project,
  evidence_key text NOT NULL,
  source_id text NOT NULL,
  source_version integer NOT NULL,
  verdict text NOT NULL CHECK(verdict IN ('satisfied','unsatisfied','unknown')),
  occurred_at timestamptz NOT NULL,
  valid_until timestamptz,
  observed_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,evidence_key,source_version)
);
CREATE TABLE evidence_binding (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  decision_id uuid NOT NULL REFERENCES decision,
  evidence_id uuid NOT NULL REFERENCES evidence,
  UNIQUE(decision_id,evidence_id)
);
CREATE TABLE input_binding (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  assignment_id uuid NOT NULL REFERENCES assignment,
  requirement_id uuid NOT NULL REFERENCES work_requirement,
  slot_key text NOT NULL,
  purpose text NOT NULL,
  revision_id uuid REFERENCES deliverable_revision,
  acceptance_id uuid REFERENCES acceptance,
  evidence_id uuid REFERENCES evidence,
  bound_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(assignment_id,slot_key),
  CHECK((revision_id IS NOT NULL AND acceptance_id IS NOT NULL AND evidence_id IS NULL)
     OR (evidence_id IS NOT NULL AND revision_id IS NULL AND acceptance_id IS NULL))
);
CREATE INDEX consumers ON input_binding(revision_id,assignment_id);
CREATE TABLE plan_change_item (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  plan_version_id uuid NOT NULL REFERENCES plan_version,
  from_plan_work_id uuid REFERENCES plan_work,
  to_plan_work_id uuid REFERENCES plan_work,
  assignment_id uuid REFERENCES assignment,
  decision_id uuid NOT NULL REFERENCES decision,
  disposition text NOT NULL,
  reason text NOT NULL
);
CREATE TABLE readiness (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  plan_work_id uuid UNIQUE NOT NULL REFERENCES plan_work,
  verdict text NOT NULL,
  reasons text[] NOT NULL,
  evaluated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE issue (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES project,
  assignment_id uuid REFERENCES assignment,
  reason text NOT NULL,
  owner_id text NOT NULL,
  status text NOT NULL DEFAULT 'open',
  resolution text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX open_issue ON issue(project_id,assignment_id,reason)
  NULLS NOT DISTINCT WHERE status='open';
CREATE TABLE escalation (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  issue_id uuid NOT NULL REFERENCES issue,
  target_id text NOT NULL,
  reason text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE goal_evaluation (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  goal_id uuid NOT NULL REFERENCES goal,
  decision_id uuid NOT NULL REFERENCES decision,
  period_key text NOT NULL,
  verdict text NOT NULL,
  on_time boolean,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE command_receipt (
  command_id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES project,
  actor_id text NOT NULL,
  digest text NOT NULL,
  result jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE domain_event (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  project_id uuid NOT NULL REFERENCES project,
  rev integer NOT NULL,
  ordinal integer NOT NULL,
  command_id uuid NOT NULL,
  actor_id text NOT NULL,
  event_type text NOT NULL,
  detail jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(project_id,rev,ordinal)
);
CREATE TABLE outbox (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  execution_id uuid UNIQUE NOT NULL REFERENCES execution,
  status text NOT NULL DEFAULT 'pending',
  attempts integer NOT NULL DEFAULT 0,
  next_attempt_at timestamptz NOT NULL DEFAULT now(),
  lease_token uuid,
  lease_until timestamptz,
  last_error text
);
CREATE INDEX pending_actions ON outbox(status,next_attempt_at);
CREATE TABLE inbox (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  execution_id uuid UNIQUE NOT NULL REFERENCES execution,
  digest text NOT NULL,
  disposition text NOT NULL,
  received_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE timer (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  assignment_id uuid NOT NULL REFERENCES assignment,
  purpose text NOT NULL,
  due_at timestamptz NOT NULL,
  status text NOT NULL DEFAULT 'pending',
  UNIQUE(assignment_id,purpose)
);
CREATE INDEX due_actions ON timer(due_at) WHERE status='pending';
CREATE TABLE notification (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  assignment_id uuid NOT NULL REFERENCES assignment,
  recipient_id text NOT NULL,
  purpose text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(assignment_id,recipient_id,purpose)
);

CREATE TABLE member_profile (
  project_id uuid NOT NULL REFERENCES project,
  actor_id text NOT NULL,
  skills text[] NOT NULL,
  available boolean NOT NULL,
  load_percent integer NOT NULL CHECK(load_percent BETWEEN 0 AND 100),
  capacity integer NOT NULL CHECK(capacity > 0),
  PRIMARY KEY(project_id, actor_id)
);

ALTER TABLE deliverable_revision ADD COLUMN content text;
ALTER TABLE execution DROP CONSTRAINT execution_kind_check;
ALTER TABLE execution ADD CONSTRAINT execution_kind_check
  CHECK(kind IN ('plan','work','review','message','steer'));

CREATE TABLE autonomy (
  project_id uuid PRIMARY KEY REFERENCES project,
  policy_id uuid NOT NULL DEFAULT gen_random_uuid(),
  policy jsonb NOT NULL,
  pending jsonb NOT NULL DEFAULT '[]',
  remaining integer NOT NULL,
  added integer NOT NULL DEFAULT 0,
  risk_at timestamptz,
  follow_up_at timestamptz
);
CREATE INDEX autonomy_follow_up ON autonomy(follow_up_at);
CREATE INDEX autonomy_risk ON autonomy(risk_at);
CREATE INDEX pending_pm_execution ON execution(project_id)
  WHERE kind IN ('plan','steer') AND status IN ('queued','running');

CREATE TABLE work_message (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  assignment_id uuid NOT NULL REFERENCES assignment,
  in_reply_to uuid UNIQUE REFERENCES work_message,
  sender text NOT NULL,
  recipient text NOT NULL,
  topic text NOT NULL,
  body text NOT NULL,
  needs_reply boolean NOT NULL,
  resume_execution_id uuid REFERENCES execution,
  sent_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  CHECK(sender<>recipient)
);
CREATE INDEX work_message_assignment ON work_message(assignment_id,sent_at);
CREATE INDEX work_message_recipient ON work_message(recipient,sent_at);

CREATE TABLE cancellation (
  execution_id uuid PRIMARY KEY REFERENCES execution,
  state text NOT NULL DEFAULT 'pending',
  attempts integer NOT NULL DEFAULT 0,
  next_attempt_at timestamptz NOT NULL DEFAULT now(),
  lease_token uuid,
  outcome text
);

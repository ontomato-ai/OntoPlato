-- Private to one project member. No shared catalogue view or project revision change.
CREATE TABLE conversation_turn (
  project_id uuid NOT NULL REFERENCES project,
  actor_id text NOT NULL,
  thread_id uuid NOT NULL,
  position integer NOT NULL CHECK (position > 0),
  id uuid NOT NULL,
  project_revision integer NOT NULL,
  prompt text NOT NULL,
  response text NOT NULL,
  suggestion jsonb,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (project_id,actor_id,thread_id,position),
  UNIQUE (project_id,actor_id,id)
);

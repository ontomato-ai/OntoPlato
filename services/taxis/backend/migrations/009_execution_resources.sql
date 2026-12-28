-- Work-specific bindings must never appear in the member directory or become PM defaults.
ALTER TABLE runtime_binding ADD COLUMN assignment_id uuid UNIQUE REFERENCES assignment;
DROP INDEX runtime_current;
CREATE UNIQUE INDEX runtime_current ON runtime_binding(project_id,actor_id)
  WHERE retired_at IS NULL AND assignment_id IS NULL;

CREATE OR REPLACE VIEW taxis_member_profile_v1 AS
SELECT m.id,m.project_id,m.actor_id,m.role,array_to_string(p.skills,', ') AS skills,
       p.capacity,p.load_percent,p.available::int,r.adapter,r.agent_ref
FROM taxis_project_member_v1 m LEFT JOIN member_profile p ON p.project_id=m.project_id::uuid AND p.actor_id=m.actor_id
LEFT JOIN runtime_binding r ON r.project_id=m.project_id::uuid AND r.actor_id=m.actor_id AND retired_at IS NULL AND r.assignment_id IS NULL;

-- Credentials and origins stay in the trusted server profiles. A non-null definition is
-- an immutable registered target. Null definitions restrict existing profile aliases.
CREATE TABLE execution_resource (
  adapter text NOT NULL,
  agent_ref text NOT NULL,
  protocol text NOT NULL CHECK (protocol IN ('ontoplato','praxis','hermes','gateway')),
  definition jsonb,
  label text NOT NULL,
  description text NOT NULL,
  project_ids uuid[] NOT NULL,
  enabled boolean NOT NULL,
  revision integer NOT NULL DEFAULT 1,
  updated_by text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (adapter,agent_ref)
);

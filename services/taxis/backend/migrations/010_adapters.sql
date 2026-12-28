-- The two platform adapters are intrinsic to a domain. The execution identity is
-- selected on each resource, so different members never share a platform key.
ALTER TABLE execution_resource
  ADD COLUMN execution_actor text,
  ADD COLUMN platform_domain text,
  ADD COLUMN sealed_key text,
  ADD CONSTRAINT resource_identity_complete CHECK (
    num_nonnulls(execution_actor,platform_domain,sealed_key) IN (0,3)
  );

-- Only external instances have an editable lifecycle. Endpoints and protocol are
-- immutable so rebinding an adapter cannot redirect in-flight work.
CREATE TABLE execution_adapter (
  adapter text PRIMARY KEY,
  protocol text NOT NULL CHECK (protocol IN ('hermes','gateway')),
  label text NOT NULL,
  url text NOT NULL,
  health_path text,
  sealed_key text NOT NULL,
  enabled boolean NOT NULL,
  revision integer NOT NULL DEFAULT 1,
  updated_by text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX execution_adapter_name ON execution_adapter(protocol,lower(label));

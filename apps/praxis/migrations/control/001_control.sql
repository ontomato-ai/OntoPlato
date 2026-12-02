-- Control plane: which ledger schema belongs to which Ontomato domain, and the indexes that
-- let a run or step be resolved to its schema without scanning every domain.
--
-- domain_id is deliberately NOT a column on any ledger table. The schema is the isolation
-- boundary, so a query inside one domain can never see another domain's rows.

CREATE SCHEMA IF NOT EXISTS control;

CREATE TABLE IF NOT EXISTS control.ledger_domain (
  domain_id text PRIMARY KEY,
  schema_name text NOT NULL UNIQUE,
  created_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT ledger_schema_name CHECK (schema_name ~ '^ledger_[A-Za-z0-9_]+$')
);

-- Applied migrations are tracked per schema, not per database.
CREATE TABLE IF NOT EXISTS control.schema_migration (
  schema_name text NOT NULL,
  name text NOT NULL,
  applied_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (schema_name, name)
);

-- run_id and step_id are globally unique (uuid), so a lookup does not need the domain first.
CREATE TABLE IF NOT EXISTS control.run_index (
  run_id uuid PRIMARY KEY,
  domain_id text NOT NULL REFERENCES control.ledger_domain(domain_id),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS run_index_domain_created
  ON control.run_index (domain_id, created_at DESC);

CREATE TABLE IF NOT EXISTS control.step_index (
  step_id uuid PRIMARY KEY,
  run_id uuid NOT NULL,
  domain_id text NOT NULL REFERENCES control.ledger_domain(domain_id),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS step_index_run ON control.step_index (run_id);

-- Runtime domain registry. Credentials are encrypted by Praxis before they reach this table;
-- annotations and status stay queryable without exposing secret material.
CREATE TABLE IF NOT EXISTS control.praxis_domain (
  domain_id text PRIMARY KEY,
  schema_name text NOT NULL UNIQUE,
  status text NOT NULL CHECK (status IN ('provisioning','active','disabled','failed')),
  reader_role text UNIQUE,
  config_ciphertext text NOT NULL,
  revision bigint NOT NULL DEFAULT 1,
  last_error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT praxis_domain_schema_name CHECK (schema_name ~ '^ledger_[A-Za-z0-9_]+$'),
  CONSTRAINT praxis_domain_reader_role CHECK (
    reader_role IS NULL OR reader_role ~ '^[A-Za-z_][A-Za-z0-9_]*$'
  )
);

CREATE INDEX IF NOT EXISTS praxis_domain_status
  ON control.praxis_domain (status, updated_at DESC);

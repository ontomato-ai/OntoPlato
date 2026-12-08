-- PostgreSQL image entrypoint already creates the configured database and user.
-- The application owns all public tables through its verified schema lifecycle.
CREATE EXTENSION IF NOT EXISTS vector;

CREATE ROLE datagov_sync_reader WITH
  LOGIN PASSWORD 'datagov_sync_reader'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS;
ALTER ROLE datagov_sync_reader SET default_transaction_read_only = on;
GRANT CONNECT ON DATABASE datagov TO datagov_sync_reader;
GRANT USAGE ON SCHEMA public TO datagov_sync_reader;

CREATE DATABASE datagov_test;
CREATE DATABASE mlflow;

\connect datagov_test
CREATE EXTENSION IF NOT EXISTS vector;

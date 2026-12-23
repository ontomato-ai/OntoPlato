#!/usr/bin/env bash
# Creates the optional governance databases and enables pgvector on first initialization.
(
  set -euo pipefail

  datagov_db="${DATAGOV_DB:-datagov}"
  sync_db="${DATAGOV_SYNC_DB:-datasync}"
  for database in "$datagov_db" "$sync_db"; do
    case "$database" in
      ''|*[!A-Za-z0-9_]* )
        echo "Database names may contain only ASCII letters, digits, and underscores" >&2
        exit 1
        ;;
    esac
  done

  psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$POSTGRES_DB" \
    --set=datagov_db="$datagov_db" \
    --set=sync_db="$sync_db" <<'EOSQL'
SELECT format('CREATE DATABASE %I', :'datagov_db')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'datagov_db')\gexec
SELECT format('CREATE DATABASE %I', :'sync_db')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'sync_db')\gexec
EOSQL

  psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$datagov_db" \
    --command 'CREATE EXTENSION IF NOT EXISTS vector'
)

#!/usr/bin/env bash
# Creates the data-engine database on first initialization of an empty PostgreSQL volume.
# The primary platform database (POSTGRES_DB) is created by the official PostgreSQL entrypoint.
# Wrapped in a subshell so it behaves identically whether executed directly or sourced.
(
  set -euo pipefail

  engine_db="${DATA_ENGINE_DB:-ontoplato_engine}"
  if [ -z "$engine_db" ]; then
    echo "DATA_ENGINE_DB must not be empty" >&2
    exit 1
  fi

  psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" \
    --dbname "$POSTGRES_DB" \
    --set=engine_db="$engine_db" <<'EOSQL'
SELECT format('CREATE DATABASE %I', :'engine_db')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'engine_db')\gexec
EOSQL
)

#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ ! -e .env ]; then
  umask 077
  for setting in TAXIS_DB_PASSWORD TAXIS_READER_PASSWORD TAXIS_RUNTIME_PASSWORD TAXIS_BRIDGE_KEY; do
    printf '%s=%s\n' "$setting" "$(openssl rand -hex 32)"
  done > .env
fi
case "${1:-up}" in
  up) docker compose up --build -d --wait service ;;
  check)
    # Shared GitHub runners can exhaust the public ECR pull quota.
    if ! docker compose --profile test build checks; then
      [ "${GITHUB_ACTIONS:-}" = true ] || exit 1
      echo 'Taxis test build failed. Retrying with the Node image from Docker Hub.' >&2
      docker compose --profile test build --build-arg NODE_REGISTRY=docker.io/library checks
    fi
    if [ "${GITHUB_ACTIONS:-}" = true ] && ! docker compose pull db; then
      echo 'PostgreSQL pull failed. Retrying from Docker Hub.' >&2
      export TAXIS_POSTGRES_REGISTRY=docker.io/library
      docker compose pull db
    fi
    docker compose --profile test run --rm checks
    ;;
  down) docker compose down ;;
  *) echo 'Use up, check or down' >&2
     exit 2 ;;
esac

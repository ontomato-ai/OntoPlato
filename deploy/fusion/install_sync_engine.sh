#!/usr/bin/env bash
# Install or recreate the sync engine API and worker for a fused deployment.
#
# Usage:
#   ./install_sync_engine.sh --env-file /opt/fusion/sync-engine.env [--docker-host unix:///var/run/docker.sock]
#
# Host mode is required: the sync engine reads runtime context from the governance backend.
# The env file supplies the image, networks, and backend URL on each run.
# Re-running replaces the named containers without removing databases or volumes.
set -euo pipefail

ENV_FILE=""
DOCKER_HOST_URI="unix:///var/run/docker.sock"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env-file) ENV_FILE="$2"; shift 2 ;;
    --docker-host) DOCKER_HOST_URI="$2"; shift 2 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

[[ -n "$ENV_FILE" && -f "$ENV_FILE" ]] || { echo "--env-file must point to an existing file" >&2; exit 2; }

# shellcheck disable=SC1090
set -a; . "$ENV_FILE"; set +a

: "${DATA_SYNC_IMAGE:?DATA_SYNC_IMAGE is required}"
: "${DATA_SYNC_NETWORK_HOST:?DATA_SYNC_NETWORK_HOST is required}"
: "${DATA_SYNC_NETWORK_APP:?DATA_SYNC_NETWORK_APP is required}"
: "${DATA_SYNC_INTERNAL_TOKEN:?DATA_SYNC_INTERNAL_TOKEN is required}"
: "${DATA_SYNC_SOURCE_DB_CONTAINER:?DATA_SYNC_SOURCE_DB_CONTAINER is required}"

DOCKER=(docker -H "$DOCKER_HOST_URI")
API=datagov-fusion-sync-api
WORKER=datagov-fusion-sync-worker

# Read the governance database URL and convert it for psycopg.
SOURCE_DB_URL="$("${DOCKER[@]}" exec "$DATA_SYNC_SOURCE_DB_CONTAINER" sh -c 'echo "$DATABASE_URL"' \
  | sed 's#^postgresql+asyncpg://#postgresql://#')"
[[ -n "$SOURCE_DB_URL" ]] || { echo "Could not read DATABASE_URL from $DATA_SYNC_SOURCE_DB_CONTAINER" >&2; exit 1; }

start_api() {
  "${DOCKER[@]}" rm -f "$API" >/dev/null 2>&1 || true
  "${DOCKER[@]}" run -d --name "$API" \
    --network "$DATA_SYNC_NETWORK_HOST" --restart unless-stopped \
    --env-file "$ENV_FILE" \
    -e "DATA_SYNC_SOURCE_DATABASE_URL=$SOURCE_DB_URL" \
    "$DATA_SYNC_IMAGE" python -m uvicorn app.main:app --host 0.0.0.0 --port 19081 >/dev/null
  "${DOCKER[@]}" network connect --alias data-sync-backend "$DATA_SYNC_NETWORK_APP" "$API" >/dev/null
}

start_worker() {
  "${DOCKER[@]}" rm -f "$WORKER" >/dev/null 2>&1 || true
  "${DOCKER[@]}" run -d --name "$WORKER" \
    --network "$DATA_SYNC_NETWORK_APP" --restart unless-stopped \
    --env-file "$ENV_FILE" \
    -e DATA_SYNC_SERVICE_ROLE=worker \
    -e "DATA_SYNC_SOURCE_DATABASE_URL=$SOURCE_DB_URL" \
    --entrypoint python "$DATA_SYNC_IMAGE" -m app.worker >/dev/null
}

start_api
start_worker

echo "Waiting for the sync engine health check..."
for _ in $(seq 1 30); do
  if "${DOCKER[@]}" exec "$API" python -c 'import urllib.request;urllib.request.urlopen("http://127.0.0.1:19081/health",timeout=3)' >/dev/null 2>&1; then
    echo "The sync engine is ready (host mode)"
    "${DOCKER[@]}" exec "$API" python -c 'import urllib.request,json;print(json.load(urllib.request.urlopen("http://127.0.0.1:19081/runtime-mode")))'
    exit 0
  fi
  sleep 2
done

echo "Sync engine health check timed out; check the $API logs" >&2
exit 1

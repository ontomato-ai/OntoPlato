#!/usr/bin/env bash
# 融合部署：确保独立同步引擎的发布 worker 存在。
#
# 背景：sync-api 容器提供读写 API，但发布批次由 worker 角色消费。只起 API 时批次会一直
# 停在 running。本脚本从运行中的 API 容器继承镜像与环境，创建/重建 worker，并补上：
#   DATA_SYNC_SERVICE_ROLE=worker
#   DATA_SYNC_SOURCE_DATABASE_URL=postgresql://...（源库只读连接，取自治理后端 DATABASE_URL）
#
# 用法：
#   ./ensure_sync_worker.sh --docker-host unix:///var/run/docker.sock \
#     --api-container datagov-fusion-sync-api --backend-container datagov-4410-backend-1 \
#     --worker-name datagov-fusion-sync-worker --network datagov-4410_datagov-net
set -euo pipefail

DOCKER_HOST_VALUE="unix:///var/run/docker.sock"
API_CONTAINER="datagov-fusion-sync-api"
BACKEND_CONTAINER="datagov-4410-backend-1"
WORKER_NAME="datagov-fusion-sync-worker"
NETWORK="datagov-4410_datagov-net"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --docker-host) DOCKER_HOST_VALUE="$2"; shift 2 ;;
    --api-container) API_CONTAINER="$2"; shift 2 ;;
    --backend-container) BACKEND_CONTAINER="$2"; shift 2 ;;
    --worker-name) WORKER_NAME="$2"; shift 2 ;;
    --network) NETWORK="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

docker_cmd() { DOCKER_HOST="$DOCKER_HOST_VALUE" docker "$@"; }

image=$(docker_cmd inspect "$API_CONTAINER" --format '{{.Config.Image}}')
env_file=$(mktemp)
trap 'rm -f "$env_file"' EXIT
docker_cmd inspect "$API_CONTAINER" --format '{{range .Config.Env}}{{println .}}{{end}}' \
  | grep -vE '^(PATH|HOSTNAME|HOME|PWD)=' > "$env_file"

# 源库连接：同步 worker 直接读治理业务库；scheme 必须是 psycopg 接受的 postgresql://。
source_url=$(docker_cmd exec "$BACKEND_CONTAINER" sh -c 'echo "$DATABASE_URL"' \
  | sed 's#^postgresql+asyncpg://#postgresql://#')
if [[ -z "$source_url" ]]; then
  echo "backend DATABASE_URL is empty; cannot configure source data plane" >&2
  exit 3
fi

docker_cmd network connect "$NETWORK" "$API_CONTAINER" >/dev/null 2>&1 || true
docker_cmd rm -f "$WORKER_NAME" >/dev/null 2>&1 || true
docker_cmd run -d \
  --name "$WORKER_NAME" \
  --network "$NETWORK" \
  --restart unless-stopped \
  --env-file "$env_file" \
  -e DATA_SYNC_SERVICE_ROLE=worker \
  -e "DATA_SYNC_SOURCE_DATABASE_URL=$source_url" \
  --entrypoint python \
  "$image" -m app.worker >/dev/null

sleep 3
if [[ "$(docker_cmd inspect "$WORKER_NAME" --format '{{.State.Status}}')" != "running" ]]; then
  docker_cmd logs --tail 20 "$WORKER_NAME" >&2 || true
  echo "sync worker failed to start" >&2
  exit 4
fi
echo "sync worker ready: $WORKER_NAME ($image)"

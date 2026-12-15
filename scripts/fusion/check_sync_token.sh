#!/usr/bin/env bash
# 校验治理后端与同步引擎共用同一个内部令牌。
#
# 同步引擎在独立形态下只接受 `X-Data-Sync-Token`（或独立访问密钥）。后端代理会替浏览器
# 代持这个令牌，但两边值不一致时，同步模块的所有接口都会 403「独立同步需要有效管理员
# 访问密钥」——界面上看像"页面打不开"，实际是配置漂移。
#
# 用法：
#   ./check_sync_token.sh --backend-container datagov-4410-backend-1 \
#     --sync-container datagov-fusion-sync-api [--docker-host unix:///var/run/docker.sock]
set -uo pipefail

BACKEND_CONTAINER=""
SYNC_CONTAINER=""
DOCKER_HOST_URL=${DOCKER_HOST:-unix:///var/run/docker.sock}

while [ $# -gt 0 ]; do
  case "$1" in
    --backend-container) BACKEND_CONTAINER=$2; shift 2 ;;
    --sync-container) SYNC_CONTAINER=$2; shift 2 ;;
    --docker-host) DOCKER_HOST_URL=$2; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

[ -n "$BACKEND_CONTAINER" ] || { echo "--backend-container 必填" >&2; exit 2; }
[ -n "$SYNC_CONTAINER" ] || { echo "--sync-container 必填" >&2; exit 2; }

docker_() { DOCKER_HOST="$DOCKER_HOST_URL" docker "$@"; }

read_token() {
  local container=$1
  docker_ exec "$container" sh -c 'printf %s "${DATA_SYNC_INTERNAL_TOKEN:-}"' 2>/dev/null
}

if ! docker_ inspect "$BACKEND_CONTAINER" >/dev/null 2>&1; then
  echo "  ! 后端容器不存在：$BACKEND_CONTAINER（跳过令牌校验）" >&2
  exit 0
fi
if ! docker_ inspect "$SYNC_CONTAINER" >/dev/null 2>&1; then
  echo "  ! 同步引擎容器不存在：$SYNC_CONTAINER（跳过令牌校验）" >&2
  exit 0
fi

backend_token=$(read_token "$BACKEND_CONTAINER")
sync_token=$(read_token "$SYNC_CONTAINER")

if [ -z "$sync_token" ]; then
  echo "  ! 同步引擎未设置 DATA_SYNC_INTERNAL_TOKEN（跳过令牌校验）" >&2
  exit 0
fi
if [ -z "$backend_token" ]; then
  echo "  ✗ 后端未设置 DATA_SYNC_INTERNAL_TOKEN，同步模块会整体 403" >&2
  echo "    请在后端环境里配置与同步引擎相同的值，然后重建后端容器" >&2
  exit 1
fi

backend_hash=$(printf %s "$backend_token" | sha256sum | cut -c1-12)
sync_hash=$(printf %s "$sync_token" | sha256sum | cut -c1-12)

if [ "$backend_hash" != "$sync_hash" ]; then
  echo "  ✗ 两端 DATA_SYNC_INTERNAL_TOKEN 不一致（后端 $backend_hash / 同步 $sync_hash）" >&2
  echo "    同步接口会返回 403「独立同步需要有效管理员访问密钥」" >&2
  echo "    修法：把后端的 DATA_SYNC_INTERNAL_TOKEN 改成同步引擎的值（只比哈希，不打印明文），重建后端容器后重跑本检查" >&2
  exit 1
fi

echo "  ✓ 内部令牌一致（$sync_hash）"

#!/usr/bin/env bash
# 部署后的收尾步骤：把该自动的事情做完，避免现场人员记步骤。
#
# 包含：1) 把平台模型投影到治理后端（幂等）；2) 同步引擎内部令牌一致性；
#       3) 可选网络体检；4) 可选验收脚本。
#
# 用法：
#   ./post_deploy.sh --platform-pg <pg容器> --env-file <平台.env> --domain-id <域> \
#     --governance-api http://127.0.0.1:18080 \
#     [--network-check <host>:<port> --backend-container <后端容器>] \
#     [--sync-container datagov-fusion-sync-api] \
#     [--verify ./verify_fusion.sh --preview http://host:15175 --token <tk>]
set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
BACKEND_CONTAINER=""
SYNC_CONTAINER=${SYNC_CONTAINER:-datagov-fusion-sync-api}
SYNC_DOMAINS=()
SYNC_PROJECT_ID=""
SYNC_NETWORK=${SYNC_NETWORK:-datagov-4410_datagov-net}
PLATFORM_URL=${PLATFORM_URL:-http://127.0.0.1:3000}
MODEL_DOCKER_HOST=${DOCKER_HOST:-unix:///var/run/docker.sock}
NETWORK_DOCKER_HOST=unix:///var/run/docker.sock
PLATFORM_PG=""
ENV_FILE=""
DOMAIN_ID=""
GOVERNANCE_API="http://127.0.0.1:18080"
ADMIN_USER="admin"
ADMIN_PASSWORD=${GOVERNANCE_ADMIN_PASSWORD:-}
NETWORK_TARGETS=()
VERIFY_CMD=()

while [ $# -gt 0 ]; do
  case "$1" in
    --platform-pg) PLATFORM_PG=$2; shift 2 ;;
    --env-file) ENV_FILE=$2; shift 2 ;;
    --domain-id) DOMAIN_ID=$2; shift 2 ;;
    --governance-api) GOVERNANCE_API=$2; shift 2 ;;
    --admin-user) ADMIN_USER=$2; shift 2 ;;
    --admin-password) ADMIN_PASSWORD=$2; shift 2 ;;
    --network-check) NETWORK_TARGETS+=("$2"); shift 2 ;;
    --backend-container) BACKEND_CONTAINER=$2; shift 2 ;;
    --sync-container) SYNC_CONTAINER=$2; shift 2 ;;
    --sync-domain) SYNC_DOMAINS+=("$2"); shift 2 ;;
    --sync-project-id) SYNC_PROJECT_ID=$2; shift 2 ;;
    --sync-network) SYNC_NETWORK=$2; shift 2 ;;
    --platform-url) PLATFORM_URL=$2; shift 2 ;;
    --model-docker-host) MODEL_DOCKER_HOST=$2; shift 2 ;;
    --network-docker-host) NETWORK_DOCKER_HOST=$2; shift 2 ;;
    --verify) shift; VERIFY_CMD=("$@"); break ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

[ -n "$PLATFORM_PG" ] || { echo "--platform-pg 必填" >&2; exit 2; }
[ -n "$ENV_FILE" ] || { echo "--env-file 必填" >&2; exit 2; }
[ -n "$ADMIN_PASSWORD" ] || { echo "缺少治理管理员密码：--admin-password 或 GOVERNANCE_ADMIN_PASSWORD" >&2; exit 2; }

fails=0
step() { echo; echo "== $*"; }

step "1/4 投影平台模型"
model_args=(--platform-pg "$PLATFORM_PG" --env-file "$ENV_FILE")
[ -n "$DOMAIN_ID" ] && model_args+=(--domain-id "$DOMAIN_ID")
if DOCKER_HOST="$MODEL_DOCKER_HOST" python3 "$SCRIPT_DIR/project_platform_model.py" \
  "${model_args[@]}" \
  --governance-api "$GOVERNANCE_API" --admin-user "$ADMIN_USER" --admin-password "$ADMIN_PASSWORD"; then
  echo "  ✓ 模型已就绪"
else
  echo "  ✗ 模型投影失败（对话会报“无可用 LLM 配置”）" >&2
  fails=$((fails + 1))
fi

step "1.5/4 发布 worker"
if [ -n "$SYNC_PROJECT_ID" ] && [ ${#SYNC_DOMAINS[@]} -gt 0 ] && [ -n "$BACKEND_CONTAINER" ]; then
  if DOCKER_HOST="$MODEL_DOCKER_HOST" "$SCRIPT_DIR/ensure_sync_worker.sh" \
    --docker-host "$MODEL_DOCKER_HOST" --api-container "$SYNC_CONTAINER" \
    --backend-container "$BACKEND_CONTAINER" --network "$SYNC_NETWORK"; then
    echo "  ✓ 同步 worker 已就绪"
  else
    echo "  ✗ 同步 worker 启动失败：批次会停在 running" >&2; fails=$((fails+1))
  fi
else
  echo "  - 未提供 --sync-project-id/--sync-domain/--backend-container，跳过 worker"
fi
step "2/4 同步引擎令牌一致性"
if [ -z "$BACKEND_CONTAINER" ]; then
  echo "  - 未提供 --backend-container，跳过"
elif "$SCRIPT_DIR/check_sync_token.sh" --backend-container "$BACKEND_CONTAINER" \
    --sync-container "$SYNC_CONTAINER" --docker-host "$NETWORK_DOCKER_HOST"; then
  echo "  ✓ 同步接口鉴权配置正确"
else
  echo "  ✗ 同步接口会整体 403，先修令牌再继续" >&2
  fails=$((fails + 1))
fi

step "3/4 网络体检"
if [ ${#NETWORK_TARGETS[@]} -eq 0 ] || [ -z "$BACKEND_CONTAINER" ]; then
  echo "  - 未提供 --network-check/--backend-container，跳过"
else
  for target in "${NETWORK_TARGETS[@]}"; do
    host=${target%%:*}
    port=${target##*:}
    if "$SCRIPT_DIR/check_host_network.sh" --host-ip "$host" --backend-container "$BACKEND_CONTAINER" \
        --docker-host "$NETWORK_DOCKER_HOST" \
        --host-port "$port" >/tmp/post-deploy-net.log 2>&1; then
      echo "  ✓ ${host}:${port} 可达"
    else
      echo "  ! ${host}:${port} 不可达，详见 /tmp/post-deploy-net.log" >&2
    fi
  done
fi

step "4/4 验收"
if [ ${#VERIFY_CMD[@]} -eq 0 ]; then
  echo "  - 未提供 --verify，跳过（建议部署后手动跑一次 verify_fusion.sh）"
else
  if "${VERIFY_CMD[@]}"; then
    echo "  ✓ 验收通过"
  else
    echo "  ✗ 验收失败" >&2
    fails=$((fails + 1))
  fi
fi

echo
if [ "$fails" -eq 0 ]; then
  echo "部署收尾完成"
  exit 0
fi
echo "部署收尾有 ${fails} 项失败，见上面的输出" >&2
exit 1

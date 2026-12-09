#!/usr/bin/env bash
# 部署后的收尾步骤：把该自动的事情做完，避免现场人员记步骤。
#
# 包含：1) 把平台模型投影到治理后端（幂等）；2) 可选网络体检；3) 可选验收脚本。
#
# 用法：
#   ./post_deploy.sh --platform-pg <pg容器> --env-file <平台.env> --domain-id <域> \
#     --governance-api http://127.0.0.1:18080 \
#     [--network-check 10.203.1.175:23306 --backend-container <后端容器>] \
#     [--verify ./verify_fusion.sh --preview http://host:15175 --token <tk>]
set -uo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
BACKEND_CONTAINER=""
MODEL_DOCKER_HOST=${DOCKER_HOST:-unix:///var/run/docker.sock}
NETWORK_DOCKER_HOST=unix:///var/run/docker.sock
PLATFORM_PG=""
ENV_FILE=""
DOMAIN_ID=""
GOVERNANCE_API="http://127.0.0.1:18080"
ADMIN_USER="admin"
ADMIN_PASSWORD="admin123"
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
    --model-docker-host) MODEL_DOCKER_HOST=$2; shift 2 ;;
    --network-docker-host) NETWORK_DOCKER_HOST=$2; shift 2 ;;
    --verify) shift; VERIFY_CMD=("$@"); break ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

[ -n "$PLATFORM_PG" ] || { echo "--platform-pg 必填" >&2; exit 2; }
[ -n "$ENV_FILE" ] || { echo "--env-file 必填" >&2; exit 2; }
[ -n "$DOMAIN_ID" ] || { echo "--domain-id 必填" >&2; exit 2; }

fails=0
step() { echo; echo "== $*"; }

step "1/3 投影平台模型"
if DOCKER_HOST="$MODEL_DOCKER_HOST" python3 "$SCRIPT_DIR/project_platform_model.py" \
  --platform-pg "$PLATFORM_PG" --env-file "$ENV_FILE" --domain-id "$DOMAIN_ID" \
  --governance-api "$GOVERNANCE_API" --admin-user "$ADMIN_USER" --admin-password "$ADMIN_PASSWORD"; then
  echo "  ✓ 模型已就绪"
else
  echo "  ✗ 模型投影失败（对话会报“无可用 LLM 配置”）" >&2
  fails=$((fails + 1))
fi

step "2/3 网络体检"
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

step "3/3 验收"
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

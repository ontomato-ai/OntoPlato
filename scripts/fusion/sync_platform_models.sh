#!/usr/bin/env bash
# 周期性把平台已配置的模型投影到治理后端（幂等）。
#
# 现场不需要任何模板：脚本直接读平台 `agent_runtime.model_settings`，自动选择已配置
# 默认模型的域；治理侧的模型配置是全局的，多域时按顺序投影、最后一个生效。
#
# 可由 cron/systemd timer 调用，环境参数全部走变量：
#   PLATFORM_PG=ontoplato-postgres-1 \
#   ENV_FILE=/opt/platform/.env \
#   GOVERNANCE_API=http://127.0.0.1:18080 \
#   ./sync_platform_models.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
: "${PLATFORM_PG:?PLATFORM_PG is required}"
: "${ENV_FILE:?ENV_FILE is required}"

exec python3 "$SCRIPT_DIR/project_platform_model.py" \
  --platform-pg "$PLATFORM_PG" \
  --env-file "$ENV_FILE" \
  --governance-api "${GOVERNANCE_API:-http://127.0.0.1:18080}" \
  --admin-user "${GOVERNANCE_ADMIN_USER:-admin}" \
  --admin-password "${GOVERNANCE_ADMIN_PASSWORD:?GOVERNANCE_ADMIN_PASSWORD is required}" \
  --docker "${DOCKER_CLI:-docker}" \
  "$@"

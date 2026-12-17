#!/usr/bin/env bash
# Install the periodic platform-model projection (cron) for a fused deployment.
#
# Usage:
#   ./install_model_sync.sh --source-dir <dir with project_platform_model.py + sync_platform_models.sh> \
#     --env-file /etc/ontoplato-fusion/model-sync.env --ops-dir /data/.../fusion-scripts [--schedule "*/10 * * * *"]
# The env file must use `export KEY=value` lines; cron sources it and execs the sync script.
set -euo pipefail
SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_TARGET=""; OPS_DIR=""; SCHEDULE="*/10 * * * *"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --source-dir) SOURCE_DIR="$2"; shift 2 ;;
    --env-file) ENV_TARGET="$2"; shift 2 ;;
    --ops-dir) OPS_DIR="$2"; shift 2 ;;
    --schedule) SCHEDULE="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
[[ -n "$ENV_TARGET" && -n "$OPS_DIR" ]] || { echo "--env-file and --ops-dir are required" >&2; exit 2; }
[[ -f "$SOURCE_DIR/project_platform_model.py" && -f "$SOURCE_DIR/sync_platform_models.sh" ]] || { echo "source scripts missing" >&2; exit 2; }
if ! grep -q '^export ' "$ENV_TARGET"; then
  echo "env file must use export KEY=value lines" >&2; exit 2
fi
install -d -m 755 "$OPS_DIR"
install -m 755 "$SOURCE_DIR/project_platform_model.py" "$OPS_DIR/project_platform_model.py"
install -m 755 "$SOURCE_DIR/sync_platform_models.sh" "$OPS_DIR/sync_platform_models.sh"
install -d -m 755 "$(dirname "$OPS_DIR")/logs"
log_file="$(dirname "$OPS_DIR")/logs/model-sync.log"
install -m 600 "$ENV_TARGET" "$ENV_TARGET"
printf '%s root /bin/sh -c ". %s && exec %s/sync_platform_models.sh >> %s 2>&1"\n' "$SCHEDULE" "$ENV_TARGET" "$OPS_DIR" "$log_file" > /etc/cron.d/ontoplato-model-sync
chmod 644 /etc/cron.d/ontoplato-model-sync
echo "installed model projection: $OPS_DIR (cron $SCHEDULE)"

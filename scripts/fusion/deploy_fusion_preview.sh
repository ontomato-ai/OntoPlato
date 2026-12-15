#!/usr/bin/env bash
# Restart the fused preview on the resolved artefacts and prove it answers.
#
# Restarting by hand has bitten this project more than once: a half-written dist
# starts and then serves 404s, an old process keeps the port, and the preview's
# --api-origin and the session bridge's --backend drift apart.
#
# Usage:
#   deploy_fusion_preview.sh --script <serve_readonly_preview.py> \
#     --ui-dist <dir> --sync-dist <dir> \
#     --listen <addr> --port <port> \
#     --api-origin <url> --parent-origin <url> [--log <file>] [--pid-file <file>]
set -euo pipefail

SCRIPT=""
UI_DIST=""
SYNC_DIST=""
LISTEN="127.0.0.1"
PORT=""
API_ORIGIN=""
PARENT_ORIGIN=""
PREFIX=${PREFIX:-/apps/app-datagov-workbench/}
LOG=""
PID_FILE=""

while [ $# -gt 0 ]; do
  case "$1" in
    --script) SCRIPT=$2; shift 2 ;;
    --ui-dist) UI_DIST=$2; shift 2 ;;
    --sync-dist) SYNC_DIST=$2; shift 2 ;;
    --listen) LISTEN=$2; shift 2 ;;
    --port) PORT=$2; shift 2 ;;
    --api-origin) API_ORIGIN=$2; shift 2 ;;
    --parent-origin) PARENT_ORIGIN=$2; shift 2 ;;
    --log) LOG=$2; shift 2 ;;
    --pid-file) PID_FILE=$2; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

for required in SCRIPT UI_DIST PORT API_ORIGIN PARENT_ORIGIN; do
  [ -n "${!required}" ] || { echo "--${required,,} is required" >&2; exit 2; }
done

# Refuse to start on a half-written build: this is the failure that looks like
# "the page is blank" rather than "the build failed".
[ -f "$UI_DIST/index.html" ] || { echo "UI dist has no index.html: $UI_DIST" >&2; exit 1; }
if [ -n "$SYNC_DIST" ]; then
  [ -f "$SYNC_DIST/index.html" ] || { echo "sync dist has no index.html: $SYNC_DIST" >&2; exit 1; }
fi

port_pids() {
  ss -H -lntp "( sport = :$PORT )" 2>/dev/null | grep -oP 'pid=\K[0-9]+' | sort -u || true
}

stop_previous() {
  local pids
  pids=$(port_pids)
  [ -z "$pids" ] && return 0
  for pid in $pids; do
    ps -p "$pid" -o args= 2>/dev/null | grep -q serve_readonly_preview || continue
    kill "$pid" 2>/dev/null || true
  done
  for _ in $(seq 1 20); do
    [ -z "$(port_pids)" ] && break
    sleep 0.5
  done
  [ -z "$(port_pids)" ] || { echo "port $PORT is still held" >&2; exit 1; }
}

args=(--dist-dir "$UI_DIST" --prefix "$PREFIX" --listen "$LISTEN" --port "$PORT" --parent-origin "$PARENT_ORIGIN" --api-origin "$API_ORIGIN")
[ -n "$SYNC_DIST" ] && args+=(--sync-ui-dir "$SYNC_DIST" --sync-ui-prefix /apps/app-datagov-workbench/sync/)

stop_previous
if [ -n "$LOG" ]; then
  mkdir -p "$(dirname "$LOG")"
  setsid nohup python3 "$SCRIPT" "${args[@]}" >"$LOG" 2>&1 </dev/null &
else
  setsid nohup python3 "$SCRIPT" "${args[@]}" >/dev/null 2>&1 </dev/null &
fi
[ -n "$PID_FILE" ] && echo $! >"$PID_FILE"

for _ in $(seq 1 40); do
  if curl -fsS -m 2 -o /dev/null "http://$LISTEN:$PORT/apps/app-datagov-workbench/build-info.json" 2>/dev/null; then
    echo "preview ready on http://$LISTEN:$PORT"
    exit 0
  fi
  sleep 0.5
done

echo "preview did not answer on http://$LISTEN:$PORT" >&2
[ -n "$LOG" ] && tail -20 "$LOG" >&2
exit 1

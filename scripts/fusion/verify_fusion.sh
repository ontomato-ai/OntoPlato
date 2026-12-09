#!/usr/bin/env bash
# One acceptance run for the fused deployment.
#
# Every earlier round re-derived which checks matter, sometimes skipping one.
# This runs the same set every time and fails on the first miss:
#   platform health, governance backend health, the platform read of the domain
#   tables, the platform session exchange, the preview answering, and the
#   browser journey that exercises the three-pane module.
#
# Usage:
#   verify_fusion.sh --platform <url> --backend <url> --preview <url> --token <tk>
#                    --journey-image <image> [--journey-script <dir>]
set -euo pipefail

PLATFORM=""
BACKEND=""
PREVIEW=""
TOKEN=""
IMAGE=""
JOURNEY_DIR=""
DOCKER=${DOCKER_BIN:-docker}

while [ $# -gt 0 ]; do
  case "$1" in
    --platform) PLATFORM=$2; shift 2 ;;
    --backend) BACKEND=$2; shift 2 ;;
    --preview) PREVIEW=$2; shift 2 ;;
    --token) TOKEN=$2; shift 2 ;;
    --journey-image) IMAGE=$2; shift 2 ;;
    --journey-script) JOURNEY_DIR=$2; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

for required in PLATFORM BACKEND PREVIEW TOKEN IMAGE; do
  [ -n "${!required}" ] || { echo "--${required,,} is required" >&2; exit 2; }
done

failures=0
check() {
  local name=$1 expected=$2 url=$3 headers=${4:-}
  local status
  # shellcheck disable=SC2086
  status=$(curl -sS -m 20 -o /dev/null -w '%{http_code}' $headers "$url" || echo 000)
  if [ "$status" = "$expected" ]; then
    echo "ok   $name ($status)"
  else
    echo "FAIL $name (got $status, want $expected)" >&2
    failures=$((failures + 1))
  fi
}

check "platform health" 200 "$PLATFORM/api/health"
check "governance backend" 200 "$BACKEND/health"
check "domain tables read" 200 "$PLATFORM/api/data-query/platform/fusion/tables?limit=1" "-H tk:$TOKEN"
check "platform session" 200 "$PLATFORM/api/datagov-session?projectId=1" "-X POST -H tk:$TOKEN"
check "preview" 200 "$PREVIEW/apps/app-datagov-workbench/build-info.json"

if [ -n "$JOURNEY_DIR" ]; then
  [ -d "$JOURNEY_DIR" ] || { echo "journey dir missing: $JOURNEY_DIR" >&2; exit 2; }
  log="$JOURNEY_DIR/verify-journey.log"
  $DOCKER run --rm --network host --memory 1600m \
    -e JOURNEY_PLATFORM="$PLATFORM" \
    -v "$JOURNEY_DIR/sessions.json:/fixture/sessions.json:ro" \
    -v "$JOURNEY_DIR/check_175_journey.cjs:/fixture/check_175_journey.cjs:ro" \
    -v "$JOURNEY_DIR/journey-out:/out" \
    --entrypoint node "$IMAGE" /fixture/check_175_journey.cjs >"$log" 2>&1 &
  journey_pid=$!
  for _ in $(seq 1 100); do
    if grep -qE 'PASS|FAIL' "$log" 2>/dev/null; then break; fi
    sleep 3
  done
  wait "$journey_pid" || true
  if grep -q '^PASS' "$log" 2>/dev/null; then
    echo "ok   journey ($(tail -1 "$log"))"
  elif grep -q '^FAIL' "$log" 2>/dev/null; then
    echo "FAIL journey: $(tail -3 "$log" | tr '\n' ' ')" >&2
    failures=$((failures + 1))
  else
    echo "FAIL journey: no verdict (see $log)" >&2
    failures=$((failures + 1))
  fi
fi

if [ "$failures" -ne 0 ]; then
  echo "$failures check(s) failed" >&2
  exit 1
fi
echo "all checks passed"

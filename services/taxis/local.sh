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
    docker compose --profile test build checks
    docker compose --profile test run --rm checks
    ;;
  down) docker compose down ;;
  *) echo 'Use up, check or down' >&2
     exit 2 ;;
esac

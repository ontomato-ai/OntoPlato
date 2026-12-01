#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
public_sha=${1:?用法：scripts/set-public-pin.sh <公共完整 SHA>}
[[ "$public_sha" =~ ^[0-9a-f]{40}$ ]] || {
  echo "需要公共仓的 40 位小写提交 SHA" >&2
  exit 1
}
checked_out=$(git -C ../ontomato rev-parse HEAD)
if [ "$checked_out" != "$public_sha" ]; then
  printf '相邻公共检出为 %s，请先检出目标 %s\n' "$checked_out" "$public_sha" >&2
  exit 1
fi

pnpm install --lockfile-only --no-frozen-lockfile --ignore-scripts
printf '%s\n' "$public_sha" > scripts/ci-public-pin

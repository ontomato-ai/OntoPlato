#!/usr/bin/env bash
# Build the fused interfaces reproducibly.
#
# Rounds were lost to build pitfalls that are easy to repeat:
#   * the host runs out of memory and vite exits without writing index.html;
#   * the sync interface silently falls back to the legacy read path unless
#     VITE_DATAGOV_SHELL is set;
#   * a node_modules symlink into a host path does not resolve inside the
#     container, so the build dies with MODULE_NOT_FOUND.
#
# This script frees stale probe containers, mounts the real dependency tree,
# builds into <dir>/dist, and refuses to report success without index.html.
#
# Usage:
#   DOCKER_HOST=unix:///run/ontomato419-docker/docker.sock \
#     build_fusion_ui.sh --builder <node image> --ui <dir> [--sync <dir>] \
#                        [--node-modules <dir>]
set -euo pipefail

DOCKER=${DOCKER_BIN:-docker}
BUILDER_IMAGE=""
UI_DIR=""
SYNC_DIR=""
NODE_MODULES=""

while [ $# -gt 0 ]; do
  case "$1" in
    --ui) UI_DIR=$2; shift 2 ;;
    --sync) SYNC_DIR=$2; shift 2 ;;
    --builder) BUILDER_IMAGE=$2; shift 2 ;;
    --node-modules) NODE_MODULES=$2; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

[ -n "$BUILDER_IMAGE" ] || { echo "--builder IMAGE is required" >&2; exit 2; }
[ -n "$UI_DIR" ] || { echo "--ui DIR is required" >&2; exit 2; }

free_stale_probes() {
  $DOCKER ps -a --format '{{.Names}} {{.Image}}' \
    | awk '/workbench-candidate|fusion-probe/ && $1 !~ /fusion-test-workbench/ {print $1}' \
    | xargs -r $DOCKER rm -f >/dev/null 2>&1 || true
}

build_one() {
  local src=$1 label=$2
  local deps=$NODE_MODULES
  if [ -z "$deps" ] && [ -L "$src/node_modules" ]; then
    deps=$(readlink -f "$src/node_modules")
  fi
  if [ -z "$deps" ]; then
    [ -d "$src/node_modules" ] || { echo "$label: missing node_modules in $src" >&2; exit 1; }
    deps="$src/node_modules"
  fi
  [ -d "$deps" ] || { echo "$label: node_modules target missing: $deps" >&2; exit 1; }

  rm -rf "$src/dist"
  $DOCKER run --rm --network none --memory 6g --cpus 3 \
    -v "$src:/src" -v "$deps:/src/node_modules" \
    -w /src \
    -e VITE_DATAGOV_SHELL=ontoplato \
    -e VITE_DATAGOV_BASE_PATH=/apps/app-datagov-workbench/ \
    -e VITE_BASE_PATH=/apps/app-datagov-workbench/sync/ \
    --entrypoint node "$BUILDER_IMAGE" \
    --max-old-space-size=4096 ./node_modules/vite/bin/vite.js build --outDir /src/dist --emptyOutDir
  if [ ! -f "$src/dist/index.html" ]; then
    echo "BUILD INCOMPLETE: $label produced no index.html (usually out of memory)" >&2
    exit 1
  fi
  echo "built $label -> $src/dist"
}

free_stale_probes
[ -n "$SYNC_DIR" ] && build_one "$SYNC_DIR" "sync interface"
build_one "$UI_DIR" "workbench interface"
echo OK

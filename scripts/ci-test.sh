#!/usr/bin/env bash
# Run Node lint, typecheck, unit tests, script tests, and Java tests inside the same
# base images used by product builds. Does not depend on host Node/pnpm and writes
# node_modules with the caller's uid/gid.
set -euo pipefail

container_owner_label="io.ontomato.ci.test-job=${CI_JOB_ID:-}"
if [ "${1:-}" = cleanup ]; then
  : "${CI_JOB_ID:?cleanup requires CI_JOB_ID}"
  # All test containers use --rm and are removed by Docker once stopped.
  docker ps -q --filter "label=$container_owner_label" | xargs -r docker stop
  exit
fi

cd "$(dirname "$0")/.."
repo_root=$(realpath "$PWD")

# Single source of truth for the Node builder image and pnpm version.
dockerfile="$repo_root/docker/workbench/Dockerfile"
node_image=$(sed -n 's/^ARG NODE_BUILDER_IMAGE=//p' "$dockerfile" | head -1)
pnpm_version=$(sed -n 's/^ARG PNPM_VERSION=//p' "$dockerfile" | head -1)
[ -n "$node_image" ] && [ -n "$pnpm_version" ] || {
  echo "Failed to read NODE_BUILDER_IMAGE or PNPM_VERSION from $dockerfile" >&2; exit 1; }
[ -f "$repo_root/pom.xml" ] || {
  echo "Missing $repo_root/pom.xml" >&2; exit 1; }

# Keep HOME and pnpm store under ignored .build/ and mount at the exact host path so
# symlinks inside node_modules remain valid on the host.
ci_root="$repo_root/.build/ci-test"
mkdir -p "$ci_root/home" "$ci_root/store"

# Tests invoke git. Mount the repository root (and worktree common .git dir when
# running in a worktree) and register it as safe.directory.
mount_paths=()
container_mounts=()
append_mount() {
  local target=$1 existing
  for existing in ${mount_paths[@]+"${mount_paths[@]}"}; do
    case "$target" in
      "$existing"|"$existing"/*) return 0 ;;
    esac
  done
  mount_paths+=("$target")
  container_mounts+=(--volume "$target:$target")
}

safe_dirs=()
append_safe_dir() {
  local dir=$1 existing
  for existing in ${safe_dirs[@]+"${safe_dirs[@]}"}; do
    [ "$existing" = "$dir" ] && return 0
  done
  safe_dirs+=("$dir")
}

top=$(cd "$repo_root" && realpath "$(git rev-parse --show-toplevel)")
common=$(cd "$repo_root" && realpath "$(git rev-parse --git-common-dir)")
append_safe_dir "$repo_root"
append_safe_dir "$top"
append_mount "$top"
append_mount "$repo_root"
append_mount "$ci_root"
append_mount "$common"

git_safe_env=(--env "GIT_CONFIG_COUNT=${#safe_dirs[@]}")
for i in "${!safe_dirs[@]}"; do
  git_safe_env+=(--env "GIT_CONFIG_KEY_${i}=safe.directory" --env "GIT_CONFIG_VALUE_${i}=${safe_dirs[$i]}")
done

time_phase() {
  local name=$1 started=$SECONDS exit_code=0
  shift
  if [ -n "${CI_TEST_PHASE_FILE:-}" ]; then
    printf '%s\n' "$name" > "$CI_TEST_PHASE_FILE"
  fi
  "$@" || exit_code=$?
  printf 'CI_TEST_TIMING phase=%s seconds=%s exit_code=%s\n' "$name" "$((SECONDS - started))" "$exit_code" >&2
  return "$exit_code"
}

docker run --rm --label "$container_owner_label" \
  --user "$(id -u):$(id -g)" \
  --env HOME="$ci_root/home" \
  --env CI_TEST_PHASE_FILE \
  --env npm_config_store_dir="$ci_root/store" \
  "${git_safe_env[@]}" \
  "${container_mounts[@]}" \
  --workdir "$repo_root" \
  --entrypoint bash \
  "$node_image" -c "$(declare -f time_phase)"'
    set -euo pipefail
    # /usr/local is not writable as non-root; install pnpm under HOME.
    prefix="$HOME/pnpm"
    time_phase pnpm-setup npm install --global --prefix "$prefix" "pnpm@'"$pnpm_version"'" >/dev/null
    export PATH="$prefix/bin:$PATH"
    pnpm --version
    time_phase frozen-lockfile pnpm install --frozen-lockfile
    printf "CI_TEST_CACHE_LOCK_SHA=%s\n" "$(sha256sum pnpm-lock.yaml | cut -d " " -f1)" > .build/ci-test-cache.env
    time_phase lint pnpm lint
    time_phase typecheck pnpm typecheck
    time_phase node-tests pnpm test
    time_phase script-tests pnpm test:scripts
  '

time_phase java-tests bash scripts/ci-test-java.sh --label "$container_owner_label"

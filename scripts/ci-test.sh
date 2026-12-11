#!/usr/bin/env bash
# Run Node lint, typecheck, unit tests, script tests, and Java tests inside the same
# base images used by product builds. Does not depend on host Node/pnpm and writes
# node_modules with the caller's uid/gid.
#
# Usage:
#   scripts/ci-test.sh [all|lint|typecheck|node-tests-packages|node-tests-workbench-server|node-tests-platform-web|node-tests-web [shard]|script-tests|java-tests|cleanup]
set -euo pipefail

phase=${1:-all}
shard=${2:-}

container_owner_label="io.ontomato.ci.test-job=${CI_JOB_ID:-}"
if [ "$phase" = cleanup ]; then
  : "${CI_JOB_ID:?cleanup requires CI_JOB_ID}"
  # All test containers use --rm and are removed by Docker once stopped.
  docker ps -q --filter "label=$container_owner_label" | xargs -r docker stop
  exit
fi

case "$phase" in
  all | lint | typecheck | node-tests-packages | node-tests-workbench-server | node-tests-platform-web | node-tests-web | script-tests | java-tests) ;;
  *)
    echo "Unknown ci-test phase: $phase" >&2
    exit 2
    ;;
esac

cd "$(dirname "$0")/.."
repo_root=$(realpath "$PWD")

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

[ -f "$repo_root/pom.xml" ] || {
  echo "Missing $repo_root/pom.xml" >&2; exit 1; }

if [ "$phase" = java-tests ]; then
  time_phase java-tests bash scripts/ci-test-java.sh --label "$container_owner_label"
  exit
fi

# Single source of truth for the Node builder image and pnpm version.
dockerfile="$repo_root/docker/workbench/Dockerfile"
node_image=$(sed -n 's/^ARG NODE_BUILDER_IMAGE=//p' "$dockerfile" | head -1)
pnpm_version=$(sed -n 's/^ARG PNPM_VERSION=//p' "$dockerfile" | head -1)
[ -n "$node_image" ] && [ -n "$pnpm_version" ] || {
  echo "Failed to read NODE_BUILDER_IMAGE or PNPM_VERSION from $dockerfile" >&2; exit 1; }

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
    phase=$1
    shard=$2
    pnpm_version=$3
    # /usr/local is not writable as non-root; install pnpm under HOME.
    prefix="$HOME/pnpm"
    time_phase pnpm-setup npm install --global --prefix "$prefix" "pnpm@$pnpm_version" >/dev/null
    export PATH="$prefix/bin:$PATH"
    pnpm --version
    time_phase frozen-lockfile pnpm install --frozen-lockfile
    printf "CI_TEST_CACHE_LOCK_SHA=%s\n" "$(sha256sum pnpm-lock.yaml | cut -d " " -f1)" > .build/ci-test-cache.env

    # Match the runner core count up to 4 workers (more happy-dom workers saturate Vite transforms).
    vitest_workers=$(nproc)
    if [ "$vitest_workers" -gt 4 ]; then
      vitest_workers=4
    fi
    echo "CI_VITEST_WORKERS=$vitest_workers nproc=$(nproc)"

    run_node_tests_packages() {
      pnpm --filter @ontomato/skill-scripts build
      pnpm --filter @ontomato/contracts test
      pnpm --workspace-concurrency=1 -r \
        --filter "!@ontomato/contracts" \
        --filter "!@ontomato/apps-sdk" \
        --filter "!@ontomato/workbench-server" \
        --filter "!@ontomato/platform-web" \
        --if-present run test --minWorkers=1 --maxWorkers="$vitest_workers"
    }

    run_node_tests_workbench_server() {
      pnpm --filter @ontomato/skill-scripts build
      pnpm --filter @ontomato/workbench-server run test --minWorkers=1 --maxWorkers="$vitest_workers"
    }

    run_node_tests_platform_web() {
      pnpm --filter @ontomato/skill-scripts build
      pnpm --filter @ontomato/platform-web run test --minWorkers=1 --maxWorkers="$vitest_workers"
    }

    run_node_tests_web() {
      pnpm --filter @ontomato/skill-scripts build
      local args=(--minWorkers=1 --maxWorkers="$vitest_workers")
      if [ -n "$shard" ]; then
        args=(--shard="$shard" "${args[@]}")
      fi
      pnpm --filter @ontomato/workbench run test:web "${args[@]}"
    }

    case "$phase" in
      all)
        time_phase lint pnpm lint
        time_phase typecheck pnpm typecheck
        time_phase node-tests pnpm test
        time_phase script-tests pnpm test:scripts
        ;;
      lint)
        time_phase lint pnpm lint
        ;;
      typecheck)
        time_phase typecheck pnpm typecheck
        ;;
      node-tests-packages)
        time_phase node-tests-packages run_node_tests_packages
        ;;
      node-tests-workbench-server)
        time_phase node-tests-workbench-server run_node_tests_workbench_server
        ;;
      node-tests-platform-web)
        time_phase node-tests-platform-web run_node_tests_platform_web
        ;;
      node-tests-web)
        time_phase "node-tests-web${shard:+-$shard}" run_node_tests_web
        ;;
      script-tests)
        time_phase script-tests pnpm test:scripts
        ;;
    esac
  ' _ "$phase" "$shard" "$pnpm_version"

if [ "$phase" = all ]; then
  time_phase java-tests bash scripts/ci-test-java.sh --label "$container_owner_label"
fi

#!/usr/bin/env bash
# 在构建用的同一枚 Node 基础镜像里跑企业 Node 测试：不依赖 Runner 主机的 Node/pnpm，也不在共享机器上
# 装全局包。工作区与 prepare 产出的 ../ontomato 按流水线里的同一路径挂进去，node_modules 由当前
# uid/gid 写出，shell executor 下次清理不会碰到 root 拥有的文件。
set -euo pipefail

container_owner_label="io.ontomato.ci.test-job=${CI_JOB_ID:-}"
if [ "${1:-}" = cleanup ]; then
  : "${CI_JOB_ID:?清理测试容器需要 CI_JOB_ID}"
  # 测试容器都用 --rm，停止后由 Docker 删除。
  docker ps -q --filter "label=$container_owner_label" | xargs -r docker stop
  exit
fi

cd "$(dirname "$0")/.."
repo_root=$(realpath "$PWD")
public_root=$(realpath ../ontomato)

# 基础镜像与 pnpm 版本只有一处归属：公共仓构建镜像用的那两个值。
dockerfile="$public_root/docker/workbench/Dockerfile"
node_image=$(sed -n 's/^ARG NODE_BUILDER_IMAGE=//p' "$dockerfile" | head -1)
pnpm_version=$(sed -n 's/^ARG PNPM_VERSION=//p' "$dockerfile" | head -1)
[ -n "$node_image" ] && [ -n "$pnpm_version" ] || {
  echo "无法从 $dockerfile 读取 NODE_BUILDER_IMAGE 或 PNPM_VERSION" >&2; exit 1; }
[ -f "$public_root/pom.xml" ] || {
  echo "缺少 $public_root/pom.xml：prepare 的公共检出没恢复" >&2; exit 1; }

# HOME 与 pnpm store 都留在被忽略的 .build/ 下。按原路径挂载，容器里写入的绝对路径在宿主机上
# 仍然有效：node_modules 里的 store 软链不会因为容器内的 /ci 而悬空。
ci_root="$repo_root/.build/ci-test"
mkdir -p "$ci_root/home" "$ci_root/store"

# 测试会调用 git。按涉及的 Git 顶层目录去重挂载（合并单仓下整仓只挂一次，避免分子目录挂载产生
# 跨文件系统边界触发 git 拒绝向上查找）；worktree 额外挂载其 common .git 目录；涉及的 Git
# 顶层目录一并登记为 safe.directory。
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

append_safe_dir "$repo_root"
append_safe_dir "$public_root"
common_dirs=()
for root in "$repo_root" "$public_root"; do
  top=$(cd "$root" && realpath "$(git rev-parse --show-toplevel)")
  common=$(cd "$root" && realpath "$(git rev-parse --git-common-dir)")
  append_safe_dir "$top"
  append_mount "$top"
  common_dirs+=("$common")
done
append_mount "$repo_root"
append_mount "$public_root"
append_mount "$ci_root"
for common in "${common_dirs[@]}"; do
  append_mount "$common"
done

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

# macOS 的 Docker Desktop 把挂载点本身显示为 root 所有，容器里的 git 会以 dubious ownership 拒绝这两个检出；
# 登记为 safe.directory。CI 上检出与容器用户同属一个 uid，这项不起作用。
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
    # 只读镜像里的 /usr/local，非 root 写不了，pnpm 装进 HOME 下的前缀。
    prefix="$HOME/pnpm"
    time_phase pnpm-setup npm install --global --prefix "$prefix" "pnpm@'"$pnpm_version"'" >/dev/null
    export PATH="$prefix/bin:$PATH"
    # pnpm 建的 store 软链要能指向同一个宿主机路径，容器内外的绝对路径必须一致。
    pnpm --version
    time_phase frozen-lockfile pnpm install --frozen-lockfile
    printf "CI_TEST_CACHE_LOCK_SHA=%s\n" "$(sha256sum pnpm-lock.yaml | cut -d " " -f1)" > .build/ci-test-cache.env
    # 类型检查跑在测试之前：跨仓的类型跟随（词条、实现引用公共的契约）没有别的关口，测试与构建都不查类型。
    time_phase typecheck pnpm typecheck
    time_phase node-tests pnpm test
    time_phase script-tests pnpm test:scripts
  '

time_phase java-tests bash scripts/ci-test-java.sh --label "$container_owner_label"

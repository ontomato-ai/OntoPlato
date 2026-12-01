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
repo_root=$PWD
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

# 测试会调用 git。本机 worktree 的 .git 只是指针，Git 数据在主仓的 .git 里，按原路径另挂进去；
# CI 的普通克隆数据就在已挂载的检出里，不多挂。
git_mounts=()
for root in "$repo_root" "$public_root"; do
  common=$(cd "$root" && cd "$(git rev-parse --git-common-dir)" && pwd)
  [ "$common" = "$root/.git" ] || git_mounts+=(--volume "$common:$common")
done

time_phase() {
  local name=$1 started=$SECONDS exit_code=0
  shift
  "$@" || exit_code=$?
  printf 'CI_TEST_TIMING phase=%s seconds=%s exit_code=%s\n' "$name" "$((SECONDS - started))" "$exit_code" >&2
  return "$exit_code"
}

# macOS 的 Docker Desktop 把挂载点本身显示为 root 所有，容器里的 git 会以 dubious ownership 拒绝这两个检出；
# 登记为 safe.directory。CI 上检出与容器用户同属一个 uid，这项不起作用。
docker run --rm --label "$container_owner_label" \
  --user "$(id -u):$(id -g)" \
  --env HOME="$ci_root/home" \
  --env npm_config_store_dir="$ci_root/store" \
  --env GIT_CONFIG_COUNT=2 \
  --env GIT_CONFIG_KEY_0=safe.directory --env GIT_CONFIG_VALUE_0="$repo_root" \
  --env GIT_CONFIG_KEY_1=safe.directory --env GIT_CONFIG_VALUE_1="$public_root" \
  --volume "$repo_root:$repo_root" \
  --volume "$public_root:$public_root" \
  --volume "$ci_root:$ci_root" \
  ${git_mounts[@]+"${git_mounts[@]}"} \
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

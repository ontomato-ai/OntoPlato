#!/bin/sh
set -eu

# 达梦（DM8）驱动：把 wheel 自带的加密模块目录加进动态库搜索路径。
# dmPython 自带的 dmpython.libs / dmssl 里放了 libcrypto.so / libssl.so，驱动**按文件名**
# dlopen 加密模块；这两个目录不在搜索路径里时连接直接失败：
#   dmPython.DatabaseError: [CODE:-70089] Encryption module failed to load
# 真机实测（2026-09-25）：同一个 wheel，平台 backend 镜像能连、data-sync 镜像不能，
# 差别只在搜索路径；设上 LD_LIBRARY_PATH 后立即恢复正常。路径按实际安装位置动态算，
# 不写死 Python 版本。
dm_libs="$(python - <<'PY' 2>/dev/null || true
import importlib.util
import os

spec = importlib.util.find_spec("dmPython")
site = os.path.dirname(spec.origin) if spec and spec.origin else ""
dirs = [os.path.join(site, name) for name in ("dmpython.libs", "dmssl")]
print(":".join(path for path in dirs if os.path.isdir(path)), end="")
PY
)"
if [ -n "$dm_libs" ]; then
  LD_LIBRARY_PATH="$dm_libs${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  export LD_LIBRARY_PATH
fi

# 用户 2026-10-21（线上 BUG：GET /application/target-plugins 长期 500）：
# 入口脚本必须和 `app/config.py` 用**同一套路径口径**。应用默认值是相对**当前工作目录**的
# `./storage/...`；这里原来写死 `/app/storage/...`。compose 只要用 bind mount 把 working_dir
# 改到 `/workspace/data-sync-service/backend`（source-deploy / 开发栈就是这么做的），两边就指向
# 不同目录：入口脚本准备的是镜像内 /app/storage，应用却去 mkdir 宿主机 root:root 的
# /workspace/.../storage → PermissionError → 目标插件接口一直 500。
# 现在所有默认值都按 `$PWD` 解析（镜像里 PWD=/app，与旧行为等价），并创建/授权应用真正会写的目录。
work_dir="$(pwd)"
export_root="${DATA_SYNC_EXPORT_ROOT:-$work_dir/storage/exports}"
target_plugin_state_path="${TARGET_PLUGIN_STATE_PATH:-$work_dir/storage/target_plugins/state.json}"
target_plugin_external_root="${TARGET_PLUGIN_EXTERNAL_ROOT:-$work_dir/storage/target_plugins/external}"
target_plugin_state_root="$(dirname "$target_plugin_state_path")"

# 安全兜底：下面会对目标目录做 `chown -R`，绝不能落到 cwd 根（"."）或文件系统根（"/"）。
case "$target_plugin_state_root" in
  "" | "." | "/")
    echo "[data-sync-entrypoint] 非法 TARGET_PLUGIN_STATE_PATH: $target_plugin_state_path" >&2
    exit 1
    ;;
esac
case "$target_plugin_external_root" in
  "" | "." | "/")
    echo "[data-sync-entrypoint] 非法 TARGET_PLUGIN_EXTERNAL_ROOT: $target_plugin_external_root" >&2
    exit 1
    ;;
esac

mkdir -p "$export_root" "$target_plugin_state_root" "$target_plugin_external_root"

# API and the sync worker share this role folder. Backend and sync have
# different numeric UIDs. Only prepare our own directory, not the shared volume.
if [ -n "${DIAGNOSTIC_LOG_DIR:-}" ]; then
  mkdir -p "$DIAGNOSTIC_LOG_DIR/data-sync-backend"
  chown appuser:appuser "$DIAGNOSTIC_LOG_DIR/data-sync-backend"
fi

# Named volumes are mounted after the image filesystem and may be root-owned; host bind
# mounts may be root-owned too. Normalize ownership so appuser can write the paths the app
# actually uses. Export root only touches directories (existing export files must not be
# copied or rewritten during startup); target-plugin state is small metadata and is chowned
# recursively so a root-owned legacy state.json from a previous bad start can still be replaced.
find "$export_root" -type d -exec chown appuser:appuser {} +
chown -R appuser:appuser "$target_plugin_state_root"
if [ "$target_plugin_external_root" != "$target_plugin_state_root" ]; then
  chown -R appuser:appuser "$target_plugin_external_root"
fi

# 把应用实际使用的路径打进日志：以后再出现"入口脚本/应用指向不同目录"时一眼可见。
echo "[data-sync-entrypoint] export root: $export_root"
echo "[data-sync-entrypoint] target plugin state: $target_plugin_state_path"
echo "[data-sync-entrypoint] target plugin external root: $target_plugin_external_root"

# Keep an explicit argv[0] for the shell launched by `su`.  Passing `--`
# here is interpreted as an option terminator by the Debian `su` shipped in
# the runtime image, so the first real command argument becomes `$0` and
# `python -m ...` is misparsed as an attempt to execute `-m`.
exec su -s /bin/sh -c 'exec "$@"' appuser -- data-sync-service "$@"

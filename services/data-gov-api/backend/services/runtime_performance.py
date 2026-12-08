"""运行时性能调度服务（单机动态生效，无需重启）。

管理员在系统设置中调整并发参数后立即生效：
- 配置文档持久化在 Redis（key: datagov:runtime:performance:v1），
  主服务与 data-sync 服务共享同一份事实源；
- 写入后向 Redis 频道发布变更通知，data-sync 订阅后即时应用；
- Redis 不可用时降级为进程内默认值（settings 基线），不阻断启动。

"auto" 模式根据宿主机 CPU/内存/磁盘能力自适应计算推荐值；
"manual" 模式在推荐值基础上叠加管理员覆盖。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
from typing import Any, Optional

from app.config import settings
from app.log_config import get_logger

logger = get_logger(__name__)

REDIS_DOCUMENT_KEY = "datagov:runtime:performance:v1"
REDIS_CHANGE_CHANNEL = "datagov:runtime:performance:changed"

# 可动态调度的参数键（主服务 + data-sync 共用）。
PERFORMANCE_KEYS = (
    "ai_runtime_max_concurrent_executions",
    "data_sync_pipeline_max_concurrent_runs",
    "release_worker_concurrency",
    "manual_export_concurrency",
    "m3_write_max_concurrency",
    "m3_write_max_inflight_rows",
    "llm_structuring_auto_max_concurrency",
    # 源读连接池：PostgresSourcePool 每次目标执行都新建，动态生效且无重启。
    "data_sync_source_database_pool_size",
    # 关系上下文预算已从动态调度移除（2026-10-22 终态）：改为平台内部固定安全上限
    # + data-sync 小批/自动拆批，不再由现场按内存调节。
)

# 每个键的取值边界（自动与手动共享）。
_KEY_BOUNDS: dict[str, tuple[int, int]] = {
    "ai_runtime_max_concurrent_executions": (1, 32),
    "data_sync_pipeline_max_concurrent_runs": (1, 8),
    "release_worker_concurrency": (1, 16),
    "manual_export_concurrency": (1, 8),
    "m3_write_max_concurrency": (1, 16),
    "m3_write_max_inflight_rows": (100, 100000),
    "llm_structuring_auto_max_concurrency": (1, 16),
    "data_sync_source_database_pool_size": (1, 8),
}

# 进程内缓存：写入/刷新时更新；读路径（同步信号量钩子）零 I/O。
_process_cache: dict[str, Any] = {
    "mode": "auto",
    "overrides": {},
    "revision": 0,
    "effective": {},
    "updated_at": None,
    "updated_by": None,
    "loaded": False,
}
_cache_lock = asyncio.Lock()
_last_refresh_ts = 0.0
_CACHE_TTL_SECONDS = 30.0


def _clamp(value: Any, key: str) -> int:
    minimum, maximum = _KEY_BOUNDS[key]
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = minimum
    return max(minimum, min(maximum, number))


def _memory_bytes_from_proc() -> Optional[tuple[int, int]]:
    """从 /proc/meminfo 读取物理内存总量与可用量（Linux 容器）。"""
    try:
        values: dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as handle:
            for line in handle:
                name, rest = line.split(":", 1)
                values[name.strip()] = int(rest.split()[0]) * 1024
        return values.get("MemTotal"), values.get("MemAvailable")
    except Exception:
        return None


def collect_host_capacity() -> dict[str, Any]:
    """采集宿主机基础能力（CPU 核数 / 内存 / 数据卷磁盘）。"""
    cpu_count = os.cpu_count() or 2
    memory = _memory_bytes_from_proc()
    if memory is None:
        try:
            import psutil  # type: ignore

            virtual = psutil.virtual_memory()
            memory = (int(virtual.total), int(virtual.available))
        except Exception:
            memory = (0, 0)
    storage_root = getattr(settings, "UPLOAD_DIR", None) or "."
    try:
        usage = shutil.disk_usage(storage_root)
        disk_total, disk_free = int(usage.total), int(usage.free)
    except Exception:
        disk_total, disk_free = 0, 0
    return {
        "cpu_count": int(cpu_count),
        "memory_total_bytes": int(memory[0] or 0),
        "memory_available_bytes": int(memory[1] or 0),
        "disk_total_bytes": disk_total,
        "disk_free_bytes": disk_free,
    }


def recommended_settings(capacity: Optional[dict[str, Any]] = None) -> dict[str, int]:
    """根据宿主能力计算推荐并发值（auto 模式的基线）。"""
    capacity = capacity or collect_host_capacity()
    cpu = max(1, int(capacity.get("cpu_count") or 2))
    memory_free = int(capacity.get("memory_available_bytes") or 0)
    memory_total = int(capacity.get("memory_total_bytes") or 0)
    disk_free = int(capacity.get("disk_free_bytes") or 0)

    # 资源受限时整体降档，避免多用户并发压垮单机。
    low_memory = memory_total > 0 and memory_free < 2 * 1024 ** 3
    low_disk = disk_free > 0 and disk_free < 2 * 1024 ** 3
    scale = 0.5 if (low_memory or low_disk) else 1.0

    def scaled(value: int) -> int:
        return max(1, int(value * scale))

    return {
        "ai_runtime_max_concurrent_executions": scaled(min(16, max(2, cpu))),
        "data_sync_pipeline_max_concurrent_runs": scaled(min(4, max(1, cpu // 2))),
        "release_worker_concurrency": scaled(min(8, max(1, cpu))),
        "manual_export_concurrency": scaled(min(4, max(1, cpu // 2))),
        "m3_write_max_concurrency": scaled(min(8, max(2, cpu // 2))),
        "m3_write_max_inflight_rows": scaled(2000),
        "llm_structuring_auto_max_concurrency": scaled(min(8, max(2, cpu // 2))),
        # 源读连接池跟随并发任务量档位；上限保守，避免占满源库连接配额。
        "data_sync_source_database_pool_size": scaled(min(4, max(2, cpu // 4))),
    }


def _recommend_context_rows(memory_free: int, *, scale: float) -> int:
    """已废弃（2026-10-22 终态）：关系上下文预算不再由用户/内存推荐，仅保留兼容入口。"""

    return 200_000


def _recommend_context_mib(memory_free: int, *, scale: float) -> int:
    """已废弃（2026-10-22 终态）：关系上下文预算不再由用户/内存推荐，仅保留兼容入口。"""

    return 256


def effective_settings(
    *,
    mode: str,
    overrides: dict[str, Any],
    capacity: Optional[dict[str, Any]] = None,
) -> dict[str, int]:
    """合并推荐值与管理员覆盖（manual 模式才应用覆盖）。"""
    recommended = recommended_settings(capacity)
    effective = dict(recommended)
    if mode == "manual":
        for key in PERFORMANCE_KEYS:
            if key in overrides and overrides[key] not in (None, ""):
                effective[key] = _clamp(overrides[key], key)
    return effective


def _redis_url() -> str:
    return str(getattr(settings, "REDIS_URL", "") or "").strip()


def _sync_cache_from_document(document: dict[str, Any], capacity: Optional[dict[str, Any]] = None) -> None:
    mode = str(document.get("mode") or "auto").strip().lower()
    if mode not in {"auto", "manual"}:
        mode = "auto"
    overrides = document.get("overrides") if isinstance(document.get("overrides"), dict) else {}
    normalized_overrides = {
        key: _clamp(overrides[key], key)
        for key in PERFORMANCE_KEYS
        if key in overrides and overrides[key] not in (None, "")
    }
    effective = effective_settings(mode=mode, overrides=normalized_overrides, capacity=capacity)
    _process_cache.update({
        "mode": mode,
        "overrides": normalized_overrides,
        "revision": int(document.get("revision") or 0),
        "effective": effective,
        "updated_at": document.get("updated_at"),
        "updated_by": document.get("updated_by"),
        "loaded": True,
    })


async def _redis_client():
    import redis.asyncio as aioredis

    url = _redis_url()
    if not url:
        return None
    try:
        return aioredis.from_url(url, decode_responses=True)
    except Exception:
        return None


async def load_document(force: bool = False) -> dict[str, Any]:
    """读取配置文档（进程内 TTL 缓存 + Redis 持久层）。"""
    global _last_refresh_ts
    now = time.monotonic()
    if _process_cache.get("loaded") and not force and now - _last_refresh_ts < _CACHE_TTL_SECONDS:
        return dict(_process_cache)
    async with _cache_lock:
        now = time.monotonic()
        if _process_cache.get("loaded") and not force and now - _last_refresh_ts < _CACHE_TTL_SECONDS:
            return dict(_process_cache)
        capacity = collect_host_capacity()
        client = await _redis_client()
        raw = None
        if client is not None:
            try:
                raw = await client.get(REDIS_DOCUMENT_KEY)
                await client.aclose()
            except Exception:
                raw = None
        if raw is None:
            # Redis 不可用或尚无配置：保留进程内已有状态（管理员刚保存的
            # 配置在无 Redis 时也能持续生效），首次加载才初始化默认值。
            if _process_cache.get("loaded"):
                _last_refresh_ts = time.monotonic()
                return dict(_process_cache)
            document = {"mode": "auto", "overrides": {}, "revision": 0, "updated_at": None, "updated_by": None}
            _sync_cache_from_document(document, capacity=capacity)
            _last_refresh_ts = time.monotonic()
            return dict(_process_cache)
        document: dict[str, Any] = {}
        try:
            document = json.loads(raw)
        except json.JSONDecodeError:
            document = {}
        if not isinstance(document, dict) or not document.get("mode"):
            document = {"mode": "auto", "overrides": {}, "revision": 0, "updated_at": None, "updated_by": None}
        _sync_cache_from_document(document, capacity=capacity)
        _last_refresh_ts = time.monotonic()
        return dict(_process_cache)


async def save_document(
    *,
    mode: str,
    overrides: dict[str, Any],
    updated_by: Optional[str] = None,
) -> dict[str, Any]:
    """保存管理员配置并发布变更通知（即时生效）。"""
    from datetime import datetime, timezone

    normalized_mode = str(mode or "auto").strip().lower()
    if normalized_mode not in {"auto", "manual"}:
        raise ValueError("mode 必须是 auto 或 manual")
    raw_overrides = overrides if isinstance(overrides, dict) else {}
    normalized_overrides = {
        key: _clamp(raw_overrides[key], key)
        for key in PERFORMANCE_KEYS
        if key in raw_overrides and raw_overrides[key] not in (None, "")
    }
    previous = await load_document(force=True)
    document = {
        "mode": normalized_mode,
        "overrides": normalized_overrides,
        "revision": int(previous.get("revision") or 0) + 1,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "updated_by": updated_by,
    }
    capacity = collect_host_capacity()
    _sync_cache_from_document(document, capacity=capacity)
    client = await _redis_client()
    if client is not None:
        try:
            await client.set(REDIS_DOCUMENT_KEY, json.dumps(document, ensure_ascii=False))
            await client.publish(REDIS_CHANGE_CHANNEL, json.dumps({"revision": document["revision"]}, ensure_ascii=False))
            await client.aclose()
        except Exception:
            logger.warning("运行时性能配置写入 Redis 失败，本次修改仅在当前进程生效", exc_info=True)
    return dict(_process_cache)


def sync_effective(key: str, fallback: Any) -> int:
    """同步读取生效值（供信号量等同步钩子零 I/O 使用）。"""
    value = _process_cache.get("effective") or {}
    if key in value:
        return int(value[key])
    return int(fallback or 0)


__all__ = [
    "PERFORMANCE_KEYS",
    "REDIS_CHANGE_CHANNEL",
    "REDIS_DOCUMENT_KEY",
    "collect_host_capacity",
    "effective_settings",
    "load_document",
    "recommended_settings",
    "save_document",
    "sync_effective",
]

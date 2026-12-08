"""data-sync 运行时性能配置（由主服务动态下发，无需重启）。

- 基线取 settings（.env/Compose 仍是兜底），运行时可被主服务的
  「系统设置 → 性能调度」覆盖；
- 通过 Redis 发布订阅即时感知变更，并周期轮询主服务内部接口兜底；
- 进程内注册表提供零 I/O 的同步读取，供管道闸门/并发槽使用。
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from typing import Any, Optional

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

REDIS_CHANGE_CHANNEL = "datagov:runtime:performance:changed"
POLL_INTERVAL_SECONDS = 60.0

# data-sync 关心的键：默认值取自 settings（基线）。
_REGISTRY_LOCK = threading.Lock()
_registry: dict[str, int] = {}
_revision = 0
_last_applied_at: Optional[str] = None


def _defaults() -> dict[str, int]:
    def value(name: str, fallback: int) -> int:
        try:
            return max(1, int(getattr(settings, name, fallback) or fallback))
        except (TypeError, ValueError):
            return max(1, int(fallback))

    return {
        "data_sync_pipeline_max_concurrent_runs": value("DATA_SYNC_PIPELINE_MAX_CONCURRENT_RUNS", 2),
        "release_worker_concurrency": value("RELEASE_WORKER_CONCURRENCY", 4),
        "manual_export_concurrency": value("MANUAL_EXPORT_CONCURRENCY", 4),
        "m3_write_max_concurrency": value("M3_WRITE_MAX_CONCURRENCY", 8),
        "m3_write_max_inflight_rows": value("M3_WRITE_MAX_INFLIGHT_ROWS", 2000),
        "llm_structuring_auto_max_concurrency": value("LLM_STRUCTURING_AUTO_MAX_CONCURRENCY", 8),
        "data_sync_source_database_pool_size": value("DATA_SYNC_SOURCE_DATABASE_POOL_SIZE", 2),
        # 关系上下文预算已从动态调度移除（2026-10-22 终态）：固定小批请求 + 平台内部
        # 安全上限，data-sync 不再读取/接受这三个配置。
    }


def get_int(key: str) -> int:
    with _REGISTRY_LOCK:
        if key in _registry:
            return int(_registry[key])
    return int(_defaults().get(key) or 1)


def get_int_or_none(key: str) -> Optional[int]:
    """运行时注册表中存在该键才返回（否则 None，调用方用 settings 兜底）。"""
    with _REGISTRY_LOCK:
        if key in _registry:
            return int(_registry[key])
    return None


def revision() -> int:
    with _REGISTRY_LOCK:
        return int(_revision)


def last_applied_at() -> Optional[str]:
    with _REGISTRY_LOCK:
        return _last_applied_at


def apply_settings(values: dict[str, Any], *, revision_id: int) -> None:
    """应用主服务下发的新配置（仅接受已知键，按基线键做正整数钳制）。"""
    global _revision, _last_applied_at
    defaults = _defaults()
    normalized: dict[str, int] = {}
    for key, fallback in defaults.items():
        raw = values.get(key)
        try:
            number = int(raw)
        except (TypeError, ValueError):
            number = fallback
        normalized[key] = max(1, number)
    from datetime import datetime, timezone

    with _REGISTRY_LOCK:
        _registry.update(normalized)
        _revision = int(revision_id or 0)
        _last_applied_at = datetime.now(timezone.utc).isoformat()
    logger.info("runtime performance applied: %s (revision=%s)", normalized, revision_id)


async def pull_from_main_service() -> bool:
    """从主服务内部接口拉取当前生效配置。"""
    base = str(settings.MAIN_BACKEND_API_BASE or "").strip().rstrip("/")
    token = str(settings.DATA_SYNC_INTERNAL_TOKEN or "").strip()
    if not base or not token:
        return False
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(
                f"{base}/internal/runtime-performance/data-sync",
                headers={"x-data-sync-token": token},
                params={"revision": revision()},
            )
            response.raise_for_status()
            payload = response.json()
    except Exception:
        logger.debug("runtime performance pull failed", exc_info=True)
        return False
    if payload.get("unchanged"):
        return True
    settings_payload = payload.get("settings")
    if isinstance(settings_payload, dict) and settings_payload:
        apply_settings(settings_payload, revision_id=int(payload.get("revision") or 0))
        return True
    return False


async def _subscribe_redis() -> None:
    url = str(settings.REDIS_URL or "").strip()
    if not url:
        return
    import redis.asyncio as aioredis

    while True:
        try:
            client = aioredis.from_url(url, decode_responses=True)
            pubsub = client.pubsub()
            await pubsub.subscribe(REDIS_CHANGE_CHANNEL)
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                try:
                    payload = json.loads(message.get("data") or "{}")
                except json.JSONDecodeError:
                    payload = {}
                if int(payload.get("revision") or 0) != revision():
                    await pull_from_main_service()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("runtime performance redis subscription failed, retrying", exc_info=True)
        finally:
            try:
                await client.aclose()
            except Exception:
                pass
        await asyncio.sleep(5.0)


async def runtime_performance_sync_worker() -> None:
    """订阅 Redis 变更 + 周期轮询主服务，保持运行时配置与主服务一致。"""
    await pull_from_main_service()
    subscriber = asyncio.create_task(_subscribe_redis())
    try:
        while True:
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
            await pull_from_main_service()
    finally:
        subscriber.cancel()
        try:
            await subscriber
        except asyncio.CancelledError:
            pass


class DynamicAsyncGate:
    """可在线调整上限的异步并发闸门（只限制新进入，不打断进行中的任务）。"""

    def __init__(self, limit: int) -> None:
        self._limit = max(1, int(limit))
        self._active = 0
        self._condition = asyncio.Condition()

    def set_limit(self, limit: int) -> None:
        self._limit = max(1, int(limit))

    def current_limit(self) -> int:
        return self._limit

    async def acquire(self) -> None:
        async with self._condition:
            await self._condition.wait_for(lambda: self._active < self._limit)
            self._active += 1

    async def release(self) -> None:
        async with self._condition:
            self._active = max(0, self._active - 1)
            self._condition.notify_all()


__all__ = [
    "DynamicAsyncGate",
    "REDIS_CHANGE_CHANNEL",
    "apply_settings",
    "get_int",
    "last_applied_at",
    "pull_from_main_service",
    "revision",
    "runtime_performance_sync_worker",
]

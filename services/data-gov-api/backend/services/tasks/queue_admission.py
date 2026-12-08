"""重型流水线任务的按队列准入租约（2026-10-08）。

背景：文件接入、行物化、质量画像三个队列合并到一个 `data-worker` 进程池后，
池子大小是**总量**，单个队列不再有上限。历史形态里这两个重任务族各有自己的
Worker（质量画像并发 1、行物化并发 2），合并进程后这个「每个重任务族的上限」
必须在别处表达，否则稳定性会静默退化：

- 质量画像是全表排序/哈希，吃 PostgreSQL 临时文件和内存（一支重的画像任务能把
  临时文件顶到上限）；
- 大文件行物化单任务实测 ~560MB、单核打满、单个文件可跑 10 分钟以上。

一批这样的任务同时到达就会占满整个池子，把用户可见的文件解析（快、轻）挤到
后面。所以这里按「任务族」发放带 TTL 的 Redis 租约：**在队列里排队，而不是在
Worker 里排队**——拿不到租约的任务 `self.retry` 回队列并释放子进程，有空位再跑。

三个性质：
1. **跨副本全局生效**：租约在 Redis 里计数，多开一个 `data-worker` 副本不会把
   某一族的并发放大（想放大就调上限，别靠堆副本）。
2. **自愈**：租约带 TTL 且由执行中的任务定期续租；进程崩了租约最多 TTL 后过期，
   不会永久占位（过期成员在每次申请时顺手清理）。
3. **fail-open**：Redis 不可用或脚本异常时**放行**。宁可多跑一个重任务，也不能
   让所有流水线因为准入判断失败而卡死。
"""

from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator, Optional

logger = logging.getLogger(__name__)

ADMISSION_KEY_PREFIX = "datagov:queue-admission"

# 申请租约：先清过期成员，再判断上限；同一个 holder 重复申请只续期。
_ACQUIRE_SCRIPT = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local holder = ARGV[3]
local deadline = tonumber(ARGV[4])
redis.call('ZREMRANGEBYSCORE', key, '-inf', now)
if redis.call('ZSCORE', key, holder) then
  redis.call('ZADD', key, deadline, holder)
  redis.call('EXPIRE', key, math.ceil(deadline - now) + 60)
  return 1
end
if redis.call('ZCARD', key) < limit then
  redis.call('ZADD', key, deadline, holder)
  redis.call('EXPIRE', key, math.ceil(deadline - now) + 60)
  return 1
end
return 0
"""

_client_lock = threading.Lock()
_client: Optional[Any] = None
_script: Optional[Any] = None


def _build_redis_client() -> Any:
    """自建带连接/读写超时的客户端。

    不复用 `celery_app._get_redis_client()`：那个客户端没有超时，准入判定一旦
    卡在网络上就会把 prefork 子进程连同任务一起挂住（表现为任务被 receive 却
    永远不 start、消息留在 unacked）。这里给 2 秒超时，超时走 fail-open 放行。
    """
    import redis

    from services.tasks.celery_app import _resolve_broker_url

    return redis.Redis.from_url(
        _resolve_broker_url(),
        decode_responses=True,
        socket_timeout=2,
        socket_connect_timeout=2,
    )


def _redis() -> Any:
    """进程内复用同一个 Redis 客户端（脚本对象挂在它上面）。"""
    global _client
    if _client is not None:
        return _client
    with _client_lock:
        if _client is None:
            _client = _build_redis_client()
        return _client


def _acquire_script() -> Any:
    """惰性注册 Lua 脚本。

    注意不要在持有 `_client_lock` 时调用 `_redis()`（同一把非重入锁会死锁，
    2026-10-08 真机踩到：任务被 receive 后永远不执行）。
    """
    global _script
    if _script is not None:
        return _script
    client = _redis()
    with _client_lock:
        if _script is None:
            _script = client.register_script(_ACQUIRE_SCRIPT)
        return _script


def reset_admission_client() -> None:
    """测试与连接重建用：丢掉缓存的客户端与脚本。"""
    global _client, _script
    with _client_lock:
        _client = None
        _script = None


def admission_key(pool: str) -> str:
    return f"{ADMISSION_KEY_PREFIX}:{str(pool).strip()}"


def _admission_settings() -> tuple[int, int, int, int]:
    from app.config import settings

    lease = max(int(getattr(settings, "QUEUE_ADMISSION_LEASE_SECONDS", 120) or 120), 30)
    retry_min = max(int(getattr(settings, "QUEUE_ADMISSION_RETRY_MIN_SECONDS", 10) or 10), 1)
    retry_max = max(
        int(getattr(settings, "QUEUE_ADMISSION_RETRY_MAX_SECONDS", 60) or 60), retry_min
    )
    return lease, retry_min, retry_max, 0


def admission_retry_countdown(retries: int) -> int:
    """拿不到租约时的重投间隔：线性退避到上限，避免忙等。"""
    _lease, retry_min, retry_max, _unused = _admission_settings()
    return min(retry_min * (1 + max(int(retries or 0), 0)), retry_max)


def data_worker_capacity_warning() -> Optional[str]:
    """池子必须大于「重任务族上限之和」，否则重任务占满后没有槽位跑文件解析。

    这是合并成一个进程池之后新增的约束：以前每个重任务族有自己的 Worker，
    池子再小也只影响自己；现在共享池子，上限配得比池子还大就等于没限住，
    快路径（文件解析/轻量任务）会被顶到队列里干等。
    """
    try:
        from app.config import settings

        pool = int(getattr(settings, "DATA_WORKER_CONCURRENCY", 0) or 0)
        row_limit = max(int(getattr(settings, "DATA_WORKER_FILE_ROW_MAX_CONCURRENT", 0) or 0), 0)
        quality_limit = max(int(getattr(settings, "DATA_WORKER_QUALITY_MAX_CONCURRENT", 0) or 0), 0)
    except Exception:  # noqa: BLE001 - 配置不可读时不阻塞启动
        return None
    if pool <= row_limit + quality_limit:
        return (
            "data-worker 并发池没有快路径余量："
            f"DATA_WORKER_CONCURRENCY={pool} <= 数据行入库上限 {row_limit} + 质量画像上限 {quality_limit}；"
            "重任务占满后文件解析会一直排队，建议把池子调到「上限之和 + 2」以上"
        )
    return None


def admission_status(pool: str, *, now: Optional[float] = None) -> Optional[int]:
    """当前持有租约的任务数（已剔除过期）；Redis 不可用时返回 None。"""
    timestamp = float(now if now is not None else time.time())
    key = admission_key(pool)
    try:
        client = _redis()
        client.zremrangebyscore(key, "-inf", timestamp)
        return int(client.zcard(key) or 0)
    except Exception:
        logger.warning("queue admission status unavailable pool=%s", pool, exc_info=True)
        return None


def try_acquire_slot(
    *,
    pool: str,
    holder: str,
    limit: int,
    lease_seconds: Optional[int] = None,
    now: Optional[float] = None,
) -> bool:
    """申请一个任务族租约；`limit <= 0` 表示不限并发（直接放行）。"""
    bounded_limit = int(limit or 0)
    if bounded_limit <= 0:
        return True
    _lease, _retry_min, _retry_max, _unused = _admission_settings()
    lease = max(int(lease_seconds or _lease), 30)
    timestamp = float(now if now is not None else time.time())
    try:
        result = _acquire_script()(
            keys=[admission_key(pool)],
            args=[timestamp, bounded_limit, str(holder), timestamp + lease],
        )
    except Exception:
        logger.warning(
            "queue admission unavailable pool=%s holder=%s；放行本次任务", pool, holder, exc_info=True
        )
        return True
    granted = bool(int(result or 0))
    if not granted:
        logger.info(
            "queue_admission_waiting pool=%s holder=%s limit=%s running=%s",
            pool,
            holder,
            bounded_limit,
            admission_status(pool),
        )
    return granted


def refresh_slot(
    *,
    pool: str,
    holder: str,
    lease_seconds: Optional[int] = None,
    now: Optional[float] = None,
) -> bool:
    """续租（持有者仍在自己名下时才续）。"""
    _lease, _retry_min, _retry_max, _unused = _admission_settings()
    lease = max(int(lease_seconds or _lease), 30)
    timestamp = float(now if now is not None else time.time())
    try:
        client = _redis()
        key = admission_key(pool)
        if not client.zscore(key, str(holder)):
            return False
        client.zadd(key, {str(holder): timestamp + lease})
        client.expire(key, int(lease) + 60)
        return True
    except Exception:
        logger.warning("queue admission refresh unavailable pool=%s", pool, exc_info=True)
        return False


def release_slot(*, pool: str, holder: str) -> None:
    """释放租约；holder 唯一，直接 ZREM 不会误删别人的租约。"""
    try:
        _redis().zrem(admission_key(pool), str(holder))
    except Exception:
        logger.warning("queue admission release unavailable pool=%s", pool, exc_info=True)


def _refresh_loop(stop_event: threading.Event, *, pool: str, holder: str, interval: float) -> None:
    while not stop_event.wait(max(float(interval), 5.0)):
        if not refresh_slot(pool=pool, holder=holder):
            logger.warning(
                "queue admission lease lost pool=%s holder=%s（TTL 过期后被他人回收）", pool, holder
            )
            return


@contextmanager
def admission_lease(
    *,
    pool: str,
    holder: str,
    limit: int,
    lease_seconds: Optional[int] = None,
) -> Iterator[bool]:
    """`with admission_lease(...) as granted:` —— 拿不到租约时 `granted is False`。

    拿到租约时会起一个续租线程，退出 `with` 一定释放；长任务（行物化/画像）
    执行期间必须保持租约有效，否则会被其他任务重复占用。
    """
    _lease, _retry_min, _retry_max, _unused = _admission_settings()
    lease = max(int(lease_seconds or _lease), 30)
    if not try_acquire_slot(pool=pool, holder=holder, limit=limit, lease_seconds=lease):
        yield False
        return
    stop_event = threading.Event()
    thread = threading.Thread(
        target=_refresh_loop,
        kwargs={
            "stop_event": stop_event,
            "pool": pool,
            "holder": holder,
            "interval": max(lease / 3.0, 5.0),
        },
        name=f"queue-admission-refresh:{pool}",
        daemon=True,
    )
    thread.start()
    try:
        yield True
    finally:
        stop_event.set()
        thread.join(timeout=2)
        release_slot(pool=pool, holder=holder)


__all__ = [
    "ADMISSION_KEY_PREFIX",
    "admission_key",
    "admission_lease",
    "admission_retry_countdown",
    "admission_status",
    "data_worker_capacity_warning",
    "refresh_slot",
    "release_slot",
    "reset_admission_client",
    "try_acquire_slot",
]

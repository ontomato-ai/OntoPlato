"""映射样例试跑只读 I/O 调度，按来源串行且限制跨来源并发。"""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar
from weakref import WeakValueDictionary

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

_T = TypeVar("_T")
_SessionFactory = Callable[[], AbstractAsyncContextManager[Any]]
_MAX_CONCURRENT_SOURCE_READS = 4


@dataclass(frozen=True)
class DryRunSourceRead(Generic[_T]):
    datasource_id: int
    read: Callable[[Any], Awaitable[_T]]


@dataclass
class _ReadLimits:
    total: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(_MAX_CONCURRENT_SOURCE_READS))
    sources: WeakValueDictionary[int, asyncio.Lock] = field(default_factory=WeakValueDictionary)

    @asynccontextmanager
    async def slot(self, datasource_id: int):
        source_lock = self.sources.get(datasource_id)
        if source_lock is None:
            source_lock = self.sources[datasource_id] = asyncio.Lock()
        # 等待同一来源时不占总并发槽。
        async with source_lock, self.total:
            yield


def _read_limits() -> _ReadLimits:
    loop = asyncio.get_running_loop()
    limits = getattr(loop, "_mapping_dry_run_read_limits", None)
    if limits is None:
        limits = loop._mapping_dry_run_read_limits = _ReadLimits()
    return limits


def _independent_session_factory(db: Any) -> _SessionFactory | None:
    if isinstance(db, AsyncSession) and isinstance(db.bind, AsyncEngine):
        if not (db.new or db.dirty or db.deleted):
            return async_sessionmaker(bind=db.bind, expire_on_commit=False, autoflush=False)
    # 显式连接或未刷新的修改需要在原事务可见时，仅允许顺序执行。
    return None


async def _read_source(db: Any, read: DryRunSourceRead[_T], factory: _SessionFactory | None) -> _T:
    async with _read_limits().slot(read.datasource_id):
        if factory is None:
            return await read.read(db)
        async with factory() as session:
            return await read.read(session)


async def _ordered_reads(
    db: Any,
    reads: Sequence[DryRunSourceRead[_T]],
    factory: _SessionFactory | None,
    *,
    first_truthy: bool,
) -> list[_T]:
    if not reads:
        return []
    if factory is None:
        values = []
        for read in reads:
            value = await _read_source(db, read, None)
            values.append(value)
            if first_truthy and value:
                break
        return values

    tasks: dict[int, asyncio.Task[_T]] = {}
    active_sources: set[int] = set()
    values = []

    def fill_window(start: int) -> None:
        for index in range(start, len(reads)):
            if len(tasks) >= _MAX_CONCURRENT_SOURCE_READS:
                break
            read = reads[index]
            if read.datasource_id in active_sources:
                continue
            active_sources.add(read.datasource_id)
            tasks[index] = asyncio.create_task(_read_source(db, read, factory))

    try:
        for index, read in enumerate(reads):
            fill_window(index)
            value = await tasks[index]
            values.append(value)
            del tasks[index]
            active_sources.remove(read.datasource_id)
            if first_truthy and value:
                break
        return values
    finally:
        for task in tasks.values():
            if not task.done() and not task.cancelling():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks.values(), return_exceptions=True)


async def read_dry_run_sources(
    db: Any,
    reads: Sequence[DryRunSourceRead[_T]],
    *,
    session_factory: _SessionFactory | None = None,
) -> list[_T]:
    """并行读取独立来源，产出顺序保留输入顺序。"""
    factory = session_factory if session_factory is not None else _independent_session_factory(db)
    return await _ordered_reads(db, reads, factory, first_truthy=False)


async def first_dry_run_source_result(
    db: Any,
    reads: Sequence[DryRunSourceRead[_T]],
    *,
    session_factory: _SessionFactory | None = None,
) -> _T | None:
    """按输入顺序取第一个有样本的来源，停止并清理后续预取。"""
    factory = session_factory if session_factory is not None else _independent_session_factory(db)
    result = await _ordered_reads(db, reads, factory, first_truthy=True)
    return result[-1] if result and result[-1] else None

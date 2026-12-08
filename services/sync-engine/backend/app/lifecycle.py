"""FastAPI lifecycle management for durable background workers."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from typing import Any

from .execution_role import runs_workers


WorkerFactory = Callable[[], Awaitable[None]]
logger = logging.getLogger(__name__)


async def supervise_worker(factory: WorkerFactory, health: dict[str, str], *, restart_delay: float = 1.0) -> None:
    """Keep an unexpected worker exit recoverable and visible to readiness."""
    name = factory.__name__
    failures = 0
    while True:
        health[name] = "running"
        try:
            await factory()
            raise RuntimeError(f"后台任务 {name} 意外返回")
        except asyncio.CancelledError:
            health[name] = "stopped"
            raise
        except Exception:
            failures += 1
            health[name] = "restarting"
            logger.exception("Background worker stopped; restarting worker=%s", name)
            await asyncio.sleep(min(30.0, max(0.01, restart_delay) * 2 ** min(failures - 1, 5)))


def build_lifespan(
    *,
    initialize: Callable[[], None],
    recoveries: Iterable[Callable[[], None]],
    worker_factories: Callable[[], Iterable[WorkerFactory]],
):
    @asynccontextmanager
    async def lifespan(_app: Any) -> AsyncIterator[None]:
        initialize()
        if runs_workers():
            for recover in recoveries:
                recover()

        worker_health: dict[str, str] = {}
        tasks = [
            asyncio.create_task(supervise_worker(factory, worker_health), name=factory.__name__)
            for factory in worker_factories()
            if runs_workers() or factory.__name__ == "runtime_performance_sync_worker"
        ]
        if _app is not None:
            _app.state.execution_tasks = tasks
            _app.state.execution_worker_health = worker_health
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

    return lifespan


__all__ = ["WorkerFactory", "build_lifespan", "supervise_worker"]

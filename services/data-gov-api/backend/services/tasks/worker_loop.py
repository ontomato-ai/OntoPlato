"""Celery worker 进程的常驻事件循环。

背景（真机事故，2026-09-13）：worker 进程里用一次性 `asyncio.run` 跑异步初始化/
清理，会在**临时循环**里创建 asyncpg 连接；那次调用结束后循环关闭，但 SQLAlchemy
连接池仍留着那条连接。此后

* 同一进程的任务在常驻循环里复用它 → `RuntimeError: ... got Future ... attached
  to a different loop`（发布校验任务因此失败，候选永久卡在 validating）；
* prefork 场景下父进程（celery 主进程）这样跑过之后，**之后 fork 出来的子进程
  会继承这个被污染的池**，子进程的第一个任务就会踩中同样的错误。

因此 worker 进程里所有需要事件循环的代码都必须走这里：一个进程一个常驻循环，
并且不要再制造第二个循环；DB 层另有 `NullPool`（worker 角色）作为结构性兜底，
保证连接不会跨循环存活。
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, Coroutine, TypeVar

_T = TypeVar("_T")

_WORKER_LOOP: asyncio.AbstractEventLoop | None = None
_WORKER_LOOP_PID: int | None = None


def get_worker_event_loop() -> asyncio.AbstractEventLoop:
    """返回本进程的常驻事件循环（fork 后按 PID 重建）。"""

    global _WORKER_LOOP, _WORKER_LOOP_PID
    current_pid = os.getpid()
    if (
        _WORKER_LOOP is None
        or _WORKER_LOOP.is_closed()
        or _WORKER_LOOP_PID != current_pid
    ):
        _WORKER_LOOP = asyncio.new_event_loop()
        _WORKER_LOOP_PID = current_pid
    return _WORKER_LOOP


def run_on_worker_loop(coro: Coroutine[Any, Any, _T]) -> _T:
    """在常驻循环上把协程跑到结束；严禁改用 `asyncio.run`。"""

    return get_worker_event_loop().run_until_complete(coro)


def dispose_engine_pool_on_worker_loop() -> None:
    """释放当前进程的 DB 连接池，避免 fork 出来的子进程继承跨循环连接。

    启动期/清理期做完 DB 工作后调用。worker 角色本身就是 `NullPool`（无连接可留），
    这里主要覆盖「运维显式关掉了不池化」以及 API 进程退出前的场景。
    """

    from app.database import engine

    try:
        run_on_worker_loop(engine.dispose())
    except Exception:  # noqa: BLE001 - 释放失败不能影响 worker 启动/退出
        import logging

        logging.getLogger(__name__).warning(
            "Unable to dispose database engine after worker bootstrap",
            exc_info=True,
        )


__all__ = [
    "dispose_engine_pool_on_worker_loop",
    "get_worker_event_loop",
    "run_on_worker_loop",
]

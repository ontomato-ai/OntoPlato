"""LangGraph checkpoint factory for the unified Harness Agent.

Runtime checkpointing is delegated to LangGraph's official Postgres saver.
This module only adapts project configuration to the official saver.
"""

from __future__ import annotations

import logging
import asyncio
from contextlib import AsyncExitStack
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app.runtime_bootstrap import (
    current_event_loop_is_psycopg_compatible,
    ensure_windows_selector_event_loop_policy,
)

logger = logging.getLogger(__name__)

_checkpointer: Any = None
_checkpoint_stack: AsyncExitStack | None = None
_checkpoint_init_lock = asyncio.Lock()


def _to_psycopg_url(database_url: str) -> str:
    """Convert SQLAlchemy asyncpg URLs to psycopg-compatible Postgres URLs."""
    if database_url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + database_url.removeprefix("postgresql+asyncpg://")
    if database_url.startswith("postgresql+psycopg://"):
        return "postgresql://" + database_url.removeprefix("postgresql+psycopg://")
    parsed = urlsplit(database_url)
    if parsed.scheme in {"postgresql", "postgres"}:
        return database_url
    return urlunsplit(parsed)


async def get_checkpointer(engine=None):
    """Return the official LangGraph async Postgres checkpointer."""
    global _checkpointer, _checkpoint_stack
    if _checkpointer is not None:
        return _checkpointer

    async with _checkpoint_init_lock:
        if _checkpointer is not None:
            return _checkpointer

        try:
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        except ImportError as exc:
            raise RuntimeError(
                "缺少官方 LangGraph Postgres checkpointer 依赖："
                "请安装 langgraph-checkpoint-postgres。"
            ) from exc

        from app.config import settings

        ensure_windows_selector_event_loop_policy()
        if not current_event_loop_is_psycopg_compatible():
            raise RuntimeError(
                "AI runtime 状态存储需要 Windows SelectorEventLoop。"
                "请使用 `python -m app.run_server` 启动后端，或在 Uvicorn 创建事件循环前设置 "
                "asyncio.WindowsSelectorEventLoopPolicy()。"
            )
        from services.ai_runtime.postgres_pool import create_runtime_pool

        stack = AsyncExitStack()
        try:
            pool = create_runtime_pool(_to_psycopg_url(settings.DATABASE_URL))
            await stack.enter_async_context(pool)
            await pool.wait(timeout=15)
            checkpointer = AsyncPostgresSaver(pool)
        except BaseException:
            await stack.aclose()
            raise
        _checkpoint_stack = stack
        _checkpointer = checkpointer
        logger.info("LangGraph AsyncPostgresSaver connection ready")
        return _checkpointer


async def reset_checkpointer() -> None:
    """Reset the cached official checkpointer, closing its connection context."""
    global _checkpointer, _checkpoint_stack
    _checkpointer = None
    if _checkpoint_stack is not None:
        await _checkpoint_stack.aclose()
    _checkpoint_stack = None

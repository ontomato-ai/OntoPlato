"""LangGraph store factory for DeepAgents runtime memory/state.

The runtime store is delegated to LangGraph's official Postgres store. This
module only adapts platform configuration to the official implementation.
"""

from __future__ import annotations

import logging
import asyncio
from contextlib import AsyncExitStack
from typing import Any

from app.runtime_bootstrap import (
    current_event_loop_is_psycopg_compatible,
    ensure_windows_selector_event_loop_policy,
)
from services.ai_runtime.checkpoint_saver import _to_psycopg_url

logger = logging.getLogger(__name__)

_RUNTIME_SCHEMA_LOCK_KEYS = (0x44474F56, 0x4C475250)
_RUNTIME_SCHEMA_INDEX_MIGRATIONS = {
    "store_prefix_idx": ("store", 1),
    "checkpoints_thread_id_idx": ("checkpointer", 6),
    "checkpoint_blobs_thread_id_idx": ("checkpointer", 7),
    "checkpoint_writes_thread_id_idx": ("checkpointer", 8),
}

_runtime_store: Any = None
_runtime_store_stack: AsyncExitStack | None = None
_runtime_store_init_lock = asyncio.Lock()


async def _repair_unready_runtime_indexes(
    coordinator: Any,
    *,
    store_migrations: list[str],
    checkpoint_migrations: list[str],
) -> None:
    async with coordinator.cursor() as cursor:
        await cursor.execute(
            "SELECT c.relname AS index_name "
            "FROM pg_index i "
            "JOIN pg_class c ON c.oid = i.indexrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = current_schema() AND c.relname = ANY(%s) "
            "AND i.indisvalid AND i.indisready",
            (list(_RUNTIME_SCHEMA_INDEX_MIGRATIONS),),
        )
        ready_indexes = {row["index_name"] for row in await cursor.fetchall()}

    for index_name in set(_RUNTIME_SCHEMA_INDEX_MIGRATIONS) - ready_indexes:
        migration_source, migration_version = _RUNTIME_SCHEMA_INDEX_MIGRATIONS[index_name]
        migrations = store_migrations if migration_source == "store" else checkpoint_migrations
        migration = migrations[migration_version]
        if index_name not in migration:
            raise RuntimeError(
                f"LangGraph runtime 索引迁移版本不兼容：{index_name}"
            )
        async with coordinator.cursor() as cursor:
            await cursor.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{index_name}"')
            await cursor.execute(migration)
        logger.warning("Repaired unready LangGraph runtime index: %s", index_name)


async def _validate_runtime_indexes(coordinator: Any) -> None:
    async with coordinator.cursor() as cursor:
        await cursor.execute(
            "SELECT c.relname AS index_name, i.indisvalid, i.indisready "
            "FROM pg_index i "
            "JOIN pg_class c ON c.oid = i.indexrelid "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = current_schema() AND c.relname = ANY(%s)",
            (list(_RUNTIME_SCHEMA_INDEX_MIGRATIONS),),
        )
        states = {
            row["index_name"]: (row["indisvalid"], row["indisready"])
            for row in await cursor.fetchall()
        }
    invalid_indexes = [
        name
        for name in _RUNTIME_SCHEMA_INDEX_MIGRATIONS
        if states.get(name) != (True, True)
    ]
    if invalid_indexes:
        raise RuntimeError(
            "LangGraph runtime 状态索引未就绪：" + ", ".join(invalid_indexes)
        )


async def bootstrap_langgraph_runtime_schema(
    database_url: str | None = None,
    *,
    timeout_seconds: float | None = None,
) -> None:
    """Run official LangGraph migrations before any business transaction starts."""
    try:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from langgraph.store.postgres.aio import AsyncPostgresStore
        from psycopg import AsyncConnection
        from psycopg.rows import dict_row
    except ImportError as exc:
        raise RuntimeError(
            "缺少官方 LangGraph Postgres 状态存储依赖："
            "请安装 langgraph-checkpoint-postgres。"
        ) from exc

    from app.config import settings

    ensure_windows_selector_event_loop_policy()
    if not current_event_loop_is_psycopg_compatible():
        raise RuntimeError(
            "AI runtime 状态存储初始化需要 Windows SelectorEventLoop。"
        )

    connection_url = _to_psycopg_url(database_url or settings.DATABASE_URL)
    deadline_seconds = float(
        timeout_seconds
        if timeout_seconds is not None
        else settings.AI_RUNTIME_SCHEMA_BOOTSTRAP_TIMEOUT_SECONDS
    )

    async def _run_bootstrap() -> None:
        lock_acquired = False
        async with await AsyncConnection.connect(
            connection_url,
            autocommit=True,
            prepare_threshold=0,
            row_factory=dict_row,
        ) as coordinator:
            async with coordinator.cursor() as cursor:
                await cursor.execute(
                    "SELECT set_config('statement_timeout', %s, false)",
                    (str(max(int(deadline_seconds * 1000), 1)),),
                )
            waiting_logged = False
            while not lock_acquired:
                async with coordinator.cursor() as cursor:
                    await cursor.execute(
                        "SELECT pg_try_advisory_lock(%s, %s) AS acquired",
                        _RUNTIME_SCHEMA_LOCK_KEYS,
                    )
                    row = await cursor.fetchone()
                    lock_acquired = bool(row and row.get("acquired"))
                if not lock_acquired:
                    if not waiting_logged:
                        logger.info("Waiting for LangGraph runtime schema bootstrap lock")
                        waiting_logged = True
                    await asyncio.sleep(0.1)
            try:
                async with AsyncPostgresSaver.from_conn_string(connection_url) as checkpointer:
                    async with checkpointer.conn.cursor() as cursor:
                        await cursor.execute(
                            "SELECT set_config('statement_timeout', %s, false)",
                            (str(max(int(deadline_seconds * 1000), 1)),),
                        )
                    await checkpointer.setup()
                async with AsyncPostgresStore.from_conn_string(connection_url) as store:
                    async with store.conn.cursor() as cursor:
                        await cursor.execute(
                            "SELECT set_config('statement_timeout', %s, false)",
                            (str(max(int(deadline_seconds * 1000), 1)),),
                        )
                    await store.setup()
                store = None
                await _repair_unready_runtime_indexes(
                    coordinator,
                    store_migrations=AsyncPostgresStore.MIGRATIONS,
                    checkpoint_migrations=AsyncPostgresSaver.MIGRATIONS,
                )
                await _validate_runtime_indexes(coordinator)
            finally:
                if lock_acquired:
                    async with coordinator.cursor() as cursor:
                        await cursor.execute(
                            "SELECT pg_advisory_unlock(%s, %s)",
                            _RUNTIME_SCHEMA_LOCK_KEYS,
                        )
                        row = await cursor.fetchone()
                        if not row or not next(iter(row.values())):
                            logger.warning("LangGraph runtime schema advisory lock was not held")

    try:
        async with asyncio.timeout(deadline_seconds):
            await _run_bootstrap()
    except TimeoutError as exc:
        raise RuntimeError(
            f"LangGraph runtime 状态表初始化超时（{deadline_seconds:g} 秒）"
        ) from exc

    logger.info("LangGraph runtime state schema ready")


async def get_runtime_store(engine: Any = None):
    """Return the official LangGraph async Postgres store used by DeepAgents."""
    global _runtime_store, _runtime_store_stack
    if _runtime_store is not None:
        return _runtime_store

    async with _runtime_store_init_lock:
        if _runtime_store is not None:
            return _runtime_store

        if engine is not None:
            # The official Postgres store works from a psycopg connection string,
            # not a SQLAlchemy engine. Keep this boundary strict so runtime memory
            # cannot silently fork into a duplicate store implementation.
            raise RuntimeError("官方 LangGraph Store 需要 DATABASE_URL；不再支持传入 SQLAlchemy engine。")

        try:
            from langgraph.store.postgres.aio import AsyncPostgresStore
        except ImportError as exc:
            raise RuntimeError(
                "缺少官方 LangGraph Postgres Store 依赖：请安装 langgraph-checkpoint-postgres。"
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
            store = AsyncPostgresStore(pool)
        except BaseException:
            await stack.aclose()
            raise
        _runtime_store_stack = stack
        _runtime_store = store
        logger.info("LangGraph AsyncPostgresStore connection ready")
        return _runtime_store


async def reset_runtime_store() -> None:
    """Reset the cached official store, closing its connection context."""
    global _runtime_store, _runtime_store_stack
    _runtime_store = None
    if _runtime_store_stack is not None:
        await _runtime_store_stack.aclose()
    _runtime_store_stack = None

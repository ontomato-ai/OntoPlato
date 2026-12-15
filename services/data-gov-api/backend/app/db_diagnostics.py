"""数据库侧的可观测性：慢 SQL 与连接池等待。

业务日志只能说明「接口慢」，说不出「哪条 SQL 慢、等了多久连接」。这里在引擎上挂
SQLAlchemy 事件，超过阈值才记一行 WARNING，正常请求不产生噪音。

阈值可通过环境变量调整：
- ``SLOW_SQL_MS``（默认 2000）：单条语句执行耗时
- ``SLOW_DB_WAIT_MS``（默认 1500）：从池里取连接（含新建连接）的等待耗时
"""
from __future__ import annotations

import logging
import os
import re
import time

from sqlalchemy import event

logger = logging.getLogger("db.diagnostics")

SLOW_SQL_MS = float(os.getenv("SLOW_SQL_MS", "2000"))
SLOW_DB_WAIT_MS = float(os.getenv("SLOW_DB_WAIT_MS", "1500"))

# SQL 里可能带字面量（手机号、身份证、连接串），打日志前压成一行并截断。
_WHITESPACE = re.compile(r"\s+")
_LITERAL = re.compile(r"'(?:[^']|'')*'")


def _summarize(statement: str, limit: int = 240) -> str:
    text = _LITERAL.sub("'?'", _WHITESPACE.sub(" ", str(statement or "")).strip())
    return text[:limit]


def _pool_state(sync_engine) -> str:
    try:
        pool = sync_engine.pool
        return (
            f"size={pool.size()} checkedout={pool.checkedout()} "
            f"overflow={pool.overflow()} timeout={pool.timeout()}"
        )
    except Exception:
        return "size=? checkedout=? overflow=? timeout=?"


def install(engine) -> None:
    """在 AsyncEngine 上安装监听。重复调用只安装一次。"""

    sync_engine = getattr(engine, "sync_engine", engine)
    if getattr(sync_engine, "_datagov_db_diagnostics", False):
        return
    sync_engine._datagov_db_diagnostics = True  # type: ignore[attr-defined]

    @event.listens_for(sync_engine, "before_cursor_execute")
    def _before(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        context._datagov_query_started = time.perf_counter()

    @event.listens_for(sync_engine, "after_cursor_execute")
    def _after(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        started = getattr(context, "_datagov_query_started", None)
        if started is None:
            return
        elapsed_ms = (time.perf_counter() - started) * 1000
        if elapsed_ms < SLOW_SQL_MS:
            return
        try:
            rowcount = cursor.rowcount
        except Exception:
            rowcount = -1
        logger.warning(
            "slow_sql duration_ms=%.1f rowcount=%s executemany=%s pool=[%s] sql=%s",
            elapsed_ms,
            rowcount,
            bool(executemany),
            _pool_state(sync_engine),
            _summarize(statement),
        )

    @event.listens_for(sync_engine, "checkout")
    def _checkout(dbapi_connection, record, proxy):  # noqa: ANN001
        proxy._datagov_checkout_started = time.perf_counter()

    @event.listens_for(sync_engine, "checkin")
    def _checkin(dbapi_connection, record):  # noqa: ANN001
        # 借出过久往往意味着长事务占着连接，池会被拖干。
        started = getattr(dbapi_connection, "_datagov_checkout_started", None)
        if started is None:
            return
        held_ms = (time.perf_counter() - started) * 1000
        if held_ms >= max(SLOW_DB_WAIT_MS * 5, 10000):
            logger.warning(
                "long_connection_hold held_ms=%.1f pool=[%s]",
                held_ms,
                _pool_state(sync_engine),
            )

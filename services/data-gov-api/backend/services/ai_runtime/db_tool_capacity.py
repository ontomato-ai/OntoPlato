"""Capacity policy for database-backed Harness tools."""

from __future__ import annotations


DB_TOOL_CAPACITY_LIMIT = 4
DB_CONNECTION_RESERVE = 2


def effective_db_tool_capacity(pool_size: int, max_overflow: int) -> int:
    """Return database-tool concurrency while reserving runtime connections."""

    available = int(pool_size) + int(max_overflow) - DB_CONNECTION_RESERVE
    return min(DB_TOOL_CAPACITY_LIMIT, max(1, available))

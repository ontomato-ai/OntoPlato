"""PostgreSQL 实际标识符契约；不改变本体逻辑技术键。"""

from __future__ import annotations


def postgresql_physical_identifier(value: str) -> str:
    """与 PostgreSQL NAMEDATALEN=64 的 63 字节截断一致，不另造 hash。"""
    return str(value).encode("utf-8")[:63].decode("utf-8", errors="ignore")

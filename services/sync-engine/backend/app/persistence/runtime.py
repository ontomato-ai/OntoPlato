from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from app.config import settings
from app.database import ConnectionProxy, PostgresRuntime


_runtime: PostgresRuntime | None = None
_runtime_key: tuple[str, str, int, int, int] | None = None


def postgres_runtime() -> PostgresRuntime:
    global _runtime, _runtime_key
    key = (
        settings.DATA_SYNC_DATABASE_URL,
        settings.DATA_SYNC_DB_SCHEMA,
        int(settings.DATA_SYNC_CONTROL_STATEMENT_TIMEOUT_SECONDS),
        int(settings.DATA_SYNC_CONTROL_IDLE_IN_TRANSACTION_TIMEOUT_SECONDS),
        int(settings.DATA_SYNC_CONTROL_TEMP_FILE_LIMIT_KB),
    )
    if _runtime is None or _runtime_key != key:
        close_postgres_runtime()
        _runtime = PostgresRuntime(
            key[0],
            schema=key[1],
            statement_timeout_ms=key[2] * 1_000,
            idle_in_transaction_timeout_ms=key[3] * 1_000,
            temp_file_limit_kb=key[4],
        )
        _runtime_key = key
    return _runtime


@contextmanager
def postgres_db_conn() -> Iterator[ConnectionProxy]:
    with postgres_runtime().connection() as connection:
        yield connection


def close_postgres_runtime() -> None:
    global _runtime, _runtime_key
    if _runtime is not None:
        _runtime.close()
    _runtime = None
    _runtime_key = None


__all__ = ["close_postgres_runtime", "postgres_db_conn", "postgres_runtime"]

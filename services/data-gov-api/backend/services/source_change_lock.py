"""Transaction-scoped serialization for one datasource's change lifecycle."""

from __future__ import annotations

from sqlalchemy import text


# Keep this range distinct from file materialization and schema-refresh locks.
SOURCE_CHANGE_ADVISORY_LOCK_OFFSET = 4_100_000_000


async def acquire_source_change_lock(db, datasource_id: int | None) -> None:
    """Serialize observations and proposal transitions for one datasource.

    The platform persists governance state in PostgreSQL.  A transaction-level
    advisory lock is intentionally released by the caller's commit/rollback,
    so a failed scan cannot leave a session-level lock behind in the pool.
    """

    if datasource_id in (None, ""):
        return
    get_bind = getattr(db, "get_bind", None)
    bind = get_bind() if callable(get_bind) else None
    if getattr(getattr(bind, "dialect", None), "name", "") != "postgresql":
        return
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": SOURCE_CHANGE_ADVISORY_LOCK_OFFSET + int(datasource_id)},
    )


__all__ = ["SOURCE_CHANGE_ADVISORY_LOCK_OFFSET", "acquire_source_change_lock"]

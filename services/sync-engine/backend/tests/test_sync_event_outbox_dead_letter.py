"""死信分类：永久性失败（目标端 4xx）不再无限重试，可重试失败保持原有语义。"""
import asyncio
import json
from datetime import datetime, timezone

from app import main
from app.sync_event_outbox import SyncEventOutboxPublisher
from postgres_test_support import reset_main_database


class _Permanent(RuntimeError):
    pass


class _Transient(RuntimeError):
    pass


def _insert_event(project_id: int = 4) -> int:
    now = datetime.now(timezone.utc).isoformat()
    with main.db_conn() as conn:
        cursor = conn.execute(
            """
            insert into sync_event_outbox (project_id, event_type, sequence_no, payload, created_at)
            values (?,?,?,?::jsonb,?)
            """,
            (project_id, "source_change_release_ack", 0, json.dumps({"project_id": project_id}), now),
        )
        return int(cursor.lastrowid)


def _row(event_id: int) -> dict:
    with main.db_conn() as conn:
        row = conn.execute(
            "select published_at, dead_lettered_at, attempt_count, last_error, claim_token "
            "from sync_event_outbox where id=?",
            (event_id,),
        ).fetchone()
    return dict(row)


def test_permanent_error_is_dead_lettered_and_not_reclaimed():
    reset_main_database(main, "data_sync_test_outbox_dead_letter")
    event_id = _insert_event()
    publisher = SyncEventOutboxPublisher(main.db_conn)

    async def sender(_event):
        raise _Permanent("目标端拒绝：引用不匹配")

    published = asyncio.run(publisher.publish_once(
        sender,
        event_type="source_change_release_ack",
        is_permanent_error=lambda exc: isinstance(exc, _Permanent),
    ))

    assert published == 0
    row = _row(event_id)
    assert row["published_at"] is None
    assert row["dead_lettered_at"] is not None
    assert row["attempt_count"] == 1
    assert "引用不匹配" in row["last_error"]
    assert row["claim_token"] is None

    # 关键：死信不再被 claim，不会反复占用投递配额
    replay = asyncio.run(publisher.publish_once(
        sender,
        event_type="source_change_release_ack",
        is_permanent_error=lambda exc: isinstance(exc, _Permanent),
    ))
    assert replay == 0
    assert _row(event_id)["attempt_count"] == 1


def test_transient_error_releases_claim_and_stays_retryable():
    reset_main_database(main, "data_sync_test_outbox_retry")
    event_id = _insert_event()
    publisher = SyncEventOutboxPublisher(main.db_conn)
    attempts = {"count": 0}

    async def sender(_event):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise _Transient("网络抖动")
        return None

    first = asyncio.run(publisher.publish_once(
        sender,
        event_type="source_change_release_ack",
        is_permanent_error=lambda exc: isinstance(exc, _Permanent),
    ))
    assert first == 0
    row = _row(event_id)
    assert row["dead_lettered_at"] is None      # 可重试：不进死信
    assert row["attempt_count"] == 1
    assert row["claim_token"] is None            # 租约已释放，可再次 claim

    second = asyncio.run(publisher.publish_once(
        sender,
        event_type="source_change_release_ack",
        is_permanent_error=lambda exc: isinstance(exc, _Permanent),
    ))
    assert second == 1
    row = _row(event_id)
    assert row["published_at"] is not None
    assert row["dead_lettered_at"] is None

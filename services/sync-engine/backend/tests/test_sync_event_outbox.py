import asyncio
from datetime import datetime, timezone

from postgres_test_support import reset_main_database


def setup_function():
    from app import main

    reset_main_database(main, "data_sync_test_outbox")


def _insert_batch(main, batch_id: int):
    now = datetime.now(timezone.utc).isoformat()
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into release_batches
            (id,project_id,batch_code,name,source_type,scope_type,scope_config,target_summary,status,
             progress_percent,created_at,updated_at)
            values (?,?,?,?,'data_sync','full','{}','[]','draft',0,?,?)
            """,
            (batch_id, 8, f"batch-{batch_id}", f"Batch {batch_id}", now, now),
        )


def test_outbox_publisher_marks_only_successfully_sent_events():
    from app import main
    from app.release_job_queue import ReleaseJobQueue
    from app.sync_event_outbox import SyncEventOutboxPublisher

    _insert_batch(main, 21)
    queue = ReleaseJobQueue(main.db_conn)
    queue.append_event(project_id=8, batch_id=21, event_type="release.queued", payload={})
    queue.append_event(project_id=8, batch_id=21, event_type="release.started", payload={})

    sent = []

    async def sender(event):
        sent.append(event["event_type"])
        if event["event_type"] == "release.started":
            raise RuntimeError("redis unavailable")

    publisher = SyncEventOutboxPublisher(main.db_conn)
    assert asyncio.run(publisher.publish_once(sender, limit=10)) == 1
    assert sent == ["release.queued", "release.started"]

    with main.db_conn() as conn:
        rows = conn.execute(
            "select event_type,published_at from sync_event_outbox order by id"
        ).fetchall()
    assert rows[0]["published_at"] is not None
    assert rows[1]["published_at"] is None


def test_outbox_publishers_claim_events_without_duplicate_delivery():
    from app import main
    from app.release_job_queue import ReleaseJobQueue
    from app.sync_event_outbox import SyncEventOutboxPublisher

    _insert_batch(main, 22)
    ReleaseJobQueue(main.db_conn).append_event(
        project_id=8,
        batch_id=22,
        event_type="release.queued",
        payload={},
    )

    first_claimed = asyncio.Event()
    release_first = asyncio.Event()
    sent_by_second: list[str] = []

    async def first_sender(event):
        first_claimed.set()
        await release_first.wait()

    async def second_sender(event):
        sent_by_second.append(str(event["event_type"]))

    async def exercise():
        first = asyncio.create_task(
            SyncEventOutboxPublisher(main.db_conn).publish_once(
                first_sender,
                limit=10,
            )
        )
        await first_claimed.wait()
        second_result = await SyncEventOutboxPublisher(main.db_conn).publish_once(
            second_sender,
            limit=10,
        )
        release_first.set()
        first_result = await first
        return first_result, second_result

    first_result, second_result = asyncio.run(exercise())

    assert first_result == 1
    assert second_result == 0
    assert sent_by_second == []

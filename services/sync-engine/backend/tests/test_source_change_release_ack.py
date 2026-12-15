def test_build_source_change_release_ack_payload_uses_source_batch_and_change_set():
    from app.source_change_release_ack import build_source_change_release_ack_payload

    payload = build_source_change_release_ack_payload(
        project_id=4,
        release_batch_id=901,
        scope_type="incremental",
        scope_config={
            "source_data_batch_id": "cdc:batch-17",
            "source_change_batch_id": 17,
            "change_set_id": "cs-17",
        },
        status="completed",
        error=None,
        result={"objects_written": 3},
    )

    assert payload == {
        "project_id": 4,
        "release_batch_id": 901,
        "batch_id": "cdc:batch-17",
        "source_data_batch_id": "cdc:batch-17",
        "source_change_batch_id": 17,
        "change_set_id": "cs-17",
        "status": "completed",
        "error": None,
        "result": {"objects_written": 3},
    }


def test_build_source_change_release_ack_payload_skips_non_incremental_or_unbound_scope():
    from app.source_change_release_ack import build_source_change_release_ack_payload

    assert build_source_change_release_ack_payload(
        project_id=4,
        release_batch_id=901,
        scope_type="full",
        scope_config={"source_data_batch_id": "cdc:batch-17"},
        status="completed",
        error=None,
        result={},
    ) is None
    assert build_source_change_release_ack_payload(
        project_id=4,
        release_batch_id=901,
        scope_type="incremental",
        scope_config={"change_set_id": "cs-17"},
        status="completed",
        error=None,
        result={},
    ) is None


def test_release_finalization_notifies_bound_source_batch(monkeypatch):
    import asyncio
    import json
    from datetime import datetime, timezone

    from app import main
    from postgres_test_support import reset_main_database

    reset_main_database(main, "data_sync_test_source_change_ack")
    now = datetime.now(timezone.utc).isoformat()
    scope = {
        "source_data_batch_id": "cdc:batch-17",
        "source_change_batch_id": 17,
        "change_set_id": "cs-17",
    }
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into release_batches
            (id,project_id,batch_code,name,source_type,scope_type,scope_config,target_summary,status,
             progress_percent,created_at,updated_at)
            values (?,?,?,?,?,'incremental',?::jsonb,?::jsonb,'draft',0,?,?)
            """,
            (
                917,
                4,
                "batch-917",
                "source data callback",
                "data_sync",
                json.dumps(scope),
                json.dumps([{"id": 1, "target_type": "m3", "target_key": "m3-1", "name": "M3"}]),
                now,
                now,
            ),
        )
    from test_release_job_queue import _publication_plan

    main.pin_publication_plan(917, _publication_plan(4))

    async def execute_target(**_kwargs):
        return {"objects_written": 2, "relations_written": 0, "failure_count": 0, "sink": {}}

    monkeypatch.setattr(main, "execute_publication_target", execute_target)
    monkeypatch.setattr(main.settings, "MAIN_BACKEND_API_BASE", "http://backend:8080/api/v1")
    monkeypatch.setattr(main.settings, "DATA_SYNC_INTERNAL_TOKEN", "sync-secret")

    asyncio.run(main.execute_release_batch(4, 917))

    with main.db_conn() as conn:
        rows = conn.execute(
            "select payload from sync_event_outbox where event_type='source_change_release_ack'"
        ).fetchall()
    assert len(rows) == 1
    payload = rows[0]["payload"]
    assert payload["batch_id"] == "cdc:batch-17"
    assert payload["change_set_id"] == "cs-17"
    assert payload["status"] == "completed"


def test_cancelled_release_notifies_bound_source_batch(monkeypatch):
    import asyncio
    import json
    from datetime import datetime, timezone

    from app import main
    from postgres_test_support import reset_main_database
    from test_release_job_queue import _publication_plan

    reset_main_database(main, "data_sync_test_source_change_cancel_ack")
    now = datetime.now(timezone.utc).isoformat()
    scope = {"source_data_batch_id": "cdc:batch-cancel"}
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into release_batches
            (id,project_id,batch_code,name,source_type,scope_type,scope_config,target_summary,status,
             progress_percent,created_at,updated_at)
            values (?,?,?,?,?,'incremental',?::jsonb,'[]'::jsonb,'cancelled',100,?,?)
            """,
            (918, 4, "batch-918", "cancelled source callback", "data_sync", json.dumps(scope), now, now),
        )
    main.pin_publication_plan(918, _publication_plan(4))

    monkeypatch.setattr(main.settings, "MAIN_BACKEND_API_BASE", "http://backend:8080/api/v1")
    monkeypatch.setattr(main.settings, "DATA_SYNC_INTERNAL_TOKEN", "sync-secret")
    asyncio.run(main.execute_release_batch(4, 918))

    with main.db_conn() as conn:
        rows = conn.execute(
            "select payload from sync_event_outbox where event_type='source_change_release_ack'"
        ).fetchall()
    assert len(rows) == 1
    assert rows[0]["payload"]["status"] == "cancelled"

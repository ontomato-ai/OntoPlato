import asyncio
import json
import time
from contextlib import suppress
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from postgres_test_support import reset_main_database


def setup_function():
    from app import main

    reset_main_database(main, "data_sync_test_release_jobs")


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
            (batch_id, 7, f"batch-{batch_id}", f"Batch {batch_id}", now, now),
        )


def _publication_plan(project_id: int) -> dict:
    from app.publication.contracts import recompute_publication_plan_checksum

    plan = {
        "contract": "data-sync-plan/v1",
        "project_id": project_id,
        "release_scope": {"scope_type": "full"},
        "ontology": {
            "ontology_id": 9007,
            "ontology_version": "v1",
            "semantic_revision_id": 1707,
            "mapping_bundle_id": 2307,
            "release_candidate_id": 3107,
            "release_candidate_status": "published",
            "release_candidate_hash": "c" * 64,
            "publish_namespace": "quality_test",
            "classes": [
                {
                    "class_name": "ResearchProject",
                    "identity_rule": {
                        "primary_source_table": "research_project",
                        "id_expression": "{namespace}_ResearchProject:{research_project.id}",
                    },
                }
            ],
            "relationships": [],
        },
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "sources": [],
        "quality_policy": {},
        "release_content_hash": "release-3107",
        "release_validation_snapshot_id": 8207,
        "validation_snapshot_hash": "snapshot-8207",
        "release_quality_status": "passed",
        "target_eligibility": {"*": "ready"},
    }
    plan.update({
        "ontology_id": 9007,
        "ontology_version": "v1",
        "semantic_revision_id": 1707,
        "mapping_bundle_id": 2307,
        "release_candidate_id": 3107,
        "release_candidate_status": "published",
        "release_candidate_hash": "c" * 64,
        "version_binding": {
            "ontology_id": 9007,
            "ontology_version": "v1",
            "semantic_revision_id": 1707,
            "mapping_bundle_id": 2307,
            "release_candidate_id": 3107,
            "release_candidate_status": "published",
            "release_candidate_hash": "c" * 64,
            "release_content_hash": "release-3107",
            "release_validation_snapshot_id": 8207,
            "validation_snapshot_hash": "snapshot-8207",
            "release_quality_status": "passed",
            "target_eligibility": {"*": "ready"},
        },
    })
    return recompute_publication_plan_checksum(plan)


def _api_source_publication_plan(project_id: int) -> dict:
    from app.publication.contracts import recompute_publication_plan_checksum

    plan = _publication_plan(project_id)
    plan["release_scope"]["api_source_sync"] = {
        "policy_id": 3,
        "resource_binding_id": 4,
        "checkpoint_version": 7,
        "window": {"upper_bound": "2026-08-13T00:59:00Z"},
    }
    return recompute_publication_plan_checksum(plan)


def _freeze_test_targets(conn, batch_id, targets, *, running=False):
    project = conn.execute("select project_id from release_batches where id=?", (batch_id,)).fetchone()["project_id"]
    for target in targets:
        conn.execute("""insert into publish_targets
            (id,project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,now(),now()) on conflict(id) do nothing""",
            (target["id"], project, target["target_key"], target["name"], target["target_type"], target["endpoint"],
             target.get("auth_type", "basic"), json.dumps(target.get("auth_config", {})), json.dumps(target.get("config", {}))))
    conn.execute("""update release_batches set target_summary=?, status=case when ? then 'running' else status end
                 where id=?""", (json.dumps(targets), running, batch_id))


def _set_release_targets(main, batch_id: int, target_ids: list[int]) -> None:
    targets = [
        {
            "id": target_id,
            "target_key": f"m3-{target_id}",
            "target_type": "m3",
            "name": f"M3 {target_id}",
            "endpoint": "https://m3.example.test",
            "auth_type": "basic",
            "auth_config": {},
            "config": {},
        }
        for target_id in target_ids
    ]
    with main.db_conn() as conn:
        _freeze_test_targets(conn, batch_id, targets)


@pytest.mark.parametrize("kind,port", [("postgresql", 5432), ("mysql", 3306), ("dm", 5236), ("m3", 8080)])
def test_changed_server_with_same_space_is_rejected_before_writing(monkeypatch, kind, port):
    from unittest.mock import AsyncMock
    from app import main
    _insert_batch(main, 56)
    target = {"id": 203, "target_type": kind, "target_key": "dest", "name": "public",
              "endpoint": f"https://old.example.test:{port}", "config": {"database": "orders", "schema": "public"}}
    with main.db_conn() as conn:
        _freeze_test_targets(conn, 56, [target])
        conn.execute("update publish_targets set endpoint=? where id=203", (f"https://new.example.test:{port}",))
    main.pin_publication_plan(56, _publication_plan(7))
    write = AsyncMock()
    monkeypatch.setattr(main, "execute_publication_target", write)
    asyncio.run(main.execute_release_batch(7, 56))
    with main.db_conn() as conn:
        row = conn.execute("select status,error_message from release_batches where id=56").fetchone()
    assert row["status"] == "failed" and "目标位置" in row["error_message"]
    write.assert_not_awaited()


def test_release_job_queue_is_idempotent_and_claims_once():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    _insert_batch(main, 11)
    queue = ReleaseJobQueue(main.db_conn)
    first = queue.enqueue(project_id=7, batch_id=11, payload={"main_api_base": "http://host/api/v1"})
    second = queue.enqueue(project_id=7, batch_id=11, payload={"main_api_base": "http://host/api/v1"})

    assert first["id"] == second["id"]
    claimed = queue.claim("worker-1", lease_seconds=30)
    assert claimed["batch_id"] == 11
    assert queue.claim("worker-2", lease_seconds=30) is None


def test_release_job_queue_persists_configured_retry_attempt_limit():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    _insert_batch(main, 19)
    queue = ReleaseJobQueue(main.db_conn)
    job = queue.enqueue(
        project_id=7,
        batch_id=19,
        payload={"retry_backoff_seconds": 12},
        max_attempts=2,
    )

    assert job["max_attempts"] == 2
    assert job["payload"]["retry_backoff_seconds"] == 12


def test_expired_final_attempt_is_reconciled_without_touching_active_or_retryable_jobs():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    queue = ReleaseJobQueue(main.db_conn)
    for batch_id, attempts in ((191, 1), (192, 2), (193, 1)):
        _insert_batch(main, batch_id)
        queue.enqueue(project_id=7, batch_id=batch_id, payload={}, max_attempts=attempts)
        queue.claim(f"worker-{batch_id}", lease_seconds=60)
        with main.db_conn() as conn:
            conn.execute("update release_batches set status='running' where id=?", (batch_id,))
    with main.db_conn() as conn:
        conn.execute("update release_jobs set lease_until=now()-interval '1 second' where batch_id in (191,192)")
        now = datetime.now(timezone.utc).isoformat()
        conn.execute("""insert into class_progress(release_batch_id,class_name,class_type,status,created_at,updated_at)
                        values (191,'Customer','object','running',?,?)""", (now, now))
    assert queue.reconcile_exhausted_leases() == 1
    assert queue.reconcile_exhausted_leases() == 0
    with main.db_conn() as conn:
        rows = conn.execute("select batch_id,status from release_jobs order by batch_id").fetchall()
        batch = conn.execute("select status from release_batches where id=191").fetchone()
        class_progress = conn.execute("select status from class_progress where release_batch_id=191").fetchone()
    assert [(row["batch_id"], row["status"]) for row in rows] == [(191, "failed"), (192, "running"), (193, "running")]
    assert batch["status"] == "failed"
    assert class_progress["status"] == "failed"
    assert queue.claim("recovery", lease_seconds=60)["batch_id"] == 192


def test_nonretryable_failure_terminates_job_without_exhausting_attempts():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    _insert_batch(main, 194)
    queue = ReleaseJobQueue(main.db_conn)
    job = queue.enqueue(project_id=7, batch_id=194, payload={}, max_attempts=3)
    queue.claim("worker-contract", lease_seconds=60)
    assert queue.fail(job["id"], "invalid mapping", "worker-contract", retryable=False)
    assert queue.claim("another-worker") is None
    with main.db_conn() as conn:
        row = conn.execute("select status,attempt_count from release_jobs where id=?", (job["id"],)).fetchone()
    assert (row["status"], row["attempt_count"]) == ("failed", 1)


def test_failed_release_keeps_committed_counts_and_review_policy(monkeypatch):
    import httpx
    from app import main

    _insert_batch(main, 195)
    _set_release_targets(main, 195, [1951])
    main.pin_publication_plan(195, _publication_plan(7))

    async def fail_after_writes(**kwargs):
        kwargs["stage_callback"]({"key": "write_relations", "progress_percent": 88})
        error = httpx.ReadError("target stream interrupted")
        error.pipeline_result = {"objects_written": 12, "relations_written": 2, "partial_commit": True, "write_outcome": "commit_unknown"}
        raise error

    monkeypatch.setattr(main, "execute_publication_target", fail_after_writes)
    # True means the queue attempt is finished; partial commits require review.
    assert asyncio.run(main.execute_release_batch_safely(7, 195)) is True
    with main.db_conn() as conn:
        row = conn.execute("select runtime_summary from release_tasks where batch_id=195").fetchone()
    records = json.loads(row["runtime_summary"])["records"]
    assert (records["objects_written"], records["relations_written"]) == (12, 2)
    assert records["failure"]["retryable"] is True
    assert records["failure"]["write_outcome"] == "commit_unknown"


def test_transient_source_failure_without_writes_remains_retryable(monkeypatch):
    import httpx
    from app import main

    _insert_batch(main, 196)
    _set_release_targets(main, 196, [1961])
    main.pin_publication_plan(196, _publication_plan(7))

    async def fail_before_writes(**kwargs):
        kwargs["stage_callback"]({"key": "source_prepare", "progress_percent": 10})
        raise httpx.ConnectError("source reader unavailable")

    monkeypatch.setattr(main, "execute_publication_target", fail_before_writes)
    assert asyncio.run(main.execute_release_batch_safely(7, 196)) is False


def test_api_source_checkpoint_callback_runs_once_after_all_targets_succeed(monkeypatch):
    from app import api_source_checkpoint, main

    _insert_batch(main, 31)
    _set_release_targets(main, 31, [301, 302])
    main.pin_publication_plan(31, _api_source_publication_plan(7))
    callback_calls = []

    async def execute_target(**_kwargs):
        return {
            "objects_written": 1,
            "relations_written": 0,
            "failure_count": 0,
            "source_checkpoints": [{
                "scan_id": "binding-4",
                "candidate_cursor": {"updated_at": "2026-08-13T00:58:00Z", "record_id": "r9"},
            }],
            "sink": {},
        }

    async def commit_checkpoint(**kwargs):
        callback_calls.append(kwargs)
        return {"committed_version": 8, "checkpoint_status": "confirmed"}

    monkeypatch.setattr(main, "execute_publication_target", execute_target)
    monkeypatch.setattr(api_source_checkpoint, "commit_release_checkpoint", commit_checkpoint)

    asyncio.run(main.execute_release_batch(7, 31))

    with main.db_conn() as conn:
        batch = conn.execute(
            "select status from release_batches where id=?", (31,)
        ).fetchone()
    assert batch["status"] == "completed"
    assert len(callback_calls) == 1
    assert callback_calls[0]["release_batch_id"] == 31
    assert len(callback_calls[0]["target_results"]) == 2


def test_api_source_checkpoint_callback_is_skipped_when_any_target_fails(monkeypatch):
    from app import api_source_checkpoint, main

    _insert_batch(main, 32)
    _set_release_targets(main, 32, [311, 312])
    main.pin_publication_plan(32, _api_source_publication_plan(7))
    callback_calls = []
    calls = []

    async def execute_target(**kwargs):
        target_id = int(kwargs["target"]["id"])
        calls.append(target_id)
        if target_id == 312 and calls.count(target_id) == 1:
            raise RuntimeError("target 312 failed")
        return {
            "objects_written": 1,
            "relations_written": 0,
            "failure_count": 0,
            "source_checkpoints": [{
                "scan_id": "binding-4",
                "candidate_cursor": {"updated_at": "2026-08-13T00:58:00Z", "record_id": "r9"},
            }],
            "sink": {},
        }

    async def commit_checkpoint(**kwargs):
        callback_calls.append(kwargs)
        return {"checkpoint_status": "confirmed", "committed_version": 8}

    monkeypatch.setattr(main, "execute_publication_target", execute_target)
    monkeypatch.setattr(api_source_checkpoint, "commit_release_checkpoint", commit_checkpoint)

    asyncio.run(main.execute_release_batch(7, 32))

    with main.db_conn() as conn:
        batch = conn.execute(
            "select status,error_message from release_batches where id=?", (32,)
        ).fetchone()
    assert batch["status"] == "failed"
    assert "target 312 failed" in batch["error_message"]
    assert callback_calls == []
    asyncio.run(main.resume_release(7, 32))
    from app.release_job_queue import ReleaseJobQueue
    job = ReleaseJobQueue(main.db_conn).claim("resume-worker", lease_seconds=30)
    asyncio.run(main.execute_release_batch(7, 32, job_id=job['id'], lease_owner="resume-worker"))
    assert calls.count(311) == 1
    assert calls.count(312) == 2
    assert len(callback_calls) == 1
    receipts = callback_calls[0]["target_results"]
    assert len({item['task_id'] for item in receipts}) == 2
    assert all(item['status'] == 'completed' and item['result']['source_checkpoints'] for item in receipts)


def test_api_source_checkpoint_callback_failure_fails_the_release_batch(monkeypatch):
    from app import api_source_checkpoint, main

    _insert_batch(main, 33)
    _set_release_targets(main, 33, [321])
    main.pin_publication_plan(33, _api_source_publication_plan(7))

    async def execute_target(**_kwargs):
        return {
            "objects_written": 1,
            "relations_written": 0,
            "failure_count": 0,
            "source_checkpoints": [{
                "scan_id": "binding-4",
                "candidate_cursor": {"updated_at": "2026-08-13T00:58:00Z", "record_id": "r9"},
            }],
            "sink": {},
        }

    async def fail_checkpoint(**_kwargs):
        raise RuntimeError("checkpoint CAS conflict")

    monkeypatch.setattr(main, "execute_publication_target", execute_target)
    monkeypatch.setattr(api_source_checkpoint, "commit_release_checkpoint", fail_checkpoint)

    asyncio.run(main.execute_release_batch(7, 33))

    with main.db_conn() as conn:
        batch = conn.execute(
            "select status,error_message from release_batches where id=?", (33,)
        ).fetchone()
    assert batch["status"] == "failed"
    assert "checkpoint CAS conflict" in batch["error_message"]


def test_scheduled_api_release_creation_is_idempotent_by_dispatch_key():
    from app import main
    from app.api.schemas import ReleaseBatchPayload

    payload = ReleaseBatchPayload(
        name="明道客户增量同步",
        source_type="data_sync",
        scope_type="full",
        scope_config={"api_source_dispatch_key": "api-policy-3-20260813T010000Z"},
        target_ids=[91],
    )

    original = main.get_available_targets
    main.get_available_targets = lambda project_id, target_ids=None: [{
        "id": 91,
        "target_type": "m3",
        "target_key": "m3-91",
        "name": "M3 91",
        "endpoint": "https://m3.example.test",
        "auth_config": {},
        "config": {},
    }]
    try:
        first = asyncio.run(main.create_release(7, payload))
        second = asyncio.run(main.create_release(7, payload))
    finally:
        main.get_available_targets = original

    assert first.data["id"] == second.data["id"]
    with main.db_conn() as conn:
        count = conn.execute(
            "select count(*) as count from release_batches where project_id=?",
            (7,),
        ).fetchone()["count"]
    assert count == 1


def test_scheduled_api_release_creation_rejects_empty_target_selection():
    from fastapi import HTTPException
    from app import main
    from app.api.schemas import ReleaseBatchPayload

    payload = ReleaseBatchPayload(
        name="明道客户增量同步",
        source_type="data_sync",
        scope_type="full",
        scope_config={"api_source_dispatch_key": "api-policy-4-20260813T010000Z"},
        target_ids=[],
    )

    with pytest.raises(HTTPException, match="target|目标") as exc_info:
        asyncio.run(main.create_release(7, payload))

    assert exc_info.value.status_code == 422
    with main.db_conn() as conn:
        count = conn.execute(
            "select count(*) as count from release_batches where project_id=?",
            (7,),
        ).fetchone()["count"]
    assert count == 0


def test_scheduled_api_release_creation_rejects_unknown_target_selection(monkeypatch):
    from fastapi import HTTPException
    from app import main
    from app.api.schemas import ReleaseBatchPayload

    monkeypatch.setattr(main, "get_available_targets", lambda *_args, **_kwargs: [])
    payload = ReleaseBatchPayload(
        source_type="data_sync",
        scope_config={"api_source_dispatch_key": "api-policy-5-20260813T010000Z"},
        target_ids=[999],
    )

    with pytest.raises(HTTPException, match="target|目标") as exc_info:
        asyncio.run(main.create_release(7, payload))

    assert exc_info.value.status_code == 422


def test_release_job_queue_recovers_expired_lease():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    _insert_batch(main, 12)
    queue = ReleaseJobQueue(main.db_conn)
    queued = queue.enqueue(project_id=7, batch_id=12, payload={})
    queue.claim("worker-1", lease_seconds=30)
    with main.db_conn() as conn:
        conn.execute(
            "update release_jobs set lease_until=?, status='running' where id=?",
            ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), queued["id"]),
        )

    recovered = queue.claim("worker-2", lease_seconds=30)
    assert recovered["id"] == queued["id"]
    assert recovered["attempt_count"] == 2


def test_release_job_queue_reopens_an_exhausted_failed_job():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    _insert_batch(main, 26)
    queue = ReleaseJobQueue(main.db_conn)
    queued = queue.enqueue(project_id=7, batch_id=26, payload={})
    with main.db_conn() as conn:
        conn.execute(
            """
            update release_jobs
            set status='failed', attempt_count=max_attempts, available_at=?
            where id=?
            """,
            (datetime.now(timezone.utc).isoformat(), queued["id"]),
        )

    reopened = queue.enqueue(project_id=7, batch_id=26, payload={"retry": True})

    assert reopened["status"] == "queued"
    assert reopened["attempt_count"] == 0
    assert queue.claim("worker-retry", lease_seconds=30)["id"] == queued["id"]


def test_release_job_queue_renews_only_the_current_workers_lease():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    _insert_batch(main, 15)
    queue = ReleaseJobQueue(main.db_conn)
    queued = queue.enqueue(project_id=7, batch_id=15, payload={})
    claimed = queue.claim("worker-1", lease_seconds=1)

    assert queue.renew(claimed["id"], "worker-1", lease_seconds=60) is True
    assert queue.renew(claimed["id"], "worker-2", lease_seconds=60) is False
    with main.db_conn() as conn:
        current = conn.execute(
            "select lease_owner,lease_until from release_jobs where id=?",
            (queued["id"],),
        ).fetchone()
    assert current["lease_owner"] == "worker-1"
    assert current["lease_until"] > datetime.now(timezone.utc)


def test_expired_release_worker_cannot_renew_or_finalize_before_reclaim():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    queue = ReleaseJobQueue(main.db_conn)

    def expired_job(batch_id: int):
        _insert_batch(main, batch_id)
        queued = queue.enqueue(project_id=7, batch_id=batch_id, payload={})
        claimed = queue.claim(f"worker-{batch_id}", lease_seconds=30)
        with main.db_conn() as conn:
            conn.execute(
                "update release_jobs set lease_until=? where id=?",
                (
                    (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
                    queued["id"],
                ),
            )
        return claimed

    expired_for_renew = expired_job(31)
    assert queue.renew(
        expired_for_renew["id"],
        "worker-31",
        lease_seconds=60,
    ) is False
    assert queue.claim("reclaimer-31", lease_seconds=30) is not None

    expired_for_complete = expired_job(32)
    assert queue.complete(expired_for_complete["id"], "worker-32") is False
    assert queue.claim("reclaimer-32", lease_seconds=30) is not None

    expired_for_fail = expired_job(33)
    assert queue.fail(expired_for_fail["id"], "stale worker", "worker-33") is False

    with main.db_conn() as conn:
        rows = conn.execute(
            "select status,lease_owner from release_jobs where batch_id in (31,32,33) order by batch_id",
        ).fetchall()
    assert [(row["status"], row["lease_owner"]) for row in rows] == [
        ("running", "reclaimer-31"),
        ("running", "reclaimer-32"),
        ("running", "worker-33"),
    ]


def test_stale_release_worker_cannot_complete_or_fail_a_reclaimed_job():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    _insert_batch(main, 25)
    queue = ReleaseJobQueue(main.db_conn)
    queued = queue.enqueue(project_id=7, batch_id=25, payload={})
    first = queue.claim("worker-1", lease_seconds=1)
    with main.db_conn() as conn:
        conn.execute(
            "update release_jobs set lease_until=? where id=?",
            (
                (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
                queued["id"],
            ),
        )

    second = queue.claim("worker-2", lease_seconds=30)

    assert first["id"] == second["id"]
    assert queue.complete(first["id"], "worker-1") is False
    assert queue.fail(first["id"], "stale worker", "worker-1") is False
    with main.db_conn() as conn:
        current = conn.execute(
            "select status,lease_owner from release_jobs where id=?",
            (queued["id"],),
        ).fetchone()
    assert current["status"] == "running"
    assert current["lease_owner"] == "worker-2"


def test_stale_release_worker_cannot_mutate_batch_execution_after_reclaim():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    _insert_batch(main, 29)
    main.pin_publication_plan(29, _publication_plan(7))
    queue = ReleaseJobQueue(main.db_conn)
    queued = queue.enqueue(project_id=7, batch_id=29, payload={})
    first = queue.claim("worker-1", lease_seconds=1)
    with main.db_conn() as conn:
        conn.execute(
            "update release_jobs set lease_until=? where id=?",
            (
                (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
                queued["id"],
            ),
        )
    queue.claim("worker-2", lease_seconds=30)

    with pytest.raises(main.ReleaseJobLeaseLost):
        asyncio.run(main.execute_release_batch(
            7,
            29,
            job_id=first["id"],
            lease_owner="worker-1",
        ))

    with main.db_conn() as conn:
        batch = conn.execute(
            "select status from release_batches where id=?", (29,)
        ).fetchone()
        task_count = conn.execute(
            "select count(*) as count from release_tasks where batch_id=?", (29,)
        ).fetchone()["count"]
    assert batch["status"] == "draft"
    assert task_count == 0


def test_publication_target_run_id_isolated_for_multiple_mql_targets():
    from app.release_pipeline import publication_target_run_id

    first = publication_target_run_id(
        30,
        {"id": 401, "target_key": "mql-a", "target_type": "mql_file"},
    )
    second = publication_target_run_id(
        30,
        {"id": 402, "target_key": "mql-b", "target_type": "mql_file"},
    )

    assert first == "release-30-mql_file:401"
    assert second == "release-30-mql_file:402"
    assert first != second


def test_release_job_heartbeat_renews_while_execution_is_running():
    from app import main

    renewals = []

    class Queue:
        def renew(self, job_id, worker_id, *, lease_seconds):
            renewals.append((job_id, worker_id, lease_seconds))
            return True

    async def exercise():
        task = asyncio.create_task(
            main.release_job_lease_heartbeat(
                Queue(),
                job_id=16,
                worker_id="worker-1",
                lease_seconds=30,
                interval_seconds=0.01,
            )
        )
        try:
            for _ in range(50):
                if len(renewals) >= 2:
                    break
                await asyncio.sleep(0.01)
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    asyncio.run(exercise())

    assert len(renewals) >= 2
    assert set(renewals) == {(16, "worker-1", 30)}


def test_release_job_worker_starts_slot_pool_with_dynamic_gate(monkeypatch):
    from app import main

    started_slots: list[int] = []
    gates_seen: list[bool] = []

    async def slot_worker(slot_id: int, gate) -> None:
        started_slots.append(slot_id)
        gates_seen.append(gate is not None)
        await asyncio.Event().wait()

    async def exercise():
        monkeypatch.setattr(main, "_release_job_slot_worker", slot_worker, raising=False)
        task = asyncio.create_task(main.release_job_worker())
        try:
            for _ in range(200):
                if len(started_slots) >= 16:
                    break
                await asyncio.sleep(0.01)
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    asyncio.run(exercise())

    # 槽位池固定为物理上限 16，实际并发由动态闸门控制（性能调度可调）。
    assert started_slots == list(range(16))
    assert all(gates_seen)


def test_onn_release_execution_does_not_block_the_api_event_loop(monkeypatch):
    from app import main

    progress_updates: list[tuple[int, int, int]] = []

    async def blocking_release(*_args, **_kwargs):
        time.sleep(0.15)
        return {"status": "completed"}

    monkeypatch.setattr(main, "execute_release_batch_guarded", blocking_release)
    monkeypatch.setattr(
        main,
        "sync_onn_data_step_progress_from_release_batch",
        lambda step_id, run_id, batch_id: progress_updates.append(
            (step_id, run_id, batch_id)
        ),
    )

    async def exercise():
        started_at = time.perf_counter()
        task = asyncio.create_task(
            main.execute_release_batch_with_onn_progress(
                7,
                17,
                step_id=31,
                run_id=41,
            )
        )
        await asyncio.sleep(0.02)
        scheduling_delay = time.perf_counter() - started_at
        result = await task
        return scheduling_delay, result

    scheduling_delay, result = asyncio.run(exercise())

    assert scheduling_delay < 0.08
    assert result == {"status": "completed"}
    assert progress_updates


def test_release_job_auth_round_trips_through_runtime_secret_contract():
    from app import main

    encrypted = main._encrypt_release_job_auth("Bearer release-token")

    assert encrypted
    assert encrypted != "Bearer release-token"
    assert main._decrypt_release_job_auth(encrypted) == "Bearer release-token"


def test_startup_recovery_finalizes_the_interrupted_release_attempt():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    _insert_batch(main, 16)
    queue = ReleaseJobQueue(main.db_conn)
    queued = queue.enqueue(project_id=7, batch_id=16, payload={})
    queue.claim("worker-1", lease_seconds=30)
    now = datetime.now(timezone.utc).isoformat()
    with main.db_conn() as conn:
        conn.execute("update release_batches set status='running' where id=?", (16,))
        conn.execute("update release_jobs set lease_until=now()-interval '1 second' where batch_id=?", (16,))
        cursor = conn.execute(
            """
            insert into release_tasks
            (batch_id,task_code,task_type,status,step_index,step_total,progress_percent,
             runtime_summary,started_at,created_at,updated_at)
            values (?,?,'m3_sync','running',4,6,26,'{}',?,?,?)
            """,
            (16, "TASK-INTERRUPTED", now, now, now),
        )
        task_id = cursor.lastrowid
        conn.execute(
            """
            insert into class_progress
            (release_batch_id,release_task_id,class_name,class_type,total_rows,processed_rows,
             failed_rows,status,created_at,updated_at)
            values (?,?,?,'object',1000,200,0,'running',?,?)
            """,
            (16, task_id, "customer", now, now),
        )

    main.recover_interrupted_running_releases()

    with main.db_conn() as conn:
        job = conn.execute(
            "select status,attempt_count,lease_owner,lease_until from release_jobs where id=?",
            (queued["id"],),
        ).fetchone()
        task = conn.execute("select status,error_message,completed_at from release_tasks where id=?", (task_id,)).fetchone()
        class_progress = conn.execute(
            "select status,error_message from class_progress where release_task_id=?",
            (task_id,),
        ).fetchone()
    assert job["status"] == "queued"
    assert job["attempt_count"] == 0
    assert job["lease_owner"] is None
    assert job["lease_until"] is None
    assert task["status"] == "cancelled"
    assert task["completed_at"] is not None
    assert "服务重启" in task["error_message"]
    assert class_progress["status"] == "cancelled"
    assert "服务重启" in class_progress["error_message"]


def test_startup_recovery_preserves_other_workers_unexpired_lease():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    _insert_batch(main, 197)
    queue = ReleaseJobQueue(main.db_conn)
    job = queue.enqueue(project_id=7, batch_id=197, payload={})
    queue.claim("other-live-worker", lease_seconds=60)
    main.recover_interrupted_running_releases()
    with main.db_conn() as conn:
        row = conn.execute("select status,lease_owner from release_jobs where id=?", (job["id"],)).fetchone()
    assert (row["status"], row["lease_owner"]) == ("running", "other-live-worker")


def test_onn_data_step_summary_exposes_llm_structuring_progress():
    from app import main

    _insert_batch(main, 17)
    now = datetime.now(timezone.utc).isoformat()
    with main.db_conn() as conn:
        conn.execute(
            "update release_batches set status='running', progress_percent=52 where id=?",
            (17,),
        )
        conn.execute(
            """
            insert into release_tasks
            (batch_id,task_code,task_type,status,step_index,step_total,progress_percent,
             runtime_summary,started_at,created_at,updated_at)
            values (?,?,'m3_sync','running',1,3,48,?::jsonb,?,?,?)
            """,
            (
                17,
                "TASK-LLM-PROGRESS",
                json.dumps(
                    {
                        "stage": "ai_structuring",
                        "target_type": "m3",
                        "ai_structuring": {
                            "status": "running",
                            "processed_rows": 192,
                            "total_rows": 300,
                            "success_rows": 190,
                            "failed_rows": 2,
                            "rule_count": 3,
                            "field_count": 3,
                            "max_concurrency": 8,
                        },
                    },
                    ensure_ascii=False,
                ),
                now,
                now,
                now,
            ),
        )

    summary = main.release_batch_progress_summary_for_onn(17)

    assert summary["ai_structuring"]["processed_rows"] == 192
    assert summary["ai_structuring"]["total_rows"] == 300
    assert summary["ai_structuring"]["max_concurrency"] == 8
    assert summary["processed_rows"] == 192
    assert summary["total"] == 300
    assert "AI结构化" in summary["message"]


def test_onn_data_step_summary_uses_class_write_progress_while_pipeline_is_running():
    from app import main

    _insert_batch(main, 19)
    now = datetime.now(timezone.utc).isoformat()
    with main.db_conn() as conn:
        conn.execute(
            "update release_batches set status='running', progress_percent=73 where id=?",
            (19,),
        )
        cursor = conn.execute(
            """
            insert into release_tasks
            (batch_id,task_code,task_type,status,step_index,step_total,progress_percent,
             runtime_summary,started_at,created_at,updated_at)
            values (?,?,'m3_sync','running',1,3,75,?::jsonb,?,?,?)
            """,
            (
                19,
                "TASK-CLASS-PROGRESS",
                json.dumps({"stage": "pipeline", "target_type": "m3"}),
                now,
                now,
                now,
            ),
        )
        task_id = int(cursor.lastrowid)
        conn.execute(
            """
            insert into class_progress
            (release_batch_id,release_task_id,class_name,class_label,class_type,
             total_rows,processed_rows,failed_rows,status,created_at,updated_at)
            values
            (?,?,?,?, 'object',100,50,0,'running',?,?),
            (?,?,?,?, 'relation',100,0,0,'running',?,?)
            """,
            (
                19,
                task_id,
                "Staff",
                "教职工",
                now,
                now,
                19,
                task_id,
                "staff_belongs_to_unit",
                "归属",
                now,
                now,
            ),
        )

    summary = main.release_batch_progress_summary_for_onn(19)

    assert 73 < summary["progress_percent"] < 84
    assert summary["task_progress_percent"] > 75
    assert summary["total"] == 200
    assert summary["written"] in (0, None)
    assert summary["object_written"] is None
    assert summary["relation_written"] is None
    assert "50/200" in summary["message"]


def test_onn_data_step_summary_preserves_row_level_quality_failures():
    from app import main

    _insert_batch(main, 18)
    now = datetime.now(timezone.utc).isoformat()
    failure = {
        "code": "mapping_conversion_error",
        "message": "值 '企业' 与目标类型 decimal 不匹配",
        "mapping_definition_id": "map_approved_funding",
        "row_index": 0,
        "scan_id": "ds-515-research-project",
        "details": {
            "datasource_id": 515,
            "table_name": "research_project",
            "field_name": "PZJF",
            "target_field": "approved_funding",
            "sample_value": "企业",
            "target_type": "decimal",
        },
    }
    with main.db_conn() as conn:
        conn.execute(
            "update release_batches set status='failed', progress_percent=100 where id=?",
            (18,),
        )
        conn.execute(
            """
            insert into release_tasks
            (batch_id,task_code,task_type,status,step_index,step_total,progress_percent,
             runtime_summary,error_message,started_at,completed_at,created_at,updated_at)
            values (?,?,'m3_sync','failed',1,1,100,?::jsonb,?,?,?,?,?)
            """,
            (
                18,
                "TASK-ROW-FAILURE",
                json.dumps(
                    {
                        "stage": "failed",
                        "records": {
                            "objects_written": 0,
                            "relations_written": 0,
                            "failure_count": 1,
                            "failures": [failure],
                        },
                    },
                    ensure_ascii=False,
                ),
                "管道质量门禁阻止发布",
                now,
                now,
                now,
                now,
            ),
        )

    summary = main.release_batch_progress_summary_for_onn(18)

    assert summary["status"] == "failed"
    assert summary["failed_records"] == 1
    assert summary["failures"] == [failure]


def test_onn_data_step_progress_exposes_class_progress_in_result_payload():
    """真机项目 56（2026-11-06）：运行到 71% 但详情对象/关系/阶段全是 0。

    进度同步原来只回写 step.summary，前端只读 step.result_payload；
    这里锁住“进度同步必须同时回写结果载荷，且带对象/关系行”。
    """
    from app import main

    _insert_batch(main, 19)
    now = datetime.now(timezone.utc).isoformat()
    with main.db_conn() as conn:
        conn.execute(
            "update release_batches set status='running', progress_percent=71 where id=?",
            (19,),
        )
        cursor = conn.execute(
            """
            insert into release_tasks
            (batch_id,task_code,task_type,status,step_index,step_total,progress_percent,
             runtime_summary,started_at,created_at,updated_at)
            values (?,?,'m3_sync','running',1,3,71,?::jsonb,?,?,?)
            """,
            (
                19,
                "TASK-PROGRESS-PAYLOAD",
                json.dumps({"stage": "pipeline", "target_type": "m3"}),
                now,
                now,
                now,
            ),
        )
        task_id = int(cursor.lastrowid)
        conn.execute(
            """
            insert into class_progress
            (release_batch_id,release_task_id,class_name,class_label,class_type,
             total_rows,processed_rows,failed_rows,status,created_at,updated_at)
            values
            (?,?,?,?,'object',100,50,0,'running',?,?),
            (?,?,?,?,'relation',100,20,0,'running',?,?)
            """,
            (
                19, task_id, "Staff", "教职工", now, now,
                19, task_id, "staff_belongs_to_unit", "归属", now, now,
            ),
        )
        conn.execute(
            """
            insert into onn_sync_runs
            (id,project_id,run_code,run_mode,status,progress_percent,selected_steps,
             summary,created_at,updated_at)
            values (41,7,'ONN-PROGRESS-PAYLOAD','one_click','running',71,?::jsonb,'{}'::jsonb,?,?)
            """,
            (json.dumps(["data"], ensure_ascii=False), now, now),
        )
        conn.execute(
            """
            insert into onn_sync_run_steps
            (run_id,project_id,step_key,label,status,progress_percent,step_index,
             summary,result_payload,created_at,updated_at)
            values (41,7,'data','对象/关系数据','running',71,1,'{}','{}',?,?)
            """,
            (now, now),
        )
        step_id = int(conn.execute(
            "select id from onn_sync_run_steps where run_id=41"
        ).fetchone()["id"])

    main.sync_onn_data_step_progress_from_release_batch(step_id, 41, 19)

    step = main.list_onn_sync_run_steps(41)[0]
    payload = step["result_payload"]
    assert isinstance(payload, dict)
    assert {item["class_type"] for item in payload["class_progresses"]} == {"object", "relation"}
    assert {row['class_type']: row['processed_rows'] for row in payload['class_progresses']} == {'object': 50, 'relation': 20}
    assert step["summary"]["object_written"] is None
    assert step["summary"]["relation_written"] is None
    assert step["summary"]["progress_percent"] >= 71


def test_onn_sync_run_persists_data_failure_details_in_step_result_payload(monkeypatch):
    from app import main

    plan = _publication_plan(7)
    failure = {
        "code": "mapping_conversion_error",
        "message": "值 '企业' 与目标类型 decimal 不匹配",
        "mapping_definition_id": "map_approved_funding",
        "row_index": 0,
        "scan_id": "ds-515-research-project",
        "details": {
            "datasource_id": 515,
            "table_name": "research_project",
            "field_name": "PZJF",
            "target_field": "approved_funding",
            "sample_value": "企业",
            "target_type": "decimal",
        },
    }
    now = datetime.now(timezone.utc).isoformat()
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into onn_sync_runs
            (id,project_id,run_code,run_mode,status,progress_percent,selected_steps,
             summary,created_at,updated_at)
            values (32,7,'ONN-ROW-FAILURE','selected','pending',0,?::jsonb,?::jsonb,?,?)
            """,
            (
                json.dumps(["data"], ensure_ascii=False),
                json.dumps(
                    {
                        "publication_plan_id": plan["plan_id"],
                        "publication_plan_checksum": plan["plan_checksum"],
                    },
                    ensure_ascii=False,
                ),
                now,
                now,
            ),
        )
        conn.execute(
            """
            insert into onn_sync_run_steps
            (run_id,project_id,step_key,label,status,progress_percent,step_index,
             summary,result_payload,created_at,updated_at)
            values (32,7,'data','数据同步','pending',0,1,'{}','{}',?,?)
            """,
            (now, now),
        )

    monkeypatch.setattr(
        main,
        "get_plugin_context_payload",
        lambda project_id: {
            "contract": "PluginRuntimeContextV2",
            "resources": {"publication_plan": plan},
        },
    )

    async def failed_data_step(*args, **kwargs):
        return {
            "status": "failed",
            "failed_records": 1,
            "failures": [failure],
            "error_message": "管道质量门禁阻止发布",
        }

    monkeypatch.setattr(main, "execute_onn_sync_step", failed_data_step)

    asyncio.run(
        main.execute_onn_sync_run(
            7,
            32,
            main.OnnSyncRunPayload(steps=["data"]),
        )
    )

    step = main.list_onn_sync_run_steps(32)[0]

    assert step["status"] == "failed"
    assert step["result_payload"]["failed_records"] == 1
    assert step["result_payload"]["failures"] == [failure]
    assert "质量门禁" in step["error_message"]


def test_release_batch_persists_m3_batch_failure_samples(monkeypatch):
    from app import main
    from app.targets.m3.sink import M3SinkBatchError

    _insert_batch(main, 19)
    plan = _publication_plan(7)
    with main.db_conn() as conn:
        _freeze_test_targets(conn, 19, [{
                    "id": 3,
                    "target_key": "m3-primary",
                    "target_type": "m3",
                    "name": "M3",
                    "endpoint": "https://m3.example.test",
                    "auth_type": "basic",
                    "auth_config": {},
                    "config": {},
                }])
    main.pin_publication_plan(19, plan)
    failures = [{
        "index": 0,
        "count": 100,
        "message": "relationship endpoint does not exist",
        "statement": "create edge relation from A to B",
    }]

    async def fail_target(**_kwargs):
        raise M3SinkBatchError(record_kind="relation", failures=failures)

    monkeypatch.setattr(main, "execute_publication_target", fail_target)

    asyncio.run(main.execute_release_batch(7, 19))

    with main.db_conn() as conn:
        task = conn.execute(
            "select runtime_summary,error_message from release_tasks where batch_id=?",
            (19,),
        ).fetchone()
        result = conn.execute(
            "select verification_summary from release_results where batch_id=?",
            (19,),
        ).fetchone()

    runtime_summary = task["runtime_summary"]
    if isinstance(runtime_summary, str):
        runtime_summary = json.loads(runtime_summary)
    verification_summary = result["verification_summary"]
    if isinstance(verification_summary, str):
        verification_summary = json.loads(verification_summary)

    assert runtime_summary["records"]["failure_count"] == 1
    assert runtime_summary["records"]["failures"] == failures
    assert verification_summary["failure_samples"] == failures
    assert "1 条记录执行失败" in task["error_message"]


def test_release_batch_keeps_real_target_error_on_batch_summary(monkeypatch):
    from app import main

    _insert_batch(main, 20)
    plan = _publication_plan(7)
    with main.db_conn() as conn:
        _freeze_test_targets(conn, 20, [{
                    "id": 3,
                    "target_key": "m3-primary",
                    "target_type": "m3",
                    "name": "M3",
                    "endpoint": "https://m3.example.test",
                    "auth_type": "basic",
                    "auth_config": {},
                    "config": {},
                }])
    main.pin_publication_plan(20, plan)

    async def fail_target(**_kwargs):
        raise RuntimeError("M3 relation endpoint does not exist")

    monkeypatch.setattr(main, "execute_publication_target", fail_target)

    asyncio.run(main.execute_release_batch(7, 20))

    with main.db_conn() as conn:
        row = conn.execute(
            "select status,error_message from release_batches where id=?",
            (20,),
        ).fetchone()
        task = conn.execute(
            "select id,status,runtime_summary from release_tasks where batch_id=?",
            (20,),
        ).fetchone()
        result = conn.execute(
            "select task_id,summary from release_results where batch_id=?",
            (20,),
        ).fetchone()

    assert row["status"] == "failed"
    assert row["error_message"].splitlines()[0] == "RuntimeError: M3 relation endpoint does not exist"
    assert "批次 ID：20" in row["error_message"]
    runtime_summary = task["runtime_summary"]
    if isinstance(runtime_summary, str):
        runtime_summary = json.loads(runtime_summary)
    assert runtime_summary["records"]["failure_count"] == 0

    from app.release_quality import build_release_quality_summary

    assert build_release_quality_summary(
        [dict(task)],
        [dict(result)],
    ) == {}


def test_release_batch_preserves_distinct_mql_artifact_keys(monkeypatch):
    from app import main

    _insert_batch(main, 24)
    plan = _publication_plan(7)
    with main.db_conn() as conn:
        _freeze_test_targets(conn, 24, [{
                    "id": 3,
                    "target_key": "mql-file",
                    "target_type": "mql_file",
                    "name": "MQL",
                    "endpoint": "file://export",
                    "auth_type": "none",
                    "auth_config": {},
                    "config": {},
                }])
    main.pin_publication_plan(24, plan)

    async def export_target(**_kwargs):
        return {
            "objects_written": 2,
            "relations_written": 0,
            "failure_count": 0,
            "sink": {
                "artifacts": [
                    {
                        "artifact_key": "m3_object_data_mql__customer-1",
                        "artifact_type": "m3_object_data_mql",
                        "filename": "customer.mql",
                        "storage_path": "7/24/customer.mql",
                        "byte_size": 12,
                        "content_type": "text/plain",
                    },
                    {
                        "artifact_key": "m3_object_data_mql__order-2",
                        "artifact_type": "m3_object_data_mql",
                        "filename": "order.mql",
                        "storage_path": "7/24/order.mql",
                        "byte_size": 10,
                        "content_type": "text/plain",
                    },
                ],
            },
        }

    monkeypatch.setattr(main, "execute_publication_target", export_target)

    asyncio.run(main.execute_release_batch(7, 24))

    with main.db_conn() as conn:
        rows = conn.execute(
            "select artifact_key,artifact_type from release_artifacts where batch_id=? and artifact_type <> 'publication_plan_snapshot' order by id",
            (24,),
        ).fetchall()
    assert [(row["artifact_key"], row["artifact_type"]) for row in rows] == [
        ("m3_object_data_mql__customer-1", "m3_object_data_mql"),
        ("m3_object_data_mql__order-2", "m3_object_data_mql"),
    ]


def test_release_batch_preserves_publication_plan_and_persists_m3_summary_artifact(monkeypatch):
    from app import main

    _insert_batch(main, 25)
    plan = _publication_plan(7)
    with main.db_conn() as conn:
        _freeze_test_targets(conn, 25, [{
                    "id": 3,
                    "target_key": "m3-primary",
                    "target_type": "m3",
                    "name": "M3",
                    "endpoint": "https://m3.example.test",
                    "auth_type": "basic",
                    "auth_config": {},
                    "config": {},
                }])
    main.pin_publication_plan(25, plan)

    async def execute_target(**_kwargs):
        return {
            "objects_written": 3,
            "relations_written": 2,
            "failure_count": 0,
            "sink": {"target_key": "m3:3", "object_count": 3, "relation_count": 2},
        }

    monkeypatch.setattr(main, "execute_publication_target", execute_target)

    asyncio.run(main.execute_release_batch(7, 25))

    with main.db_conn() as conn:
        artifacts = conn.execute(
            "select artifact_type,artifact_key from release_artifacts where batch_id=? order by id",
            (25,),
        ).fetchall()
    assert artifacts[0]["artifact_type"] == "publication_plan_snapshot"
    assert {row["artifact_type"] for row in artifacts} >= {
        "publication_plan_snapshot",
        "sync_execution_summary",
    }


def test_cancelled_release_is_not_overwritten_by_inflight_execution(monkeypatch):
    from app import main

    _insert_batch(main, 21)
    plan = _publication_plan(7)
    with main.db_conn() as conn:
        _freeze_test_targets(conn, 21, [{
                    "id": 3,
                    "target_key": "m3-primary",
                    "target_type": "m3",
                    "name": "M3",
                    "endpoint": "https://m3.example.test",
                    "auth_type": "basic",
                    "auth_config": {},
                    "config": {},
                }])
    main.pin_publication_plan(21, plan)

    async def cancel_during_execution(**_kwargs):
        with main.db_conn() as conn:
            conn.execute(
                "update release_batches set status='cancelled' where id=?",
                (21,),
            )
        return {"objects_written": 1, "relations_written": 0, "failure_count": 0, "sink": {}}

    monkeypatch.setattr(main, "execute_publication_target", cancel_during_execution)

    asyncio.run(main.execute_release_batch(7, 21))

    with main.db_conn() as conn:
        row = conn.execute(
            "select status from release_batches where id=?",
            (21,),
        ).fetchone()

    assert row["status"] == "cancelled"


def test_user_cancel_then_resume_keeps_plan_receipts_and_completed_targets():
    from app import main
    from app.release_execution import ReleaseJobLeaseLost, assert_current_release_lease, release_execution_scope

    _insert_batch(main, 31)
    _insert_batch(main, 32)
    plan = _publication_plan(7)
    main.pin_publication_plan(31, plan)
    ts = main.now_iso()
    with main.db_conn() as conn:
        conn.execute("update release_batches set status='running',progress_percent=41 where id=31")
        for name, status in (("first", "completed"), ("second", "running")):
            conn.execute("""insert into release_tasks (batch_id,task_code,task_type,status,step_index,step_total,
                         progress_percent,runtime_summary,created_at,updated_at)
                         values (31,?,'data_sync',?,1,1,41,'{}',?,?)""", (name, status, ts, ts))
            conn.execute("""insert into pipeline_runs (run_id,project_id,release_batch_id,plan_id,plan_checksum)
                         values (?,7,31,?,?)""", (name, plan["plan_id"], plan["plan_checksum"]))
            for kind in ("object", "object:City"):
                conn.execute("""insert into pipeline_sink_checkpoints (run_id,target_key,record_kind,
                             processed_rows,succeeded_rows) values (?,?,?,10,10)""", (name, name, kind))
    assert main.committed_write_counts(31)["object_write_total"] == 20
    with pytest.raises(main.HTTPException) as wrong_scope:
        asyncio.run(main.cancel_release(8, 31))
    assert wrong_scope.value.status_code == 404
    with release_execution_scope(job_id=None, batch_id=31, worker_id=None):
        assert_current_release_lease(main.db_conn)
        for _ in range(2):
            assert asyncio.run(main.cancel_release(7, 31)).data["status"] == "cancelled"
        partial = main.release_write_progress({"id": 31, "status": "cancelled"},
            [{"runtime_summary": {"records": {"objects_written": 10}}}], [])
        assert partial["object_write_total"] == partial["total_written"] == 20
        with pytest.raises(ReleaseJobLeaseLost):
            assert_current_release_lease(main.db_conn)
        assert asyncio.run(main.resume_release(7, 31)).data["status"] == "queued"
        with pytest.raises(ReleaseJobLeaseLost):
            assert_current_release_lease(main.db_conn)
    with main.db_conn() as conn:
        assert [r["status"] for r in conn.execute("select status from release_tasks where batch_id=31 order by id").fetchall()] == ["completed", "queued"]
        assert conn.execute("select progress_percent from release_batches where id=31").fetchone()["progress_percent"] == 41
        assert conn.execute("select status from release_batches where id=32").fetchone()["status"] == "draft"
        assert conn.execute("select count(*) as n from release_jobs where batch_id=31 and status='queued'").fetchone()["n"] == 1
    assert main.load_publication_plan(31, {})["plan_checksum"] == plan["plan_checksum"]
    assert main.committed_write_counts(31)["object_write_total"] == 20
    # Background cleanup must not discard a recent cancellation. After expiry
    # the user still sees the receipts and is told that a new batch is required.
    asyncio.run(main.cancel_release(7, 31))
    repo = main.PipelineStageRepository(main.db_conn)
    repo.reconcile_terminal_runs(stale_failed_run_ttl_seconds=3600)
    assert repo.get_run(run_id="second")["status"] != "checkpoint_expired"
    with main.db_conn() as conn:
        conn.execute("update pipeline_runs set updated_at=now()-interval '2 hours' where release_batch_id=31")
        conn.execute("update release_batches set updated_at=now()-interval '2 hours' where id=31")
    repo.reconcile_terminal_runs(stale_failed_run_ttl_seconds=3600)
    assert repo.get_run(run_id="second")["status"] == "checkpoint_expired"
    assert main.committed_write_counts(31)["object_write_total"] == 20
    with pytest.raises(main.HTTPException) as expired:
        asyncio.run(main.resume_release(7, 31))
    assert expired.value.status_code == 409
    asyncio.run(main.delete_release(7, 31))
    assert repo.get_run(run_id="second") is None


def test_retry_release_rejects_an_active_execution_and_preserves_its_task(monkeypatch):
    from app import main

    _insert_batch(main, 22)
    now = datetime.now(timezone.utc).isoformat()
    with main.db_conn() as conn:
        conn.execute(
            "update release_batches set status='running' where id=?",
            (22,),
        )
        conn.execute(
            """
            insert into release_tasks
            (batch_id,task_code,task_type,status,step_index,step_total,progress_percent,
             runtime_summary,started_at,created_at,updated_at)
            values (22,'TASK-ACTIVE','m3_sync','running',1,3,25,'{}',?,?,?)
            """,
            (now, now, now),
        )

    with pytest.raises(main.HTTPException) as error:
        asyncio.run(main.retry_release(7, 22))

    assert error.value.status_code == 409
    with main.db_conn() as conn:
        task = conn.execute(
            "select status from release_tasks where batch_id=?",
            (22,),
        ).fetchone()
    assert task["status"] == "running"


def test_retry_release_clears_previous_artifacts_after_a_terminal_failure():
    from app import main

    _insert_batch(main, 23)
    now = datetime.now(timezone.utc).isoformat()
    with main.db_conn() as conn:
        conn.execute(
            "update release_batches set status='failed' where id=?",
            (23,),
        )
        main.create_artifact(
            conn,
            batch_id=23,
            artifact_type="mql",
            artifact_key="old-mql",
            content="old",
            metadata={"storage_path": "23/old.mql"},
        )

    result = asyncio.run(main.retry_release(7, 23))

    assert result.data["status"] == "draft"
    with main.db_conn() as conn:
        artifacts = conn.execute(
            "select id from release_artifacts where batch_id=?",
            (23,),
        ).fetchall()
    assert artifacts == []


def test_onn_sync_run_skips_following_pending_steps_after_failure():
    from app import main

    now = datetime.now(timezone.utc).isoformat()
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into onn_sync_runs
            (id,project_id,run_code,run_mode,status,progress_percent,selected_steps,
             namespace_id,target_id,summary,created_at,started_at,updated_at)
            values (31,7,'ONN-FAIL','selected','running',40,?::jsonb,1,2,'{}',?,?,?)
            """,
            (json.dumps(["ontology", "data", "jsonrule"], ensure_ascii=False), now, now, now),
        )
        for index, step_key in enumerate(["ontology", "data", "jsonrule"], start=1):
            status = "completed" if step_key == "ontology" else ("failed" if step_key == "data" else "pending")
            conn.execute(
                """
                insert into onn_sync_run_steps
                (run_id,project_id,step_key,label,status,progress_percent,step_index,
                 summary,result_payload,error_message,created_at,updated_at)
                values (31,7,?,?,?, ?, ?,?::jsonb,'{}',?,?,?)
                """,
                (
                    step_key,
                    step_key,
                    status,
                    100 if status != "pending" else 0,
                    index,
                    json.dumps({"message": "目标执行失败"} if status == "failed" else {}, ensure_ascii=False),
                    "目标执行失败" if status == "failed" else None,
                    now,
                    now,
                ),
            )

    main.skip_following_onn_sync_steps_after_failure(
        run_id=31,
        failed_step_index=2,
        message="前序步骤失败，后续步骤未执行",
    )

    public_run = main.refresh_onn_sync_run_status(31)
    assert public_run["status"] == "failed"
    assert public_run["error_message"] == "目标执行失败"

    with main.db_conn() as conn:
        rows = conn.execute(
            "select step_key,status,progress_percent,error_message,completed_at from onn_sync_run_steps where run_id=31 order by step_index",
        ).fetchall()

    assert [row["status"] for row in rows] == ["completed", "failed", "skipped"]
    assert rows[2]["progress_percent"] == 0
    assert rows[2]["completed_at"] is not None
    assert "前序步骤失败" in rows[2]["error_message"]


def test_release_job_queue_writes_transactional_outbox_events():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    _insert_batch(main, 13)
    queue = ReleaseJobQueue(main.db_conn)
    queued = queue.enqueue(project_id=7, batch_id=13, payload={})
    queue.append_event(project_id=7, batch_id=13, event_type="release.queued", payload={"job_id": queued["id"]})
    queue.append_event(project_id=7, batch_id=13, event_type="release.started", payload={})

    with main.db_conn() as conn:
        rows = conn.execute(
            "select event_type,sequence_no,payload from sync_event_outbox where release_batch_id=? order by sequence_no",
            (13,),
        ).fetchall()
    assert [row["event_type"] for row in rows] == ["release.queued", "release.started"]
    assert [row["sequence_no"] for row in rows] == [1, 2]


def test_release_job_queue_serializes_outbox_sequence_numbers_per_batch():
    from app import main
    from app.release_job_queue import ReleaseJobQueue

    _insert_batch(main, 25)
    queue = ReleaseJobQueue(main.db_conn)

    def append(index: int):
        return queue.append_event(
            project_id=7,
            batch_id=25,
            event_type=f"release.test.{index}",
            payload={"index": index},
        )

    with ThreadPoolExecutor(max_workers=8) as executor:
        events = list(executor.map(append, range(32)))

    assert len({event["sequence_no"] for event in events}) == 32
    with main.db_conn() as conn:
        rows = conn.execute(
            "select sequence_no from sync_event_outbox where release_batch_id=? order by sequence_no",
            (25,),
        ).fetchall()
    assert [row["sequence_no"] for row in rows] == list(range(1, 33))


def test_release_execution_resumes_only_targets_without_a_completed_result(monkeypatch):
    from app import main

    _insert_batch(main, 27)
    plan = _publication_plan(7)
    targets = [
        {
            "id": 101,
            "target_key": "m3-primary",
            "target_type": "m3",
            "name": "M3 primary",
            "endpoint": "https://m3.example.test",
            "auth_type": "basic",
            "auth_config": {},
            "config": {},
        },
        {
            "id": 102,
            "target_key": "m3-secondary",
            "target_type": "m3",
            "name": "M3 secondary",
            "endpoint": "https://m3-2.example.test",
            "auth_type": "basic",
            "auth_config": {},
            "config": {},
        },
    ]
    with main.db_conn() as conn:
        _freeze_test_targets(conn, 27, targets, running=True)
        # A confirmed target no longer participates in writes on a resumed batch.
        conn.execute("update publish_targets set endpoint=? where project_id=7 and id=101", ("https://changed.example.test",))
        now = datetime.now(timezone.utc).isoformat()
        task_cursor = conn.execute(
            """
            insert into release_tasks
            (batch_id,target_id,task_code,task_type,status,step_index,step_total,
             progress_percent,runtime_summary,started_at,completed_at,created_at,updated_at)
            values (?,?,?,'m3_sync','completed',3,3,100,?::jsonb,?,?,?,?)
            """,
            (
                27,
                101,
                "TASK-COMPLETED",
                json.dumps(
                    {
                        "stage": "complete",
                        "records": {
                                "run_id": "release-27-m3:101",
                            "objects_written": 4,
                            "relations_written": 2,
                            "failure_count": 0,
                        },
                        "artifacts": [],
                    },
                    ensure_ascii=False,
                ),
                now,
                now,
                now,
                now,
            ),
        )
        completed_task_id = task_cursor.lastrowid
        conn.execute(
            """
            insert into release_results
            (batch_id,task_id,target_id,success,summary,warning_summary,error_summary,
             verification_summary,result_uri,created_at)
            values (?,?,?,1,?::jsonb,'[]'::jsonb,'{}'::jsonb,'{}'::jsonb,null,?)
            """,
            (
                27,
                completed_task_id,
                101,
                json.dumps(
                    {
                        "message": "发布管道执行完成",
                        "records": {
                            "run_id": "release-27-m3:101",
                            "objects_written": 4,
                            "relations_written": 2,
                            "failure_count": 0,
                        },
                    },
                    ensure_ascii=False,
                ),
                now,
            ),
        )
        conn.execute(
            """
            insert into pipeline_runs
            (run_id,project_id,release_batch_id,plan_id,plan_checksum,status)
            values ('release-27-m3:101',7,27,?,?, 'completed')
            """,
            (plan["plan_id"], plan["plan_checksum"]),
        )
    main.pin_publication_plan(27, plan)

    called: list[int] = []

    async def execute_target(**kwargs):
        called.append(int(kwargs["target"]["id"]))
        return {
                "run_id": f"release-27-{kwargs['target']['target_key']}",
            "objects_written": 1,
            "relations_written": 0,
            "failure_count": 0,
            "sink": {},
        }

    monkeypatch.setattr(main, "execute_publication_target", execute_target)

    asyncio.run(main.execute_release_batch(7, 27))

    assert called == [102]
    with main.db_conn() as conn:
        rows = conn.execute(
            "select target_id,status from release_tasks where batch_id=? order by target_id",
            (27,),
        ).fetchall()
        result_count = conn.execute(
            "select count(*) as count from release_results where batch_id=?",
            (27,),
        ).fetchone()["count"]
    assert [(row["target_id"], row["status"]) for row in rows] == [
        (101, "completed"),
        (102, "completed"),
    ]
    assert result_count == 2


def test_release_execution_rebuilds_a_target_when_pipeline_completed_before_task_persist(monkeypatch):
    from app import main

    _insert_batch(main, 28)
    plan = _publication_plan(7)
    target = {
        "id": 103,
        "target_key": "m3-primary",
        "target_type": "m3",
        "name": "M3 primary",
        "endpoint": "https://m3.example.test",
        "auth_type": "basic",
        "auth_config": {},
        "config": {},
    }
    with main.db_conn() as conn:
        _freeze_test_targets(conn, 28, [target], running=True)
        now = datetime.now(timezone.utc).isoformat()
        task_cursor = conn.execute(
            """
            insert into release_tasks
            (batch_id,target_id,task_code,task_type,status,step_index,step_total,
             progress_percent,runtime_summary,started_at,created_at,updated_at)
            values (?,?,?,'m3_sync','cancelled',3,3,100,'{}',?,?,?)
            """,
            (28, 103, "TASK-RESTART", now, now, now),
        )
        conn.execute(
            """
            insert into pipeline_runs
            (run_id,project_id,release_batch_id,plan_id,plan_checksum,status)
            values ('release-28-m3:103',7,28,?,?, 'completed')
            """,
            (plan["plan_id"], plan["plan_checksum"]),
        )
    main.pin_publication_plan(28, plan)

    async def execute_target(**kwargs):
        with main.db_conn() as conn:
            pipeline_run = conn.execute(
                "select status from pipeline_runs where run_id=?",
                ("release-28-m3:103",),
            ).fetchone()
        if pipeline_run is not None:
            raise AssertionError("未持久化的 completed pipeline run 必须先被重建")
        return {
            "run_id": "release-28-m3:103",
            "objects_written": 1,
            "relations_written": 0,
            "failure_count": 0,
            "sink": {},
        }

    monkeypatch.setattr(main, "execute_publication_target", execute_target)

    asyncio.run(main.execute_release_batch(7, 28))

    with main.db_conn() as conn:
        batch = conn.execute(
            "select status from release_batches where id=?",
            (28,),
        ).fetchone()
        task = conn.execute(
            "select status from release_tasks where batch_id=?",
            (28,),
        ).fetchone()
    assert batch["status"] == "completed"
    assert task["status"] == "completed"


def test_release_uses_the_first_pinned_publication_plan():
    from app import main
    from app.publication.contracts import recompute_publication_plan_checksum

    _insert_batch(main, 14)
    pinned = {
        "contract": "data-sync-plan/v1",
        "project_id": 7,
        "release_scope": {"scope_type": "full"},
        "ontology": {"publish_namespace": "first", "classes": []},
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "sources": [],
        "quality_policy": {},
    }
    recompute_publication_plan_checksum(pinned)

    main.pin_publication_plan(14, pinned)
    selected = main.load_publication_plan(14)

    assert selected["plan_id"] == pinned["plan_id"]
    assert selected["ontology"]["publish_namespace"] == "first"


def test_proxied_execution_cannot_replace_a_pinned_publication_plan():
    from app import main
    from app.publication.contracts import recompute_publication_plan_checksum
    from fastapi import HTTPException

    _insert_batch(main, 16)
    first = _publication_plan(7)
    main.pin_publication_plan(16, first)

    refreshed = _publication_plan(7)
    refreshed["ontology"]["publish_namespace"] = "refreshed"
    recompute_publication_plan_checksum(refreshed)

    with pytest.raises(HTTPException) as exc_info:
        main.pin_publication_plan(16, refreshed, replace_existing=True)

    assert exc_info.value.detail["code"] == "publication_plan_already_pinned"
    assert main.load_publication_plan(16)["ontology"]["publish_namespace"] == "quality_test"
    with main.db_conn() as conn:
        row = conn.execute(
            "select plan_id,plan_checksum from release_batches where id=?",
            (16,),
        ).fetchone()
    assert row["plan_id"] == first["plan_id"]
    assert row["plan_checksum"] == first["plan_checksum"]

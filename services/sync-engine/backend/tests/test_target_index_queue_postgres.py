"""在独立 PostgreSQL 测试数据库验证索引队列的迁移、并发与所有权。"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from uuid import uuid4

import pytest

from app.database import PostgresRuntime
from app.target_index_queue import TargetIndexQueue


@pytest.fixture
def runtime():
    url = os.getenv("TEST_DATA_SYNC_DATABASE_URL")
    if not url:
        pytest.skip("需要显式 TEST_DATA_SYNC_DATABASE_URL（独立测试数据库）")
    db = PostgresRuntime(url, schema=f"target_index_test_{uuid4().hex[:12]}")
    try:
        db.initialize()
        yield db
    finally:
        db.reset_schema()
        db.close()


def enqueue(queue, name, *, order=1, project_id=1, target="postgresql", max_attempts=3):
    return queue.enqueue(
        project_id=project_id, target=target, source_run_id=name,
        source_run_created_at=f"2026-11-25T12:00:{order:02d}+08:00",
        payload={"plan": name}, max_attempts=max_attempts,
    )


def test_new_generation_supersedes_and_fences_running_worker(runtime):
    queue = TargetIndexQueue(runtime.connection)
    with runtime.connection() as conn:
        conn.execute("""insert into pipeline_runs
            (run_id,project_id,plan_id,plan_checksum,created_at)
            values ('first',1,'plan','checksum','2026-11-25T04:00:01Z')""")
    first = queue.enqueue(project_id=1, target="postgresql", source_run_id="first", payload={"plan": "first"})
    assert first["generation"] == 1
    running = queue.claim()
    assert running["payload"] == {"plan": "first"}
    assert queue.is_current(running)
    assert queue.renew(running)
    assert enqueue(queue, "newer", order=3)["generation"] == 2
    assert enqueue(queue, "late-older", order=2) is None
    assert enqueue(queue, "newer", order=3) is None
    assert not queue.complete(running, {"stale": True})
    assert not queue.renew(running)
    assert not queue.fail(running, "stale", retry_seconds=0)
    assert not queue.is_current(running)
    next_job = TargetIndexQueue(runtime.connection).claim()
    assert next_job["source_run_id"] == "newer"
    assert queue.complete(next_job, {"created": 2})
    status = queue.get_status(1, "postgresql")
    assert status["status"] == "completed"
    assert status["result"] == {"created": 2}
    assert queue.get_status(2, "postgresql") is None
    assert queue.claim() is None


def test_skip_locked_retry_and_expired_lease_exhaustion(runtime):
    queue = TargetIndexQueue(runtime.connection)
    enqueue(queue, "locked", project_id=1)
    enqueue(queue, "unlocked", project_id=2, max_attempts=3)
    with runtime.connection() as conn, ThreadPoolExecutor(max_workers=1) as executor:
        conn.execute("select 1 from target_index_jobs where project_id=1 for update")
        job = executor.submit(queue.claim).result(timeout=5)
        assert job["project_id"] == 2
    assert queue.fail(job, "transient", retry_seconds=1000)
    assert queue.get_status(2, "postgresql")["status"] == "retry"
    other = queue.claim()
    assert other["project_id"] == 1
    assert queue.complete(other)
    assert queue.claim() is None
    with runtime.connection() as conn:
        conn.execute("update target_index_jobs set available_at=now() where project_id=2")
    job = queue.claim()
    assert job["attempt_count"] == 2
    with runtime.connection() as conn:
        conn.execute("update target_index_jobs set lease_until=now()-interval '1 second' where project_id=2")
    reclaimed = queue.claim()
    assert reclaimed["attempt_count"] == 3
    assert reclaimed["lease_token"] != job["lease_token"]
    assert not queue.complete(job)
    with runtime.connection() as conn:
        conn.execute("update target_index_jobs set lease_until=now()-interval '1 second' where project_id=2")
    assert queue.claim() is None
    assert queue.get_status(2, "postgresql")["status"] == "failed"
    assert not queue.retry_failed(1, "postgresql")
    assert queue.retry_failed(2, "postgresql")
    assert queue.claim()["attempt_count"] == 1


def test_physical_scope_mutex_and_durable_manifest(runtime):
    queue = TargetIndexQueue(runtime.connection)
    enqueue(queue, "project-one")
    enqueue(queue, "project-two", project_id=2, target="postgres-alias")
    first, second = queue.claim(), queue.claim()
    jobs = {job["project_id"]: job for job in (first, second)}
    first, second = jobs[1], jobs[2]
    scope = "postgresql:physical_database:schema"
    definition = {"table": "animals", "columns": ["name"]}
    with queue.scope_lock(scope) as locked:
        assert locked
        with queue.scope_lock(scope) as other_locked, queue.scope_lock(scope + "2") as independent:
            assert not other_locked
            assert independent
        assert not queue.record_ownership(first, scope, "idx_animals", definition, proven=True)
        assert queue.record_ownership(first, scope, "idx_animals", definition)
        fresh = TargetIndexQueue(runtime.connection)
        saw = fresh.get_manifest(1, "postgresql", scope)["idx_animals"]
        assert saw == {"state": "intent", "definition": definition}
        assert fresh.get_manifest(2, "postgres-alias", scope) == {}
        assert not queue.record_ownership(second, scope, "idx_animals", definition)
        assert not queue.record_ownership(first, scope, "idx_animals", {"table": "different"}, proven=True)
        assert queue.record_ownership(first, scope, "idx_animals", definition, proven=True)
        assert fresh.get_manifest(1, "postgresql", scope)["idx_animals"]["state"] == "owned"
        assert not queue.remove_ownership(second, scope, "idx_animals", definition)
        assert queue.remove_ownership(first, scope, "idx_animals", definition)
        assert queue.record_ownership(second, scope, "idx_animals", definition)
    with queue.scope_lock(scope) as locked:
        assert locked


def test_discovery_recovers_late_commits_and_rejects_older_runs(runtime):
    with runtime.connection() as conn:
        conn.execute("""insert into release_batches
            (id,project_id,batch_code,name,source_type,scope_type,status,created_at,updated_at)
            values (1,1,'batch','test','manual','project','completed','now','now')""")
        conn.execute("""insert into release_tasks
            (id,batch_id,target_id,task_code,task_type,status,created_at,updated_at)
            values (1,1,50,'task','publication','completed','now','now')""")
        conn.execute("""insert into pipeline_runs
            (run_id,project_id,plan_id,plan_checksum,created_at) values
            ('older',1,'plan','checksum','2026-11-25T04:00:01Z'),
            ('newer',1,'plan','checksum','2026-11-25T04:00:02Z')""")
        # 历史文本列可能包含非 JSON，迁移与发现均须能跳过。
        conn.execute("""insert into release_results (id,batch_id,task_id,success,summary,created_at)
            values (20,1,1,1,?,'now'), (19,1,1,1,?,'now')""", (
                'legacy text "index_maintenance_intent"',
                json.dumps({"index_maintenance_intent": "legacy\x00text"}),
            ))

    def add_result(conn, result_id, run_id, success=1):
        summary = json.dumps({"records": {"run_id": run_id, "sink": {"index_maintenance_intent": {
            "target": "50", "enabled": False, "indexes": [], "password": "stripped",
        }}}})
        conn.execute("""insert into release_results (id,batch_id,task_id,success,summary,created_at)
            values (?,1,1,?,?,'now')""", (result_id, success, summary))

    queue = TargetIndexQueue(runtime.connection)
    with runtime.connection() as slow:
        add_result(slow, 21, "older")
        with runtime.connection() as fast:
            add_result(fast, 22, "newer")
            add_result(fast, 23, "newer", success=0)
        assert queue.discover() == 1
    assert TargetIndexQueue(runtime.connection).discover() == 1
    assert queue.discover() == 0
    job = queue.claim()
    assert job["source_run_id"] == "newer"
    assert job["generation"] == 1
    assert job["payload"] == {"target": "50", "enabled": False, "indexes": []}
    with runtime.connection() as conn:
        rows = conn.execute("select result_id from target_index_discovery order by result_id").fetchall()
        assert [row["result_id"] for row in rows] == [21, 22]


def test_scope_busy_defers_without_spending_retry_budget(runtime):
    """同库排队不是失败：重试次数必须原样保留。"""
    queue = TargetIndexQueue(runtime.connection)
    with runtime.connection() as conn:
        conn.execute("""insert into pipeline_runs
            (run_id,project_id,plan_id,plan_checksum,created_at) values ('r1',1,'plan','sum','2026-11-25T04:00:01Z')""")
    queue.enqueue(project_id=1, target="1", source_run_id="r1", payload={"plan": "p"})
    job = queue.claim()
    assert job["attempt_count"] == 1
    assert queue.defer(job, 0, "index_scope_busy")
    status = queue.get_status(1, "1")
    assert status["status"] == "pending"
    assert status["attempt_count"] == 0
    assert status["last_error"] == "index_scope_busy"
    # 反复排队不能把任务推进 failed
    for _ in range(5):
        again = queue.claim()
        assert again is not None
        assert queue.defer(again, 0, "index_scope_busy")
    assert queue.get_status(1, "1")["status"] == "pending"

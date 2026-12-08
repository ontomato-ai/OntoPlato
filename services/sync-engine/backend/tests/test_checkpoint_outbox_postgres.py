"""显式测试库上的真实SQL/CAS/迁移验证；不连接业务库。"""
import asyncio
import json
import os
from uuid import uuid4

import pytest

from app import api_source_checkpoint as callback
from app.checkpoint_outbox import CheckpointOutbox, process_one
from app.checkpoint_outbox_migration import STATEMENTS
from app.database import PostgresRuntime


@pytest.fixture
def runtime():
    url = os.getenv("TEST_DATA_SYNC_DATABASE_URL")
    if not url:
        pytest.skip("需要显式 TEST_DATA_SYNC_DATABASE_URL（独立测试数据库）")
    db = PostgresRuntime(url, schema=f"checkpoint_test_{uuid4().hex[:12]}")
    try:
        db.initialize()
        # lead 注册迁移前也可单独验证新表SQL。
        with db.connection() as conn:
            exists = conn.execute("select to_regclass('api_checkpoint_outbox') as name").fetchone()
            if not exists["name"]:
                for statement in STATEMENTS:
                    conn.execute(statement)
            conn.execute("""insert into release_batches
                (id,project_id,batch_code,name,source_type,scope_type,status,created_at,updated_at)
                values (2,1,'callback-test','test','api','project','running','now','now')""")
            record = {"source_checkpoints": [{"scan_id": "binding-4", "scan_digest": "digest", "candidate_cursor": {"record_id": "9"}}]}
            conn.execute("""insert into release_tasks
                (id,batch_id,task_code,task_type,status,runtime_summary,created_at,updated_at)
                values (10,2,'target-test','publication','completed',?,'now','now')""", (json.dumps({"records": record}),))
            conn.execute("""insert into release_artifacts
                (batch_id,artifact_type,artifact_key,artifact_version,content,created_at)
                values (2,'publication_plan_snapshot','plan','1',?,'now')""", (json.dumps({"plan_checksum": "checksum"}),))
        yield db
    finally:
        db.reset_schema()
        db.close()


def test_postgres_prepare_restart_and_fenced_claim(runtime, monkeypatch):
    calls = []
    async def post(payload):
        calls.append(payload)
        if len(calls) == 1:
            raise RuntimeError("HTTP response lost")
        return {"idempotent_replay": True, "committed_version": 1}
    monkeypatch.setattr(callback, "post_checkpoint_payload", post)
    targets = [{"task_id": 10, "status": "completed", "result": {"source_checkpoints": [{
        "scan_id": "binding-4", "scan_digest": "digest", "candidate_cursor": {"record_id": "9"},
    }]}}]
    result = asyncio.run(callback.commit_release_checkpoint(
        project_id=1, release_batch_id=2, target_results=targets,
        dispatch_contract={"dispatch_key": "d", "policy_id": 3, "resource_binding_id": 4},
        plan_checksum="checksum", connection_factory=runtime.connection))
    assert result["checkpoint_status"] == "needs_retry"
    with runtime.connection() as conn:
        assert conn.execute("select status from release_batches where id=2").fetchone()["status"] == "needs_retry"
        conn.execute("update api_checkpoint_outbox set available_at=now()")
    queue = CheckpointOutbox(runtime.connection)
    old = queue.claim()
    assert old and queue.claim() is None
    with runtime.connection() as conn:
        conn.execute("update api_checkpoint_outbox set lease_until=now()-interval '1 second'")
    new = CheckpointOutbox(runtime.connection).claim()
    assert new and new["lease_token"] != old["lease_token"]
    assert not queue.finish(old, receipt={})
    asyncio.run(queue.deliver(new))
    assert calls[0] == calls[1]
    with runtime.connection() as conn:
        assert conn.execute("select status from release_batches where id=2").fetchone()["status"] == "completed"
    with runtime.connection() as conn:
        conn.execute("update api_checkpoint_outbox set available_at=now()")
    assert asyncio.run(process_one(runtime.connection))
    assert not asyncio.run(process_one(runtime.connection))

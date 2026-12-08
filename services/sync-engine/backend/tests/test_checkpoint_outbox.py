"""持久 callback 生命周期：内存替身仅模拟SQL事务，生产仅PostgresRuntime。"""
import asyncio
import copy
import json
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest

from app import api_source_checkpoint as callback
from app.checkpoint_outbox import CheckpointOutbox, process_one, recover_batch


class Rows:
    def __init__(self, rows=(), changed=0):
        self.rows = rows
        self.rowcount = changed
    def fetchone(self):
        return self.rows[0] if self.rows else None
    def fetchall(self):
        return self.rows


class Store:
    def __init__(self):
        self.intent = None
        self.tasks = [{"id": 10, "status": "completed", "runtime_summary": {"records": results()[0]["result"]}}]
        self.batch = "needs_retry"
        self.checksum = "checksum-a"
        self.ready = True
        self.acks = []
        self.fail_ack = False
        self.scope_config = {"source_data_batch_id": 7}
    @contextmanager
    def connection(self):
        old = copy.deepcopy(self.intent)
        old_acks = copy.deepcopy(self.acks)
        try:
            yield self
        except Exception:
            self.intent = old
            self.acks = old_acks
            raise
    def execute(self, statement, params=()):
        sql = " ".join(statement.split())
        if sql.startswith("select * from release_batches"):
            return Rows([{"id": 2, "project_id": 1, "status": self.batch,
                          "scope_type": "incremental", "scope_config": json.dumps(self.scope_config)}])
        if sql.startswith("select status,attempt_count,last_error,receipt,payload_hash,updated_at"):
            return Rows([copy.deepcopy(self.intent)] if self.intent else [])
        if sql.startswith("select batch_id from api_checkpoint_outbox"):
            eligible = self.intent and self.intent["status"] == "confirmed" and not json.loads(self.intent["receipt"] or "{}").get("ack_enqueued")
            return Rows([{"batch_id": 2}] if eligible else [])
        if sql.startswith("select id from sync_event_outbox"):
            return Rows([{"id": 1}] if self.acks else [])
        if sql.startswith("insert into sync_event_outbox"):
            if self.fail_ack:
                raise RuntimeError("ack storage unavailable")
            self.acks.append(json.loads(params[2]))
            return Rows(changed=1)
        if sql.startswith("update api_checkpoint_outbox set receipt"):
            self.intent["receipt"] = params[0]
            return Rows(changed=1)
        if sql.startswith("update api_checkpoint_outbox set available_at"):
            return Rows(changed=1)
        if sql.startswith("insert into api_checkpoint_outbox"):
            if not self.intent:
                self.intent = dict(zip(("intent_key", "project_id", "batch_id", "payload", "payload_hash", "target_evidence"), params))
                self.intent.update(status="pending", receipt=None, lease_token=None)
            return Rows()
        if sql.startswith("select * from api_checkpoint_outbox"):
            if "skip locked" in sql and (not self.intent or not self.ready or self.intent["lease_token"] or self.intent["status"] == "confirmed"):
                return Rows()
            return Rows([copy.deepcopy(self.intent)] if self.intent else [])
        if sql.startswith("select id,status,runtime_summary from release_tasks"):
            return Rows(self.tasks)
        if sql.startswith("update api_checkpoint_outbox set lease_token"):
            self.intent["lease_token"] = params[0]
            return Rows(changed=1)
        if sql.startswith("select content from release_artifacts"):
            return Rows([{"content": json.dumps({"plan_checksum": self.checksum})}])
        if sql.startswith("select status from release_batches"):
            return Rows([{"status": self.batch}])
        if sql.startswith("update api_checkpoint_outbox"):
            status, receipt, error, key, token = params
            if self.intent["lease_token"] != token:
                return Rows()
            self.intent.update(status=status, receipt=receipt, last_error=error, lease_token=None)
            return Rows(changed=1)
        if sql.startswith("update release_batches set status='needs_retry'"):
            if self.batch in ("running", "needs_retry"):
                self.batch = "needs_retry"
                return Rows(changed=1)
            return Rows()
        if sql.startswith("update release_batches"):
            if self.intent["status"] == "confirmed" and self.batch == "needs_retry" and all(t["status"] == "completed" for t in self.tasks):
                self.batch = "completed"
            return Rows()
        raise AssertionError(sql)


def results():
    return [{"task_id": 10, "status": "completed", "result": {"source_checkpoints": [{
        "scan_id": "binding-4", "candidate_cursor": {"record_id": "r9"}, "scan_digest": "digest-a",
    }]}}]


def run_commit(store, **kwargs):
    return asyncio.run(callback.commit_release_checkpoint(
        project_id=1, release_batch_id=2, target_results=kwargs.pop("target_results", results()),
        dispatch_contract={"dispatch_key": "dispatch-a", "policy_id": 3, "resource_binding_id": 4},
        plan_checksum=kwargs.pop("plan_checksum", "checksum-a"), connection_factory=store.connection, **kwargs))


def test_lost_http_response_restart_replays_frozen_payload_and_confirms(monkeypatch):
    store = Store()
    payloads = []
    async def post(payload):
        payloads.append(copy.deepcopy(payload))
        if len(payloads) == 1:
            raise httpx.ReadError("response lost after main commit")
        return {"idempotent_replay": True, "committed_version": 1}
    monkeypatch.setattr(callback, "post_checkpoint_payload", post)
    assert run_commit(store)["checkpoint_status"] == "needs_retry"
    assert store.batch == "needs_retry"
    # 全新queue实例模拟重启，只从持久intent发送，无读取器参与。
    assert asyncio.run(process_one(store.connection, "restarted-worker"))
    assert payloads[0] == payloads[1]
    assert payloads[1]["source_checkpoints"][0]["scan_digest"] == "digest-a"
    assert store.intent["status"] == "confirmed"
    assert store.batch == "completed"
    assert run_commit(store)["idempotent_replay"] is True
    assert len(payloads) == 2


def test_duplicate_concurrent_claim_and_stale_cas(monkeypatch):
    store = Store()
    async def fail(payload):
        raise httpx.ReadTimeout("unknown")
    monkeypatch.setattr(callback, "post_checkpoint_payload", fail)
    run_commit(store)
    queue = CheckpointOutbox(store.connection)
    first = queue.claim()
    assert queue.claim() is None
    store.intent["lease_token"] = "new-owner"
    assert not queue.finish(first, receipt={"committed_version": 1})
    assert store.batch == "needs_retry"


def test_checksum_change_cannot_replace_intent_or_send(monkeypatch):
    store = Store()
    async def fail(payload):
        raise httpx.ReadTimeout("unknown")
    monkeypatch.setattr(callback, "post_checkpoint_payload", fail)
    run_commit(store)
    original = store.intent["payload"]
    with pytest.raises(ValueError, match="immutable"):
        run_commit(store, plan_checksum="checksum-b")
    assert store.intent["payload"] == original
    store.checksum = "checksum-b"
    assert asyncio.run(process_one(store.connection))
    assert "checksum changed" in store.intent["last_error"]
    assert store.intent["status"] == "needs_retry"


@pytest.mark.parametrize("mode", ["missing", "failed", "cancelled"])
def test_missing_candidate_or_unsuccessful_target_creates_no_intent(mode):
    store = Store()
    targets = results()
    if mode == "missing":
        targets[0]["result"]["source_checkpoints"] = []
    else:
        targets.append({"task_id": 11, "status": mode, "result": {}})
    with pytest.raises(ValueError):
        run_commit(store, target_results=targets)
    assert store.intent is None


def test_durable_target_failure_never_recovers_batch(monkeypatch):
    store = Store()
    async def fail(payload):
        raise httpx.ReadTimeout("unknown")
    monkeypatch.setattr(callback, "post_checkpoint_payload", fail)
    run_commit(store)
    store.tasks[0]["status"] = "failed"
    store.batch = "failed"
    assert asyncio.run(process_one(store.connection))
    assert store.intent["status"] == "needs_retry"
    assert store.batch == "failed"


def test_prepare_rejects_unassociated_durable_result_without_intent():
    store = Store()
    store.tasks[0]["runtime_summary"] = {"records": {"source_checkpoints": []}}
    with pytest.raises(ValueError, match="association"):
        run_commit(store)
    assert store.intent is None


def test_prepared_intent_crash_recovers_without_reexecuting_targets(monkeypatch):
    store = Store()
    original_claim = CheckpointOutbox.claim
    monkeypatch.setattr(CheckpointOutbox, "claim", lambda *args: None)
    assert run_commit(store)["checkpoint_status"] == "pending"
    assert store.intent["status"] == "pending"
    assert store.batch == "needs_retry"
    monkeypatch.setattr(CheckpointOutbox, "claim", original_claim)
    async def post(payload):
        return {"committed_version": 1}
    monkeypatch.setattr(callback, "post_checkpoint_payload", post)
    assert asyncio.run(process_one(store.connection))
    assert store.batch == "completed"


def test_confirmed_ack_failure_is_retried_without_reposting_checkpoint(monkeypatch):
    store = Store()
    calls = []
    async def post(payload):
        calls.append(payload)
        return {"committed_version": 1}
    monkeypatch.setattr(callback, "post_checkpoint_payload", post)
    assert run_commit(store)["checkpoint_status"] == "confirmed"
    store.fail_ack = True
    assert asyncio.run(recover_batch(store.connection, 2))
    assert store.intent["status"] == "confirmed" and store.batch == "completed"
    assert not json.loads(store.intent["receipt"]).get("ack_enqueued")
    assert store.acks == []
    store.fail_ack = False
    assert asyncio.run(process_one(store.connection, "restarted"))
    assert len(store.acks) == 1 and len(calls) == 1
    assert store.acks[0]["status"] == "completed"
    assert json.loads(store.intent["receipt"])["ack_enqueued"] is True
    assert not asyncio.run(process_one(store.connection))
    assert asyncio.run(recover_batch(store.connection, 2))
    assert len(store.acks) == 1


def test_confirmed_ack_reuses_existing_outbox_event(monkeypatch):
    store = Store()
    async def post(payload):
        return {"committed_version": 1}
    monkeypatch.setattr(callback, "post_checkpoint_payload", post)
    run_commit(store)
    store.acks.append({"release_batch_id": 2, "status": "completed"})
    assert asyncio.run(recover_batch(store.connection, 2))
    assert len(store.acks) == 1
    assert json.loads(store.intent["receipt"])["ack_enqueued"] is True


def test_pending_recovery_never_enqueues_failed_or_completed_ack(monkeypatch):
    store = Store()
    async def post(payload):
        raise httpx.ReadTimeout("unknown commit")
    monkeypatch.setattr(callback, "post_checkpoint_payload", post)
    run_commit(store)
    assert asyncio.run(recover_batch(store.connection, 2))
    assert store.intent["status"] == "needs_retry"
    assert store.acks == [] and store.batch == "needs_retry"


def test_confirmed_without_source_change_scope_marks_notification_done(monkeypatch):
    store = Store()
    store.scope_config = {}
    async def post(payload):
        return {"committed_version": 1}
    monkeypatch.setattr(callback, "post_checkpoint_payload", post)
    run_commit(store)
    assert asyncio.run(process_one(store.connection))
    assert store.acks == []
    assert json.loads(store.intent["receipt"])["ack_enqueued"]
    assert not asyncio.run(process_one(store.connection))


def test_http_already_committed_success_is_receipt(monkeypatch):
    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, *args, **kwargs):
            return httpx.Response(200, json={"success": True, "data": {"idempotent_replay": True, "committed_version": 1}})
    monkeypatch.setattr(callback.httpx, "AsyncClient", Client)
    monkeypatch.setattr(callback.settings, "MAIN_BACKEND_API_BASE", "http://main/api/v1")
    monkeypatch.setattr(callback.settings, "DATA_SYNC_INTERNAL_TOKEN", "test")
    assert asyncio.run(callback.post_checkpoint_payload({}))["idempotent_replay"]

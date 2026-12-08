"""Regression coverage for release ownership, recovery and partial-write facts."""
import asyncio
from contextlib import contextmanager, suppress

import httpx
import pytest

from app.release_execution import (
    ReleaseJobLeaseLost,
    batch_failure_can_retry,
    failure_is_retryable,
    release_execution_scope,
    release_failure_facts,
)


def test_wrapped_connection_failure_is_retryable_but_contract_error_is_not():
    original = httpx.ConnectError("refused")
    wrapped = RuntimeError("relation reader failed")
    wrapped.__cause__ = original
    assert failure_is_retryable(wrapped)
    assert not failure_is_retryable(ValueError("invalid connection field"))
    assert not failure_is_retryable(httpx.UnsupportedProtocol("invalid URL scheme"))
    assert not failure_is_retryable(httpx.LocalProtocolError("invalid header"))
    wrapped.retryable = False
    assert not failure_is_retryable(wrapped)


def _failed(*, retryable=True, committed=False, unknown=False):
    return {"status": "failed", "result": {"failure": {
        "retryable": retryable,
        "partial_commit": committed,
        "write_outcome": "commit_unknown" if unknown else "partially_committed" if committed else "not_started",
    }}}


def test_retry_policy_respects_partial_commit_and_review_decisions():
    assert batch_failure_can_retry([_failed()], partial_failure="pause_and_review")
    assert not batch_failure_can_retry([_failed(committed=True)], partial_failure="pause_and_review")
    assert not batch_failure_can_retry([_failed(unknown=True)], partial_failure="pause_and_review")
    assert not batch_failure_can_retry([{"status": "completed", "result": {}}, _failed()], partial_failure="pause_and_review")
    assert batch_failure_can_retry([_failed(committed=True)], partial_failure="retry")
    assert not batch_failure_can_retry([_failed(retryable=False)], partial_failure="retry")


def test_failure_progress_retains_committed_counts_and_unknown_outcome():
    from app.main import merge_release_failure_progress

    error = httpx.ReadError("lost commit acknowledgement")
    error.pipeline_result = {"objects_written": 12, "relations_written": 2, "partial_commit": True}
    error.target_write_progress = {"objects_written": 13, "relations_written": 2, "commit_unknown": True}
    result = merge_release_failure_progress({"objects_written": 0, "failure_count": 0}, error)
    assert result["objects_written"] == 13
    assert result["relations_written"] == 2
    assert result["failure_count"] == 0
    assert result["counts_scope"] == "acknowledged_lower_bound"
    assert release_failure_facts(error, stage="write_objects", progress=result) == {
        "domain": "target", "exception_type": "ReadError", "retryable": True,
        "partial_commit": True, "write_outcome": "commit_unknown",
    }


def test_sql_write_acknowledgements_are_not_reported_as_data_verification():
    from app.main import merge_sink_relation_readback

    verification = {"verified": True, "mode": "publication_pipeline"}
    merge_sink_relation_readback(verification, {
        "verified": False, "write_completed": True,
        "verification_scope": "write_acknowledgements",
    })
    assert verification["verified"] is False
    assert verification["write_completed"] is True
    assert verification["verification_scope"] == "write_acknowledgements"


class _LeaseConnection:
    def __init__(self):
        self.valid = True
        self.parameters = []

    def execute(self, sql, params):
        self.parameters.append(params)
        return self

    def fetchone(self):
        return {"id": 1} if self.valid else None


@pytest.mark.asyncio
async def test_standard_release_lease_fences_each_target_batch_and_relation_delete():
    from app.targets.lease_guard import LeaseGuardedSink

    class Sink:
        object_count = 0
        relation_count = 0
        def __init__(self):
            self.calls = []
        async def write_objects(self, rows):
            self.calls.append("write")
            self.object_count += len(rows)
        async def delete_relations(self, rows):
            self.calls.append("delete_relation")

    connection = _LeaseConnection()
    @contextmanager
    def factory():
        yield connection

    sink = Sink()
    guarded = LeaseGuardedSink(sink, factory)
    with release_execution_scope(job_id=7, batch_id=9, worker_id="worker-current"):
        await guarded.write_objects([{"id": "a"}])
        connection.valid = False
        with pytest.raises(ReleaseJobLeaseLost):
            await guarded.write_objects([{"id": "b"}])
        with pytest.raises(ReleaseJobLeaseLost):
            await guarded.delete_relations([{"id": "edge"}])
    assert sink.calls == ["write"]
    assert all(params == (7, 9, "worker-current") for params in connection.parameters)


@pytest.mark.asyncio
async def test_m3_inner_requests_stop_on_lease_loss_and_keep_acknowledged_window_rows():
    from app.targets.lease_guard import LeaseGuardedSink
    from app.targets.m3.sink import M3Sink

    connection = _LeaseConnection()
    @contextmanager
    def factory():
        yield connection

    class Transport:
        def __init__(self): self.calls = []
        async def execute(self, statement):
            self.calls.append(statement)
            connection.valid = False

    sink = M3Sink({"id": 1}, concurrency=2, batch_rows=1)
    LeaseGuardedSink(sink, factory)
    transport = Transport()
    with release_execution_scope(job_id=7, batch_id=9, worker_id="worker-current"):
        with pytest.raises(ReleaseJobLeaseLost):
            await sink._execute_records("object", ["write 1", "write 2", "write 3"], transport,
                                        batch_rows=1, count_attribute="object_count")
    assert transport.calls == ["write 1;"]
    assert sink.object_count == 1


@pytest.mark.asyncio
async def test_failed_sink_call_exposes_only_its_uncheckpointed_acknowledgements():
    from app.targets.lease_guard import LeaseGuardedSink

    class Sink:
        object_count = 10
        relation_count = 0
        async def write_objects(self, rows):
            self.object_count += 2
            raise httpx.ReadError("third record commit outcome unknown")

    guarded = LeaseGuardedSink(Sink(), lambda: None)
    with pytest.raises(httpx.ReadError) as error:
        await guarded.write_objects([{}, {}, {}])
    progress = error.value.target_write_progress
    assert progress["objects_written"] == 12
    assert progress["uncheckpointed_objects_written"] == 2
    assert progress["uncheckpointed_relations_written"] == 0
    assert progress["write_outcome"] == "commit_unknown"


@pytest.mark.asyncio
async def test_worker_supervisor_restarts_failed_worker_and_cancels_cleanly():
    from app.lifecycle import supervise_worker

    attempts = 0
    restarted = asyncio.Event()
    health = {}
    async def worker():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ConnectionError("control database restarting")
        restarted.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(supervise_worker(worker, health, restart_delay=0.01))
    await asyncio.wait_for(restarted.wait(), timeout=1)
    assert attempts == 2
    assert health["worker"] == "running"
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    assert health["worker"] == "stopped"
    assert attempts == 2


@pytest.mark.asyncio
async def test_health_exposes_worker_restart_and_queue_claim_failures(monkeypatch):
    from app import main
    from fastapi import HTTPException

    monkeypatch.setattr(main.app.state, "execution_tasks", [], raising=False)
    monkeypatch.setattr(main.app.state, "execution_worker_health", {"release_job_worker": "restarting"}, raising=False)
    with pytest.raises(HTTPException) as failed:
        await main.health()
    assert failed.value.status_code == 503
    assert "release_job_worker" in failed.value.detail["failed_workers"]
    main.app.state.execution_worker_health["release_job_worker"] = "running"
    assert (await main.health())["status"] == "ok"
    main.RELEASE_CLAIM_FAILURES.add(94)
    try:
        with pytest.raises(HTTPException):
            await main.health()
    finally:
        main.RELEASE_CLAIM_FAILURES.discard(94)


@pytest.mark.asyncio
async def test_heartbeat_recovers_transient_control_database_error():
    from app.main import release_job_lease_heartbeat

    attempts = 0
    class Queue:
        def renew(self, *_args, **_kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise ConnectionError("control database restarting")
            return False
    await asyncio.wait_for(release_job_lease_heartbeat(Queue(), job_id=7, worker_id="owner", lease_seconds=60, interval_seconds=0.01), 1)
    assert attempts == 2


@pytest.mark.asyncio
async def test_queue_claim_failure_releases_gate_and_recovers(monkeypatch):
    from app import main

    recovered = asyncio.Event()
    calls = 0
    class Queue:
        def __init__(self, _factory):
            pass
        def claim(self, *_args, **_kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise ConnectionError("control database restarting")
            return None

    class Gate:
        acquired = 0
        released = 0
        async def acquire(self):
            self.acquired += 1
        async def release(self):
            self.released += 1

    original_sleep = asyncio.sleep
    async def quick_sleep(delay):
        if calls >= 2:
            recovered.set()
        await original_sleep(0.001)

    monkeypatch.setattr(main, "ReleaseJobQueue", Queue)
    monkeypatch.setattr(main.asyncio, "sleep", quick_sleep)
    gate = Gate()
    task = asyncio.create_task(main._release_job_slot_worker(93, gate))
    await asyncio.wait_for(recovered.wait(), 1)
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
    main.RELEASE_CLAIM_FAILURES.discard(93)
    assert calls >= 2
    assert gate.acquired == gate.released


@pytest.mark.asyncio
async def test_m3_failed_batch_keeps_successful_sub_batch_count():
    from app.targets.m3.sink import M3Sink, M3SinkBatchError

    class Transport:
        async def execute(self, statement):
            if "bad" in statement:
                raise httpx.ReadError("lost acknowledgement")

    sink = M3Sink({"id": 2, "target_type": "m3"}, concurrency=2, batch_rows=1)
    with pytest.raises(M3SinkBatchError) as caught:
        await sink._execute_records("object", ["good", "bad", "good-again"], Transport(), count_attribute="object_count")
    # Other requests already in flight are accounted for. Later windows wait for recovery.
    assert sink.object_count == 1
    assert caught.value.retryable
    assert caught.value.commit_unknown

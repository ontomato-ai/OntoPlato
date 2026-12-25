"""Lineage refresh worker stops terminal 409 replay and backs off retryable errors."""

import asyncio
import sys
import types

import pytest
from fastapi import HTTPException

# The isolated verification venv ships psycopg itself but not the optional
# connection-pool wrapper. These tests exercise the pure refresh policy and
# never open a database or a pool.
try:
    import psycopg_pool  # noqa: F401
except ModuleNotFoundError:
    pool_stub = types.ModuleType("psycopg_pool")
    pool_stub.ConnectionPool = object
    sys.modules["psycopg_pool"] = pool_stub

from app.fact_snapshots import evaluate_lineage_refresh, get_lineage_refresh_state  # noqa: F401


class HydrateProbe:
    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = []

    async def __call__(self, project_id, namespace):
        self.calls.append((project_id, namespace))
        if self.errors:
            error = self.errors.pop(0)
            if error is not None:
                raise error
        return {"ok": True}


async def _scenario_explicit_non_retryable_409_is_attempted_once_until_host_state_changes():
    context = {"resources": {"publication_plan": {"ontology": {"publish_namespace": "tenant_a"}}}}
    conflict = HTTPException(
        409,
        detail={
            "code": "runtime_context_state_conflict",
            "message": "当前发布状态与同步上下文冲突，请先在主服务处理发布状态",
            "retryable": False,
            "upstream_status": 409,
        },
    )
    probe = HydrateProbe([conflict, conflict, conflict])
    first = await evaluate_lineage_refresh(
        17, context, "2026-12-25T00:00:00Z", None, hydrate=probe, now_epoch=1000
    )
    assert first["outcome"] == "blocked"
    assert first["state"]["status"] == "blocked"
    assert first["state"]["next_attempt_at"] is None
    assert first["state"]["error_status"] == 409
    assert "发布状态" in first["state"]["error_message"]
    assert first["state"]["error_detail"]["retryable"] is False
    assert len(probe.calls) == 1

    # The 120-second scheduler tick must not replay the same terminal conflict.
    for tick in (1120, 1240, 1360):
        skipped = await evaluate_lineage_refresh(
            17, context, "2026-12-25T00:00:00Z", first["state"], hydrate=probe, now_epoch=tick
        )
        assert skipped["action"] == "skipped"
        assert skipped["reason"] == "blocked"
    assert len(probe.calls) == 1

    # A host context refresh (timestamp or payload change) reopens exactly one probe.
    changed = await evaluate_lineage_refresh(
        17, context, "2026-12-25T00:01:00Z", first["state"], hydrate=probe, now_epoch=1480
    )
    assert changed["outcome"] == "blocked"
    assert len(probe.calls) == 2
    changed_payload = await evaluate_lineage_refresh(
        17, {**context, "revision": 2}, "2026-12-25T00:01:00Z", changed["state"], hydrate=probe,
        now_epoch=1600,
    )
    assert changed_payload["outcome"] == "blocked"
    assert len(probe.calls) == 3


async def _scenario_retryable_failures_use_exponential_backoff_and_recover_on_success():
    context = {"resources": {"publication_plan": {"ontology": {"publish_namespace": "tenant_a"}}}}
    unavailable = HTTPException(
        502,
        detail={"code": "runtime_context_unavailable", "message": "主服务暂不可用", "retryable": True},
    )
    probe = HydrateProbe([unavailable, unavailable, unavailable])
    first = await evaluate_lineage_refresh(
        9, context, "v1", None, hydrate=probe, now_epoch=1000
    )
    assert first["outcome"] == "retryable"
    assert first["state"]["attempts"] == 1
    assert first["state"]["next_attempt_at"] == 1120

    waiting = await evaluate_lineage_refresh(
        9, context, "v1", first["state"], hydrate=probe, now_epoch=1060
    )
    assert waiting["action"] == "skipped"
    assert waiting["reason"] == "backoff"
    assert waiting["retry_in_seconds"] == 60
    assert len(probe.calls) == 1

    second = await evaluate_lineage_refresh(
        9, context, "v1", first["state"], hydrate=probe, now_epoch=1120
    )
    assert second["state"]["attempts"] == 2
    assert second["state"]["next_attempt_at"] == 1360
    assert second["next_retry_seconds"] == 240

    third = await evaluate_lineage_refresh(
        9, context, "v1", second["state"], hydrate=probe, now_epoch=1360
    )
    assert third["state"]["attempts"] == 3
    assert third["next_retry_seconds"] == 480
    assert third["next_retry_seconds"] > 120

    probe.errors.append(None)
    recovered = await evaluate_lineage_refresh(
        9, context, "v1", third["state"], hydrate=probe, now_epoch=1840
    )
    assert recovered["outcome"] == "succeeded"
    assert recovered["state"]["status"] == "ok"
    assert recovered["state"]["attempts"] == 0
    assert recovered["state"]["error_code"] is None
    assert recovered["state"]["next_attempt_at"] == 1960
    assert recovered["notify"] is True


async def _scenario_a_409_without_an_explicit_non_retryable_marker_keeps_backoff():
    context = {"resources": {"publication_plan": {"ontology": {"publish_namespace": "tenant_a"}}}}
    ambiguous = HTTPException(409, detail={"code": "runtime_context_changed", "message": "状态变化"})
    probe = HydrateProbe([ambiguous])
    result = await evaluate_lineage_refresh(
        3, context, "v1", None, hydrate=probe, now_epoch=1000
    )
    assert result["outcome"] == "retryable"
    assert result["state"]["status"] == "retryable"
    assert result["state"]["next_attempt_at"] == 1120

def test_explicit_non_retryable_409_is_attempted_once_until_host_state_changes():
    asyncio.run(_scenario_explicit_non_retryable_409_is_attempted_once_until_host_state_changes())


def test_retryable_failures_use_exponential_backoff_and_recover_on_success():
    asyncio.run(_scenario_retryable_failures_use_exponential_backoff_and_recover_on_success())


def test_a_409_without_an_explicit_non_retryable_marker_keeps_backoff():
    asyncio.run(_scenario_a_409_without_an_explicit_non_retryable_marker_keeps_backoff())
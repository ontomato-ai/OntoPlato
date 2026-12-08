import asyncio

import pytest

from app import release_pipeline
from app.targets.registry import build_target_plugin_registry


def test_registered_sql_target_is_publishable():
    registry = build_target_plugin_registry()

    assert registry.publishable("mysql") is True
    assert registry.publishable("postgresql") is True


def test_disabled_sql_target_is_not_publishable():
    registry = build_target_plugin_registry(state={"postgresql": {"enabled": False}})

    assert registry.publishable("postgresql") is False
    with pytest.raises(ValueError, match="停用"):
        registry.build_sink({"target_type": "postgresql"})


def test_service_manifest_contains_relational_target_plugins():
    from app.main import manifest

    payload = manifest()
    types = {item["target_type"] for item in payload["target_plugins"]}

    assert {"mysql", "postgresql"} <= types


def test_publication_target_run_id_keeps_target_type_isolation():
    assert release_pipeline.publication_target_run_id(3, {"id": 7, "target_type": "mysql"}) == "release-3-mysql:7"
    assert release_pipeline.publication_target_run_id(3, {"id": 7, "target_type": "postgresql"}) == "release-3-postgresql:7"


def test_target_execution_policy_exposes_pinned_batch_and_parallelism():
    policy = release_pipeline.target_execution_policy({
        "target_type": "m3",
        "config": {
            "sync_execution_policy": {
                "enabled": True,
                "batch_size": 240,
                "max_parallelism": 3,
                "retry": {"max_attempts": 2, "backoff_seconds": 7},
            },
        },
    })

    assert policy is not None
    assert policy["batch_size"] == 240
    assert policy["max_parallelism"] == 3
    assert policy["retry"] == {"max_attempts": 2, "backoff_seconds": 7}


def test_auto_trigger_target_is_blocked_when_policy_disabled():
    """自动触发的目标快照（带顶层 sync_execution_policy）enabled=false 时拦截。"""
    target = {
        "target_type": "m3",
        "sync_execution_policy": {
            "contract": "data-sync-target-execution-policy/v1",
            "configured": True,
            "allowed": True,
            "policy": {"enabled": False, "trigger": "on_change_approved"},
        },
        "config": {
            "sync_execution_policy": {"enabled": False, "trigger": "on_change_approved"},
        },
    }
    assert release_pipeline.target_sync_disabled_for_auto_trigger(target) is True


def test_manual_target_is_not_blocked_when_policy_disabled():
    """手动一键同步的快照（无顶层 sync_execution_policy）不受 enabled 开关拦截。"""
    target = {
        "target_type": "m3",
        "config": {
            "sync_execution_policy": {"enabled": False, "trigger": "manual"},
        },
    }
    assert release_pipeline.target_sync_disabled_for_auto_trigger(target) is False

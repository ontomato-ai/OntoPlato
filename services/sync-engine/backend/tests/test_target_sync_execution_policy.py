from __future__ import annotations

import importlib

import httpx
import pytest

from postgres_test_support import drop_main_database, reset_main_database


main = importlib.import_module("app.main")


def setup_function():
    reset_main_database(main, "data_sync_test_target_execution_policy")


def teardown_function():
    drop_main_database(main)


def test_target_policy_accepts_ontology_change_trigger():
    from app.target_sync_execution_policy import normalize_target_sync_execution_policy

    policy, _revision = normalize_target_sync_execution_policy({"trigger": "on_ontology_change"})

    assert policy["trigger"] == "on_ontology_change"


def test_target_policy_normalizes_legacy_fields_and_checks_target_capabilities():
    from app.target_sync_execution_policy import (
        resolve_target_sync_execution_policy,
        validate_target_sync_execution_policy,
    )

    result = validate_target_sync_execution_policy(
        {
            "enabled": True,
            "mode": "full_incremental",
            "ddl_mode": "existing_only",
            "batch_size": 200,
            "max_parallelism": 2,
            "retry": {"max_attempts": 4, "backoff_seconds": 8},
        },
        {
            "incremental": True,
            "upsert": True,
            "delete": False,
            "tombstone": False,
            "ddl": "auto",
            "idempotency": True,
            "max_parallelism": 4,
        },
    )

    assert result["allowed"] is True
    assert result["policy"]["ddl_mode"] == "block"
    assert result["policy"]["batch_size"] == 200
    assert result["policy"]["retry"] == {"max_attempts": 4, "backoff_seconds": 8}

    from app.target_sync_execution_policy import normalize_target_sync_execution_policy

    wrapped, _wrapped_revision = normalize_target_sync_execution_policy({
        "syncExecution": {"enabled": True, "batch_size": 123},
    })
    assert wrapped["enabled"] is True
    assert wrapped["batch_size"] == 123

    merged = resolve_target_sync_execution_policy(
        {
            "enabled": True,
            "trigger": "on_change_approved",
            "mode": "full_incremental",
            "delete_mode": "tombstone",
            "ddl_mode": "review",
            "batch_size": 1000,
            "max_parallelism": 4,
            "require_release_validation": False,
        },
        {
            "enabled": False,
                            "trigger": "on_change_approved",
            "mode": "incremental",
            "delete_mode": "block",
            "ddl_mode": "block",
            "batch_size": 200,
            "max_parallelism": 1,
            "require_release_validation": True,
        },
    )

    assert merged["allowed"] is True
    assert merged["policy"]["enabled"] is False
    assert merged["policy"]["delete_mode"] == "block"
    assert merged["policy"]["batch_size"] == 200
    assert merged["policy"]["require_release_validation"] is True


def test_target_policy_rejects_capability_and_project_policy_broadening():
    from app.target_sync_execution_policy import (
        resolve_target_sync_execution_policy,
        validate_target_sync_execution_policy,
    )

    invalid_capability = validate_target_sync_execution_policy(
        {"enabled": True, "delete_mode": "tombstone"},
        {"incremental": True, "upsert": True, "ddl": "none", "idempotency": True},
    )
    assert invalid_capability["allowed"] is False
    assert "delete" in invalid_capability["missing_capabilities"]

    oversized_batch = validate_target_sync_execution_policy(
        {"enabled": True, "batch_size": 1_001},
        {
            "incremental": True,
            "upsert": True,
            "ddl": "none",
            "idempotency": True,
            "max_parallelism": 8,
            "max_batch_size": 1_000,
        },
    )
    assert oversized_batch["allowed"] is False
    assert "batch_size" in oversized_batch["missing_capabilities"]

    broadened = resolve_target_sync_execution_policy(
        {"enabled": True, "trigger": "manual", "delete_mode": "block"},
        {"trigger": "on_change_approved", "delete_mode": "tombstone"},
    )
    assert broadened["allowed"] is False
    assert {"trigger", "delete_mode"}.issubset(set(broadened["violations"]))


def test_release_retry_policy_uses_the_most_restrictive_target_values():
    policy = main.release_batch_retry_policy([
        {
            "config": {
                "sync_execution_policy": {
                    "enabled": True,
                    "retry": {"max_attempts": 5, "backoff_seconds": 3},
                    "partial_failure": "retry",
                },
            },
        },
        {
            "config": {
                "sync_execution_policy": {
                    "enabled": True,
                    "retry": {"max_attempts": 2, "backoff_seconds": 12},
                    "partial_failure": "pause_and_review",
                },
            },
        },
    ])

    assert policy == {
        "max_attempts": 2,
        "backoff_seconds": 12,
        "partial_failure": "pause_and_review",
    }


@pytest.mark.asyncio
async def test_partially_committed_transient_release_respects_pinned_retry_policy(monkeypatch):
    from app.release_execution import batch_failure_can_retry

    monkeypatch.setattr(main, "release_batch_failure_can_retry", lambda _batch_id, policy: batch_failure_can_retry([
        {"status": "failed", "result": {"failure": {"retryable": True, "partial_commit": True}}},
    ], partial_failure=policy["partial_failure"]))
    async def failed_with(policy: dict):
        return main.BaseResponse(data={
            "status": "failed",
            "target_summary": [{"config": {"sync_execution_policy": policy}}],
        })

    monkeypatch.setattr(
        main,
        "execute_release_batch_guarded",
        lambda *_args, **_kwargs: failed_with({"enabled": True, "partial_failure": "retry"}),
    )
    assert await main.execute_release_batch_safely(901, 902) is False

    monkeypatch.setattr(
        main,
        "execute_release_batch_guarded",
        lambda *_args, **_kwargs: failed_with({"enabled": True, "partial_failure": "pause_and_review"}),
    )
    assert await main.execute_release_batch_safely(901, 902) is True


@pytest.mark.asyncio
async def test_target_policy_api_persists_validated_policy_and_returns_read_model():
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        created = await client.post(
            "/api/v1/application/targets?project_id=801",
            json={
                "target_key": "mysql-policy",
                "name": "MySQL policy",
                "target_type": "mysql",
                "endpoint": "127.0.0.1:3306",
                "auth_type": "basic",
                "auth_config": {"username": "root", "password": "secret"},
                "config": {"host": "127.0.0.1", "port": 3306, "database": "demo"},
                "is_primary": True,
                "is_active": True,
            },
        )
        assert created.status_code == 200
        target_id = int(created.json()["data"]["id"])

        saved = await client.put(
            f"/api/v1/application/targets/{target_id}/sync-execution-policy?project_id=801",
            json={
                "policy": {
                    "enabled": True,
                    "trigger": "manual",
                    "mode": "incremental",
                    "write_mode": "upsert",
                    "delete_mode": "block",
                    "ddl_mode": "auto",
                    "batch_size": 250,
                    "max_parallelism": 1,
                    "retry": {"max_attempts": 2, "backoff_seconds": 5},
                    "require_release_validation": True,
                }
            },
        )

        assert saved.status_code == 200
        body = saved.json()["data"]
        assert body["configured"] is True
        assert body["policy"]["batch_size"] == 250
        assert body["policy"]["retry"]["max_attempts"] == 2
        assert body["capabilities"]["ddl"] is True
        revision = body["policy_revision"]

        loaded = await client.get(
            f"/api/v1/application/targets/{target_id}/sync-execution-policy?project_id=801"
        )
        assert loaded.status_code == 200
        assert loaded.json()["data"]["policy_revision"] == revision
        assert loaded.json()["data"]["policy"]["batch_size"] == 250

        tombstone = await client.put(
            f"/api/v1/application/targets/{target_id}/sync-execution-policy?project_id=801",
            json={"policy": {"enabled": True, "delete_mode": "tombstone"}},
        )
        assert tombstone.status_code == 200
        assert tombstone.json()["data"]["policy"]["delete_mode"] == "tombstone"
        assert tombstone.json()["data"]["capabilities"]["tombstone"] is True

        too_parallel = await client.put(
            f"/api/v1/application/targets/{target_id}/sync-execution-policy?project_id=801",
            json={"policy": {"enabled": True, "max_parallelism": 2}},
        )
        assert too_parallel.status_code == 422
        assert "max_parallelism" in too_parallel.json()["detail"]["missing_capabilities"]


@pytest.mark.asyncio
async def test_release_batch_pins_effective_target_policy_and_blocks_broadening():
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        created = await client.post(
            "/api/v1/application/targets?project_id=802",
            json={
                "target_key": "mysql-release-policy",
                "name": "MySQL release policy",
                "target_type": "mysql",
                "endpoint": "127.0.0.1:3306",
                "auth_type": "basic",
                "auth_config": {"username": "root", "password": "secret"},
                "config": {
                    "host": "127.0.0.1",
                    "port": 3306,
                    "database": "demo",
                    "sync_execution_policy": {
                        "enabled": True,
                        "trigger": "on_change_approved",
                        "mode": "incremental",
                        "write_mode": "upsert",
                        "delete_mode": "block",
                        "ddl_mode": "block",
                        "batch_size": 200,
                        "max_parallelism": 1,
                        "require_release_validation": True,
                    },
                },
                "is_primary": True,
                "is_active": True,
            },
        )
        assert created.status_code == 200
        target_id = int(created.json()["data"]["id"])

        release = await client.post(
            "/api/v1/application/releases?project_id=802",
            json={
                "name": "target policy release",
                "source_type": "data_sync",
                "scope_type": "incremental",
                "scope_config": {
                    "sync_execution_policy": {
                        "enabled": True,
                        "trigger": "on_change_approved",
                        "mode": "full_incremental",
                        "write_mode": "upsert",
                        "delete_mode": "block",
                        "ddl_mode": "review",
                        "batch_size": 1000,
                        "max_parallelism": 4,
                        "require_release_validation": False,
                    },
                },
                "target_ids": [target_id],
            },
        )
        assert release.status_code == 200
        target_snapshot = release.json()["data"]["target_summary"][0]
        assert target_snapshot["sync_execution_policy"]["policy"]["mode"] == "incremental"
        assert target_snapshot["sync_execution_policy"]["policy"]["batch_size"] == 200
        assert target_snapshot["sync_execution_policy"]["policy"]["require_release_validation"] is True

        broadened = await client.post(
            "/api/v1/application/releases?project_id=802",
            json={
                "source_type": "data_sync",
                "scope_type": "incremental",
                "scope_config": {
                    "sync_execution_policy": {
                        "enabled": True,
                        "trigger": "on_change_approved",
                        "mode": "incremental",
                        "write_mode": "upsert",
                        "delete_mode": "block",
                        "ddl_mode": "block",
                        "batch_size": 100,
                        "max_parallelism": 1,
                        "require_release_validation": True,
                    },
                },
                "target_ids": [target_id],
            },
        )
        assert broadened.status_code == 409
        assert "batch_size" in broadened.json()["detail"]["violations"]


@pytest.mark.asyncio
async def test_automatic_change_release_excludes_disabled_and_manual_targets():
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        def payload(target_key: str, trigger: str, enabled: bool):
            return {
                "target_key": target_key,
                "name": target_key,
                "target_type": "mysql",
                "endpoint": "127.0.0.1:3306",
                "auth_type": "basic",
                "auth_config": {"username": "root", "password": "secret"},
                "config": {
                    "host": "127.0.0.1",
                    "port": 3306,
                    "database": "demo",
                    "sync_execution_policy": {
                        "enabled": enabled,
                        "trigger": trigger,
                        "mode": "incremental",
                        "write_mode": "upsert",
                        "delete_mode": "block",
                        "ddl_mode": "block",
                        "batch_size": 100,
                        "max_parallelism": 1,
                        "require_release_validation": True,
                    },
                },
                "is_primary": target_key == "auto-target",
                "is_active": True,
            }

        responses = [
            await client.post("/api/v1/application/targets?project_id=803", json=payload("auto-target", "on_change_approved", True)),
            await client.post("/api/v1/application/targets?project_id=803", json=payload("manual-target", "manual", True)),
            await client.post("/api/v1/application/targets?project_id=803", json=payload("disabled-target", "on_change_approved", False)),
            await client.post("/api/v1/application/targets?project_id=803", json=payload("scheduled-target", "scheduled", True)),
        ]
        assert all(response.status_code == 200 for response in responses)
        target_ids = [int(response.json()["data"]["id"]) for response in responses]

        created = await client.post(
            "/api/v1/application/releases?project_id=803",
            json={
                "source_type": "data_sync",
                "scope_type": "incremental",
                "scope_config": {
                    "sync_execution_policy": {
                        "enabled": True,
                        "trigger": "on_change_approved",
                        "mode": "incremental",
                        "write_mode": "upsert",
                        "delete_mode": "block",
                        "ddl_mode": "block",
                        "batch_size": 100,
                        "max_parallelism": 1,
                        "require_release_validation": True,
                    },
                },
                "target_ids": target_ids,
            },
        )
        assert created.status_code == 200
        data = created.json()["data"]
        assert [item["target_key"] for item in data["target_summary"]] == ["auto-target"]
        skipped = data["scope_config"]["target_sync_policy_skipped_targets"]
        assert {item["target_key"] for item in skipped} == {"manual-target", "disabled-target", "scheduled-target"}

        blocked = await client.post(
            "/api/v1/application/releases?project_id=803",
            json={
                "source_type": "data_sync",
                "scope_type": "incremental",
                "scope_config": {
                    "sync_execution_policy": {
                        "enabled": True,
                        "trigger": "on_change_approved",
                        "mode": "incremental",
                        "write_mode": "upsert",
                        "delete_mode": "block",
                        "ddl_mode": "block",
                        "batch_size": 100,
                        "max_parallelism": 1,
                        "require_release_validation": True,
                    },
                },
                "target_ids": target_ids[1:],
            },
        )
        assert blocked.status_code == 409
        assert blocked.json()["detail"]["code"] == "no_target_enabled_for_sync_trigger"

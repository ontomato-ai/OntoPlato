import hashlib
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from postgres_test_support import reset_main_database


def setup_function():
    from app import main

    reset_main_database(main, "data_sync_test_release_validation_gate")


def _identity(plan: dict) -> dict:
    identity = {
        key: plan.get(key)
        for key in (
            "contract",
            "project_id",
            "release_scope",
            "ontology",
            "mapping",
            "sources",
            "quality_policy",
        )
    }
    binding = {
        key: plan.get(key)
        for key in (
            "release_content_hash",
            "release_validation_snapshot_id",
            "validation_snapshot_hash",
            "release_quality_status",
            "target_eligibility",
        )
    }
    if any(value not in (None, "", [], {}) for value in binding.values()):
        identity["release_binding"] = binding
    return identity


def valid_plan() -> dict:
    plan = {
        "contract": "data-sync-plan/v1",
        "project_id": 42,
        "release_scope": {"scope_type": "full"},
        "ontology": {
            "ontology_id": 9,
            "ontology_version": "v2",
            "semantic_revision_id": 17,
            "mapping_bundle_id": 23,
            "release_candidate_id": 31,
            "release_candidate_status": "published",
            "release_candidate_hash": "c" * 64,
            "publish_namespace": "jd",
            "classes": [{"class_name": "Order"}],
            "relationships": [],
        },
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "sources": [],
        "quality_policy": {},
        "release_content_hash": "release-31",
        "release_validation_snapshot_id": 82,
        "validation_snapshot_hash": "snapshot-82",
        "release_quality_status": "passed",
        "target_eligibility": {"m3:target-12": "ready"},
    }
    plan["ontology_id"] = 9
    plan["ontology_version"] = "v2"
    plan["semantic_revision_id"] = 17
    plan["mapping_bundle_id"] = 23
    plan["release_candidate_id"] = 31
    plan["release_candidate_status"] = "published"
    plan["release_candidate_hash"] = "c" * 64
    plan["version_binding"] = {
        key: plan.get(key)
        for key in (
            "ontology_id",
            "ontology_version",
            "semantic_revision_id",
            "mapping_bundle_id",
            "release_candidate_id",
            "release_candidate_status",
            "release_candidate_hash",
            "release_content_hash",
            "release_validation_snapshot_id",
            "validation_snapshot_hash",
            "release_quality_status",
            "target_eligibility",
        )
    }
    checksum = hashlib.sha256(
        json.dumps(_identity(plan), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    plan["plan_checksum"] = checksum
    plan["publication_plan_checksum"] = checksum
    plan["plan_id"] = f"dsp-{checksum[:32]}"
    return plan


def test_waived_release_is_valid_history_but_blocked_for_sync():
    from app.publication.contracts import validate_publication_plan
    from app.publication.quality import require_target_ready

    plan = valid_plan()
    plan["release_quality_status"] = "released_with_waiver"
    plan["target_eligibility"] = {"m3:target-12": "blocked"}
    plan["version_binding"]["release_quality_status"] = "released_with_waiver"
    plan["version_binding"]["target_eligibility"] = {"m3:target-12": "blocked"}
    checksum = hashlib.sha256(
        json.dumps(_identity(plan), ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    plan["plan_checksum"] = checksum
    plan["publication_plan_checksum"] = checksum
    plan["plan_id"] = f"dsp-{checksum[:32]}"

    validated = validate_publication_plan(plan, require_published_candidate=True)
    assert validated["release_quality_status"] == "released_with_waiver"
    with pytest.raises(HTTPException) as exc_info:
        require_target_ready(validated, "m3:target-12")
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "release_target_not_ready"


def test_ready_target_requires_snapshot_and_checksum_binding():
    from app.publication.contracts import validate_publication_plan

    validated = validate_publication_plan(valid_plan(), require_published_candidate=True)
    assert validated["target_eligibility"]["m3:target-12"] == "ready"
    assert validated["publication_plan_checksum"] == validated["plan_checksum"]


def test_target_eligibility_is_independent_per_target():
    from app.publication.quality import resolve_publication_plan_quality

    plan = valid_plan()
    plan["target_eligibility"] = {"m3:1": "ready", "smartqa:2": "blocked"}
    result = resolve_publication_plan_quality(plan)
    assert result["target_eligibility"]["m3:1"] == "ready"
    assert result["target_eligibility"]["smartqa:2"] == "blocked"


def test_stale_target_is_blocked_without_mutating_published_quality():
    from app.publication.quality import require_target_ready

    plan = valid_plan()
    plan["target_eligibility"] = {"m3:target-12": "stale"}
    plan["version_binding"]["target_eligibility"] = {"m3:target-12": "stale"}

    with pytest.raises(HTTPException) as exc_info:
        require_target_ready(plan, "m3:target-12")

    assert plan["release_quality_status"] == "passed"
    assert exc_info.value.detail["eligibility"] == "stale"
    assert exc_info.value.detail["required_action"] == "refresh_validation"


@pytest.mark.parametrize(
    "field",
    ["release_validation_snapshot_id", "validation_snapshot_hash", "publication_plan_checksum"],
)
def test_missing_release_validation_binding_is_blocked(field):
    from app.publication.contracts import validate_publication_plan

    plan = valid_plan()
    plan.pop(field, None)
    with pytest.raises(ValueError):
        validate_publication_plan(plan, require_published_candidate=True)


def _insert_batch(main, batch_id: int) -> None:
    with main.db_conn() as conn:
        conn.execute(
            """
            insert into release_batches
            (id,project_id,batch_code,name,source_type,scope_type,scope_config,target_summary,status,
             progress_percent,created_at,updated_at)
            values (?,?,?,?,'data_sync','full','{}','[]','draft',0,now(),now())
            """,
            (batch_id, 42, f"batch-{batch_id}", f"Batch {batch_id}"),
        )


def test_first_pinned_publication_plan_cannot_be_replaced():
    from app import main
    from app.publication.contracts import recompute_publication_plan_checksum

    _insert_batch(main, 91)
    first = valid_plan()
    main.pin_publication_plan(91, first)

    changed = valid_plan()
    changed["ontology"]["publish_namespace"] = "changed"
    recompute_publication_plan_checksum(changed)

    with pytest.raises(HTTPException) as exc_info:
        main.pin_publication_plan(91, changed, replace_existing=True)

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "publication_plan_already_pinned"
    assert main.load_publication_plan(91)["plan_checksum"] == first["plan_checksum"]


def test_batch_target_gate_checks_each_target_independently():
    from app import main

    plan = valid_plan()
    plan["target_eligibility"] = {"m3:12": "ready", "smartqa:13": "blocked"}
    plan["version_binding"]["target_eligibility"] = dict(plan["target_eligibility"])

    main.require_batch_targets_ready(
        plan,
        [{"id": 12, "target_type": "m3"}],
    )
    with pytest.raises(HTTPException) as exc_info:
        main.require_batch_targets_ready(
            plan,
            [{"id": 13, "target_type": "smartqa"}],
        )
    assert exc_info.value.detail["target"] == "smartqa:13"


@pytest.mark.asyncio
async def test_run_release_reuses_pinned_plan_without_hydrating_working_copy(monkeypatch):
    from app import main
    from app.publication.contracts import recompute_publication_plan_checksum

    _insert_batch(main, 92)
    targets = [{"id": 12, "target_type": "m3", "target_key": "m3-12"}]
    with main.db_conn() as conn:
        conn.execute(
            "update release_batches set target_summary=?::jsonb where id=?",
            (json.dumps(targets), 92),
        )
    plan = valid_plan()
    plan["target_eligibility"] = {"m3:12": "ready"}
    plan["version_binding"]["target_eligibility"] = {"m3:12": "ready"}
    recompute_publication_plan_checksum(plan)
    main.pin_publication_plan(92, plan)

    async def unexpected_hydration(*_args, **_kwargs):
        raise AssertionError("已固定批次不能重新读取当前工作稿")

    async def fake_execute(*_args, **_kwargs):
        return {"status": "accepted"}

    monkeypatch.setattr(main, "hydrate_runtime_context", unexpected_hydration)
    monkeypatch.setattr(main, "execute_release_batch_guarded", fake_execute)

    result = await main.run_release(
        42,
        92,
        SimpleNamespace(headers={"x-plugin-runtime-context-url": "http://main/context"}),
        wait=True,
    )

    assert result == {"status": "accepted"}


@pytest.mark.asyncio
async def test_create_release_pins_target_bound_plan_when_context_is_available(monkeypatch):
    from app import main
    from app.api.schemas import ReleaseBatchPayload
    from app.publication.contracts import recompute_publication_plan_checksum

    plan = valid_plan()
    plan["target_eligibility"] = {"*": "ready"}
    plan["version_binding"]["target_eligibility"] = {"*": "ready"}
    recompute_publication_plan_checksum(plan)
    context = {
        "contract": "PluginRuntimeContextV2",
        "resources": {"publication_plan": plan},
    }
    target = {
        "id": 12,
        "target_key": "m3-12",
        "name": "M3",
        "target_type": "m3",
        "endpoint": "https://m3.example.test",
        "auth_type": "basic",
        "auth_config": {},
        "config": {},
    }

    async def fake_hydration(*_args, **_kwargs):
        return context

    monkeypatch.setattr(main, "hydrate_runtime_context", fake_hydration)
    monkeypatch.setattr(main, "get_available_targets", lambda *_args, **_kwargs: [target])

    response = await main.create_release(
        42,
        ReleaseBatchPayload(target_ids=[12]),
        request=SimpleNamespace(
            headers={"x-plugin-runtime-context-url": "http://main/context"}
        ),
    )

    pinned = main.load_publication_plan(int(response.data["id"]))
    assert pinned["target_eligibility"] == {"m3:12": "ready"}
    assert pinned["publication_plan_checksum"] == pinned["plan_checksum"]


@pytest.mark.asyncio
async def test_pipeline_rechecks_target_gate_before_source_or_llm(monkeypatch):
    from app import release_pipeline
    from app.publication.contracts import recompute_publication_plan_checksum

    plan = valid_plan()
    plan["target_eligibility"] = {"m3:12": "blocked"}
    plan["version_binding"]["target_eligibility"] = {"m3:12": "blocked"}
    recompute_publication_plan_checksum(plan)

    def unexpected_source_pool(*_args, **_kwargs):
        raise AssertionError("目标资格失败时不应读取源数据或调用 LLM")

    monkeypatch.setattr(release_pipeline, "PostgresSourcePool", unexpected_source_pool)

    with pytest.raises(HTTPException) as exc_info:
        await release_pipeline.execute_publication_target(
            plan=plan,
            target={"id": 12, "target_type": "m3"},
            project_id=42,
            release_batch_id=91,
            control_runtime=SimpleNamespace(connection=None),
        )
    assert exc_info.value.detail["code"] == "release_target_not_ready"

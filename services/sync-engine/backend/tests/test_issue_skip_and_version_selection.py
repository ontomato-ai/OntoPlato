"""问题跳过策略与本体版本选择的单元契约测试。"""

import pytest

from tests.test_publication_plan_contract import published_candidate_plan


def _quality_plan(blockers, *, release_quality_status="passed", user_selected=False):
    return {
        "release_scope": {
            "scope_type": "full",
            **(
                {"user_selected_release_candidate": True, "release_candidate_id": 15}
                if user_selected
                else {}
            ),
        },
        "release_quality_status": release_quality_status,
        "quality_policy": {"blocking_issues": blockers},
    }


def test_skip_resolution_moves_skippable_blocker_into_execution_skips():
    from app.publication.quality import resolve_publication_plan_quality

    plan = _quality_plan([
        {
            "code": "mapping_ir_missing",
            "severity": "error",
            "target_object": "Order",
            "target_field": "amount",
            "reason": "缺少可执行映射规则。",
        },
        {
            "code": "ontology_model_missing",
            "severity": "fatal",
            "reason": "本体不存在。",
        },
    ])
    resolution = resolve_publication_plan_quality(
        plan,
        issue_handling={"mapping_ir_missing": "skip"},
    )

    assert [item["code"] for item in resolution["blocking_issues"]] == [
        "ontology_model_missing"
    ]
    assert resolution["execution_skips"] == [
        {
            "code": "mapping_ir_missing",
            "level": "attribute",
            "class_name": "Order",
            "field_name": "amount",
            "relationship_key": "",
            "message": "缺少可执行映射规则。",
        }
    ]
    assert resolution["skip_scope"] == {
        "classes": [],
        "relationships": [],
        "class_attributes": {"Order": ["amount"]},
    }


def test_skip_resolution_keeps_unknown_handling_blocking():
    from app.publication.quality import resolve_publication_plan_quality

    plan = _quality_plan([
        {
            "code": "ontology_model_missing",
            "severity": "fatal",
            "reason": "本体不存在。",
        }
    ])
    resolution = resolve_publication_plan_quality(
        plan,
        issue_handling={"ontology_model_missing": "skip"},
    )

    assert [item["code"] for item in resolution["blocking_issues"]] == [
        "ontology_model_missing"
    ]
    assert resolution["execution_skips"] == []


def test_skip_resolution_requires_explicit_decision():
    from app.publication.quality import resolve_publication_plan_quality

    plan = _quality_plan([
        {
            "code": "mapping_ir_missing",
            "severity": "error",
            "target_object": "Order",
            "target_field": "amount",
            "reason": "缺少可执行映射规则。",
        }
    ])
    resolution = resolve_publication_plan_quality(plan)

    assert [item["code"] for item in resolution["blocking_issues"]] == [
        "mapping_ir_missing"
    ]
    assert resolution["execution_skips"] == []


def test_skip_scope_folds_relationship_and_class_levels():
    from app.publication.quality import build_execution_skip_scope

    scope = build_execution_skip_scope([
        {"code": "missing_identity_rule", "level": "class", "class_name": "Legacy"},
        {
            "code": "relationship_materialization_driver_missing",
            "level": "relationship",
            "relationship_key": "owns",
        },
    ])

    assert scope["classes"] == ["Legacy"]
    assert scope["relationships"] == ["owns"]
    assert scope["class_attributes"] == {}


def test_release_quality_becomes_warning_for_user_selected_version():
    from app.publication.quality import resolve_publication_plan_quality

    plan = _quality_plan([], release_quality_status="blocked", user_selected=True)
    resolution = resolve_publication_plan_quality(plan)

    assert resolution["blocking_issues"] == []
    warning_codes = [item.get("code") for item in resolution["warnings"]]
    assert "release_quality_not_syncable" in warning_codes


def test_release_quality_stays_blocking_without_user_selection():
    from app.publication.quality import resolve_publication_plan_quality

    plan = _quality_plan([], release_quality_status="blocked", user_selected=False)
    resolution = resolve_publication_plan_quality(plan)

    assert [item["code"] for item in resolution["blocking_issues"]] == [
        "release_quality_not_syncable"
    ]


def test_released_with_waiver_is_warning_for_latest_published_version():
    from app.publication.quality import resolve_publication_plan_quality

    plan = _quality_plan(
        [], release_quality_status="released_with_waiver", user_selected=False
    )
    resolution = resolve_publication_plan_quality(plan)

    assert resolution["ready"] is True
    assert resolution["blocking_issues"] == []
    warning = next(
        item
        for item in resolution["warnings"]
        if item.get("code") == "release_quality_waived"
    )
    assert warning["release_quality_status"] == "released_with_waiver"


def test_user_selected_superseded_candidate_passes_execution_contract():
    from app.publication.contracts import validate_publication_plan

    plan = published_candidate_plan()
    plan["release_scope"]["user_selected_release_candidate"] = True
    plan["release_candidate_status"] = "superseded"
    plan["ontology"]["release_candidate_status"] = "superseded"
    plan["version_binding"]["release_candidate_status"] = "superseded"

    validated = validate_publication_plan(
        plan,
        verify_checksum=False,
        require_published_candidate=True,
    )

    assert validated["release_candidate_status"] == "superseded"


def test_superseded_candidate_still_rejected_without_user_selection():
    from app.publication.contracts import validate_publication_plan

    plan = published_candidate_plan()
    plan["release_candidate_status"] = "superseded"
    plan["ontology"]["release_candidate_status"] = "superseded"
    plan["version_binding"]["release_candidate_status"] = "superseded"

    with pytest.raises(ValueError, match="必须为 published"):
        validate_publication_plan(
            plan,
            verify_checksum=False,
            require_published_candidate=True,
        )


def test_user_selected_defective_quality_status_passes_execution_contract():
    from app.publication.contracts import validate_publication_plan

    plan = published_candidate_plan()
    plan["release_scope"]["user_selected_release_candidate"] = True
    plan["release_quality_status"] = "blocked"
    plan["version_binding"]["release_quality_status"] = "blocked"

    validated = validate_publication_plan(
        plan,
        verify_checksum=False,
        require_published_candidate=True,
    )

    assert validated["release_quality_status"] == "blocked"


def test_runtime_context_scope_projection_carries_version_selection():
    from app import main

    scoped = main.runtime_context_scope_config({
        "namespace": "e2e_ns_p10",
        "release_candidate_id": 15,
        "user_selected_release_candidate": True,
        "credential": "must-not-cross-boundary",
    })

    assert scoped == {
        "namespace": "e2e_ns_p10",
        "release_candidate_id": 15,
        "user_selected_release_candidate": True,
    }


def test_runtime_context_scope_projection_carries_incremental_binding():
    from app import main

    scoped = main.runtime_context_scope_config({
        "change_set_id": "cs-abc123",
        "change_set_checksum": "checksum-64",
        "source_revision": {"data_revision_id": 30, "data_fingerprint": "fp-30"},
        "source_tables": ["customer", "order"],
        "change_refs": ["data_batch:managed:xyz"],
        "release_candidate_id": 33,
        "credential": "must-not-cross-boundary",
    })

    assert scoped["change_set_id"] == "cs-abc123"
    assert scoped["change_set_checksum"] == "checksum-64"
    assert scoped["source_revision"] == {"data_revision_id": 30, "data_fingerprint": "fp-30"}
    assert scoped["source_tables"] == ["customer", "order"]
    assert scoped["change_refs"] == ["data_batch:managed:xyz"]
    assert scoped["release_candidate_id"] == 33
    assert "credential" not in scoped


def test_ontology_sync_subset_codes_get_user_skip_levels():
    """回归：本体完成校验同步子集的新 code 在同步预检可按关系/类/属性跳过。"""
    from app.publication.quality import issue_skip_level

    relationship_codes = [
        "missing_relationship_source",
        "missing_relationship_target",
        "missing_relationship_predicate",
        "missing_relationship_rule",
        "missing_relationship_materialization_driver_table",
        "same_table_split_strategy_required",
        "bidirectional_duplicate_relationships",
        "duplicate_m3_relationship_key",
        "relationship_rule_endpoint_mismatch",
        "relationship_rule_identity_expression_mismatch",
        "relationship_materialization_not_validated",
        "relationship_materialization_data_blocked",
        "missing_relationship_key",
    ]
    for code in relationship_codes:
        assert issue_skip_level(code) == "relationship", code

    class_codes = [
        "non_deterministic_identity_rule",
        "invalid_identity_source_key_mappings",
        "identity_source_schema_not_found",
        "identity_source_schema_ambiguous",
        "identity_source_schema_unavailable",
        "identity_source_field_not_found",
        "identity_expression_field_not_found",
        "identity_source_data_unavailable",
        "empty_materialized_identity",
        "identity_field_mapping_out_of_sync",
        "missing_identity_rule",
        "constant_materialized_identity",
    ]
    for code in class_codes:
        assert issue_skip_level(code) == "class", code

    assert issue_skip_level("source_field_coverage_incomplete") == "attribute"

    # 模型空壳/源结构识别是整体性基础设施问题：保持硬阻断，不支持跳过
    for code in (
        "missing_entities",
        "missing_attributes",
        "missing_domains",
        "missing_field_mappings",
        "source_schema_recognition_incomplete",
    ):
        assert issue_skip_level(code) is None, code


def test_waived_governance_issue_becomes_execution_skip():
    """⑮：平台标了 waived_by_governance_ignore 的问题，消费侧按"跳过并留痕"处理。

    真机：忽略"对象缺身份规则"后预检通过，但数据步骤硬失败
    （`对象 customer 缺少确定性身份规则`）→ 整条 run failed。应改为跳过该对象、其余照常。
    """

    from app.main import _waived_governance_issues_from_plan
    from app.publication.quality import build_execution_skip_scope, build_execution_skips

    plan = {
        "quality_policy": {
            "warnings": [
                {
                    "code": "missing_identity_rule",
                    "target_type": "entity",
                    "target": "customer",
                    "waived_by_governance_ignore": True,
                },
                {"code": "unassigned_entities", "target": "customer"},
            ]
        }
    }

    issues = _waived_governance_issues_from_plan(plan)
    assert [item["code"] for item in issues] == ["missing_identity_rule"]

    handling = {"missing_identity_rule": "skip"}
    skips, remaining = build_execution_skips(issues, handling)
    assert remaining == []
    assert skips and skips[0]["level"] == "class"
    scope = build_execution_skip_scope(skips)
    assert scope["classes"] == ["customer"]

    # 没有忽略标记的问题不进跳过清单
    assert _waived_governance_issues_from_plan(
        {"quality_policy": {"warnings": [{"code": "missing_identity_rule", "target": "customer"}]}}
    ) == []

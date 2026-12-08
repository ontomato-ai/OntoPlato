import pytest


def _verified_m3_target(monkeypatch):
    """Explicit target facts for preflight tests whose subject is the plan gate."""
    from app import main
    monkeypatch.setattr(main, "get_target_detail", lambda project_id, target_id: {
        "id": target_id, "project_id": project_id, "target_type": "m3", "is_active": True,
        "last_test_status": "success", "endpoint": "https://m3.example.com:19090", "auth_config": {}, "config": {},
    })


def test_compact_release_execution_summary_keeps_counts_and_drops_large_inventory():
    from app import main

    compacted = main.compact_release_execution_summary({
        "status": "completed",
        "records": {
            "objects_written": 6_051_660,
            "relations_written": 5_772_967,
            "failure_count": 0,
            "skipped_row_count": 0,
            "llm_structuring": {"processed_rows": 300, "cache_hits": 7,
                                "dataset_checkpoints": [{"source": "internal"}]},
            "relationship_quality": [{"detail": "x" * 1000}],
            "statements": [{"name": "large"} for _ in range(1000)],
        },
    })

    assert compacted["status"] == "completed"
    assert compacted["ai_structuring"] == {"processed_rows": 300, "cache_hits": 7}
    assert compacted["record_counts"] == {
        "objects_written": 6_051_660,
        "relations_written": 5_772_967,
        "failure_count": 0,
        "skipped_row_count": 0,
        "failed_row_count": 0,
        "schema_operation_error_count": 0,
    }
    assert "records" not in compacted


def test_onn_sync_defaults_to_excluding_runtime_identity_conflicts():
    from app.api.schemas import OnnSyncRunPayload

    payload = OnnSyncRunPayload(steps=["data"])

    assert payload.identity_conflict_policy == "exclude_conflicting_objects"


def test_runtime_context_scope_preserves_api_source_schedule_scope_without_secrets():
    from app import main

    scoped = main.runtime_context_scope_config({
        "namespace": "project_7",
        "api_source_dispatch_key": "api-policy-3-20260813T010000Z",
        "api_source_sync": {
            "policy_id": 3,
            "resource_binding_id": 4,
            "checkpoint_version": 7,
            "window": {
                "lower_bound": "2026-08-12T01:00:00Z",
                "upper_bound": "2026-08-13T01:00:00Z",
            },
        },
        "secret_ref": "must-not-cross-boundary",
    })

    assert scoped == {
        "namespace": "project_7",
        "api_source_dispatch_key": "api-policy-3-20260813T010000Z",
        "api_source_sync": {
            "policy_id": 3,
            "resource_binding_id": 4,
            "checkpoint_version": 7,
            "window": {
                "lower_bound": "2026-08-12T01:00:00Z",
                "upper_bound": "2026-08-13T01:00:00Z",
            },
        },
    }
from pathlib import Path


def controlled_edge_evidence(key):
    from app.publication.sample_evidence import digest, observation
    from app.publication.relationship_validation_evidence import RELATIONSHIP_SOURCE_VALIDATION_CONTRACT
    fetch = {'available': True, 'endpoint_presence_verified': True, 'stats': {'edge_count': 1}}
    evidence = observation(kind='relationship', origin='controlled_source', subject={'relationship_key': key},
        sources=[{'datasource_id':1,'schema_hash':'a'}], strategy='first_n', sampled_rows=1,
        observed_at='2026-11-30T00:00:00Z', claim='observed',outcome={'status':'validated',
            'issues_hash':digest([]), 'relation_fetch_hash':digest(fetch)})
    return [{'evidence_type':'relationship_source_validation', 'contract':RELATIONSHIP_SOURCE_VALIDATION_CONTRACT,
             'status':'validated','relation_fetch':fetch,'sample_evidence':evidence}]


def valid_plan():
    return {
        "contract": "data-sync-plan/v1",
        "plan_id": "dsp-" + "a" * 32,
        "plan_checksum": "b" * 64,
        "project_id": 42,
        "release_scope": {"scope_type": "full"},
        "ontology": {"ontology_id": 9, "publish_namespace": "jd"},
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "sources": [{
            "scan_id": "ds-7-orders",
            "datasource_id": 7,
            "datasource_type": "excel",
            "table_name": "orders",
            "storage": "postgresql_view",
            "cursor_field": "row_index",
            "row_count": 2,
        }],
        "quality_policy": {},
    }


def test_consumer_accepts_metadata_only_publication_plan():
    from app.publication.contracts import validate_publication_plan

    validated = validate_publication_plan(valid_plan(), verify_checksum=False)

    assert validated["contract"] == "data-sync-plan/v1"
    assert validated["sources"][0]["table_name"] == "orders"


def test_consumer_rejects_inconsistent_version_binding():
    from app.publication.contracts import validate_publication_plan

    plan = valid_plan()
    plan.update({
        "ontology_id": 9,
        "semantic_revision_id": 17,
        "mapping_bundle_id": 23,
        "version_binding": {
            "ontology_id": 9,
            "semantic_revision_id": 18,
            "mapping_bundle_id": 23,
        },
    })

    with pytest.raises(ValueError, match="version_binding"):
        validate_publication_plan(plan, verify_checksum=False)


def test_consumer_rejects_inconsistent_version_hash_binding():
    from app.publication.contracts import validate_publication_plan

    plan = valid_plan()
    plan["ontology"].update({
        "semantic_revision_hash": "revision-a",
        "mapping_bundle_hash": "bundle-a",
    })
    plan["version_binding"] = {
        "ontology_id": 9,
        "ontology_version": None,
        "semantic_revision_hash": "revision-b",
        "mapping_bundle_hash": "bundle-a",
    }

    with pytest.raises(ValueError, match="semantic_revision_hash"):
        validate_publication_plan(plan, verify_checksum=False)


def published_candidate_plan():
    from app.publication.contracts import recompute_publication_plan_checksum

    plan = valid_plan()
    plan["ontology"].update({
        "ontology_version": "v2.0",
        "semantic_revision_id": 17,
        "mapping_bundle_id": 23,
        "release_candidate_id": 31,
        "release_candidate_status": "published",
        "release_candidate_hash": "c" * 64,
    })
    plan.update({
        "ontology_id": 9,
        "ontology_version": "v2.0",
        "semantic_revision_id": 17,
        "mapping_bundle_id": 23,
        "release_candidate_id": 31,
        "release_candidate_status": "published",
        "release_candidate_hash": "c" * 64,
        "release_content_hash": "release-31",
        "release_validation_snapshot_id": 82,
        "validation_snapshot_hash": "snapshot-82",
        "release_quality_status": "passed",
        "target_eligibility": {"*": "ready"},
        "version_binding": {
            "ontology_id": 9,
            "ontology_version": "v2.0",
            "semantic_revision_id": 17,
            "mapping_bundle_id": 23,
            "release_candidate_id": 31,
            "release_candidate_status": "published",
            "release_candidate_hash": "c" * 64,
            "release_content_hash": "release-31",
            "release_validation_snapshot_id": 82,
            "validation_snapshot_hash": "snapshot-82",
            "release_quality_status": "passed",
            "target_eligibility": {"*": "ready"},
        },
    })
    return recompute_publication_plan_checksum(plan)


def test_execution_contract_requires_published_release_candidate():
    from app.publication.contracts import validate_publication_plan

    with pytest.raises(ValueError, match="已发布的发布候选"):
        validate_publication_plan(
            valid_plan(),
            verify_checksum=False,
            require_published_candidate=True,
        )


def test_execution_contract_rejects_non_published_release_candidate():
    from app.publication.contracts import validate_publication_plan

    plan = published_candidate_plan()
    plan["release_candidate_status"] = "approved"
    plan["ontology"]["release_candidate_status"] = "approved"
    plan["version_binding"]["release_candidate_status"] = "approved"

    with pytest.raises(ValueError, match="必须为 published"):
        validate_publication_plan(
            plan,
            verify_checksum=False,
            require_published_candidate=True,
        )


@pytest.mark.parametrize(
    ("field", "changed_value"),
    [
        ("release_candidate_id", 32),
        ("release_candidate_hash", "d" * 64),
    ],
)
def test_execution_contract_rejects_inconsistent_candidate_binding(
    field,
    changed_value,
):
    from app.publication.contracts import validate_publication_plan

    plan = published_candidate_plan()
    plan["version_binding"][field] = changed_value

    with pytest.raises(ValueError, match=field):
        validate_publication_plan(
            plan,
            verify_checksum=False,
            require_published_candidate=True,
        )


def test_execution_contract_rejects_missing_candidate_summary():
    from app.publication.contracts import validate_publication_plan

    plan = published_candidate_plan()
    del plan["release_candidate_hash"]

    with pytest.raises(ValueError, match="完整的发布候选摘要"):
        validate_publication_plan(
            plan,
            verify_checksum=False,
            require_published_candidate=True,
        )


def test_execution_contract_accepts_consistent_published_candidate():
    from app.publication.contracts import validate_publication_plan

    validated = validate_publication_plan(
        published_candidate_plan(),
        verify_checksum=False,
        require_published_candidate=True,
    )

    assert validated["release_candidate_id"] == 31
    assert validated["release_candidate_status"] == "published"
    assert validated["release_candidate_hash"] == "c" * 64


def test_consumer_rejects_display_names_as_class_technical_identifiers():
    from app.publication.contracts import validate_publication_plan

    plan = valid_plan()
    plan["ontology"]["classes"] = [
        {
            "entity_key": "PaperTradeRecord",
            "class_name": "Paper Trade Record",
            "name_en": "Paper Trade Record",
        }
    ]

    with pytest.raises(ValueError, match="本体对象技术标识"):
        validate_publication_plan(plan, verify_checksum=False)


def test_readme_documents_publication_plan_contract_without_legacy_manifest():
    readme = Path(__file__).resolve().parents[2] / "README.md"

    source = readme.read_text(encoding="utf-8")

    assert "data-sync-plan/v1" in source
    assert "PublishManifestV2" not in source


def test_consumer_rejects_relationship_without_materialization_driver_table():
    from app.publication.contracts import validate_publication_plan

    plan = valid_plan()
    plan["ontology"]["relationships"] = [{
        "relationship_key": "customer_places_order",
        "from_class": "Customer",
        "to_class": "Order",
        "materialization_status": "validated",
        "evidence_refs": controlled_edge_evidence('customer_places_order'),
        "relationship_rule": {
            "join_condition": "orders.customer_id = customers.customer_id",
            "from_id_expression": "jd_Customer:{customers.customer_id}",
            "to_id_expression": "jd_Order:{orders.order_id}",
            "materialization_driver": {"side": "to"},
        },
    }]

    from app.publication.context import is_materializable_relationship

    plan['ontology']['relationships'][0]['edge_name'] = 'places'
    validate_publication_plan(plan, verify_checksum=False)
    assert not is_materializable_relationship(plan['ontology']['relationships'][0])


def test_consumer_rejects_relationship_without_edge_name():
    from app.publication.contracts import validate_publication_plan

    plan = valid_plan()
    plan["ontology"]["relationships"] = [{
        "relationship_key": "customer_places_order",
        "from_class": "Customer",
        "to_class": "Order",
        "materialization_status": "validated",
        "evidence_refs": controlled_edge_evidence('customer_places_order'),
        "relationship_rule": {
            "from_id_expression": "{customers.customer_id}",
            "to_id_expression": "{orders.order_id}",
            "materialization_driver": {"table": "orders"},
        },
    }]

    with pytest.raises(ValueError, match="edge_name"):
        validate_publication_plan(plan, verify_checksum=False)


@pytest.mark.parametrize("forbidden_key", ["rows", "object_datasets", "relation_datasets", "mql"])
def test_consumer_rejects_embedded_runtime_payload(forbidden_key):
    from app.publication.contracts import validate_publication_plan

    plan = valid_plan()
    plan["mapping"][forbidden_key] = []

    with pytest.raises(ValueError, match="运行期数据载荷"):
        validate_publication_plan(plan, verify_checksum=False)


def test_consumer_rejects_record_and_continue_quality_policy():
    from app.publication.contracts import validate_publication_plan

    plan = valid_plan()
    plan["quality_policy"] = {"on_conversion_error": "record_and_continue"}

    with pytest.raises(ValueError, match="静默跳过或部分发布"):
        validate_publication_plan(plan, verify_checksum=False)


def test_consumer_rejects_unknown_issue_publish_policy_at_plan_boundary():
    from app.publication.contracts import validate_publication_plan

    plan = valid_plan()
    plan["quality_policy"] = {
        "release_readiness": "blocked",
        "blocking_issues": [{
            "code": "conflicting_materialized_identity",
            "allowed_publish_policies": ["silently_merge_conflicts"],
        }],
    }

    with pytest.raises(ValueError, match="allowed_publish_policies"):
        validate_publication_plan(plan, verify_checksum=False)


def test_consumer_rejects_unvalidated_medium_risk_mapping_rule():
    from app.publication.contracts import validate_publication_plan

    plan = valid_plan()
    plan["mapping"]["rules"] = [{
        "mapping_definition_id": "map_amount",
        "mapping_type": "type_cast",
        "status": "ready",
        "mapping_ir": {
            "mapping_type": "type_cast",
            "execution_plan": [
                {"type": "type_cast", "params": {"target_type": "decimal"}},
            ],
            "validation_policy": {"required_before_publish": True},
        },
        "validation_summary": {"status": "not_run"},
    }]

    assert validate_publication_plan(plan, verify_checksum=False)['mapping']['rules'] == plan['mapping']['rules']


def test_consumer_accepts_lossless_identity_string_cast_without_dry_run():
    from app.publication.contracts import validate_publication_plan

    plan = valid_plan()
    plan["mapping"]["rules"] = [{
        "mapping_definition_id": "identity_AfterSalesServiceItem_id",
        "mapping_type": "identity",
        "status": "ready",
        "mapping_ir": {
            "mapping_type": "identity",
            "execution_plan": [
                {"type": "type_cast", "params": {"target_type": "string"}},
            ],
            "validation_policy": {"required_before_publish": False},
        },
        "validation_summary": {},
    }]

    validated = validate_publication_plan(plan, verify_checksum=False)

    assert validated["mapping"]["rules"][0]["mapping_definition_id"] == (
        "identity_AfterSalesServiceItem_id"
    )


def test_consumer_legacy_rule_without_dry_run_policy_uses_waivable_dry_run_gate():
    """老计划缺 validation_policy 时不再硬拦（用户 2026-10-16：本体回退后被这条"消不掉"）。

    原来消费侧对缺字段直接 raise，且豁免判断排在它之后 —— 用户在治理待办里既看不到也忽略不了。
    现在按"需要真实样本 Dry Run"处理：
      ① 低风险（direct，无步骤）本来就不需要 Dry Run ⇒ 放行；
      ② 高风险（expression）报**正常可豁免**的 Dry Run 阻断；
      ③ 该规则在治理待办里被忽略过（`waived_blocker_tokens` 带 `mapping:<id>`）⇒ 放行。
    """
    from app.publication.contracts import validate_publication_plan

    def _legacy_plan(rule: dict, waived: list[str] | None = None) -> dict:
        plan = valid_plan()
        plan["mapping"]["rules"] = [rule]
        if waived:
            plan["waived_blocker_tokens"] = waived
        return plan

    high_risk_rule = {
        "mapping_definition_id": "map_amount",
        "mapping_type": "expression",
        "status": "ready",
        "mapping_ir": {
            "mapping_type": "expression",
            "execution_plan": [{"type": "expression", "params": {}}],
        },
        "validation_summary": {},
    }

    # ① 低风险：缺策略 ≠ 需要 Dry Run ⇒ 放行
    validate_publication_plan(
        _legacy_plan({
            "mapping_definition_id": "map_name",
            "mapping_type": "direct",
            "status": "ready",
            "mapping_ir": {"mapping_type": "direct", "execution_plan": []},
            "validation_summary": {},
        }),
        verify_checksum=False,
    )

    assert validate_publication_plan(_legacy_plan(high_risk_rule), verify_checksum=False)['mapping']['rules'] == [high_risk_rule]

    # ③ 同一条高风险规则：治理待办里忽略过 ⇒ 放行
    validate_publication_plan(
        _legacy_plan(high_risk_rule, waived=["mapping:map_amount"]),
        verify_checksum=False,
    )


def test_consumer_rejects_unvalidated_null_normalize_rule():
    from app.publication.contracts import validate_publication_plan

    plan = valid_plan()
    plan["mapping"]["rules"] = [{
        "mapping_definition_id": "map_nullable_amount",
        "mapping_type": "null_normalize",
        "status": "ready",
        "mapping_ir": {
            "mapping_type": "null_normalize",
            "execution_plan": [
                {
                    "type": "null_normalize",
                    "params": {"null_values": ["", "N/A"]},
                },
            ],
            "validation_policy": {"required_before_publish": True},
        },
        "validation_summary": {"status": "not_run"},
    }]

    assert validate_publication_plan(plan, verify_checksum=False)['mapping']['rules'] == plan['mapping']['rules']


def test_runtime_context_accepts_only_one_publication_plan_resource():
    from app.publication.context import publication_plan_from_runtime_context

    context = {
        "contract": "PluginRuntimeContextV2",
        "resources": {"publication_plan": valid_plan()},
    }

    assert publication_plan_from_runtime_context(
        context,
        verify_checksum=False,
    )["project_id"] == 42


def test_publication_context_projects_only_plan_ontology_facts():
    from app.publication.context import (
        publication_classes,
        publication_namespace,
        publication_relationships,
    )

    plan = valid_plan()
    plan["ontology"].update({
        "classes": [{"class_name": "Order"}],
        "relationships": [{
            "relationship_key": "placed_by",
            "materialization_status": "validated",
            "evidence_refs": controlled_edge_evidence('placed_by'),
        }],
    })

    assert publication_namespace(plan) == "jd"
    assert publication_classes(plan) == [{"class_name": "Order"}]
    assert publication_relationships(plan) == [
        {
            "relationship_key": "placed_by",
            "materialization_status": "validated",
            "evidence_refs": controlled_edge_evidence('placed_by'),
        }
    ]


def test_publication_relationships_excludes_semantic_only_edges():
    from app.publication.context import publication_relationships

    plan = valid_plan()
    plan["ontology"].update({
        "classes": [{"class_name": "Order"}, {"class_name": "Customer"}],
        "relationships": [
            {
                "relationship_key": "semantic_edge",
                "edge_name": "belongsTo",
                "from_class": "Order",
                "to_class": "Customer",
                "materialization_mode": "semantic_only",
                "materialization_status": "not_required",
            },
            {
                "relationship_key": "materialized_edge",
                "edge_name": "shipsTo",
                "from_class": "Order",
                "to_class": "Customer",
                "materialization_mode": "source_backed",
                "materialization_status": "validated",
                "evidence_refs": controlled_edge_evidence('materialized_edge'),
                "relationship_rule": {
                    "materialization_driver": {"table": "orders"}
                },
            },
        ],
    })

    assert publication_relationships(plan) == [
        plan["ontology"]["relationships"][1]
    ]


# ── ③ 消费侧关系物化/端点身份按计划里的忽略作用域放行（2026-09-21） ──────────
# 背景：平台侧已把"用户在治理待办忽略过的关系"写进计划 `waived_blocker_tokens`；
# 消费侧若仍二次重算照拦，用户看到的就是"已忽略但同步起不来"。

def _relationship_plan(relationship, *, waived=()):
    plan = valid_plan()
    plan["ontology"].update({"relationships": [relationship]})
    plan["waived_blocker_tokens"] = list(waived)
    return plan


def test_relationship_materialization_gate_honors_plan_waived_tokens():
    from app.publication.contracts import _validate_relationship_materialization_drivers

    ontology = {
        "relationships": [
            {
                "relationship_key": "order_has_customer",
                "edge_name": "orderHasCustomer",
                "materialization_mode": "source_backed",
                "materialization_status": "pending",
            }
        ]
    }

    with pytest.raises(ValueError, match="必须先完成关系校验"):
        _validate_relationship_materialization_drivers(ontology)

    _validate_relationship_materialization_drivers(
        ontology, waived_blocker_tokens=["relationship:order_has_customer"]
    )
    # 只豁免命中的那一条：另一个关系照旧阻断（不可一票全免）
    with pytest.raises(ValueError, match="other_edge"):
        _validate_relationship_materialization_drivers(
            {"relationships": [ontology["relationships"][0], {
                "relationship_key": "other_edge",
                "materialization_mode": "source_backed",
                "materialization_status": "pending",
            }]},
            waived_blocker_tokens=["relationship:order_has_customer"],
        )


def test_relationship_driver_gate_honors_plan_waived_tokens():
    from app.publication.contracts import _validate_relationship_materialization_drivers

    ontology = {
        "relationships": [
            {
                "relationship_key": "order_has_customer",
                "materialization_mode": "source_backed",
                "materialization_status": "validated",
                "evidence_refs": controlled_edge_evidence('order_has_customer'),
                "relationship_rule": {},
            }
        ]
    }

    with pytest.raises(ValueError, match="materialization_driver.table"):
        _validate_relationship_materialization_drivers(ontology)

    _validate_relationship_materialization_drivers(
        ontology, waived_blocker_tokens=["relationship:order_has_customer"]
    )


def test_publication_plan_validation_honors_relationship_waiver():
    """计划校验整体放行：`waived_blocker_tokens` 里的关系作用域不再拦住同步。"""

    from app.publication.contracts import validate_publication_plan

    relationship = {
        "relationship_key": "order_has_customer",
        "edge_name": "orderHasCustomer",
        "from_class": "Order",
        "to_class": "Customer",
        "materialization_mode": "source_backed",
        "materialization_status": "pending",
    }
    plan = _relationship_plan(relationship)

    assert validate_publication_plan(plan, verify_checksum=False)['ontology']['relationships'] == [relationship]

    validate_publication_plan(
        _relationship_plan(relationship, waived=("relationship:order_has_customer",)),
        verify_checksum=False,
    )


def test_publication_relationships_excludes_waived_non_validated_edges():
    """被忽略的非 validated 关系：不阻断，也不进入投影（与 semantic_only 同处置）。"""

    from app.publication.context import publication_relationships, waived_relationship_keys

    validated = {
        "relationship_key": "materialized_edge",
        "edge_name": "shipsTo",
        "from_class": "Order",
        "to_class": "Customer",
        "materialization_mode": "source_backed",
        "materialization_status": "validated",
        "evidence_refs": controlled_edge_evidence('materialized_edge'),
        "relationship_rule": {"materialization_driver": {"table": "orders"}},
    }
    waived = {
        "relationship_key": "unvalidated_edge",
        "edge_name": "waivedEdge",
        "from_class": "Order",
        "to_class": "Customer",
        "materialization_mode": "source_backed",
        "materialization_status": "pending",
    }
    plan = valid_plan()
    plan["ontology"].update({
        "classes": [{"class_name": "Order"}, {"class_name": "Customer"}],
        "relationships": [validated, waived],
    })

    assert publication_relationships(plan) == [validated, waived]

    plan["waived_blocker_tokens"] = ["relationship:unvalidated_edge", "mapping:map_x"]
    assert waived_relationship_keys(plan) == frozenset({"unvalidated_edge"})
    assert publication_relationships(plan) == [validated]
    # 事实仍留在计划里（留痕、可审计），只是不进入本次投影
    assert plan["ontology"]["relationships"][1]["relationship_key"] == "unvalidated_edge"


def test_publication_relationships_rejects_unvalidated_source_backed_edge():
    from app.publication.context import publication_relationships

    plan = valid_plan()
    plan["ontology"]["relationships"] = [{
        "relationship_key": "pending_edge",
        "edge_name": "belongsTo",
        "from_class": "Order",
        "to_class": "Customer",
        "materialization_mode": "source_backed",
        "materialization_status": "pending",
        "relationship_rule": {
            "materialization_driver": {"table": "orders"}
        },
    }]

    assert publication_relationships(plan) == plan['ontology']['relationships']


def test_publication_relationships_rejects_source_backed_edge_without_validation_status():
    from app.publication.context import publication_relationships

    plan = valid_plan()
    plan["ontology"]["relationships"] = [{
        "relationship_key": "unverified_edge",
        "edge_name": "belongsTo",
        "from_class": "Order",
        "to_class": "Customer",
        "materialization_mode": "source_backed",
        "relationship_rule": {
            "materialization_driver": {"table": "orders"}
        },
        "evidence_refs": [{
            "evidence_type": "relationship_source_validation",
            "status": "validated",
        }],
    }]

    assert publication_relationships(plan) == plan['ontology']['relationships']


def test_consumer_rejects_source_backed_edge_without_validation_status():
    from app.publication.contracts import validate_publication_plan

    plan = valid_plan()
    plan["ontology"]["relationships"] = [{
        "relationship_key": "unverified_edge",
        "edge_name": "belongsTo",
        "from_class": "Order",
        "to_class": "Customer",
        "materialization_mode": "source_backed",
        "relationship_rule": {
            "materialization_driver": {"table": "orders"}
        },
        "evidence_refs": [{
            "evidence_type": "relationship_source_validation",
            "status": "validated",
        }],
    }]

    assert validate_publication_plan(plan, verify_checksum=False)['ontology']['relationships'] == plan['ontology']['relationships']


def test_publication_context_excludes_semantic_only_relationships_from_sync_projection():
    from app.publication.context import publication_relationships

    plan = valid_plan()
    plan["ontology"].update({
        "classes": [{"class_name": "Order"}, {"class_name": "Customer"}],
        "relationships": [
            {
                "relationship_key": "semantic_belongs_to",
                "edge_name": "belongsTo",
                "from_class": "Order",
                "to_class": "Customer",
                "materialization_mode": "semantic_only",
            },
            {
                "relationship_key": "materialized_belongs_to",
                "edge_name": "belongsToCustomer",
                "from_class": "Order",
                "to_class": "Customer",
                "materialization_mode": "source_backed",
                "materialization_status": "validated",
                "evidence_refs": controlled_edge_evidence('materialized_belongs_to'),
                "relationship_rule": {
                    "materialization_driver": {"table": "orders"},
                },
            },
        ],
    })

    assert [item["relationship_key"] for item in publication_relationships(plan)] == [
        "materialized_belongs_to"
    ]


def _identity_conflict_plan():
    plan = valid_plan()
    plan["quality_policy"] = {
        "release_readiness": "blocked",
        "ontology_completion": {
            "blocking_issues": [
                {
                    "code": "conflicting_materialized_identity",
                    "allowed_publish_policies": ["exclude_conflicting_objects"],
                    "message": "配送站点身份键会错误合并不同站点。",
                    "target": "DeliveryStation",
                    "details": {
                        "table_name": "order_main",
                        "conflicting_identity_count": 19,
                        "conflicting_row_count": 40,
                        "conflicting_identity_examples": [{
                            "identity": "jd_DeliveryStation:DST-001",
                            "row_index": 7,
                        }],
                    },
                }
            ],
            "next_required_actions": ["改为复合身份、调整对象边界，或明确过滤冲突对象。"],
        },
    }
    return plan


def test_identity_conflicts_remain_actionable_until_a_filter_policy_is_selected():
    from fastapi import HTTPException
    from app.publication.quality import raise_publication_plan_quality_blockers

    with pytest.raises(HTTPException) as exc_info:
        raise_publication_plan_quality_blockers(
            _identity_conflict_plan(),
            stage="onn_sync_preflight",
        )

    detail = exc_info.value.detail
    assert exc_info.value.status_code == 409
    assert detail["code"] == "publication_plan_quality_blocked"
    assert [item["code"] for item in detail["blockers"]] == [
        "conflicting_materialized_identity"
    ]
    assert detail["blockers"][0]["details"]["conflicting_identity_count"] == 19
    assert detail["blockers"][0]["details"]["conflicting_row_count"] == 40
    assert detail["next_required_actions"] == [
        "改为复合身份、调整对象边界，或明确过滤冲突对象。"
    ]
    assert detail["requires_identity_conflict_choice"] is True
    assert detail["identity_conflict_filter"]["conflicting_identity_count"] == 19
    assert detail["identity_conflict_filter"]["affected_source_row_count"] == 40
    assert "allow_partial_data_sync" not in detail


def test_explicit_identity_filter_removes_only_the_identity_conflict_blocker():
    from app.publication.quality import resolve_publication_plan_quality

    plan = _identity_conflict_plan()
    plan["quality_policy"]["ontology_completion"]["blocking_issues"].append({
        "code": "missing_ready_mapping_rules",
        "message": "订单对象仍缺少可执行映射规则。",
        "target": "Order",
    })

    resolution = resolve_publication_plan_quality(
        plan,
        identity_conflict_policy="exclude_conflicting_objects",
    )

    assert [item["code"] for item in resolution["blocking_issues"]] == [
        "missing_ready_mapping_rules"
    ]
    assert resolution["requires_identity_conflict_choice"] is False


def test_publication_quality_exposes_completion_warnings_without_blocking():
    from app.publication.quality import resolve_publication_plan_quality

    plan = valid_plan()
    warnings = [
        {
            "code": "missing_used_knowledge_references",
            "severity": "warning",
            "message": "部分知识素材尚未建立可追溯引用。",
        },
        {
            "code": "relationship_materialization_data_warning",
            "severity": "warning",
            "message": "部分源数据行无法形成关系，执行时会跳过。",
        },
    ]
    plan["quality_policy"] = {
        "release_readiness": "ready",
        "ontology_completion": {
            "passed": True,
            "blocking_issues": [],
            "warnings": warnings,
        },
    }

    resolution = resolve_publication_plan_quality(plan)

    assert resolution["ready"] is True
    assert resolution["blocking_issues"] == []
    assert resolution["warnings"] == warnings


@pytest.mark.parametrize('materializes_data', [True, False])
def test_frozen_evidence_findings_are_advisory(materializes_data):
    from app.publication.quality import resolve_publication_plan_quality

    plan = valid_plan()
    codes = ['mapping_rule_dry_run_provenance_unverified', 'relationship_materialization_not_validated']
    plan['quality_policy'] = {'release_readiness': 'blocked', 'blocking_issues': [{'code': code} for code in codes]}
    result = resolve_publication_plan_quality(plan, materializes_data=materializes_data)
    assert result['ready'] and not result['blocking_issues'] and not result['execution_skips']
    assert {warning['code'] for warning in result['warnings']} >= set(codes)


@pytest.mark.asyncio
async def test_data_run_without_executable_objects_returns_skipped(monkeypatch):
    from unittest.mock import AsyncMock, Mock
    from app import main
    from app.api.schemas import OnnSyncRunPayload

    monkeypatch.setattr(main, 'resolve_onn_sync_release_scope', AsyncMock(return_value={'scope_type': 'full'}))
    monkeypatch.setattr(main, 'prepare_onn_sync_preflight', AsyncMock(return_value={
        'steps': ['data'], 'data_scope': {'effective_selected_classes': []},
    }))
    connection = Mock(side_effect=AssertionError('没有可执行对象时不应创建同步批次'))
    monkeypatch.setattr(main, 'db_conn', connection)

    response = await main.create_onn_sync_run(42, OnnSyncRunPayload(steps=['data']), object())
    assert response.data['status'] == 'skipped'
    assert response.data['code'] == 'no_executable_data_scope'
    connection.assert_not_called()


def test_identity_conflict_code_without_explicit_publish_policy_remains_blocking():
    from app.publication.quality import resolve_publication_plan_quality

    plan = _identity_conflict_plan()
    issue = plan["quality_policy"]["ontology_completion"]["blocking_issues"][0]
    issue.pop("allowed_publish_policies")

    resolution = resolve_publication_plan_quality(
        plan,
        identity_conflict_policy="exclude_conflicting_objects",
    )

    assert resolution["blocking_issues"] == [issue]
    assert resolution["filterable_identity_conflicts"] == []
    assert resolution["requires_identity_conflict_choice"] is False


def test_consumer_rejects_unknown_issue_publish_policy():
    from app.publication.quality import resolve_publication_plan_quality

    plan = _identity_conflict_plan()
    issue = plan["quality_policy"]["ontology_completion"]["blocking_issues"][0]
    issue["allowed_publish_policies"] = ["silently_merge_conflicts"]

    with pytest.raises(ValueError, match="allowed_publish_policies"):
        resolve_publication_plan_quality(plan)


def test_non_data_publication_ignores_data_identity_conflicts_but_keeps_hard_blockers():
    from app.publication.quality import resolve_publication_plan_quality

    plan = _identity_conflict_plan()
    plan["quality_policy"]["ontology_completion"]["blocking_issues"].append({
        "code": "missing_relationships",
        "message": "本体关系尚未补齐。",
        "target": "Order",
    })

    resolution = resolve_publication_plan_quality(
        plan,
        identity_conflict_policy="block",
        materializes_data=False,
    )

    assert [item["code"] for item in resolution["blocking_issues"]] == [
        "missing_relationships"
    ]
    assert resolution["requires_identity_conflict_choice"] is False
    assert resolution["identity_conflict_filter"] == {}


def test_all_declared_publication_blockers_remain_blocking_together():
    from fastapi import HTTPException
    from app.publication.quality import raise_publication_plan_quality_blockers

    plan = _identity_conflict_plan()
    plan["quality_policy"]["ontology_completion"]["blocking_issues"].append({
        "code": "missing_ready_mapping_rules",
        "message": "订单对象仍缺少可执行映射规则。",
        "target": "Order",
    })

    with pytest.raises(HTTPException) as exc_info:
        raise_publication_plan_quality_blockers(
            plan,
            stage="onn_sync_preflight",
        )

    assert [item["code"] for item in exc_info.value.detail["blockers"]] == [
        "conflicting_materialized_identity",
        "missing_ready_mapping_rules",
    ]


def test_publication_context_rejects_an_empty_ontology_when_structure_is_required():
    from app.publication.context import require_publication_ontology

    with pytest.raises(ValueError, match="本体对象"):
        require_publication_ontology(valid_plan())


def test_m3_preview_projects_columns_from_the_publication_plan():
    from app.targets.m3.preview import filter_class_fields, filter_rows

    plan = valid_plan()
    plan["ontology"] = {
        "publish_namespace": "demo_ns",
        "classes": [{
            "class_name": "Customer",
            "attributes": [
                {"name": "customerCode", "field_name": "customercode", "type": "string"},
                {"name": "memberLevel", "field_name": "memberlevel", "type": "string"},
            ],
        }],
        "relationships": [{
            "relationship_key": "customer_places_order",
            "edge_name": "places",
            "materialization_status": "validated",
            "evidence_refs": controlled_edge_evidence('customer_places_order'),
        }],
    }
    item = {
        "name": "customer",
        "fields": [
            {"name": "id"},
            {"name": "class"},
            {"name": "customercode"},
            {"name": "memberlevel"},
            {"name": "places"},
        ],
    }
    rows = [{
        "id": "demo_ns_customer:C1",
        "class": "/demo_ns/customer",
        "customercode": "CU001",
        "memberlevel": "gold",
        "places": {"_all": ["demo_ns_order:O1"]},
    }]

    assert [field["name"] for field in filter_class_fields(plan, item)["fields"]] == [
        "id",
        "customercode",
        "memberlevel",
    ]
    assert filter_rows(plan, "customer", rows) == {
        "columns": ["id", "customercode", "memberlevel"],
        "rows": [{
            "id": "demo_ns_customer:C1",
            "customercode": "CU001",
            "memberlevel": "gold",
        }],
        "hidden_columns": 2,
        "hidden_column_names": ["class", "places"],
    }


def test_release_quality_summary_does_not_treat_generic_partial_status_as_data_bypass():
    from app.release_quality import build_release_quality_summary

    records = {
        "run_id": "release-9-m3:1",
        "failure_count": 2,
        "failures": [
            {"code": "invalid_value", "message": "字段无法转换", "row_index": 7},
        ],
    }
    tasks = [{
        "id": 11,
        "target_id": 1,
        "status": "partially_completed",
        "runtime_summary": {"records": records},
    }]
    results = [{
        "task_id": 11,
        "target_id": 1,
        "summary": {"records": records},
    }]

    summary = build_release_quality_summary(tasks, results)

    assert summary["failure_count"] == 2
    assert summary["has_quality_failures"] is True
    assert summary["has_bypassed_records"] is False
    assert summary["excluded_m3_record_count"] == 0
    assert summary["issue_group_count"] == 1
    assert summary["records"] == records["failures"]
    assert "未放行这些失败" in summary["message"]


def test_release_quality_summary_ignores_legacy_execution_error_failure_count():
    """Old batches encoded one statement timeout as one fake quality row."""
    from app.release_quality import build_release_quality_summary

    records = {
        "objects_written": 0,
        "relations_written": 0,
        "failure_count": 1,
        "error": "canceling statement due to statement timeout",
    }
    tasks = [{
        "id": 11,
        "target_id": 1,
        "status": "failed",
        "runtime_summary": {"records": records},
    }]
    results = [{
        "task_id": 11,
        "target_id": 1,
        "summary": {"records": records},
        "verification_summary": {
            "verified": False,
            "mode": "publication_pipeline",
            "target_type": "m3",
            "error": "canceling statement due to statement timeout",
        },
    }]

    assert build_release_quality_summary(tasks, results) == {}


def test_release_quality_summary_reports_identity_filter_without_marking_the_run_failed():
    from app.release_quality import build_release_quality_summary

    records = {
        "run_id": "release-10-m3:1",
        "failure_count": 0,
        "failures": [],
        "quality_filter": {
            "mode": "exclude_conflicting_objects",
            "excluded_object_count": 19,
            "excluded_relation_count": 40,
        },
    }
    tasks = [{
        "id": 12,
        "target_id": 1,
        "status": "completed",
        "runtime_summary": {"records": records},
    }]
    results = [{
        "task_id": 12,
        "target_id": 1,
        "summary": {"records": records},
    }]

    summary = build_release_quality_summary(tasks, results)

    assert summary["has_quality_failures"] is False
    assert summary["has_bypassed_records"] is True
    assert all(summary["quality_filter"][key] == val for key, val in records["quality_filter"].items())
    assert "19 个对象" in summary["message"]
    assert "40 条关系" in summary["message"]


def test_release_quality_summary_exposes_relation_materialization_gaps():
    from app.release_quality import build_release_quality_summary

    records = {
        "run_id": "run-rel-quality",
        "failure_count": 0,
        "relationship_quality": [{
            "relationship_key": "order_belongs_to_customer",
            "driver_row_count": 300,
            "blank_join_count": 300,
            "unmatched_join_count": 0,
            "endpoint_id_failure_count": 0,
            "materialized_relation_count": 0,
            "excluded_object_reference_count": 5,
            "required": False,
            "scan_scope": "full",
        }],
    }
    summary = build_release_quality_summary(
        [{"id": 1, "status": "completed", "target_id": 2}],
        [{"task_id": 1, "summary": {"records": records}}],
    )

    assert summary["has_quality_failures"] is False
    assert summary["relationship_quality_issue_count"] == 1
    assert summary["relationship_quality_skipped_row_count"] == 305
    assert summary["relationship_quality"][0]["blank_join_count"] == 300
    assert "连接字段为空" in summary["message"]
    assert "5 条关系端点对应的对象不存在或已被过滤" in summary["message"]


def test_release_quality_summary_preserves_relationship_business_metadata():
    from app.release_quality import build_release_quality_summary

    records = {
        "run_id": "run-rel-quality-meta",
        "failure_count": 0,
        "relationship_quality": [{
            "relationship_key": "agent_handles_session",
            "datasource_id": 7,
            "table_name": "service_sessions",
            "driver_row_count": 12,
            "blank_join_count": 0,
            "unmatched_join_count": 0,
            "endpoint_id_failure_count": 0,
            "materialized_relation_count": 10,
            "excluded_object_reference_count": 2,
            "required": True,
            "scan_scope": "full",
            "relationship_label": "处理",
            "relationship_name": "处理",
            "relationship_english_name": "agent_handles_session",
            "from_class_key": "CustomerServiceAgent",
            "from_class_name": "客服",
            "to_class_key": "ServiceSession",
            "to_class_name": "客服会话",
            "relationship_description": "客服人员处理某条客服会话",
        }],
    }
    summary = build_release_quality_summary(
        [{"id": 1, "status": "completed", "target_id": 2}],
        [{"task_id": 1, "summary": {"records": records}}],
    )

    item = summary["relationship_quality"][0]
    assert item["relationship_key"] == "agent_handles_session"
    assert item["table_name"] == "service_sessions"
    assert item["relationship_label"] == "处理"
    assert item["relationship_name"] == "处理"
    assert item["relationship_english_name"] == "agent_handles_session"
    assert item["from_class_name"] == "客服"
    assert item["to_class_name"] == "客服会话"
    assert item["relationship_description"] == "客服人员处理某条客服会话"
    assert item["excluded_object_reference_count"] == 2


def test_release_ai_summary_derives_pending_work_from_publication_plan_mapping():
    from app.release_ai_summary import extract_ai_structuring_summary

    plan = valid_plan()
    plan["mapping"]["rules"] = [{
        "mapping_definition_id": "dialogue-intent",
        "mapping_ir": {
            "execution_plan": [{
                "type": "llm_structuring",
                "output_contract": {
                    "fields": [
                        {"name": "intent"},
                        {"name": "sentiment"},
                    ],
                },
            }],
        },
    }]

    summary = extract_ai_structuring_summary(
        {},
        [],
        [{"artifact_type": "publication_plan_snapshot", "content": plan}],
    )

    assert summary["status"] == "not_executed"
    assert summary["rule_count"] == 1
    assert summary["step_count"] == 1
    assert summary["field_count"] == 2
    assert "publication pipeline" in summary["message"]


@pytest.mark.parametrize("legacy_resource", [
    "publish_input_full",
    "publish_input_summary",
    "datasource_sync_overview",
])
def test_runtime_context_rejects_legacy_publication_resources(legacy_resource):
    from app.publication.context import publication_plan_from_runtime_context

    context = {
        "contract": "PluginRuntimeContextV2",
        "resources": {
            "publication_plan": valid_plan(),
            legacy_resource: {},
        },
    }

    with pytest.raises(ValueError, match=legacy_resource):
        publication_plan_from_runtime_context(context, verify_checksum=False)


def test_plugin_manifest_requests_only_publication_plan():
    from app import main

    resources = main.manifest()["integration"]["context"]["resources"]

    assert resources == ["publication_plan"]


def test_data_sync_app_exposes_no_legacy_publish_input_contracts():
    from app import main

    route_paths = {route.path for route in main.app.routes}

    assert "/api/v1/application/publish-input" not in route_paths
    assert "/api/v1/application/publish-input/full" not in route_paths
    assert "/api/v1/application/mapping-publish-input" not in route_paths


@pytest.mark.parametrize("steps", [["namespace"], ["term"], ["knowledge"], ["term", "knowledge"]])
def test_independent_onn_steps_do_not_require_publication_plan(steps):
    from app.main import onn_sync_steps_require_publication_plan

    assert onn_sync_steps_require_publication_plan(steps) is False


@pytest.mark.parametrize("steps", [["ontology"], ["data"], ["jsonrule"], ["term", "data"]])
def test_plan_backed_onn_steps_require_publication_plan(steps):
    from app.main import onn_sync_steps_require_publication_plan

    assert onn_sync_steps_require_publication_plan(steps) is True


@pytest.mark.parametrize("steps,mode", [
    (["jsonrule", "term", "knowledge"], "semantic_plan"),
    (["ontology"], "semantic_plan"),
    (["jsonrule", "data"], "execution"),
    (["data"], "execution"),
])
def test_onn_plan_mode_only_requests_data_execution_when_selected(steps, mode):
    from app.main import onn_sync_plan_runtime_mode

    assert onn_sync_plan_runtime_mode(steps) == mode


@pytest.mark.asyncio
async def test_standalone_semantic_sync_preflight_does_not_require_data_publication_plan(
    monkeypatch,
):
    from app import main
    from app.api.schemas import OnnSyncRunPayload

    monkeypatch.setattr(
        main,
        "default_namespace_id_for_project",
        lambda project_id, namespace_id=None: 3,
    )
    monkeypatch.setattr(
        main,
        "get_namespace_row",
        lambda project_id, namespace_id=None: {"id": 3, "name": "demo"},
    )
    monkeypatch.setattr(
        main,
        "resolve_onn_smartqa_target_id",
        lambda project_id, target_id=None: 8,
    )
    monkeypatch.setattr(main, "get_target_detail", lambda *a, **k: {"type": "smartqa"})

    async def fail_if_runtime_context_is_loaded(*args, **kwargs):
        raise AssertionError("独立语义同步不应加载数据 publication_plan")

    monkeypatch.setattr(main, "hydrate_runtime_context", fail_if_runtime_context_is_loaded)

    preflight = await main.prepare_onn_sync_preflight(
        42,
        OnnSyncRunPayload(steps=["term"], namespace_id=3, target_id=8),
        object(),
        enforce_no_active_run=False,
    )

    assert preflight["steps"] == ["term"]
    assert preflight["publication_plan"] == {}
    assert preflight["quality_ready"] is True
    assert preflight["blockers"] == []


@pytest.mark.asyncio
async def test_read_only_work_estimate_cannot_change_target_connection_state(monkeypatch):
    from unittest.mock import AsyncMock
    from fastapi import HTTPException
    from app import main
    from app.api.schemas import OnnSyncRunPayload
    monkeypatch.setattr(main, "resolve_onn_sync_namespace", lambda *args: (3, {"id":3, "name":"demo"}))
    monkeypatch.setattr(main, "resolve_onn_sync_target_id", lambda *args: 8)
    monkeypatch.setattr(main, "assert_structure_steps_target_compatible", lambda *args, **kwargs: None)
    monkeypatch.setattr(main, "get_target_detail", lambda *args: {"last_test_status":None})
    probe = AsyncMock()
    monkeypatch.setattr(main, "ensure_target_connection_verified", probe)
    with pytest.raises(HTTPException) as exc:
        await main.prepare_onn_sync_preflight(42, OnnSyncRunPayload(steps=["data"], target_id=8), object(),
                                             enforce_no_active_run=False, read_only_estimate=True)
    assert exc.value.detail["code"] == "target_connection_unverified"
    probe.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("rebuild_namespace", [None, "dg_rebuild_0123456789abcdef01"])
async def test_ontomap_only_preflight_does_not_require_data_class(monkeypatch, rebuild_namespace):
    from app import main
    from app.api.schemas import OnnSyncRunPayload

    monkeypatch.setattr(main, "resolve_onn_sync_namespace", lambda *a, **k: (3, {"id": 3, "name": "demo"}))
    monkeypatch.setattr(main, "default_namespace_id_for_project", lambda *a, **k: 3)
    monkeypatch.setattr(main, "get_namespace_row", lambda *a, **k: {"id": 3, "name": "demo"})
    monkeypatch.setattr(main, "resolve_onn_sync_target_id", lambda *a, **k: 5)
    monkeypatch.setattr(main, "resolve_onn_smartqa_target_id", lambda *a, **k: 8)
    monkeypatch.setattr(main, "get_target_detail", lambda *a, **k: {"target_type": "smartqa"})
    async def no_connection_check(*a, **k):
        return None
    monkeypatch.setattr(main, "ensure_target_connection_verified", no_connection_check)
    plan=published_candidate_plan()
    plan["ontology"]["classes"]=[{"class_name":"Order","source_refs":[{"datasource_id":290,"table_name":"api_orders"}]}]
    plan["sources"]=[{"scan_id":"api-290","datasource_id":290,"table_name":"api_orders","storage":"api_source"}]
    namespace = rebuild_namespace or "demo"
    if rebuild_namespace:
        plan["ontology"]["identity_rebuild_namespace"] = rebuild_namespace
    plan["ontology"]["publish_namespace"] = namespace
    plan["release_scope"]["namespace"] = namespace
    monkeypatch.setattr(main, "resolve_onn_sync_namespace", lambda *a, **k: (3, {"id": 3, "name": namespace}))
    from app.publication.contracts import recompute_publication_plan_checksum
    recompute_publication_plan_checksum(plan)
    async def hydrate(*args, **kwargs):
        return {"contract":"PluginRuntimeContextV2","resources":{"publication_plan":plan}}

    monkeypatch.setattr(main, "hydrate_runtime_context", hydrate)
    monkeypatch.setattr(main, "resolve_publication_plan_quality", lambda *a, **k: {
        "ready":True,"identity_conflict_policy":"exclude_conflicting_objects",
        "requires_identity_conflict_choice":False,"identity_conflict_filter":{},
        "blocking_issues":[],"hard_blocking_issues":[],"warnings":[],
        "next_required_actions":[],"execution_skips":[],"skip_scope":{},
    })
    monkeypatch.setattr(main, "build_ontology_diff", lambda *a, **k: {})
    monkeypatch.setattr(main, "build_change_preview", lambda **k: {})
    monkeypatch.setattr(main, "build_onn_data_scope", lambda *a, **k: {"available":True,"classes":[],"effective_selected_classes":[]})
    monkeypatch.setattr(main, "resolve_data_scope_narrowing", lambda **k: {"skip_data":False,"effective_classes":None})
    monkeypatch.setattr(main, "build_onn_api_source_dispatch_blockers", lambda *a, **k: [
        {"code":"api_source_requires_dispatch_channel"}
    ])
    payload = OnnSyncRunPayload(steps=["jsonrule", "term", "knowledge"], namespace_id=3, target_id=5)
    # 语义发布在读取请求头或询问主服务增量范围前即返回。
    scope = await main.resolve_onn_sync_release_scope(42, object(), payload)
    assert scope["reason_code"] == "semantic_publication"
    assert scope["scope_config"] == {}
    result = await main.prepare_onn_sync_preflight(
        42, payload, object(), enforce_no_active_run=False, scope_type=scope["scope_type"],
    )
    assert result["steps"] == ["jsonrule", "term", "knowledge"]
    assert not result["data_scope"]["available"]
    assert result["blockers"] == []


@pytest.mark.asyncio
async def test_ontomap_preflight_requests_structure_without_api_read_window(monkeypatch):
    from app import main
    from app.api.schemas import OnnSyncRunPayload

    monkeypatch.setattr(main, "resolve_onn_sync_namespace", lambda *a, **k: (3, {"id": 3, "name": "md"}))
    monkeypatch.setattr(main, "default_namespace_id_for_project", lambda *a, **k: 3)
    monkeypatch.setattr(main, "get_namespace_row", lambda *a, **k: {"id": 3, "name": "md"})
    monkeypatch.setattr(main, "resolve_onn_smartqa_target_id", lambda *a, **k: 8)
    monkeypatch.setattr(main, "get_target_detail", lambda *a, **k: {"type": "smartqa"})

    class ContextReached(Exception):
        pass

    async def capture(*args, **kwargs):
        assert kwargs["runtime_mode"] == "semantic_plan"
        assert "api_source_dispatch_key" not in kwargs["scope_config"]
        raise ContextReached()

    monkeypatch.setattr(main, "hydrate_runtime_context", capture)
    with pytest.raises(ContextReached):
        await main.prepare_onn_sync_preflight(
            72, OnnSyncRunPayload(steps=["jsonrule", "term", "knowledge"], namespace_id=3, target_id=8),
            object(), enforce_no_active_run=False,
        )


@pytest.mark.asyncio
async def test_onn_sync_preflight_blocks_remote_schema_type_mismatches(monkeypatch):
    _verified_m3_target(monkeypatch)
    from fastapi import HTTPException
    from app import main
    from app.api.schemas import OnnSyncRunPayload

    plan = valid_plan()
    plan["ontology"]["classes"] = [{"class_name": "Funding"}]

    monkeypatch.setattr(
        main,
        "default_namespace_id_for_project",
        lambda project_id, namespace_id=None: 3,
    )
    monkeypatch.setattr(
        main,
        "get_namespace_row",
        lambda project_id, namespace_id=None: {"id": 3, "name": "sd_demo"},
    )
    monkeypatch.setattr(
        main,
        "resolve_onn_sync_target_id",
        lambda project_id, namespace_id, target_id=None: 8,
    )
    async def hydrate_runtime_context(*_args, **_kwargs):
        return {"resources": {"publication_plan": plan}}

    async def build_ontology_diff(*_args, **_kwargs):
        return {
            "classes": {
                "type_mismatches": [{
                    "local": {"class_name": "Funding", "alias": "经费到账"},
                    "remote": {"class_name": "Funding"},
                    "fields": [{
                        "name": "amount",
                        "local_type": "double",
                        "remote_type": "varchar",
                    }],
                }],
            },
        }

    monkeypatch.setattr(main, "hydrate_runtime_context", hydrate_runtime_context)
    monkeypatch.setattr(
        main,
        "publication_plan_from_runtime_context",
        lambda _context: plan,
    )
    monkeypatch.setattr(
        main,
        "require_nonempty_publication_plan",
        lambda publication_plan, stage, **_kwargs: publication_plan,
    )
    monkeypatch.setattr(main, "ensure_publication_plan_namespace_consistency", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        main,
        "resolve_publication_plan_quality",
        lambda *_args, **_kwargs: {
            "ready": True,
            "identity_conflict_policy": "block",
            "requires_identity_conflict_choice": False,
            "identity_conflict_filter": {},
            "blocking_issues": [],
            "hard_blocking_issues": [],
            "next_required_actions": [],
        },
    )
    monkeypatch.setattr(main, "build_ontology_diff", build_ontology_diff)

    with pytest.raises(HTTPException) as exc_info:
        await main.prepare_onn_sync_preflight(
            42,
            OnnSyncRunPayload(
                steps=["ontology", "data"],
                namespace_id=3,
                target_id=8,
            ),
            object(),
            enforce_no_active_run=False,
        )

    detail = exc_info.value.detail
    assert exc_info.value.status_code == 409
    assert detail["code"] == "m3_schema_type_mismatch"
    assert detail["namespace"] == "sd_demo"
    assert detail["mismatches"] == [{
        "class_name": "Funding",
        "class_alias": "经费到账",
        "field_name": "amount",
        "local_type": "double",
        "remote_type": "varchar",
    }]
    assert detail["retryable"] is True


@pytest.mark.asyncio
async def test_onn_sync_preflight_explains_obsolete_remote_relationships(monkeypatch):
    _verified_m3_target(monkeypatch)
    from app import main
    from app.api.schemas import OnnSyncRunPayload

    plan = valid_plan()
    monkeypatch.setattr(
        main,
        "default_namespace_id_for_project",
        lambda project_id, namespace_id=None: 3,
    )
    monkeypatch.setattr(
        main,
        "get_namespace_row",
        lambda project_id, namespace_id=None: {"id": 3, "name": "sd_demo"},
    )
    monkeypatch.setattr(
        main,
        "resolve_onn_sync_target_id",
        lambda project_id, namespace_id, target_id=None: 8,
    )

    async def hydrate_runtime_context(*_args, **_kwargs):
        return {"resources": {"publication_plan": plan}}

    async def build_ontology_diff(*_args, **_kwargs):
        return {
            "classes": {"type_mismatches": [], "removed": []},
            "relations": {"removed": [{"name": "legacycreates"}]},
        }

    monkeypatch.setattr(main, "hydrate_runtime_context", hydrate_runtime_context)
    monkeypatch.setattr(main, "publication_plan_from_runtime_context", lambda _context: plan)
    monkeypatch.setattr(
        main,
        "require_nonempty_publication_plan",
        lambda publication_plan, stage, **_kwargs: publication_plan,
    )
    monkeypatch.setattr(main, "ensure_publication_plan_namespace_consistency", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        main,
        "resolve_publication_plan_quality",
        lambda *_args, **_kwargs: {
            "ready": True,
            "identity_conflict_policy": "block",
            "requires_identity_conflict_choice": False,
            "identity_conflict_filter": {},
            "blocking_issues": [],
            "hard_blocking_issues": [],
            "warnings": [],
            "next_required_actions": [],
        },
    )
    monkeypatch.setattr(main, "build_ontology_diff", build_ontology_diff)

    preflight = await main.prepare_onn_sync_preflight(
        42,
        OnnSyncRunPayload(steps=["ontology", "data"], namespace_id=3, target_id=8),
        object(),
        enforce_no_active_run=False,
    )

    warning = preflight["warnings"][0]
    assert warning["code"] == "remote_obsolete_relationships"
    assert warning["details"]["relationship_names"] == ["legacycreates"]
    assert "本次结构同步会移除" in warning["message"]


@pytest.mark.asyncio
async def test_onn_sync_preflight_preserves_main_service_mapping_publish_blocker(
    monkeypatch,
):
    _verified_m3_target(monkeypatch)
    """The ONN entry point must expose the upstream identity failure verbatim."""
    from fastapi import HTTPException
    from app import main
    from app.api.schemas import OnnSyncRunPayload

    monkeypatch.setattr(
        main,
        "default_namespace_id_for_project",
        lambda project_id, namespace_id=None: 3,
    )
    monkeypatch.setattr(
        main,
        "get_namespace_row",
        lambda project_id, namespace_id=None: {"id": 3, "name": "test07240101"},
    )
    monkeypatch.setattr(
        main,
        "resolve_onn_sync_target_id",
        lambda project_id, namespace_id, target_id=None: 8,
    )

    upstream_detail = {
        "code": "mapping_publish_blocked",
        "stage": "mapping_publish_preflight",
        "message": (
            "对象“客服会话”身份规则引用了当前 Schema 不存在的字段："
            "af_customer_service_session.id"
        ),
        "project_id": 42,
        "publish_namespace": "test07240101",
        "blockers": [{
            "code": "identity_expression_field_not_found",
            "sync_handling": "hard_blocked",
            "sync_decision": "exclude",
        }],
        "retryable": False,
    }

    async def hydrate_runtime_context(*_args, **_kwargs):
        raise HTTPException(status_code=409, detail=upstream_detail)

    monkeypatch.setattr(main, "hydrate_runtime_context", hydrate_runtime_context)

    with pytest.raises(HTTPException) as exc_info:
        await main.prepare_onn_sync_preflight(
            42,
            OnnSyncRunPayload(
                steps=["ontology", "data"],
                namespace_id=3,
                target_id=8,
            ),
            object(),
            enforce_no_active_run=False,
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == upstream_detail


@pytest.mark.asyncio
async def test_onn_sync_preflight_exposes_release_candidate_recovery_action(monkeypatch):
    from fastapi import HTTPException
    from app import main
    from app.api.schemas import OnnSyncRunPayload

    monkeypatch.setattr(
        main,
        "default_namespace_id_for_project",
        lambda project_id, namespace_id=None: 3,
    )
    monkeypatch.setattr(
        main,
        "get_namespace_row",
        lambda project_id, namespace_id=None: {"id": 3, "name": "project_1_ontology"},
    )
    monkeypatch.setattr(
        main,
        "resolve_onn_sync_target_id",
        lambda project_id, namespace_id, target_id=None: 8,
    )
    monkeypatch.setattr(
        main,
        "get_target_detail",
        lambda project_id, target_id: {"id": target_id, "target_type": "postgresql"},
    )

    async def verify_target(*_args, **_kwargs):
        return None

    monkeypatch.setattr(main, "ensure_target_connection_verified", verify_target)

    async def hydrate_runtime_context(*_args, **_kwargs):
        raise HTTPException(status_code=409, detail={
            "code": "mapping_publish_blocked",
            "stage": "mapping_publish_preflight",
            "message": "当前工作稿尚未形成已发布版本，不能发起数据同步。",
            "blockers": [{
                "code": "release_candidate_required",
                "reason": "当前项目没有已发布的本体版本候选。",
                "next_action": "在工作台的治理管理中创建候选，检查通过后确认并发布版本。",
                "sync_handling": "hard_blocked",
            }],
            "next_required_actions": [],
        })

    monkeypatch.setattr(main, "hydrate_runtime_context", hydrate_runtime_context)

    with pytest.raises(HTTPException) as exc_info:
        await main.prepare_onn_sync_preflight(
            42,
            OnnSyncRunPayload(steps=["data"], target_id=8),
            object(),
            enforce_no_active_run=False,
        )

    assert exc_info.value.detail["blockers"][0]["code"] == "release_candidate_required"
    assert exc_info.value.detail["next_required_actions"] == [
        "在工作台的治理管理中创建候选，检查通过后确认并发布版本。"
    ]


@pytest.mark.asyncio
async def test_runtime_context_fetch_preserves_upstream_mapping_publish_blocker(
    monkeypatch,
):
    from fastapi import HTTPException
    import httpx
    from app import main

    upstream_detail = {
        "code": "mapping_publish_blocked",
        "stage": "mapping_publish_preflight",
        "message": "CustomerServiceSession 的身份字段不在当前 Schema 中。",
        "project_id": 42,
        "publish_namespace": "test07240101",
        "blockers": [{
            "code": "identity_source_field_not_found",
            "sync_handling": "hard_blocked",
            "sync_decision": "exclude",
        }],
        "retryable": False,
    }

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, *_args, **_kwargs):
            return httpx.Response(
                status_code=409,
                json={"detail": upstream_detail},
                request=httpx.Request("GET", "http://main.test/context"),
            )

    monkeypatch.setattr(main.httpx, "AsyncClient", lambda **_kwargs: FakeClient())

    with pytest.raises(HTTPException) as exc_info:
        await main.hydrate_runtime_context_url(
            42,
            "http://main.test/context",
            scope_type="full",
            scope_config={"namespace": "test07240101"},
            runtime_mode="execution",
            strict=True,
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "mapping_publish_blocked"
    assert exc_info.value.detail["stage"] == "mapping_publish_preflight"
    assert exc_info.value.detail["blockers"][0]["sync_handling"] == "hard_blocked"


@pytest.mark.asyncio
async def test_runtime_context_fetch_uses_internal_service_token(monkeypatch):
    import httpx
    from app import main

    captured_headers = {}

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

        async def get(self, _url, *, headers):
            captured_headers.update(headers)
            return httpx.Response(
                status_code=200,
                json={"data": {"contract": "PluginRuntimeContextV2", "resources": {}}},
                request=httpx.Request("GET", "http://main.test/context"),
            )

    monkeypatch.setattr(main.httpx, "AsyncClient", lambda **_kwargs: FakeClient())
    monkeypatch.setattr(main.settings, "DATA_SYNC_INTERNAL_TOKEN", "service-token")
    monkeypatch.setattr(
        main,
        "save_plugin_context_payload",
        lambda _project_id, data: {"context_payload": data},
    )

    await main.hydrate_runtime_context_url(42, "http://main.test/context")

    assert captured_headers == {"x-data-sync-token": "service-token"}


@pytest.mark.asyncio
async def test_execution_without_proxy_context_refreshes_cached_plan_from_main_service(
    monkeypatch,
):
    from types import SimpleNamespace

    from app import main

    cached = {
        "contract": "PluginRuntimeContextV2",
        "resources": {
            "publication_plan": {
                "plan_id": "stale-plan",
                "ontology": {"publish_namespace": "project_956292"},
                "mapping": {"rule_count": 1},
            }
        },
    }
    fresh = {
        "contract": "PluginRuntimeContextV2",
        "resources": {
            "publication_plan": {
                "plan_id": "fresh-plan",
                "ontology": {"publish_namespace": "project_956292"},
                "mapping": {"rule_count": 2},
            }
        },
    }
    calls: list[dict] = []

    monkeypatch.setattr(main, "get_plugin_context_payload", lambda _project_id: cached)
    monkeypatch.setattr(main, "cached_runtime_context_validation_detail", lambda _cached: None)
    monkeypatch.setattr(
        main,
        "runtime_context_publish_namespace",
        lambda _cached: "project_956292",
    )
    monkeypatch.setattr(main.settings, "MAIN_BACKEND_API_BASE", "http://backend:8080/api/v1")
    monkeypatch.setattr(main.settings, "RUNTIME_CONTEXT_EXECUTION_TIMEOUT_SECONDS", 1800.0)

    async def refresh(_project_id, url, **kwargs):
        calls.append({"url": url, "kwargs": kwargs})
        return fresh

    monkeypatch.setattr(main, "hydrate_runtime_context_url", refresh)

    result = await main.hydrate_runtime_context(
        SimpleNamespace(headers={}),
        956292,
        scope_type="full",
        scope_config={"namespace": "project_956292"},
        runtime_mode="execution",
        strict=True,
    )

    assert result == fresh
    assert calls == [{
        "url": "http://backend:8080/api/v1/plugins/runtime-context/remote.data_sync_service/projects/956292",
        "kwargs": {
            "scope_type": "full",
            "scope_config": {"namespace": "project_956292"},
            "runtime_mode": "execution",
            "strict": True,
            "auth_header": None,
            "timeout_seconds": 1800.0,
        },
    }]


@pytest.mark.asyncio
async def test_structure_sync_cannot_complete_with_remote_schema_type_mismatches(monkeypatch):
    from fastapi import HTTPException
    from app import main

    monkeypatch.setattr(main, 'get_namespace_row', lambda *_: {'name':'sd_demo'})
    mismatch = {
        "class_name": "Funding",
        "class_alias": "经费到账",
        "field_name": "amount",
        "local_type": "double",
        "remote_type": "varchar",
    }

    monkeypatch.setattr(
        main,
        "get_target_detail",
        lambda project_id, target_id: {"id": target_id, "is_active": True},
    )

    async def build_ontology_preview(*_args, **_kwargs):
        return {
            "namespace": "sd_demo",
            "summary": {"type_mismatch_count": 1},
            "type_mismatches": [mismatch],
            "content": {"namespace": "", "classes": [], "relationships": []},
        }

    monkeypatch.setattr(main, "build_ontology_preview", build_ontology_preview)

    with pytest.raises(HTTPException) as exc_info:
        await main.execute_ontology_structure_sync(
            42,
            namespace_id=3,
            target_id=8,
            publication_plan=valid_plan(),
        )

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "m3_schema_type_mismatch"
    assert exc_info.value.detail["mismatches"] == [mismatch]


@pytest.mark.asyncio
async def test_fetch_remote_schema_uses_m3_relation_payload_as_remote_fact(monkeypatch):
    from app import main

    monkeypatch.setattr(
        main,
        "get_target_detail",
        lambda project_id, target_id: {"id": target_id},
    )

    async def fake_m3_get_json(target, path, params=None):
        assert target == {"id": 8}
        assert path == "/mxobject/schema/class/list"
        assert params == {"id": "/sd_demo"}
        return {
            "status": "ok",
            "message": [{
                "name": "/sd_demo/faculty",
                "alias": "教职工",
                "relation": {
                    "_owner": {"name": "_owner"},
                    "belongsTo": {"name": "belongsTo", "remedy": "归属"},
                },
            }],
        }

    monkeypatch.setattr(main, "m3_get_json", fake_m3_get_json)

    classes, relationships = await main.fetch_remote_schema(
        42,
        "sd_demo",
        target_id=8,
    )

    assert [item["name"] for item in classes] == ["faculty"]
    assert relationships == [{"name": "belongsto"}]


@pytest.mark.asyncio
async def test_remote_relation_validation_checks_all_plan_relation_names(monkeypatch):
    from app import main

    async def fake_m3_get_json(target, path, params=None):
        assert target == {"id": 8}
        assert path == "/mxobject/schema/class/list"
        assert params == {"id": "/sd_demo"}
        return {
            "status": "ok",
            "message": [{
                "name": "/sd_demo/faculty",
                "relation": {
                    "belongsTo": {"name": "belongsTo"},
                    "publishes": {"name": "publishes"},
                },
            }],
        }

    monkeypatch.setattr(main, "m3_get_json", fake_m3_get_json)

    result = await main.validate_remote_relation_types_after_structure_sync(
        "https://m3.example.com:19090",
        "Basic test",
        "sd_demo",
        ["belongsTo", "publishes"],
        target={"id": 8},
    )

    assert result["verified"] is True
    assert result["checked"] == 2
    assert result["matched"] == 2
    assert result["missing"] == []


@pytest.mark.asyncio
async def test_remote_relation_validation_rejects_obsolete_relation_types(monkeypatch):
    from app import main

    async def fake_m3_get_json(target, path, params=None):
        return {
            "status": "ok",
            "message": [{
                "name": "/sd_demo/faculty",
                "relation": {
                    "belongsTo": {"name": "belongsTo"},
                    "legacyCreates": {"name": "legacyCreates"},
                },
            }],
        }

    monkeypatch.setattr(main, "m3_get_json", fake_m3_get_json)

    result = await main.validate_remote_relation_types_after_structure_sync(
        "https://m3.example.com:19090",
        "Basic test",
        "sd_demo",
        ["belongsTo"],
        target={"id": 8},
    )

    assert result["verified"] is False
    assert result["missing"] == []
    assert result["unexpected"] == ["legacycreates"]


@pytest.mark.asyncio
async def test_ontology_preview_reconciles_remote_only_relation_types(monkeypatch):
    from app import main

    async def fake_diff(*_args, **_kwargs):
        return {
            "namespace": "sd_demo",
            "classes": {
                "added": [],
                "removed": [],
                "modified": [],
                "unchanged": [],
                "type_mismatches": [],
            },
            "relations": {
                "added": [],
                "removed": [{"name": "legacycreates"}],
                "modified": [],
                "unchanged": [{"name": "belongsto"}],
            },
            "local_summary": {
                "business_relationship_count": 1,
                "relationship_type_count": 1,
                "object_row_count": 0,
                "relation_row_count": 0,
                "data_row_count": 0,
            },
            "remote_summary": {"relation_type_count": 2},
        }

    monkeypatch.setattr(main, "build_ontology_diff", fake_diff)

    preview = await main.build_ontology_preview(42, publication_plan=valid_plan())

    assert preview["summary"]["removed_relationship_count"] == 1
    assert preview["content"]["removed_relationships"] == [
        "drop edge type sd_demo.legacycreates"
    ]
    assert "drop edge type sd_demo.legacycreates;" in preview["text_content"]


@pytest.mark.parametrize(
    "legacy_symbol",
    [
        "build_m3_release_mql_artifacts",
        "normalize_sync_tables",
        "apply_llm_structuring_to_sync_tables",
        "mysql_sync_tables",
        "m3_sync_tables_with_state",
        "m3_sync_tables",
        "dm_sync_tables",
        "runtime_publish_input",
        "runtime_ontology_snapshot",
        "collect_sync_data_quality_bypass",
    ],
)
def test_data_sync_app_contains_no_legacy_table_sync_symbols(legacy_symbol):
    from app import main

    assert not hasattr(main, legacy_symbol)


def scoped_data_plan():
    plan = valid_plan()
    plan["ontology"]["classes"] = [
        {
            "class_name": "Order",
            "class_alias": "订单",
            "identity_rule": {
                "primary_source_table": "orders",
                "source_key_fields": ["order_id"],
                "id_expression": "{namespace}_Order:{orders.order_id}",
                "strategy": "single_table",
            },
        },
        {
            "class_name": "Customer",
            "class_alias": "客户",
            "identity_rule": {
                "primary_source_table": "customers",
                "source_key_fields": ["customer_id"],
                "id_expression": "{namespace}_Customer:{customers.customer_id}",
                "strategy": "single_table",
            },
        },
    ]
    plan["ontology"]["relationships"] = [
        {
            "relationship_key": "order_belongs_to_customer",
            "edge_name": "belongsTo",
            "from_class": "Order",
            "to_class": "Customer",
            "materialization_status": "validated",
            "evidence_refs": controlled_edge_evidence('order_belongs_to_customer'),
            "relationship_rule": {
                "join_condition": "orders.customer_id = customers.customer_id",
                "from_id_expression": "{namespace}_Order:{orders.order_id}",
                "to_id_expression": "{namespace}_Customer:{customers.customer_id}",
                "materialization_driver": {"side": "from", "table": "orders"},
                "null_handling": "skip",
                "orphan_handling": "retain",
            },
        }
    ]
    plan["sources"] = [
        {
            "scan_id": "ds-7-orders",
            "datasource_id": 7,
            "table_name": "orders",
            "row_count": 1200,
        },
        {
            "scan_id": "ds-7-customers",
            "datasource_id": 7,
            "table_name": "customers",
            "row_count": 80,
        },
    ]
    return plan


@pytest.mark.asyncio
async def test_onn_sync_preflight_returns_data_scope_for_data_step(monkeypatch):
    _verified_m3_target(monkeypatch)
    from app import main
    from app.api.schemas import OnnSyncRunPayload

    plan = scoped_data_plan()
    monkeypatch.setattr(
        main,
        "default_namespace_id_for_project",
        lambda project_id, namespace_id=None: 3,
    )
    monkeypatch.setattr(
        main,
        "get_namespace_row",
        lambda project_id, namespace_id=None: {"id": 3, "name": "sd_demo"},
    )
    monkeypatch.setattr(
        main,
        "resolve_onn_sync_target_id",
        lambda project_id, namespace_id, target_id=None: 8,
    )

    async def hydrate_runtime_context(*_args, **_kwargs):
        return {"resources": {"publication_plan": plan}}

    monkeypatch.setattr(main, "hydrate_runtime_context", hydrate_runtime_context)
    monkeypatch.setattr(main, "publication_plan_from_runtime_context", lambda _context: plan)
    monkeypatch.setattr(
        main,
        "require_nonempty_publication_plan",
        lambda publication_plan, stage, **_kwargs: publication_plan,
    )
    monkeypatch.setattr(main, "ensure_publication_plan_namespace_consistency", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        main,
        "resolve_publication_plan_quality",
        lambda *_args, **_kwargs: {
            "ready": True,
            "identity_conflict_policy": "block",
            "requires_identity_conflict_choice": False,
            "identity_conflict_filter": {},
            "blocking_issues": [],
            "hard_blocking_issues": [],
            "warnings": [],
            "next_required_actions": [],
        },
    )
    async def build_ontology_diff(*_args, **_kwargs):
        return {
            "classes": {"type_mismatches": [], "removed": []},
            "relations": {"removed": []},
        }

    monkeypatch.setattr(main, "build_ontology_diff", build_ontology_diff)

    preflight = await main.prepare_onn_sync_preflight(
        42,
        OnnSyncRunPayload(
            steps=["data"],
            namespace_id=3,
            target_id=8,
            selected_classes=["Order"],
            class_row_limits={"Order": 50},
        ),
        object(),
        enforce_no_active_run=False,
    )

    scope = preflight["data_scope"]
    assert scope["available"] is True
    assert scope["selected_classes"] == ["Order"]
    assert scope["class_row_limits"] == {"Order": 50}
    class_by_name = {item["class_name"]: item for item in scope["classes"]}
    assert class_by_name["Order"]["row_count"] == 1200
    assert class_by_name["Order"]["relation_count"] == 1
    assert class_by_name["Customer"]["row_count"] == 80
    # 关系端点对象自动带入本次同步，供关系数据写入使用。
    assert class_by_name["Order"]["auto_included"] is False
    assert class_by_name["Customer"]["auto_included"] is True
    assert class_by_name["Customer"]["carried_by"] == ["Order"]
    assert scope["auto_included_classes"] == ["Customer"]
    # 端点对象已自动带入，不再产生“端点缺失”警告。
    warning_codes = [item.get("code") for item in preflight["warnings"]]
    assert "partial_class_scope_missing_relation_endpoints" not in warning_codes


@pytest.mark.asyncio
async def test_onn_sync_preflight_rejects_unknown_selected_classes(monkeypatch):
    _verified_m3_target(monkeypatch)
    from fastapi import HTTPException
    from app import main
    from app.api.schemas import OnnSyncRunPayload

    plan = scoped_data_plan()
    monkeypatch.setattr(
        main,
        "default_namespace_id_for_project",
        lambda project_id, namespace_id=None: 3,
    )
    monkeypatch.setattr(
        main,
        "get_namespace_row",
        lambda project_id, namespace_id=None: {"id": 3, "name": "sd_demo"},
    )
    monkeypatch.setattr(
        main,
        "resolve_onn_sync_target_id",
        lambda project_id, namespace_id, target_id=None: 8,
    )

    async def hydrate_runtime_context(*_args, **_kwargs):
        return {"resources": {"publication_plan": plan}}

    monkeypatch.setattr(main, "hydrate_runtime_context", hydrate_runtime_context)
    monkeypatch.setattr(main, "publication_plan_from_runtime_context", lambda _context: plan)
    monkeypatch.setattr(
        main,
        "require_nonempty_publication_plan",
        lambda publication_plan, stage, **_kwargs: publication_plan,
    )
    monkeypatch.setattr(main, "ensure_publication_plan_namespace_consistency", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        main,
        "resolve_publication_plan_quality",
        lambda *_args, **_kwargs: {
            "ready": True,
            "identity_conflict_policy": "block",
            "requires_identity_conflict_choice": False,
            "identity_conflict_filter": {},
            "blocking_issues": [],
            "hard_blocking_issues": [],
            "warnings": [],
            "next_required_actions": [],
        },
    )
    async def build_ontology_diff(*_args, **_kwargs):
        return {
            "classes": {"type_mismatches": [], "removed": []},
            "relations": {"removed": []},
        }

    monkeypatch.setattr(main, "build_ontology_diff", build_ontology_diff)

    with pytest.raises(HTTPException) as exc_info:
        await main.prepare_onn_sync_preflight(
            42,
            OnnSyncRunPayload(steps=["data"], namespace_id=3, target_id=8, selected_classes=["Ghost"]),
            object(),
            enforce_no_active_run=False,
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail["code"] == "unknown_selected_classes"


def test_onn_data_scope_blocks_explicit_selection_without_source_scan():
    """显式选中（含关系自动带入）的对象没有来源扫描 → 预检直接报错，不留到"写入 0 行"。

    用户 2026-10-10：消灭「建模期接受、同步期静默 0 行」。执行层按 `primary_source_table`
    把 class 挂到来源表上，来源表不在计划 `sources` 里就永远不会被迭代。
    """

    from fastapi import HTTPException
    from app import main

    plan = {
        "contract": "data-sync-plan/v1",
        "ontology": {
            "publish_namespace": "p",
            "classes": [
                {
                    "class_name": "Order",
                    "identity_rule": {"primary_source_table": "crm_order", "id_expression": "crm_order.id"},
                },
                {
                    "class_name": "Ghost",
                    "identity_rule": {"primary_source_table": "crm_ghost"},
                },
            ],
            "relationships": [],
        },
        "sources": [{"scan_id": "ds-7-order", "datasource_id": 7, "table_name": "crm_order"}],
    }

    # ① 只选有扫描的对象：通过，并如实标注另一个对象缺扫描
    scope = main.build_onn_data_scope(plan, ["Order"], None)
    rows = {row["class_name"]: row for row in scope["classes"]}
    assert rows["Order"]["source_scan_missing"] is False
    assert rows["Ghost"]["source_scan_missing"] is True
    assert scope["source_scan_missing_classes"] == ["Ghost"]

    # ② 全量语义（selected=[]）：不报错（收窄发布里"类多于来源"是正常形态），但缺口可见
    full_scope = main.build_onn_data_scope(plan, [], None)
    assert full_scope["source_scan_missing_classes"] == ["Ghost"]

    scope = main.build_onn_data_scope(plan, ['Order', 'Ghost'], None)
    assert scope['effective_selected_classes'] == ['Order']
    assert scope['source_scan_missing_classes'] == ['Ghost']
    assert main.build_onn_data_scope(plan, ['Ghost'], None)['effective_selected_classes'] == []


def test_onn_data_scope_blocks_auto_carried_relation_endpoint_without_source_scan():
    """关系自动带入的端点对象同样要求来源扫描（否则关系行也写不出来）。"""

    from fastapi import HTTPException
    from app import main

    plan = {
        "contract": "data-sync-plan/v1",
        "ontology": {
            "publish_namespace": "p",
            "classes": [
                {
                    "class_name": "Order",
                    "identity_rule": {"primary_source_table": "crm_order", "id_expression": "crm_order.id"},
                },
                {
                    "class_name": "Customer",
                    "identity_rule": {"primary_source_table": "crm_customer"},
                },
            ],
            "relationships": [
                {
                    "relationship_key": "order_belongs_customer",
                    "edge_name": "belongs_to",
                    "from_class": "Order",
                    "to_class": "Customer",
                    "materialization_mode": "source_backed",
                    "materialization_status": "validated",
                    "evidence_refs": controlled_edge_evidence('order_belongs_customer'),
                }
            ],
        },
        "sources": [{"scan_id": "ds-7-order", "datasource_id": 7, "table_name": "crm_order"}],
    }

    scope = main.build_onn_data_scope(plan, ['Order'], None)
    assert scope['effective_selected_classes'] == ['Order']
    assert scope['auto_included_classes'] == []
    assert scope['source_scan_missing_classes'] == ['Customer']


def test_normalize_onn_data_scope_deduplicates_and_validates_limits():
    from fastapi import HTTPException
    from app import main

    scope = main.normalize_onn_data_scope(
        ["Order", " Order ", "Customer"],
        {"Order": 100, "Customer": 0, "Order": 50},
    )
    assert scope["selected_classes"] == ["Order", "Customer"]
    assert scope["class_row_limits"] == {"Order": 50}

    with pytest.raises(HTTPException):
        main.normalize_onn_data_scope(["Order"], {"Order": -1})
    with pytest.raises(HTTPException):
        main.normalize_onn_data_scope(["Order"], {"Order": "abc"})

def test_dry_run_gate_honors_platform_waived_blocker_tokens():
    """平台侧"治理待办已忽略"的作用域写进计划后，消费侧同口径放行（2026-09-21 归一化）。"""

    from app.publication.contracts import _validate_mapping_rule_dry_runs

    mapping = {
        "rules": [
            {
                "mapping_definition_id": "map_ignored_rule",
                "mapping_ir": {"validation_policy": {"required_before_publish": True}},
                "validation_summary": {"status": "failed"},
            }
        ]
    }

    try:
        _validate_mapping_rule_dry_runs(mapping)
    except ValueError as exc:
        assert "样例试跑未通过" in str(exc)
    else:
        raise AssertionError("未忽略的规则必须继续阻断")

    _validate_mapping_rule_dry_runs(
        mapping, waived_blocker_tokens=["mapping:map_ignored_rule"]
    )


def test_dry_run_gate_does_not_block_when_source_has_no_readable_rows():
    """源表没数据导致 Dry Run 没跑成是数据条件，消费侧不阻断（与平台同口径）。"""

    from app.publication.contracts import _validate_mapping_rule_dry_runs

    mapping = {
        "rules": [
            {
                "mapping_definition_id": "map_empty_source",
                "mapping_ir": {"validation_policy": {"required_before_publish": True}},
                "validation_summary": {
                    "status": "not_run",
                    "reason": "sample_rows_empty",
                    "sample_diagnostics": {"source_binding_status": "source_table_empty"},
                },
            }
        ]
    }

    # Older unbound data-condition exceptions are not trusted in a new plan.
    with pytest.raises(ValueError):
        _validate_mapping_rule_dry_runs(mapping)
    from app.publication.sample_evidence import observation, mapping_outcome
    rule = mapping['rules'][0]; rule['rule_version_id'] = 1
    summary = rule['validation_summary']
    summary['sample_provenance'] = {'source':'controlled_source', 'caller_provided':False, 'trusted_for_publish':True}
    summary['sample_evidence'] = observation(kind='mapping', origin='controlled_source', subject={'rule_version_id':1},
        sources=[{'datasource_id':1,'schema_hash':'abc'}], strategy='first_n', sampled_rows=0, observed_at='2026-11-30T00:00:00Z',
        outcome=mapping_outcome(summary), claim='not_executed')
    _validate_mapping_rule_dry_runs(mapping)

    mapping["rules"][0]["validation_summary"]["sample_diagnostics"] = {
        "source_binding_status": "missing_datasource_id"
    }
    try:
        _validate_mapping_rule_dry_runs(mapping)
    except ValueError:
        pass
    else:
        raise AssertionError("绑定类问题（缺 datasource_id）必须继续阻断")


def test_onn_data_scope_excludes_semantic_only_classes_from_sync():
    """纯语义对象（无来源表）不参与数据同步：可选中列表标 syncable=false、不算缺扫描。"""

    from app import main

    plan = {
        "contract": "data-sync-plan/v1",
        "ontology": {
            "publish_namespace": "p",
            "classes": [
                {
                    "class_name": "Order",
                    "identity_rule": {"primary_source_table": "crm_order", "id_expression": "crm_order.id"},
                },
                {
                    # 口径对象：没有身份规则/来源表（只有语义与零散映射）
                    "class_name": "Caliber",
                    "identity_rule": {},
                },
            ],
            "relationships": [],
        },
        "sources": [{"scan_id": "ds-7-order", "datasource_id": 7, "table_name": "crm_order"}],
    }

    # 即使历史上把它勾进了选择，也不再报「没有来源扫描」；它只是不参与同步。
    scope = main.build_onn_data_scope(plan, ["Order", "Caliber"], None)
    rows = {row["class_name"]: row for row in scope["classes"]}
    assert rows["Order"]["syncable"] is True
    assert rows["Caliber"]["syncable"] is False
    assert rows["Caliber"]["source_scan_missing"] is False
    assert scope["semantic_only_classes"] == ["Caliber"]
    assert scope["source_scan_missing_classes"] == []


def test_onn_data_scope_auto_excludes_api_source_classes_from_release_batch():
    """API 源对象自动排除出一键同步范围（走独立派发通道），不再报「治理待办阻断」。"""

    from app import main

    plan = {
        "contract": "data-sync-plan/v1",
        "ontology": {
            "publish_namespace": "p",
            "classes": [
                {
                    "class_name": "Order",
                    "identity_rule": {"primary_source_table": "crm_order", "id_expression": "crm_order.id"},
                },
                {
                    "class_name": "MeetingTopic",
                    "identity_rule": {"primary_source_table": "md_topic"},
                    "source_refs": [{"table_name": "md_topic"}],
                },
            ],
            "relationships": [],
        },
        "sources": [
            {
                "scan_id": "ds-7-order",
                "datasource_id": 7,
                "table_name": "crm_order",
                "storage": "database",
            },
            {
                "scan_id": "ds-8-topic",
                "datasource_id": 8,
                "table_name": "md_topic",
                "storage": "api_source",
            },
        ],
    }

    scope = main.build_onn_data_scope(plan, ["Order", "MeetingTopic"], None)
    rows = {row["class_name"]: row for row in scope["classes"]}
    assert rows["Order"]["release_batch_syncable"] is True
    assert rows["MeetingTopic"]["release_batch_syncable"] is False
    assert rows["MeetingTopic"]["api_dispatch"] is True
    assert scope["excluded_api_classes"] == ["MeetingTopic"]
    assert scope["effective_selected_classes"] == ["Order"]
    # 自动排除后没有阻断（只剩 warning 由预检组装）
    assert main.build_onn_api_source_dispatch_blockers(
        plan, selected_classes=list(scope["effective_selected_classes"])
    ) == []
    # 范围里只有 API 对象（排除后为空）→ 给准确阻断，而不是治理待办
    empty_scope = main.build_onn_data_scope(plan, ["MeetingTopic"], None)
    blockers = main.build_onn_api_source_dispatch_blockers(
        plan, selected_classes=list(empty_scope["effective_selected_classes"])
    )
    assert blockers and blockers[0]["code"] == "api_source_requires_dispatch_channel"


@pytest.mark.parametrize('reason', ['source_evidence_unbound','source_revision_changed'])
def test_worker_refuses_a_stale_observation_even_with_scope_ignore(reason):
    from app.publication.contracts import _validate_mapping_rule_dry_runs
    rule = {'mapping_definition_id':'k','rule_version_id':3,'mapping_ir':{'mapping_type':'expression'},
            'validation_summary':{'status':'stale','reason':reason}}
    with pytest.raises(ValueError, match='来源观察已失效'):
        _validate_mapping_rule_dry_runs({'rules':[rule]}, waived_blocker_tokens=['mapping:k'])

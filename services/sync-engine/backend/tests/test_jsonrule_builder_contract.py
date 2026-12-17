import hashlib
import importlib
import json

import pytest


main = importlib.import_module("app.main")
from app.targets.smartqa.jsonrule import build_jsonrule_from_snapshot
from app.targets.m3.schema import resolve_relation_edge_names
from app.targets.sql.relational_jsonrule import build_relational_jsonrule


@pytest.mark.parametrize(
    ("constraints", "expected_suffix"),
    [
        (
            {"enum_dictionary": {"items": [{"value": "020", "label": "在运"}, {"value": 0}], "completeness": "confirmed"},
             "enum": ["未转换源值"]},
            "（可选值：020＝在运、0）",
        ),
        (
            {"enum_dictionary": {"items": [{"value": "在运", "label": "在运"}, {"value": "停运"}], "completeness": "confirmed"}},
            "（可选值：在运、停运）",
        ),
        (
            {"enum_dictionary": {"items": [{"value": False, "label": "暂不可用"}], "completeness": "observed"}},
            "（样本已观察值：false＝暂不可用）",
        ),
        (
            {"enum": [20, 31], "enum_dictionary": {"items": [{"value": 20, "label": "在运"}], "completeness": "observed"}},
            "（可选值：20、31）（样本已观察值：20＝在运）",
        ),
        ({"enum": [0, 20]}, "（可选值：0、20）"),
    ],
)
def test_frozen_enum_descriptions_are_shared_by_graph_direct_and_m3(constraints, expected_suffix):
    body = "馈线的运行状态（以调度记录为准）"
    attribute = {
        "field_name": "status",
        "alias": "运行状态",
        "canonical_type": "varchar",
        "description": f"{body}（值域：旧值＝退役（历史））",
        "constraint_spec": constraints,
    }
    class_def = {"class_name": "feeder", "attributes": [attribute]}
    snapshot = {"classes": [class_def]}

    graph, _ = build_jsonrule_from_snapshot(snapshot, "demo")
    direct, _ = build_relational_jsonrule(snapshot)
    for jsonrule in (graph, direct):
        status = next(item for item in jsonrule["classDefs"][0]["attrs"] if item["name"] == "status")
        assert status["showName"] == "运行状态"
        assert status["desc"] == body + expected_suffix
        assert "enum_dictionary" not in status
    assert next(field[2] for field in main.build_m3_class_fields(class_def) if field[0] == "status") == body + expected_suffix
    assert attribute["description"] == f"{body}（值域：旧值＝退役（历史））"


def test_jsonrule_keeps_short_attribute_name_and_enum_values_in_description():
    snapshot = {
        "classes": [
            {
                "class_name": "Order",
                "class_alias": "订单",
                "attributes": [
                    {
                        "name": "status",
                        "field_name": "status",
                        "alias": "订单状态",
                        "description": "订单当前处理状态（可选值：待支付、已支付、已取消）",
                        "type": "string",
                    }
                ],
            }
        ],
        "relationships": [],
    }

    jsonrule, _summary = build_jsonrule_from_snapshot(snapshot, "demo")

    status_attr = jsonrule["classDefs"][0]["attrs"][0]
    assert status_attr["showName"] == "订单状态"
    assert status_attr["desc"] == "订单当前处理状态（可选值：待支付、已支付、已取消）"

    m3_fields = main.build_m3_class_fields(snapshot["classes"][0])
    status_field = next(field for field in m3_fields if field[0] == "status")
    assert status_field[2] == "订单当前处理状态（可选值：待支付、已支付、已取消）"


def test_jsonrule_strips_internal_evidence_qualifier_from_description():
    snapshot = {
        "classes": [
            {
                "class_name": "Order",
                "class_alias": "订单",
                "attributes": [
                    {
                        "name": "status",
                        "field_name": "status",
                        "alias": "订单状态",
                        "description": "订单状态（样本已观察值：待支付、已支付；完整值域证据不足）",
                        "type": "string",
                    },
                    {
                        "name": "remark",
                        "field_name": "remark",
                        "alias": "备注",
                        "description": "数据不足以支撑该字段语义识别",
                        "type": "string",
                    },
                ],
            }
        ],
        "relationships": [],
    }

    jsonrule, _summary = build_jsonrule_from_snapshot(snapshot, "demo")
    attrs = {a["name"]: a for a in jsonrule["classDefs"][0]["attrs"]}

    # 证据限定语去掉，保留业务值域；「样本已观察值」中性化为「样本值」
    assert attrs["status"]["desc"] == "订单状态（样本值：待支付、已支付）"
    # 占位话术回退到业务兜底（alias）
    assert attrs["remark"]["desc"] == "备注"

    m3_fields = main.build_m3_class_fields(snapshot["classes"][0])
    m3_map = {field[0]: field[2] for field in m3_fields}
    assert m3_map["status"] == "订单状态（样本值：待支付、已支付）"
    assert m3_map["remark"] == "备注"


def test_jsonrule_preserves_hidden_attribute_definition_without_enabling_it():
    snapshot = {
        "classes": [
            {
                "class_name": "Order",
                "attributes": [
                    {"name": "id", "field_name": "id", "type": "string"},
                    {
                        "name": "legacy_note",
                        "field_name": "legacy_note",
                        "alias": "历史备注",
                        "type": "string",
                        "enable": False,
                    },
                ],
            }
        ],
        "relationships": [],
    }

    jsonrule, summary = build_jsonrule_from_snapshot(snapshot, "demo")

    attrs = {item["name"]: item for item in jsonrule["classDefs"][0]["attrs"]}
    assert summary["attribute_count"] == 2
    assert attrs["legacy_note"]["enable"] is False


def test_graph_form_marks_exactly_one_primary_key_per_class():
    """图谱形态使用 M3 的真实 varchar id，每类恰好一个 primaryKey。"""

    snapshot = {
        "classes": [
            {
                "class_name": "Customer",
                "class_alias": "客户",
                "attributes": [
                    {"name": "id", "field_name": "id", "type": "string", "is_primary": True},
                    {"name": "name", "field_name": "name", "alias": "客户名", "type": "string"},
                ],
            },
            {
                "class_name": "Order",
                "class_alias": "订单",
                "attributes": [
                    {"name": "id", "field_name": "id", "type": "string"},
                    {"name": "amount", "field_name": "amount", "alias": "金额", "type": "double"},
                ],
            },
            {
                "class_name": "Ticket",
                "class_alias": "工单",
                "attributes": [
                    {"name": "subject", "field_name": "subject", "alias": "主题", "type": "string"},
                    {"name": "level", "field_name": "level", "alias": "级别", "type": "string"},
                ],
            },
        ],
        "relationships": [],
    }

    jsonrule, _summary = build_jsonrule_from_snapshot(snapshot, "demo")

    for class_def in jsonrule["classDefs"]:
        keys = [attr["name"] for attr in class_def["attrs"] if attr.get("primaryKey")]
        assert len(keys) == 1, (class_def["name"], keys)

    by_name = {class_def["name"]: class_def for class_def in jsonrule["classDefs"]}
    assert [a["name"] for a in by_name["/demo/customer"]["attrs"] if a["primaryKey"]] == ["id"]
    # 业务主键标记不改变 M3 对象身份。
    assert [a["name"] for a in by_name["/demo/f_order"]["attrs"] if a["primaryKey"]] == ["id"]
    # 本地无 id 时补齐 M3 自带的对象 id，不把任意业务字段当身份。
    assert [a["name"] for a in by_name["/demo/ticket"]["attrs"] if a["primaryKey"]] == ["id"]


@pytest.mark.parametrize("business_type", ["text", "bigint", "string"])
def test_graph_primary_key_matches_m3_identity_without_retyping_business_fields(business_type):
    snapshot = {"classes": [{"class_name": "institution", "attributes": [
        {"field_name": "institution_name", "type": business_type, "is_primary": True},
    ]}]}
    jsonrule, _ = build_jsonrule_from_snapshot(snapshot, "guangdiansuo2")
    attrs = {attr["name"]: attr for attr in jsonrule["classDefs"][0]["attrs"]}
    assert attrs["id"]["primaryKey"] is True
    assert attrs["id"]["type"] == "varchar"
    assert attrs["institution_name"]["primaryKey"] is False
    assert attrs["institution_name"]["bizzKey"] is True
    assert attrs["institution_name"]["type"] == {"string": "varchar"}.get(business_type, business_type)


def _duplicate_relationships():
    return [
        {
            "relationship_key": "customer_places_order",
            "edge_name": "has",
            "from_class": "Customer",
            "to_class": "Order",
            "materialization_mode": "source_backed",
            "materialization_status": "validated",
            "relationship_rule": {"materialization_driver": {"table": "orders"}},
        },
        {
            "relationship_key": "order_has_item",
            "edge_name": "has",
            "from_class": "Order",
            "to_class": "Item",
            "materialization_mode": "source_backed",
            "materialization_status": "validated",
            "relationship_definition": {"materialization_driver": {"table": "orders"}},
            "relationship_rule": {"materialization_driver": {"table": "orders"}},
        },
        {
            "relationship_key": "order_triggers_refund",
            "edge_name": "triggers",
            "from_class": "Order",
            "to_class": "Refund",
            "materialization_mode": "source_backed",
            "materialization_status": "validated",
            "relationship_definition": {"materialization_driver": {"table": "orders"}},
            "relationship_rule": {"materialization_driver": {"table": "orders"}},
        },
    ]


def test_jsonrule_keeps_all_relationships_when_semantic_edge_names_repeat():
    relationships = _duplicate_relationships()
    expected_names = resolve_relation_edge_names(relationships)
    snapshot = {
        "classes": [{"class_name": name} for name in ("Customer", "Order", "Item", "Refund")],
        "relationships": relationships,
    }

    jsonrule, summary = build_jsonrule_from_snapshot(snapshot, "demo")

    assert summary["relationship_count"] == len(relationships)
    assert list(jsonrule["relationshipDefs"]) == expected_names
    assert [
        item["relationType"] for item in jsonrule["relationshipDefs"].values()
    ] == expected_names


def test_jsonrule_keeps_semantic_only_relationship_structure():
    snapshot = {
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
                "relationship_rule": {
                    "materialization_driver": {"table": "orders"},
                },
            },
        ],
    }

    jsonrule, summary = build_jsonrule_from_snapshot(snapshot, "demo")

    assert summary["relationship_count"] == 2
    assert list(jsonrule["relationshipDefs"]) == resolve_relation_edge_names(
        snapshot["relationships"]
    )


def test_relation_name_resolver_bounds_long_valid_edge_names_for_all_targets():
    relationships = [{
        "relationship_key": "service_conversation_link_originates_from_customer_service_session",
        "edge_name": "service_conversation_link_originates_from_customer_service_session",
        "from_class": "ServiceConversationLink",
        "to_class": "CustomerServiceSession",
        "materialization_mode": "source_backed",
        "materialization_status": "validated",
        "relationship_rule": {"materialization_driver": {"table": "service_links"}},
    }]

    resolved = resolve_relation_edge_names(relationships)
    snapshot = {
        "classes": [
            {"class_name": "ServiceConversationLink"},
            {"class_name": "CustomerServiceSession"},
        ],
        "relationships": relationships,
    }
    jsonrule, summary = build_jsonrule_from_snapshot(snapshot, "demo")

    assert len(resolved) == 1
    assert len(resolved[0]) <= 64
    assert resolved[0].startswith("service_conversation_link_originates_from_customer")
    assert list(jsonrule["relationshipDefs"]) == resolved
    assert summary["relationship_count"] == 1


def test_jsonrule_omits_legacy_semantic_only_relationship_without_definition():
    snapshot = {
        "classes": [
            {"class_name": "Order"},
            {"class_name": "Customer"},
        ],
        "relationships": [{
            "relationship_key": "order_customer_semantics",
            "edge_name": "belongsTo",
            "from_class": "Order",
            "to_class": "Customer",
            "materialization_mode": "semantic_only",
            "materialization_status": "not_required",
        }],
    }

    jsonrule, summary = build_jsonrule_from_snapshot(snapshot, "demo")

    assert summary["relationship_count"] == 1
    assert list(jsonrule["relationshipDefs"]) == ["belongsto"]


@pytest.mark.parametrize(
    ("identity_field", "identity_value"),
    [("relationship_key", "stable_key_only"), ("edge_name", "named_edge_only")],
)
def test_jsonrule_accepts_either_relationship_identity_field(identity_field, identity_value):
    relationship = {
        identity_field: identity_value,
        "from_class": "Order",
        "to_class": "Customer",
        "materialization_mode": "semantic_only",
    }
    snapshot = {
        "classes": [{"class_name": "Order"}, {"class_name": "Customer"}],
        "relationships": [relationship],
    }

    jsonrule, summary = build_jsonrule_from_snapshot(snapshot, "demo")

    assert summary["relationship_count"] == 1
    assert list(jsonrule["relationshipDefs"]) == [identity_value.lower()]


def test_jsonrule_skips_relationship_with_endpoint_missing_from_class_definitions():
    snapshot = {
        "classes": [{"class_name": "Order"}],
        "relationships": [{
            "relationship_key": "order_missing_customer",
            "edge_name": "belongsTo",
            "from_class": "Order",
            "to_class": "Customer",
            "materialization_mode": "semantic_only",
        }],
    }

    jsonrule, summary = build_jsonrule_from_snapshot(snapshot, "demo")

    assert jsonrule["relationshipDefs"] == {}
    assert summary["relationship_count"] == 0


def test_jsonrule_keeps_pending_relationship_while_publication_gate_rejects_it():
    snapshot = {
        "classes": [
            {"class_name": "Order"},
            {"class_name": "Customer"},
        ],
        "relationships": [{
            "relationship_key": "pending_order_customer",
            "edge_name": "belongsTo",
            "from_class": "Order",
            "to_class": "Customer",
            "materialization_mode": "source_backed",
            "materialization_status": "pending",
            "relationship_rule": {
                "materialization_driver": {"table": "orders"}
            },
        }],
    }

    jsonrule, summary = build_jsonrule_from_snapshot(snapshot, "demo")

    assert summary["relationship_count"] == 1
    assert list(jsonrule["relationshipDefs"]) == ["belongsto"]


@pytest.mark.parametrize(
    "realization",
    ["semantic_only", "deferred", "materialize"],
)
def test_jsonrule_keeps_relationships_without_source_data_for_every_realization(realization):
    relationship = {
        "relationship_key": f"customer_{realization}_order",
        "edge_name": "places",
        "from_class": "Customer",
        "to_class": "Order",
        "materialization_mode": realization,
        "materialization_status": "pending",
    }
    snapshot = {
        "classes": [{"class_name": "Customer"}, {"class_name": "Order"}],
        "relationships": [relationship],
    }

    jsonrule, summary = build_jsonrule_from_snapshot(snapshot, "demo")

    name = resolve_relation_edge_names([relationship])[0]
    assert summary["relationship_count"] == 1
    assert jsonrule["relationshipDefs"][name]["fromClass"] == "/demo/customer"
    assert jsonrule["relationshipDefs"][name]["toClass"] == "/demo/f_order"


@pytest.mark.asyncio
async def test_ontology_diff_keeps_all_relationships_when_semantic_edge_names_repeat(monkeypatch):
    relationships = _duplicate_relationships()
    plan = {
        "contract": "data-sync-plan/v1",
        "project_id": 9001,
        "release_scope": {"scope_type": "full", "namespace": "demo"},
        "ontology": {
            "publish_namespace": "demo",
            "classes": [{"class_name": name} for name in ("Customer", "Order", "Item", "Refund")],
            "relationships": relationships,
        },
        "mapping": {"rules": []},
        "sources": [],
        "quality_policy": {},
    }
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
    checksum = hashlib.sha256(
        json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    plan["plan_checksum"] = checksum
    plan["plan_id"] = f"dsp-{checksum[:32]}"

    async def empty_remote_schema(*_args, **_kwargs):
        return [], []

    monkeypatch.setattr(main, "fetch_remote_schema", empty_remote_schema)
    diff = await main.build_ontology_diff(9001, publication_plan=plan)

    expected_names = resolve_relation_edge_names(relationships)
    assert diff["local_summary"]["relationship_count"] == len(relationships)
    assert diff["local_summary"]["relationship_type_count"] == len(relationships)
    assert [item["name"] for item in diff["relations"]["added"]] == sorted(expected_names)

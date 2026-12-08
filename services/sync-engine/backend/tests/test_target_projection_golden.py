"""契约金文件测试：同一份 L2 发布计划在各目标适配器的投影结果必须确定。

事实源：docs/superpowers/specs/2026-08-26-发布目标投影契约设计.md

- L2 计划只承载技术键（entity_key/class_name、attr_key/field_name、
  canonical_type）与关系物化契约；展示名（name_en/name_zh）只用于注释/别名。
- M3 / SQL / SmartQA 适配器各自从技术键确定性投影；任何投影规则变更
  （命名、类型映射、保留字、截断、edge 唯一化）必须先修改本文件的金值，
  否则视为契约破坏。

已知并固化的既有行为（如需变更须单独评审）：
- M3 保留字前缀通过共享的 m3_identifier 同样作用于类名，因此类
  ``Order`` 投影为 ``f_order``（class path / nickname / RID 随之变化）。
"""

from __future__ import annotations

from app.targets.m3.mql import M3MQLContract
from app.targets.m3.schema import build_m3_class_fields
from app.targets.smartqa.jsonrule import build_jsonrule_from_snapshot
from app.targets.sql.model import compile_sql_target_model, relation_rid_column, relation_fk_name

# ---------------------------------------------------------------- 金文件夹具

GOLDEN_PLAN = {
    "ontology": {
        "sql_relation_projection_contract": "relationship-rid/v2",
        "publish_namespace": "sales",
        "classes": [
            {
                "class_name": "Customer",
                "entity_key": "Customer",
                "name_zh": "客户",
                "name_en": "Customer",
                "attributes": [
                    {"attr_key": "customerId", "field_name": "customerId", "name_zh": "客户标识", "canonical_type": "string"},
                    {"attr_key": "order", "field_name": "order", "name_zh": "订单号", "canonical_type": "string"},
                    {"attr_key": "customerName", "field_name": "customerName", "name_zh": "客户名称", "canonical_type": "string"},
                ],
            },
            {
                "class_name": "Order",
                "entity_key": "Order",
                "name_zh": "订单",
                "attributes": [
                    {"attr_key": "orderId", "field_name": "orderId", "name_zh": "订单标识", "canonical_type": "string"},
                    {"attr_key": "amount", "field_name": "amount", "name_zh": "金额", "canonical_type": "decimal"},
                    {"attr_key": "approvalDistrictOfDischargeSiteAdministrativeCodeStartingWith440AndBeyondTheLimit", "field_name": "approvalDistrictOfDischargeSiteAdministrativeCodeStartingWith440AndBeyondTheLimit", "name_zh": "超长技术键", "canonical_type": "string"},
                ],
            },
        ],
        "relationships": [
            {
                "relationship_key": "customer_places_order",
                "edge_name": "places",
                "edge_alias": "下单",
                "from_class": "Customer",
                "to_class": "Order",
                "predicate_zh": "下单",
                "predicate_en": "places",
                "cardinality": "one_to_many",
                "materialization_mode": "source_backed",
                "materialization_status": "validated", "evidence_refs": [{"evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v2", "status": "validated", "relation_fetch": {"available": True, "endpoint_presence_verified": True}}],
                "relationship_rule": {"materialization_driver": {"table": "orders"}},
            },
            {
                "relationship_key": "customer_tracks_order",
                "edge_name": "places",
                "edge_alias": "跟踪",
                "from_class": "Customer",
                "to_class": "Order",
                "predicate_zh": "跟踪",
                "predicate_en": "places",
                "cardinality": "many_to_many",
                "materialization_mode": "source_backed",
                "materialization_status": "validated", "evidence_refs": [{"evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v2", "status": "validated", "relation_fetch": {"available": True, "endpoint_presence_verified": True}}],
                "relationship_rule": {"materialization_driver": {"table": "orders"}},
            },
            {
                "relationship_key": "customer_prefers_channel",
                "edge_name": "prefers",
                "edge_alias": "偏好渠道",
                "from_class": "Customer",
                "to_class": "Order",
                "predicate_zh": "偏好渠道",
                "predicate_en": "prefers",
                "materialization_mode": "semantic_only",
                "relationship_rule": {"materialization_type": "semantic_only"},
            },
        ],
    }
}

# ---------------------------------------------------------------- M3 金文件

GOLDEN_M3_SCHEMA_STATEMENTS = [
    "create class if not exists /sales() with autosearch=true, version=false, key=manu, alias='sales', nickname='sales', namespace='sales'",
    "create class if not exists /sales/customer(id varchar \"对象ID\", customerid varchar \"客户标识\", f_order varchar \"订单号\", customername varchar \"客户名称\") with core='memory', autosearch=true, version=false, key=manu, alias='客户', nickname='sales_customer', namespace='sales'",
    "create class if not exists /sales/f_order(id varchar \"对象ID\", orderid varchar \"订单标识\", amount double \"金额\", approvaldistrictofdischargesiteadministrativecodestar_aa62e730b0 varchar \"超长技术键\") with core='memory', autosearch=true, version=false, key=manu, alias='订单', nickname='sales_f_order', namespace='sales'",
    "create edge type sales.customer_places_order '下单'",
    "create edge type sales.customer_tracks_order '跟踪'",
]

GOLDEN_M3_CLASS_FIELDS = {
    "Customer": [
        ("id", "varchar", "对象ID"),
        ("customerid", "varchar", "客户标识"),
        ("f_order", "varchar", "订单号"),
        ("customername", "varchar", "客户名称"),
    ],
    "Order": [
        ("id", "varchar", "对象ID"),
        ("orderid", "varchar", "订单标识"),
        ("amount", "double", "金额"),
        ("approvaldistrictofdischargesiteadministrativecodestar_aa62e730b0", "varchar", "超长技术键"),
    ],
}


def test_m3_projection_is_golden():
    contract = M3MQLContract(GOLDEN_PLAN)
    assert contract.schema_statements() == GOLDEN_M3_SCHEMA_STATEMENTS

    for cls in GOLDEN_PLAN["ontology"]["classes"]:
        assert build_m3_class_fields(cls) == GOLDEN_M3_CLASS_FIELDS[cls["class_name"]]


# ---------------------------------------------------------------- SQL 金文件

def test_sql_projection_is_golden():
    model = compile_sql_target_model(GOLDEN_PLAN)

    # 表名唯一来自技术键；语义关系不产生任何表/外键。
    assert set(model.tables) == {"customer", "order", "customer_order_link"}

    customer = model.tables["customer"]
    assert customer.primary_key == ("object_id",)
    assert sorted(customer.columns) == ["customer_id", "customer_name", "object_id", "order"]
    assert customer.columns["customer_id"].data_type == "string"
    assert customer.columns["order"].data_type == "string"

    order = model.tables["order"]
    assert order.primary_key == ("object_id",)
    assert sorted(order.columns) == sorted([
        "amount",
        "approval_district_of_discharge_site_administrative_code_starting_with440_and_beyond_the_limit",
        relation_rid_column("customer_places_order"),
        "object_id",
        "order_id",
    ])
    assert order.columns["amount"].data_type == "decimal"
    assert order.foreign_keys[0].column == relation_rid_column("customer_places_order")
    assert order.foreign_keys[0].target == ("customer", "object_id")

    link = model.tables["customer_order_link"]
    assert link.primary_key == ("customer_id", "order_id")
    assert set(link.columns) == {"customer_id", "order_id"}
    assert len(link.foreign_keys) == 2

    fields = dict(model.metadata_rows["_datagov_ontology_fields"])
    assert fields["order.amount"].count("decimal") == 1
    relations = dict(model.metadata_rows["_datagov_ontology_relations"])
    assert list(relations) == [relation_fk_name("customer_places_order")]


# ---------------------------------------------------------------- SmartQA 金文件

def test_smartqa_projection_is_golden():
    jsonrule, summary = build_jsonrule_from_snapshot(GOLDEN_PLAN["ontology"], "sales")

    assert jsonrule["classList"] == ["/sales/customer", "/sales/f_order"]
    assert summary == {
        "class_count": 2,
        "attribute_count": 8,
        "relationship_count": 2,
        "attr_count": 8,
        "relation_count": 2,
    }

    customer_def = next(item for item in jsonrule["classDefs"] if item["name"] == "/sales/customer")
    customer_attrs = {
        attr["name"]: attr
        for attr in customer_def["attrs"]
    }
    assert set(customer_attrs) == {"customerid", "f_order", "customername", "id"}
    assert customer_attrs["customerid"]["type"] == "varchar"
    assert customer_attrs["f_order"]["showName"] == "订单号"

    order_def = next(item for item in jsonrule["classDefs"] if item["name"] == "/sales/f_order")
    order_attrs = {attr["name"]: attr for attr in order_def["attrs"]}
    assert order_attrs["amount"]["type"] == "double"
    assert order_attrs["approvaldistrictofdischargesiteadministrativecodestar_aa62e730b0"]["type"] == "varchar"
    # Platform object identity is a separate varchar RID; business fields keep
    # their original types and cannot accidentally become the graph primary key.
    for attrs in (customer_attrs, order_attrs):
        assert attrs["id"]["primaryKey"] is True
        assert attrs["id"]["type"] == "varchar"
        assert sum(bool(attr["primaryKey"]) for attr in attrs.values()) == 1
    assert customer_attrs["customerid"]["primaryKey"] is False

    # 语义关系被排除；同名 edge_name 冲突按 relationship_key 定界。
    assert set(jsonrule["relationshipDefs"]) == {
        "customer_places_order",
        "customer_tracks_order",
    }
    places = jsonrule["relationshipDefs"]["customer_places_order"]
    assert places["fromClass"] == "/sales/customer"
    assert places["toClass"] == "/sales/f_order"
    assert places["relationType"] == "customer_places_order"
    assert places["predicate"] == "places"

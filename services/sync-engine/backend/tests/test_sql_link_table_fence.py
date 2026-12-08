"""关联表必须进入删表栅栏（数据库目标的关系删除收敛）。

背景（2026-09-20 修复）：`_datagov_ontology_classes` 原先只登记 `kind == "object"` 的表，
而 `_reconcile_schema` 的删表判定读的正是这张元数据表当栅栏。结果是：本体里删掉一个
多对多关系后，目标库里遗留的空关联表**永远**不会被识别为待删，成为孤儿表。

本测试锁死：多对多关系的关联表必须出现在 `_datagov_ontology_classes` 里
（它的删除仍受目标 `ddl_mode` 门禁，不会无条件 drop）。
"""
from app.targets.sql.model import compile_sql_target_model


def _plan_with_many_to_many() -> dict:
    return {
        "ontology": {
            "publish_namespace": "sales",
            "classes": [
                {
                    "class_name": "Customer",
                    "entity_key": "Customer",
                    "name_zh": "客户",
                    "attributes": [
                        {"attr_key": "customerId", "field_name": "customerId", "canonical_type": "string"},
                    ],
                },
                {
                    "class_name": "Order",
                    "entity_key": "Order",
                    "name_zh": "订单",
                    "attributes": [
                        {"attr_key": "orderId", "field_name": "orderId", "canonical_type": "string"},
                    ],
                },
            ],
            "relationships": [
                {
                    "relationship_key": "customer_places_order",
                    "edge_name": "places",
                    "from_class": "Customer",
                    "to_class": "Order",
                    "cardinality": "many_to_many",
                    "materialization_mode": "source_backed",
                    "materialization_status": "validated",
                },
            ],
        },
        "mapping": {"rules": []},
        "sources": [],
        "release_scope": {"scope_type": "full"},
    }


def test_many_to_many_link_table_enters_drop_fence():
    model = compile_sql_target_model(_plan_with_many_to_many())
    fence_keys = [key for key, _ in model.metadata_rows["_datagov_ontology_classes"]]

    link_tables = [name for name, table in model.tables.items() if table.kind != "object"]
    assert link_tables, "该计划应当生成关联表"
    for name in link_tables:
        assert name in fence_keys, f"关联表 {name} 未进入删表栅栏，关系删除后会成为孤儿表"
    # 对象表仍在栅栏里（首条仍应是对象表，避免影响既有读法）
    assert model.metadata_rows["_datagov_ontology_classes"][0][0] == "customer"

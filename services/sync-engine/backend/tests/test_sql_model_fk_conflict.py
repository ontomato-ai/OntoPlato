"""SQL 目标业务字段与关系 RID 分离的回归测试。

真实项目（项目 32 售后本体）常见：关系外键列与业务字段同名但类型不一致
（如 ``service_item.service_order_id`` 建模成 int，而关系外键需引用
``service_order.object_id`` 的 varchar）。此前会生成类型不兼容的外键导致建表失败。
所有业务字段（包括 string/text）都必须原样保留；关系使用独立 RID 列。
"""
from __future__ import annotations

from app.targets.sql.model import compile_sql_target_model, relation_rid_column


def _plan(service_item_type, cardinality):
    return {
        "ontology": {
            "sql_relation_projection_contract": "relationship-rid/v2",
            "classes": [
                {"entity_key": "service_order", "class_name": "service_order", "attributes": []},
                {"entity_key": "service_item", "class_name": "service_item",
                 "attributes": [{"field_name": "service_order_id", "data_type": service_item_type}]},
            ],
            "relationships": [
                {"relationship_key": "service_order_contains_item", "from_class": "service_order",
                 "to_class": "service_item", "cardinality": cardinality,
                 # 平台只物化「已验证」的关系（publication/context.py 对未带状态的
                 # source_backed 关系直接报错）；该字段后来成为必需项，fixture 补齐。
                 "materialization_mode": "source_backed",
                 "materialization_status": "validated"},
            ],
        }
    }


def test_preserves_numeric_business_key_and_creates_separate_rid_fk():
    model = compile_sql_target_model(_plan("int", "one_to_many"))
    # 业务字段 service_order_id 保留为 int 列，不生成类型不兼容的外键。
    assert model.tables["service_item"].columns["service_order_id"].data_type == "integer"
    assert model.tables["service_item"].foreign_keys[0].column == relation_rid_column("service_order_contains_item")


def test_keeps_foreign_key_when_owner_column_type_is_string():
    model = compile_sql_target_model(_plan("varchar", "one_to_many"))
    assert len(model.tables["service_item"].foreign_keys) == 1
    assert model.tables["service_item"].foreign_keys[0].target == ("service_order", "object_id")
    assert model.tables["service_item"].foreign_keys[0].column != "service_order_id"
    assert model.tables["service_item"].columns["service_order_id"].data_type == "varchar"


def test_creates_string_fk_column_when_owner_column_absent():
    # 没有同名业务字段时，外键列按 string 创建（引用 object_id）。
    plan = {
        "ontology": {
            "sql_relation_projection_contract": "relationship-rid/v2",
            "classes": [
                {"entity_key": "service_order", "class_name": "service_order", "attributes": []},
                {"entity_key": "service_item", "class_name": "service_item", "attributes": []},
            ],
            "relationships": [
                {"relationship_key": "service_order_contains_item", "from_class": "service_order",
                 "to_class": "service_item", "cardinality": "one_to_many",
                 "materialization_mode": "source_backed", "materialization_status": "validated"},
            ],
        }
    }
    model = compile_sql_target_model(plan)
    assert model.tables["service_item"].columns[relation_rid_column("service_order_contains_item")].data_type == "string"
    assert len(model.tables["service_item"].foreign_keys) == 1


def test_preserves_text_business_key_without_coercing_it_into_a_relation():
    # 达梦把 text 落 CLOB，CLOB 无法稳定 JOIN/做外键；关系端点必须收敛成 string。
    model = compile_sql_target_model(_plan("text", "one_to_many"))
    assert model.tables["service_item"].columns["service_order_id"].data_type == "text"
    assert model.tables["service_item"].foreign_keys[0].column != "service_order_id"
    assert len(model.tables["service_item"].foreign_keys) == 1

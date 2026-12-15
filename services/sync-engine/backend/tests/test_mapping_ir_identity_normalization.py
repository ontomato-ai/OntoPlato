"""批次4：data-sync _canonical_table_name / _canonical_expression 口径同步测试。

覆盖：
- _canonical_source_token 与主后端 services.source_identity.canonical_source_token 同口径
  （casefold + 去分隔符 + 保留 Unicode 中文）；
- _canonical_table_name 对分隔符/大小写变体命中物理表名；
- _canonical_expression 支持 namespace 前缀、hash_v1、裸 table.field 与中文表名。
"""

from app.pipeline.mapping_ir import MappingIRExecutor, _canonical_source_token


def _source(scan_id, datasource_id, table_name):
    return {"scan_id": scan_id, "datasource_id": datasource_id, "table_name": table_name}


def _plan(sources, classes, relationships=None):
    return {
        "project_id": 1,
        "sources": sources,
        "ontology": {
            "publish_namespace": "ns",
            "classes": classes,
            "relationships": relationships or [],
        },
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
    }


def test_canonical_source_token_matches_backend_semantics():
    assert _canonical_source_token("table_b6b4388a") == "tableb6b4388a"
    assert _canonical_source_token("Order_Item") == "orderitem"
    assert _canonical_source_token("Order-Item") == "orderitem"
    assert _canonical_source_token("订单") == "订单"
    assert _canonical_source_token("  Orders \n") == "orders"
    assert _canonical_source_token("") == ""


def test_canonical_table_name_normalizes_separators_and_case():
    ex = MappingIRExecutor(
        _plan([_source("s1", 62, "table_b6b4388a")], [])
    )
    assert ex._canonical_table_name("table_b6b4388a") == "table_b6b4388a"
    # 分隔符变体命中物理表名（casefold + 去分隔符口径）
    assert ex._canonical_table_name("tableb6b4388a") == "table_b6b4388a"
    assert ex._canonical_table_name("TABLE_B6B4388A") == "table_b6b4388a"
    # 未命中时原样返回
    assert ex._canonical_table_name("unknown_table") == "unknown_table"


def test_canonical_expression_handles_namespace_hash_and_bare_forms():
    ex = MappingIRExecutor(
        _plan(
            [_source("s1", 62, "table_b6b4388a")],
            [
                {
                    "class_name": "Order",
                    "identity_rule": {
                        "primary_source_table": "table_b6b4388a",
                        "id_expression": (
                            "{namespace}_Order:{table_b6b4388a.OrderID}"
                        ),
                    },
                }
            ],
        )
    )
    # namespace 前缀 + 花括号表名
    assert ex._canonical_expression(
        "{namespace}_Order:{table_b6b4388a.OrderID}"
    ) == "{namespace}_Order:{table_b6b4388a.OrderID}"
    # hash_v1 复合键
    assert ex._canonical_expression(
        "hash_v1({table_b6b4388a.OrderID},{table_b6b4388a.SKUId})"
    ) == "hash_v1({table_b6b4388a.OrderID},{table_b6b4388a.SKUId})"
    # 裸 table.field 形式
    assert ex._canonical_expression(
        "table_b6b4388a.OrderID"
    ) == "table_b6b4388a.OrderID"
    # 分隔符变体在表达式内也被归一化
    assert ex._canonical_expression(
        "{namespace}_Order:{tableb6b4388a.OrderID}"
    ) == "{namespace}_Order:{table_b6b4388a.OrderID}"
    # 中文表名查不到映射时原样保留（不做静默猜测）
    assert ex._canonical_expression("{订单.OrderID}") == "{订单.OrderID}"


def test_canonical_expression_maps_class_alias_to_physical_table():
    ex = MappingIRExecutor(
        _plan(
            [_source("s1", 62, "table_b6b4388a")],
            [
                {
                    "class_name": "Order",
                    "identity_rule": {
                        "primary_source_table": "table_b6b4388a",
                        "id_expression": (
                            "{namespace}_Order:{table_b6b4388a.OrderID}"
                        ),
                    },
                }
            ],
        )
    )
    # class_name 别名 -> 物理表名
    assert ex._canonical_table_name("Order") == "table_b6b4388a"
    assert ex._canonical_expression("{Order.OrderID}") == "{table_b6b4388a.OrderID}"


def test_bare_legacy_identity_field_uses_declared_source_field():
    """裸字段身份（position_name）不能变成固定对象 ID，必须按来源字段取值。"""
    plan = _plan(
        [_source("s1", 62, "position_table")],
        [
            {
                "class_name": "Position",
                "identity_rule": {
                    "primary_source_table": "position_table",
                    "source_key_fields": ["position_name_field"],
                    "id_expression": "position_name",
                },
            }
        ],
    )
    output = MappingIRExecutor(plan).transform_row(
        scan_id="s1",
        row_index=0,
        row={"position_name_field": "实习生"},
    )

    assert output.failures == []
    assert [item.object_id for item in output.objects] == ["ns_Position:实习生"]

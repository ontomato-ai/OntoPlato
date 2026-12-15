"""2026-11-04 D5 回归：空身份行必须产出 identity_value_missing 行级失败。

以前 `_render_expression` 对「身份字段值为空」返回 None，调用处直接 continue：
对象静默消失、failures 为空、skipped 为 0，目标端对账只剩"少一行"而没有任何线索。
"""

from app.pipeline.mapping_ir import MappingIRExecutor, _identity_blank_source_fields


def _plan() -> dict:
    table = "t_order"
    return {
        "contract": "data-sync-plan/v1",
        "project_id": 1,
        "ontology": {
            "publish_namespace": "ns",
            "classes": [
                {
                    "class_name": "Order",
                    "source_refs": [{"datasource_id": 9, "table_name": table}],
                    "identity_rule": {
                        "primary_source_table": table,
                        "source_key_fields": ["order_id"],
                        "id_expression": "{namespace}_Order:{t_order.order_id}",
                        "strategy": "single_table",
                    },
                }
            ],
            "relationships": [],
        },
        "mapping": {
            "contract": "mapping-ir-bundle/v1",
            "rules": [
                {
                    "mapping_definition_id": "map_order_id",
                    "mapping_type": "direct",
                    "status": "ready",
                    "mapping_ir": {
                        "mapping_definition_id": "map_order_id",
                        "status": "ready",
                        "mapping_type": "direct",
                        "source_refs": [
                            {"datasource_id": 9, "table_name": table, "field_name": "order_id"}
                        ],
                        "target_ref": {
                            "entity_key": "Order",
                            "attribute_key": "order_id",
                            "field_name": "order_id",
                            "canonical_type": "string",
                        },
                        "execution_plan": [],
                        "conditions": [],
                        "error_policy": {"on_failure": "quarantine"},
                    },
                }
            ],
        },
        "sources": [{"scan_id": "ds-9-t_order", "datasource_id": 9, "table_name": table}],
        "quality_policy": {},
    }


def test_identity_blank_source_fields_lists_blank_columns():
    assert _identity_blank_source_fields(
        "{namespace}_Order:{t_order.order_id}",
        table_name="t_order",
        source_row={"order_id": None},
    ) == ["order_id"]
    assert _identity_blank_source_fields(
        "{namespace}_Order:{t_order.order_id}",
        table_name="t_order",
        source_row={"order_id": "A-1"},
    ) == []
    # 裸 table.field 形式
    assert _identity_blank_source_fields(
        "t_order.order_id",
        table_name="t_order",
        source_row={"order_id": ""},
    ) == ["order_id"]


def test_null_identity_emits_identity_value_missing_failure():
    output = MappingIRExecutor(_plan()).transform_row(
        scan_id="ds-9-t_order",
        row_index=4,
        row={"order_id": None},
    )

    assert output.objects == []
    assert len(output.failures) == 1
    failure = output.failures[0]
    assert failure.code == "identity_value_missing"
    assert failure.table_name == "t_order"
    assert failure.row_index == 4
    assert failure.details["blank_fields"] == ["order_id"]
    assert "身份字段为空" in failure.message


def test_valid_identity_still_emits_object():
    output = MappingIRExecutor(_plan()).transform_row(
        scan_id="ds-9-t_order",
        row_index=0,
        row={"order_id": "A-1"},
    )

    assert output.failures == []
    assert [item.object_id for item in output.objects] == ["ns_Order:A-1"]


def test_identity_value_missing_is_skippable_row_failure():
    """空身份是源数据问题：跳过并列出，不整批失败；但必须计入 skipped/问题清单。"""

    from app.pipeline.orchestrator import SKIPPABLE_ROW_FAILURE_CODES

    assert "identity_value_missing" in SKIPPABLE_ROW_FAILURE_CODES


def test_streaming_object_flush_defaults_to_safe_off():
    """D4：默认不能在质量门禁前写目标（失败批次零残留）。

    开启边读边写时失败批次会把已写对象留在目标端（真机 batch 8940 残留 chapter 902）。
    """

    from app.config import Settings

    assert Settings.model_fields["DATA_SYNC_STREAMING_OBJECT_FLUSH"].default is False

from decimal import Decimal

import pytest

from app.pipeline.mapping_ir import MappingIRContractError, MappingIRExecutor, _apply_step
from test_mapping_ir_executor import _plan, _rule


def test_classify_compound_rule_reaches_sync_object_output():
    plan = _plan()
    table = plan["sources"][0]["table_name"]
    added_rule = _rule("classify", table=table, source_field="duration", entity="PaperTradeRecord", target_field="duration_class", mapping_type="classify")
    plan["mapping"]["rules"].append(added_rule)
    rule = added_rule["mapping_ir"]
    source = rule["source_refs"][0]
    scan = next(item for item in plan["sources"] if item["table_name"] == source["table_name"])
    class_def = next(item for item in plan["ontology"]["classes"] if item["class_name"] == rule["target_ref"]["entity_key"])
    row = {field: f"id-{index}" for index, field in enumerate(class_def["identity_rule"]["source_key_fields"])}
    row[source["field_name"]] = '{"minutes":"29.999999999999999999"}'
    rule["execution_plan"] = [
        {"type": "json_extract", "params": {"path": "$.minutes"}},
        {"type": "type_cast", "params": {"target_type": "decimal"}},
        {"type": "classify", "params": {"value_type": "decimal", "cases": [
            {"max": 30, "result": "short"}, {"min": 30, "result": "long"},
        ]}},
    ]
    result = MappingIRExecutor(plan).transform_row(scan_id=scan["scan_id"], row_index=0, row=row)
    assert not result.failures
    assert result.objects[0].values[rule["target_ref"]["attribute_key"]] == "short"


def test_ambiguous_classify_contract_fails_before_sync_reads_rows():
    plan = _plan()
    for source in plan["sources"]:
        source["row_count"] = 0
    plan["mapping"]["rules"][0]["mapping_ir"]["execution_plan"] = [{"type": "classify", "params": {
        "value_type": "decimal", "cases": [
            {"max": 30, "include_max": True, "result": "short"}, {"min": 30, "result": "long"},
        ],
    }}]
    with pytest.raises(MappingIRContractError, match="重叠"):
        MappingIRExecutor(plan)


def test_classify_compares_decimal_and_string_values_with_declared_type():
    step = {"type": "classify", "params": {"value_type": "decimal", "cases": [
        {"max": 30, "result": "short"}, {"min": 30, "include_min": False, "result": "long"},
    ], "on_null": "default", "on_unmatched": "null", "default": "missing"}}
    values = [None, Decimal("29.999999999999999999"), 30, 31]
    assert [_apply_step(value, step, {}) for value in values] == ["missing", "short", None, "long"]
    step = {"type": "classify", "params": {"value_type": "string", "cases": [
        {"equals": "08", "result": 0}, {"equals": "8", "result": 8},
    ]}}
    assert [_apply_step(value, step, {}) for value in ["08", "8"]] == [0, 8]

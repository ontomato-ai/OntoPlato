"""Operator parameters are validated once before an empty source can run."""
from decimal import Decimal
import json

import pytest

from app.pipeline.mapping_ir import _apply_step, MappingIRContractError, MappingIRExecutor
from app.pipeline.operator_contract import normalize_operator_params
from test_mapping_ir_executor import _plan


@pytest.mark.parametrize("value", [None, "", '{"amountNumber":1.25}'])
def test_unknown_cast_is_rejected_even_when_input_is_null(value):
    with pytest.raises(MappingIRContractError, match="json_text"):
        _apply_step(value, {"type": "type_cast", "params": {"target_type": "json_text"}}, {}, target_type="string")


@pytest.mark.parametrize("step", [{"type": "type_cast", "params": {"target_type": "json_text"}},
    {"type": "lookup_map", "params": {"lookup": {"datasource_id": 4676, "table": "dim_counterparty", "match_field": "id", "return_field": "name"}}}])
def test_empty_source_still_compiles_and_rejects_invalid_legacy_ir(step):
    plan = _plan()
    for source in plan["sources"]: source["row_count"] = 0
    plan["mapping"]["rules"][0]["mapping_ir"]["execution_plan"] = [step]
    with pytest.raises(MappingIRContractError):
        MappingIRExecutor(plan)


def test_nested_descriptor_is_not_an_inline_business_dictionary():
    with pytest.raises(MappingIRContractError, match="内联字典"):
        _apply_step("C002", {"type": "lookup_map", "params": {"lookup": {
            "datasource_id": 1008, "table": "CATEGORY", "match_field": "CATEGORY_CODE", "return_field": "NAME"}}}, {})
    assert _apply_step("C1", {"type": "lookup_map", "params": {"mapping": {"C1": "分类"}}}, {}) == "分类"
    assert _apply_step("missing", {"type": "lookup_map", "params": {"mapping": {"C1": "分类"}}}, {}) is None
    assert _apply_step(None, {"type": "lookup_map", "params": {"mapping": {}, "allow_empty": True}}, {}) is None


def test_legal_json_extract_keeps_exact_numeric_tokens():
    raw = '{"amountNumber":12345678901234567890.123456789012345678,"nested":{"business_key":"001"}}'
    result = _apply_step(raw, {"type": "json_extract", "params": {"path": "$", "as_json": True}}, {})
    assert json.loads(result, parse_float=Decimal)["amountNumber"] == Decimal("12345678901234567890.123456789012345678")
    assert _apply_step(raw, {"type": "json_extract", "params": {"path": "$.nested.business_key"}}, {}) == "001"


@pytest.mark.parametrize("alias,expected", [("varchar", "7"), ("smallint", 7), ("integer", 7),
    ("number", Decimal("7")), ("real", Decimal("7"))])
def test_shared_cast_aliases_are_executable(alias, expected):
    params = normalize_operator_params("type_cast", {"target_type": alias})
    assert _apply_step("7", {"type": "type_cast", "params": params}, {}) == expected

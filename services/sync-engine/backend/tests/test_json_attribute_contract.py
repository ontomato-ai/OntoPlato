from decimal import Decimal
import json

import pytest

from app.pipeline.json_values import exact_json_text
from app.pipeline.mapping_ir import _json_attribute_value, MappingIRConversionError


def test_nested_json_numbers_preserve_type_and_exact_digits_across_staging_text():
    value = {"score": Decimal("1.20"), "large": Decimal("9007199254740993.01"),
             "items": [Decimal("0.000000000000000001"), True, None, "001"]}
    encoded = _json_attribute_value(value, "json")
    assert json.loads(encoded, parse_float=Decimal) == value
    assert '"large":9007199254740993.01' in encoded
    # The envelope may be encoded/decoded by staging without interpreting the
    # JSON attribute's numeric tokens, which remain inside its text payload.
    staged = json.loads(json.dumps({"payload": encoded}))
    assert json.loads(staged["payload"], parse_float=Decimal) == value


def test_plain_decimal_attribute_keeps_its_independent_numeric_contract():
    value = Decimal("9007199254740993.01")
    assert _json_attribute_value(value, "decimal") is value


def test_full_mapping_executor_encodes_json_before_staging():
    from test_mapping_source_identity import _plan
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = _plan()
    for rule in plan["mapping"]["rules"]:
        rule["mapping_ir"]["target_ref"]["canonical_type"] = "json"
    value = {"score": Decimal("1.20"), "nested": [Decimal("9007199254740993.01"), "001"]}
    output = MappingIRExecutor(plan).transform_row(scan_id="a", row_index=0, row={"id": "1", "amount": value})
    assert output.failures == []
    assert json.loads(output.objects[0].values["amount"], parse_float=Decimal) == value


@pytest.mark.parametrize("value", [Decimal("NaN"), {"score": float("inf")}, "{invalid"])
def test_invalid_or_nonfinite_json_attributes_are_visible_conversion_failures(value):
    with pytest.raises(MappingIRConversionError):
        _json_attribute_value(value, "json")


def test_json_exact_encoder_keeps_business_strings_and_escaping():
    assert json.loads(exact_json_text({"key": "001", "quote": '"/\\\n'})) == {"key": "001", "quote": '"/\\\n'}


def test_json_extract_text_input_never_rounds_before_exact_output_encoding():
    from app.pipeline.mapping_ir import _json_extract

    payload = '{"nested":{"value":9007199254740993.01}}'
    assert _json_extract(payload, {"path": "nested.value"}) == Decimal("9007199254740993.01")
    encoded = _json_extract(payload, {"path": "nested", "as_json": True})
    assert json.loads(encoded, parse_float=Decimal) == {"value": Decimal("9007199254740993.01")}


@pytest.mark.asyncio
async def test_real_postgresql_jsonb_retains_nested_numeric_tokens():
    import os
    from uuid import uuid4
    import psycopg
    from psycopg import sql
    from app.targets.base import PipelineRunContext
    from app.targets.plugins.postgresql.sink import PostgreSQLSink
    from app.targets.sql.identifiers import safe_identifier

    url = os.getenv("TEST_DATA_SYNC_DATABASE_URL", "")
    if not url:
        pytest.skip("TEST_DATA_SYNC_DATABASE_URL is required")
    with psycopg.connect(url) as conn:
        database = conn.execute("select current_database()").fetchone()[0]
    assert database.startswith(("datagov_sync_fix_test_", "standard_sync_acceptance_"))
    schema = "json_contract_" + uuid4().hex[:10]
    plan = {"ontology": {"classes": [{"entity_key": "JsonRecord", "class_name": "JsonRecord",
        "attributes": [{"field_name": "payload", "data_type": "json"}]}], "relationships": []}}
    target = {"id": 1, "target_type": "postgresql", "config": {"schema": schema, "ddl_policy": "auto"}}
    sink = PostgreSQLSink(target, connection_factory=lambda _: psycopg.connect(url))
    value = {"large": Decimal("9007199254740993.01"), "nested": [Decimal("1.20"), False, "001"]}
    try:
        await sink.open(PipelineRunContext("json-contract", 42, 1, "plan-json", "a" * 64, plan))
        await sink.write_objects([{"class_name": "JsonRecord", "object_id": "JsonRecord:1",
                                   "values": {"payload": _json_attribute_value(value, "json")}}])
        await sink.finish()
        with psycopg.connect(url) as conn:
            literal = conn.execute(sql.SQL("select payload::text from {}.{}").format(
                sql.Identifier(schema), sql.Identifier(safe_identifier("JsonRecord")))).fetchone()[0]
        assert json.loads(literal, parse_float=Decimal) == value
    finally:
        await sink.abort(RuntimeError("owned fixture cleanup"))
        with psycopg.connect(url) as conn:
            conn.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(schema)))

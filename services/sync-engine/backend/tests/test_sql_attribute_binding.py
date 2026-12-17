"""Real bug9654: uppercase ontology values were silently omitted by all SQL sinks."""
from __future__ import annotations

import json
import os
from uuid import uuid4

import pytest

from app.pipeline.identity_attribute_contract import IDENTITY_ATTRIBUTE_CONTRACT_VERSION
from app.targets.base import PipelineRunContext
from app.targets.plugins.dm.sink import DMSink
from app.targets.plugins.mysql.sink import MySQLSink
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.sql.model import (SQLAttributeBindingError, SQL_ATTRIBUTE_PROJECTION_CONTRACT,
                                   bind_object_values, compile_sql_target_model)


def binding_plan(*, system_object_id=False):
    attributes = [
        {"field_name": "EMPTY_DIM_CODE", "data_type": "string"},
        {"field_name": "SUPPLIER_CODE", "data_type": "string"},
        {"field_name": "MixedCase", "data_type": "string"},
        {"field_name": "SELECT", "data_type": "string"},
        {"field_name": "id", "data_type": "integer"},
    ]
    if system_object_id:
        attributes.append({"field_name": "object_id", "data_type": "string", "generation_rule_ref": "identity_rule",
                           "generation_spec": {"system_generated": True, "identity_attribute_contract": IDENTITY_ATTRIBUTE_CONTRACT_VERSION}})
    return {"ontology": {
        "sql_attribute_projection_contract": SQL_ATTRIBUTE_PROJECTION_CONTRACT,
        "identity_attribute_contract": IDENTITY_ATTRIBUTE_CONTRACT_VERSION,
        "classes": [{"entity_key": "PurchaseOrder", "class_name": "PurchaseOrder", "attributes": attributes}],
        "relationships": [],
    }}


@pytest.mark.parametrize("sink_class", [PostgreSQLSink, MySQLSink, DMSink])
def test_all_sql_sinks_bind_exact_logical_keys_preserving_null_zero_empty_and_missing(sink_class):
    sink = sink_class({"id": 1})
    sink.model = compile_sql_target_model(binding_plan())
    record = {"class_name": "PurchaseOrder", "object_id": "PO:1", "values": {
        "EMPTY_DIM_CODE": "D0", "SUPPLIER_CODE": None, "MixedCase": "", "SELECT": "原值", "id": 0,
    }, "metadata": {"platform_only": "not an attribute"}}
    expected = {"object_id": "PO:1", "empty_dim_code": "D0", "supplier_code": None, "mixed_case": "", "select": "原值", "id": 0}
    assert bind_object_values(sink.model.tables["purchase_order"], record) == expected
    if sink_class is DMSink:
        statement, params = sink._object_merge_plan(record)
        assert params == list(expected.values())
    else:
        table, columns, values = sink._object_parts(record)
        statement = sink._object_insert_statement(table, columns, 1)
        assert values == expected
        assert columns == list(expected)
    assert '"select"' in statement or '`select`' in statement
    sparse = {**record, "values": {"EMPTY_DIM_CODE": "D1"}}
    assert bind_object_values(sink.model.tables["purchase_order"], sparse) == {"object_id": "PO:1", "empty_dim_code": "D1"}


@pytest.mark.parametrize("sink_class", [PostgreSQLSink, MySQLSink, DMSink])
def test_all_sql_sinks_reject_undeclared_physical_spelling_instead_of_guessing(sink_class):
    sink = sink_class({"id": 1})
    sink.model = compile_sql_target_model(binding_plan())
    record = {"class_name": "PurchaseOrder", "object_id": "PO:1", "values": {"empty_dim_code": "D0"}}
    with pytest.raises(SQLAttributeBindingError, match="undeclared attribute"):
        sink._object_merge_plan(record) if sink_class is DMSink else sink._object_parts(record)


@pytest.mark.parametrize("sink_class", [PostgreSQLSink, MySQLSink, DMSink])
def test_generated_object_id_alias_keeps_business_id_and_requires_platform_rid(sink_class):
    sink = sink_class({"id": 1})
    sink.model = compile_sql_target_model(binding_plan(system_object_id=True))
    record = {"class_name": "PurchaseOrder", "object_id": "PO:1", "values": {"id": 9223372036854775806, "object_id": "PO:1"}}
    assert bind_object_values(sink.model.tables["purchase_order"], record) == {"object_id": "PO:1", "id": 9223372036854775806}
    if sink_class is DMSink:
        statement, params = sink._object_merge_plan(record)
        assert params == ["PO:1", 9223372036854775806]
    else:
        table, columns, values = sink._object_parts(record)
        assert columns == ["object_id", "id"]
        assert values["id"] == 9223372036854775806
    record["values"]["object_id"] = "wrong-component"
    with pytest.raises(SQLAttributeBindingError, match="generated identity mismatch"):
        sink._object_merge_plan(record) if sink_class is DMSink else sink._object_parts(record)


@pytest.mark.parametrize("attributes", [
    [{"field_name": "FooBar"}, {"field_name": "foo_bar"}],
    [{"field_name": "SUPPLIER_CODE"}, {"field_name": "supplier_code"}],
    [{"field_name": "object_id"}], [{"field_name": "OBJECT_ID"}],
])
def test_compiler_rejects_non_bijective_or_reserved_attribute_columns(attributes):
    plan = binding_plan()
    plan["ontology"]["classes"][0]["attributes"] = attributes
    with pytest.raises(ValueError, match="sql_attribute_column_collision"):
        compile_sql_target_model(plan)


def test_class_collision_is_rejected_and_metadata_records_exact_logical_name():
    plan = binding_plan()
    model = compile_sql_target_model(plan)
    fields = dict(model.metadata_rows["_datagov_ontology_fields"])
    assert json.loads(fields["purchase_order.empty_dim_code"])["logical_field"] == "EMPTY_DIM_CODE"
    plan["ontology"]["classes"].append({"class_name": "purchase_order"})
    with pytest.raises(ValueError, match="sql_class_table_collision"):
        compile_sql_target_model(plan)


@pytest.mark.asyncio
async def test_real_postgresql_attribute_binding_round_trips_two_shapes_and_system_alias():
    import psycopg
    from psycopg import sql

    url = os.getenv("TEST_DATA_SYNC_DATABASE_URL", "")
    if not url:
        pytest.skip("An explicitly isolated PostgreSQL test database is required")
    with psycopg.connect(url) as conn:
        database = conn.execute("SELECT current_database()").fetchone()[0]
    assert database.startswith(("datagov_sync_fix_test_", "standard_sync_acceptance_")), "Refusing writes outside owned acceptance test database"
    schema = "attribute_binding_" + uuid4().hex[:14]
    owner = "owned attribute binding regression " + uuid4().hex
    created = False
    sinks = []
    try:
        with psycopg.connect(url) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            conn.execute(sql.SQL("COMMENT ON SCHEMA {} IS {}").format(sql.Identifier(schema), sql.Literal(owner)))
        created = True
        for index in range(2):
            sink = PostgreSQLSink({"id": 1, "config": {"schema": schema}}, connection_factory=lambda _: psycopg.connect(url))
            sinks.append(sink)
            await sink.open(PipelineRunContext(f"attribute-binding-{index}", 1, None, "attribute-binding", "test", binding_plan(system_object_id=True)))
            values = {"EMPTY_DIM_CODE": "D0", "SUPPLIER_CODE": "S001", "MixedCase": "大小写", "SELECT": "保留字", "id": 9223372036854775806, "object_id": "PO:1"}
            if index:
                values = {"EMPTY_DIM_CODE": "D1", "SUPPLIER_CODE": None, "object_id": "PO:1"}
            await sink.write_objects([{"class_name": "PurchaseOrder", "object_id": "PO:1", "values": values}])
            await sink.finish()
            with psycopg.connect(url) as conn:
                actual = conn.execute(sql.SQL('SELECT object_id,empty_dim_code,supplier_code,mixed_case,"select",id FROM {}.purchase_order').format(sql.Identifier(schema))).fetchall()
                assert actual == [("PO:1", "D1" if index else "D0", None if index else "S001", "大小写", "保留字", 9223372036854775806)]
    finally:
        for sink in sinks:
            await sink.abort(RuntimeError("owned attribute binding cleanup"))
        if created:
            with psycopg.connect(url) as conn:
                assert conn.execute("SELECT obj_description(oid,'pg_namespace') FROM pg_namespace WHERE nspname=%s", (schema,)).fetchone() == (owner,)
                conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

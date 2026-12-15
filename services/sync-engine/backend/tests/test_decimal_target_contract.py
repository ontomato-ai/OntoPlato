"""No SQL target may silently coerce decimal precision or scale."""
from decimal import Decimal
import os
from uuid import uuid4

import pytest

from app.targets.sql.base import SQLTargetRowError
from app.targets.sql.decimal_contract import DecimalContractError, decimal_sql_type, exact_decimal_value
from app.targets.sql.model import SQLColumn, SQLTable, SQLTargetModel, compile_sql_target_model
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.plugins.mysql.sink import MySQLSink
from app.targets.plugins.dm.sink import DMSink


VALUE = Decimal("12345678901234567890.123456789012345678")


@pytest.mark.parametrize("sink,default,explicit", [(PostgreSQLSink,"NUMERIC","NUMERIC(38,18)"),(MySQLSink,"DECIMAL(65,30)","DECIMAL(38,18)"),(DMSink,"decimal","decimal(38,18)")])
def test_decimal_ddl_keeps_18_fractional_digits(sink,default,explicit):
    assert sink._type("decimal")==default
    assert sink._type("numeric(38,18)")==explicit


@pytest.mark.parametrize("dialect",["postgresql","mysql","dm"])
def test_38_digit_value_is_not_rounded_by_the_default_contract(dialect):
    assert exact_decimal_value(VALUE,"decimal",dialect)==VALUE
    assert exact_decimal_value(str(VALUE),"decimal(38,18)",dialect)==VALUE
    with pytest.raises(DecimalContractError,match="舍入"):
        exact_decimal_value(VALUE,"decimal(38,10)",dialect)
    with pytest.raises(DecimalContractError,match="舍入"):
        exact_decimal_value(VALUE,"decimal",dialect,actual_type="decimal(38,10)")


@pytest.mark.parametrize("declaration",["decimal(0,0)","decimal(39,40)","decimal(38,18);drop table x","decimal(38,nope)","numeric(100000,2)"])
def test_invalid_or_injected_mysql_decimal_ddl_is_rejected(declaration):
    with pytest.raises(DecimalContractError):
        decimal_sql_type(declaration,"mysql")


def test_dialect_limits_and_exact_trailing_zeros():
    assert exact_decimal_value("1.2000","decimal(3,1)","mysql")==Decimal("1.2")
    assert exact_decimal_value("0.00123","numeric(3,5)","postgresql")==Decimal("0.00123")
    assert exact_decimal_value("1200","numeric(2,-2)","postgresql")==Decimal("1200")
    with pytest.raises(DecimalContractError):
        exact_decimal_value("1201","numeric(2,-2)","postgresql")
    with pytest.raises(DecimalContractError):
        exact_decimal_value("0."+"1"*31,"decimal","mysql")
    with pytest.raises(DecimalContractError):
        exact_decimal_value("1"*39,"decimal","dm")
    with pytest.raises(DecimalContractError):
        exact_decimal_value("NaN","decimal","postgresql")
    assert exact_decimal_value("1E125","decimal","dm")==Decimal("1E125")
    with pytest.raises(DecimalContractError):
        exact_decimal_value("1E126","decimal","dm")


def test_sql_projection_keeps_explicit_decimal_modifiers_with_canonical_family():
    plan={"ontology":{"classes":[{"class_name":"record","attributes":[
        {"field_name":"amount","canonical_type":"decimal","precision":38,"scale":18},
        {"field_name":"plain","canonical_type":"decimal"},
    ]}]}}
    model=compile_sql_target_model(plan)
    assert model.tables["record"].columns["amount"].data_type=="decimal(38,18)"
    assert model.tables["record"].columns["plain"].data_type=="decimal"


def test_sql_projection_reads_persisted_ontology_physical_decimal_contract():
    attribute={"field_name":"amount","canonical_type":"decimal","data_type":"decimal",
               "constraint_spec":{"schema_version":"attribute_contract/v1","physical":{"precision":38,"scale":18}}}
    plan={"ontology":{"classes":[{"class_name":"record","attributes":[attribute]}]}}
    column=compile_sql_target_model(plan).tables["record"].columns["amount"]
    assert column.data_type=="decimal(38,18)"
    assert DMSink._type(column.data_type)=="decimal(38,18)"
    assert exact_decimal_value(VALUE,column.data_type,"dm")==VALUE
    with pytest.raises(DecimalContractError,match="舍入"):
        exact_decimal_value("1.1234567890123456789",column.data_type,"dm")


@pytest.mark.parametrize("extra",[
    {"precision":20,"scale":2},
    {"precision":True,"scale":18},
    {"precision":38,"scale":False},
    {"data_type":"decimal(20,2)"},
    {"constraint_spec":{"physical":{"scale":2}}},
    {"constraint_spec":{"physical":{"precision":True,"scale":2}}},
])
def test_persisted_physical_decimal_modifiers_reject_conflicting_or_invalid_parameters(extra):
    from app.targets.sql.decimal_contract import decimal_attribute_type
    attribute={"data_type":"decimal","constraint_spec":{"physical":{"precision":38,"scale":18}},**extra}
    with pytest.raises(DecimalContractError):
        decimal_attribute_type(attribute,"decimal")
    with pytest.raises(DecimalContractError,match="不一致"):
        decimal_attribute_type({"constraint_spec":{"physical":{"precision":38,"scale":18}}},"decimal(20,2)")


def test_precision_comparison_preserves_modifiers_and_dynamic_export_semantics():
    sink=PostgreSQLSink({"id":1})
    assert not sink._type_mismatch("decimal(38,18)","numeric(38,18)")
    assert sink._type_mismatch("decimal","numeric(38,10)")
    assert not sink._type_mismatch("decimal","numeric")
    from app.targets.plugins.dm.export_sql import _column_type
    assert _column_type({"data_type":"DECIMAL","precision":38,"scale":None})=="decimal"
    assert _column_type({"data_type":"DECIMAL"})=="decimal"


@pytest.mark.parametrize("sink_class",[PostgreSQLSink,MySQLSink,DMSink])
def test_actual_legacy_column_limits_are_checked_without_querying_each_row(sink_class):
    sink=sink_class({"id":1,"target_type":"dm" if sink_class is DMSink else "postgresql" if sink_class is PostgreSQLSink else "mysql"})
    sink.model=SQLTargetModel(tables={"record":SQLTable(name="record",columns={"object_id":SQLColumn("object_id","string"),"amount":SQLColumn("amount","decimal")})})
    sink._actual_decimal_column_types={("record","amount"):"numeric(38,10)"} if sink_class is PostgreSQLSink else {"record":{"amount":"decimal(38,10)"}}
    record={"class_name":"record","object_id":"a","values":{"amount":VALUE}}
    with pytest.raises(SQLTargetRowError) as error:
        sink._object_merge_plan(record) if sink_class is DMSink else sink._object_parts(record)
    assert error.value.field_name=="amount"


@pytest.mark.asyncio
async def test_real_postgresql_target_round_trips_18_digit_scale_without_rounding():
    import psycopg
    from psycopg import sql
    from app.targets.base import PipelineRunContext

    url=os.getenv("TEST_DATA_SYNC_DATABASE_URL","")
    if not url:
        pytest.skip("An explicitly isolated PostgreSQL test database is required")
    with psycopg.connect(url) as check:
        database=check.execute("select current_database()").fetchone()[0]
    assert database.startswith(("datagov_sync_fix_test_","standard_sync_acceptance_")),"Refusing decimal integration writes outside the owned acceptance database"
    schema="decimal_precision_"+uuid4().hex[:10]
    target={"id":1,"target_type":"postgresql","config":{"schema":schema,"ddl_mode":"auto"}}
    sink=PostgreSQLSink(target,connection_factory=lambda _target:psycopg.connect(url))
    legacy_sink=None
    plan={"ontology":{"classes":[{"class_name":"precision_record","attributes":[
        {"field_name":"amount","canonical_type":"decimal"},
        {"field_name":"declared_amount","canonical_type":"decimal","precision":38,"scale":18},
        {"field_name":"physical_amount","canonical_type":"decimal","constraint_spec":{"physical":{"precision":38,"scale":18}}},
    ]}],"relationships":[]}}
    try:
        with psycopg.connect(url) as conn:
            conn.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
        await sink.open(PipelineRunContext("decimal-acceptance",1,None,"decimal-plan","decimal-checksum",plan))
        await sink.write_objects([{"class_name":"precision_record","object_id":"A","values":{"amount":VALUE,"declared_amount":VALUE,"physical_amount":VALUE}}])
        await sink.finish()
        with psycopg.connect(url) as conn:
            actual=conn.execute(sql.SQL("select amount,declared_amount,physical_amount from {}.precision_record").format(sql.Identifier(schema))).fetchone()
            assert actual==(VALUE,VALUE,VALUE)
            types=conn.execute("select column_name,numeric_precision,numeric_scale from information_schema.columns where table_schema=%s and column_name in ('amount','declared_amount','physical_amount') order by column_name",(schema,)).fetchall()
            assert types==[("amount",None,None),("declared_amount",38,18),("physical_amount",38,18)]
            conn.execute(sql.SQL("create table {}.legacy_precision(object_id text primary key,amount numeric(38,10))").format(sql.Identifier(schema)))
        # Review policy must preserve the old table and reject a lossy value;
        # reporting success after PostgreSQL rounds it would be data corruption.
        legacy_target={**target,"config":{"schema":schema,"ddl_mode":"review"}}
        legacy_sink=PostgreSQLSink(legacy_target,connection_factory=lambda _target:psycopg.connect(url))
        legacy_plan={"ontology":{"classes":[{"class_name":"legacy_precision","attributes":[{"field_name":"amount","canonical_type":"decimal"}]}],"relationships":[]}}
        await legacy_sink.open(PipelineRunContext("decimal-legacy",1,None,"decimal-legacy","decimal-checksum",legacy_plan))
        with pytest.raises(SQLTargetRowError,match="舍入"):
            await legacy_sink.write_objects([{"class_name":"legacy_precision","object_id":"A","values":{"amount":VALUE}}])
        await legacy_sink.abort(RuntimeError("legacy precision check finished"))
        with psycopg.connect(url) as conn:
            assert conn.execute(sql.SQL("select count(*) from {}.legacy_precision").format(sql.Identifier(schema))).fetchone()[0]==0
    finally:
        await sink.abort(RuntimeError("decimal acceptance cleanup"))
        if legacy_sink is not None:
            await legacy_sink.abort(RuntimeError("decimal acceptance cleanup"))
        with psycopg.connect(url) as conn:
            # The unique schema is created and owned by this one test only.
            conn.execute(sql.SQL("drop schema {} cascade").format(sql.Identifier(schema)))

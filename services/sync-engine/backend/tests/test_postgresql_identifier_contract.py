"""PG63 真机缺陷：建表成功后 catalog 物理列不能再次被当成缺失列。"""
import pytest

from app.targets.plugins.postgresql.identifiers import postgresql_physical_identifier
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.sql.model import SQLColumn, SQLTable, SQLTargetModel


ACTUAL = "issues_and_coordination_matters_delay_reason_expected_15e5dd116"
LOGICAL = ACTUAL + "a"


class CatalogConnection:
    def __init__(self, rows):
        self.rows = rows
    def cursor(self): return self
    def execute(self, *args): pass
    def fetchall(self): return self.rows
    def close(self): pass


def make_sink(columns=None):
    sink = PostgreSQLSink({"config": {"schema": "public"}})
    sink.attribute_renames = {}
    sink.object_renames = {}
    sink.model = sink._prepare_model(SQLTargetModel({"delivery_plan": SQLTable(
        "delivery_plan", columns or {LOGICAL: SQLColumn(LOGICAL)}
    )}))
    sink.connection = CatalogConnection([("delivery_plan", ACTUAL, "text", None, None)])
    sink.destructive_ddl_plan = []
    return sink


def test_pg63_preserves_existing_physical_contract_and_utf8_boundary():
    assert len(LOGICAL) == 64 and len(ACTUAL) == 63
    assert postgresql_physical_identifier(LOGICAL) == ACTUAL
    assert postgresql_physical_identifier("列" * 22) == "列" * 21
    assert postgresql_physical_identifier("Case2026_A") == "Case2026_A"


def test_pg63_collisions_fail_before_connect():
    with pytest.raises(ValueError, match="postgresql_column_identifier_collision"):
        make_sink({LOGICAL: SQLColumn(LOGICAL), ACTUAL + "b": SQLColumn(ACTUAL + "b")})
    with pytest.raises(ValueError, match="postgresql_column_identifier_collision"):
        make_sink({LOGICAL: SQLColumn(LOGICAL), ACTUAL: SQLColumn(ACTUAL)})


@pytest.mark.asyncio
async def test_pg63_catalog_comparison_prevents_duplicate_add_in_reconcile_and_preview():
    sink = make_sink()
    async def empty_set(): return set()
    async def forbidden_add(*args): raise AssertionError("existing physical column must not be added again")
    sink._fetch_previous_fields = empty_set
    sink._fetch_previous_classes = empty_set
    sink._fetch_existing_foreign_keys = empty_set
    sink._execute_isolated = forbidden_add
    assert await sink._fetch_existing_columns() == {"delivery_plan": {LOGICAL: "text"}}
    await sink._reconcile_schema()
    assert sink.schema_errors == []
    assert (await sink.preview_schema_convergence())["add_columns"] == []
    # 实际 catalog 名不能再次被技术名归一化，也不能把未知列猜成当前列。
    assert sink._logical_column_name("delivery_plan", "Case2026_A") == "Case2026_A"
    assert sink._logical_column_name("delivery_plan", ACTUAL + "other") == ACTUAL + "other"


@pytest.mark.asyncio
async def test_pg63_missing_column_is_still_added_and_type_drift_is_preserved():
    sink = make_sink()
    async def empty_set(): return set()
    sink._fetch_previous_fields = empty_set
    sink._fetch_previous_classes = empty_set
    statements = []
    async def execute(statement, params=None): statements.append(statement)
    sink._execute_isolated = execute
    sink.connection.rows = [("delivery_plan", "other_column", "text", None, None)]
    await sink._reconcile_schema()
    assert len(statements) == 1 and "ADD COLUMN" in statements[0] and LOGICAL in statements[0]
    sink.connection.rows = [("delivery_plan", ACTUAL, "bigint", None, None)]
    await sink._reconcile_schema()
    assert len(statements) == 1
    assert sink.destructive_ddl_plan[0]["column"] == LOGICAL
    assert sink.destructive_ddl_plan[0]["kind"] == "type_change"


@pytest.mark.asyncio
async def test_pg63_limits_decimal_and_fk_dependencies_use_same_logical_key():
    sink = make_sink()
    sink.connection.rows = [("delivery_plan", ACTUAL, 20, "numeric", 18, 2)]
    await sink._load_column_limits()
    assert sink._column_limits[("delivery_plan", LOGICAL)] == 20
    assert sink._actual_decimal_column_types[("delivery_plan", LOGICAL)] == "numeric(18,2)"
    sink.connection.rows = [("delivery_plan", ACTUAL, "fk_name", "parent")]
    assert await sink._fetch_foreign_key_dependencies() == [("delivery_plan", LOGICAL, "fk_name", "parent")]


@pytest.mark.asyncio
async def test_pg63_rename_and_deleted_metadata_use_physical_facts():
    sink = make_sink()
    old = "previous_expected_completion_date_" + "x" * 40
    sink.attribute_renames = {"delivery_plan": {old: LOGICAL}}
    sink._prepare_model(sink.model)
    assert sink._logical_column_name("delivery_plan", postgresql_physical_identifier(old)) == old
    removed = "removed_column_" + "x" * 60
    async def metadata(*args, **kwargs): return {("delivery_plan", LOGICAL), ("delivery_plan", removed)}
    sink._fetch_metadata_keys = metadata
    assert await sink._fetch_previous_fields() == {("delivery_plan", LOGICAL), ("delivery_plan", postgresql_physical_identifier(removed))}

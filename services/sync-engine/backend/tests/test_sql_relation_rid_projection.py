"""Business fields never stand in for committed relationship RIDs (real 862 bug)."""
import copy
import os
from uuid import uuid4

import pytest
from test_publication_plan_contract import controlled_edge_evidence

from app.targets.base import PipelineRunContext
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.plugins.mysql.sink import MySQLSink
from app.targets.plugins.dm.sink import DMSink
from app.targets.sql.model import compile_sql_target_model, relation_rid_column, sql_relation_parts, sql_canonical_type


def plan():
    def relation(key, cardinality="many_to_one"):
        return {"relationship_key": key, "from_class": "sales_order", "to_class": "customer",
                "cardinality": cardinality, "materialization_mode": "source_backed", "materialization_status": "validated",
                "evidence_refs": controlled_edge_evidence(key)}
    return {"ontology": {"sql_relation_projection_contract": "relationship-rid/v2", "classes": [
        {"class_name": "customer", "attributes": [{"field_name": "id", "canonical_type": "integer"}]},
        {"class_name": "sales_order", "attributes": [{"field_name": "customer_id", "canonical_type": "integer"}]},
    ], "relationships": [relation("billing_customer"), relation("shipping_customer"),
                            relation("order_liked_customer", "many_to_many"), relation("order_seen_customer", "many_to_many")]}}


@pytest.mark.parametrize(('cardinality', 'driver_side', 'owner'), [
    ('one_to_many', 'from', 'to'), ('many_to_one', 'to', 'from'),
])
def test_foreign_key_owner_follows_cardinality_when_driver_has_other_grain(cardinality, driver_side, owner):
    publication = plan()
    relation = publication['ontology']['relationships'][0]
    relation['cardinality'] = cardinality
    relation['relationship_rule'] = {'materialization_driver': {'side': driver_side, 'table': 'wide_sales'}}
    assert compile_sql_target_model(publication).relations['billing_customer'].owner_side == owner


@pytest.mark.asyncio
async def test_rebuild_receipt_counts_target_readback():
    import psycopg
    from psycopg import sql

    url = os.environ.get('TEST_DATA_SYNC_DATABASE_URL')
    if not url:
        pytest.skip('需要独立 PostgreSQL 测试库')
    schema = 'dg_rebuild_' + uuid4().hex[:18]
    with psycopg.connect(url) as conn:
        assert conn.execute('select current_database()').fetchone()[0].startswith('datagov_sync_fix_test_')
    publication = plan()
    publication['ontology']['identity_rebuild_namespace'] = schema
    sink = PostgreSQLSink({'id': 1, 'config': {'schema': schema}}, connection_factory=lambda _: psycopg.connect(url))
    try:
        await sink.open(PipelineRunContext('rebuild-readback', 1, None, 'plan', 'checksum', publication))
        await sink.write_objects([
            {'class_name': 'customer', 'object_id': 'C1', 'values': {'id': 1}},
            {'class_name': 'sales_order', 'object_id': 'O1', 'values': {'customer_id': 1}},
        ])
        await sink.write_relations([record('billing_customer')])
        with pytest.raises(RuntimeError, match='对象身份回读未通过'):
            await sink._verify_written_object_ids([{'class_name': 'customer', 'object_id': 'missing'}])
        assert (await sink.finish())['identity_rebuild_readback'] == {
            'object_ids_checked': 2, 'relation_endpoints_checked': 1, 'scope': 'committed_write_batches',
        }
    finally:
        await sink.abort(RuntimeError('验收结束'))
        with psycopg.connect(url) as conn:
            conn.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(schema)))


def record(key, target="C1"):
    return {"relationship_key": key, "from_class": "sales_order", "to_class": "customer", "from_id": "O1", "to_id": target}


@pytest.mark.asyncio
async def test_legacy_business_column_foreign_key_requires_review_before_target_mutation():
    import psycopg
    from psycopg import sql
    from app.targets.sql.base import SQLTargetError

    url = os.getenv("TEST_DATA_SYNC_DATABASE_URL", "")
    if not url:
        pytest.skip("Explicit isolated PostgreSQL test database required")
    schema = "legacy_relation_" + uuid4().hex[:10]
    with psycopg.connect(url) as conn:
        database = conn.execute("select current_database()").fetchone()[0]
        assert database.startswith(("datagov_sync_fix_test_", "standard_sync_acceptance_"))
        conn.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("create table {}.customer(object_id text primary key)").format(sql.Identifier(schema)))
        conn.execute(sql.SQL("create table {}.sales_order(object_id text primary key,customer_id text constraint fk_sales_order_billing_customer references {}.customer(object_id))").format(sql.Identifier(schema), sql.Identifier(schema)))
    sink = PostgreSQLSink({"id": 1, "config": {"schema": schema, "ddl_mode": "auto"}}, connection_factory=lambda _: psycopg.connect(url))
    try:
        with pytest.raises(SQLTargetError, match="sql_relation_projection_upgrade_required"):
            await sink.open(PipelineRunContext("legacy-rid", 1, None, "plan", "checksum", plan()))
        await sink.abort(RuntimeError("owned legacy fixture"))
        with psycopg.connect(url) as conn:
            assert conn.execute("select count(*) from information_schema.columns where table_schema=%s and column_name like 'rid_%%'",(schema,)).fetchone()[0] == 0
            assert conn.execute("select count(*) from information_schema.table_constraints where table_schema=%s and constraint_name='fk_sales_order_billing_customer'",(schema,)).fetchone()[0] == 1
    finally:
        await sink.abort(RuntimeError("owned legacy fixture cleanup"))
        with psycopg.connect(url) as conn:
            conn.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(schema)))


@pytest.mark.parametrize("family", ["integer", "string", "text"])
def test_business_fields_are_preserved_and_relation_columns_are_stable(family):
    value = plan()
    value["ontology"]["classes"][1]["attributes"][0]["canonical_type"] = family
    model = compile_sql_target_model(value)
    assert model.tables["sales_order"].columns["customer_id"].data_type == family
    assert {fk.column for fk in model.tables["sales_order"].foreign_keys} == {relation_rid_column("billing_customer"), relation_rid_column("shipping_customer")}
    assert len(model.relations) == 4
    reversed_plan = copy.deepcopy(value)
    reversed_plan["ontology"]["relationships"].reverse()
    assert compile_sql_target_model(reversed_plan).relations == model.relations
    assert sql_relation_parts(model, record("billing_customer"))[2] != sql_relation_parts(model, record("shipping_customer"))[2]
    links = [model.relations[key].table for key in ("order_liked_customer", "order_seen_customer")]
    assert len(set(links)) == 2
    assert all(model.tables[name].kind == "many_to_many_link" for name in links)


def test_old_ordinary_projection_requires_new_frozen_release_contract():
    value = plan()
    del value["ontology"]["sql_relation_projection_contract"]
    with pytest.raises(ValueError, match="sql_relation_projection_upgrade_required"):
        compile_sql_target_model(value)
    value["ontology"]["relationships"] = value["ontology"]["relationships"][2:3]
    assert "sales_order_customer_link" in compile_sql_target_model(value).tables


@pytest.mark.parametrize("raw,expected", [("bigint", "integer"), ("int64", "integer"), ("long", "integer"), ("int", "integer"),
                                        ("jsonb", "json"), ("object", "json"), ("array", "json")])
def test_shared_sql_type_aliases_match_platform_canonical_types(raw, expected):
    assert sql_canonical_type(raw) == expected


def test_old_changed_many_to_many_projection_requires_new_release_contract():
    value = plan()
    value["ontology"].pop("sql_relation_projection_contract")
    value["ontology"]["relationships"] = value["ontology"]["relationships"][2:]
    with pytest.raises(ValueError, match="sql_relation_projection_upgrade_required"):
        compile_sql_target_model(value)


@pytest.mark.parametrize("bad", [{"relationship_key": "unknown"}, {"relationship_key": ""}, {"to_id": None}, {"to_class": "unknown"}])
def test_unknown_ambiguous_or_incomplete_relations_are_explicit_errors(bad):
    with pytest.raises(ValueError):
        sql_relation_parts(compile_sql_target_model(plan()), {**record("billing_customer"), **bad})


def test_self_link_has_two_distinct_endpoint_columns():
    value = plan()
    value["ontology"]["relationships"] = [{"relationship_key": "customer_knows_customer", "from_class": "customer", "to_class": "customer",
        "cardinality": "many_to_many", "materialization_mode": "source_backed", "materialization_status": "validated", "evidence_refs": controlled_edge_evidence("customer_knows_customer")}]
    projection = compile_sql_target_model(value).relations["customer_knows_customer"]
    assert projection.from_column != projection.to_column


class RecordingConnection:
    def __init__(self):
        self.statements = []
        self.commits = 0
        self.rollbacks = 0
    def cursor(self): return self
    def execute(self, query, params=None): self.statements.append((str(query), params))
    def executemany(self, query, params): self.statements.append((str(query), params))
    def fetchall(self): return []
    def close(self): pass
    def commit(self): self.commits += 1
    def rollback(self): self.rollbacks += 1


@pytest.mark.asyncio
@pytest.mark.parametrize("sink_class", [PostgreSQLSink, MySQLSink, DMSink])
async def test_sql_sinks_refuse_a_different_existing_foreign_key(sink_class):
    from app.targets.sql.base import SQLRelationCardinalityConflict

    class OccupiedTarget(RecordingConnection):
        def fetchall(self):
            query, params = self.statements[-1]
            assert query.endswith("FOR UPDATE") and params == ["O1"]
            return [("O1", "C1")]

    connection = OccupiedTarget()
    sink = sink_class({"id": 1, "config": {"schema": "owned"}}, connection_factory=lambda _: connection)
    value = plan()
    sink.context = PipelineRunContext('fixture', 1, None, 'fixture', 'fixture', value)
    sink.model = compile_sql_target_model(value)
    sink.connection = connection
    with pytest.raises(SQLRelationCardinalityConflict):
        await sink.write_relations([record("billing_customer", "C2")])
    assert connection.commits == 0 and connection.rollbacks == 1
    assert len(connection.statements) == 1 and sink.relation_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("sink_class", [PostgreSQLSink, MySQLSink, DMSink])
async def test_early_fk_batches_defer_occupied_targets(sink_class):
    class Target(RecordingConnection):
        def fetchall(self):
            _, ids = self.statements[-1]
            values = {"O1": None, "O2": "previous", "O3": "C1"}
            return [(owner, values[owner]) for owner in ids if owner in values]

    connection = Target()
    sink = sink_class({"id": 1, "config": {"schema": "test"}}, connection_factory=lambda _: connection)
    sink.model = compile_sql_target_model(plan())
    sink.connection = connection
    rows = [{**record("billing_customer"), "from_id": owner} for owner in ("O1", "O2", "O3", "missing")]
    assert await sink.select_nonreplacing_relations(rows) == [rows[0], rows[2]]
    assert len(connection.statements) == 1 and connection.commits == 0
    assert await sink.select_nonreplacing_relations([rows[1]]) == []
    assert connection.rollbacks == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("sink_class", [PostgreSQLSink, MySQLSink, DMSink])
async def test_all_sql_sinks_write_delete_the_declared_rid_and_never_count_unknown_projection(sink_class):
    connection = RecordingConnection()
    sink = sink_class({"id": 1, "config": {"schema": "owned"}}, connection_factory=lambda _: connection)
    value = plan()
    sink.context = PipelineRunContext('fixture', 1, None, 'fixture', 'fixture', value)
    sink.model = compile_sql_target_model(value)
    sink.connection = connection
    await sink.write_relations([record("billing_customer"), record("shipping_customer", "C2")])
    assert sink.relation_count == 2
    assert connection.commits == 1
    writes = " ".join(query for query, _ in connection.statements)
    assert relation_rid_column("billing_customer") in writes and relation_rid_column("shipping_customer") in writes
    assert '"customer_id"' not in writes and "`customer_id`" not in writes
    with pytest.raises(ValueError):
        await sink.write_relations([record("unknown")])
    assert sink.relation_count == 2
    await sink.delete_relations([record("billing_customer")])
    assert relation_rid_column("billing_customer") in connection.statements[-1][0]


@pytest.mark.asyncio
@pytest.mark.parametrize("sink_class", [PostgreSQLSink, MySQLSink, DMSink])
async def test_lease_lost_after_sql_before_actual_commit_rolls_back_without_counting(sink_class):
    connection = RecordingConnection()
    sink = sink_class({"id": 1, "config": {"schema": "owned"}}, connection_factory=lambda _: connection)
    value = plan()
    sink.context = PipelineRunContext('fixture', 1, None, 'fixture', 'fixture', value)
    sink.model = compile_sql_target_model(value)
    sink.connection = connection
    def lost_lease():
        assert connection.statements, "The guard must run after transactional writes and immediately before commit"
        raise RuntimeError("release_task_lease_lost")
    sink.before_target_commit = lost_lease
    with pytest.raises(RuntimeError, match="release_task_lease_lost"):
        await sink.write_relations([record("billing_customer")])
    assert connection.commits == 0 and connection.rollbacks == 1
    assert sink.relation_count == 0


@pytest.mark.asyncio
async def test_real_postgresql_preserves_business_keys_and_separates_four_relations_with_idempotent_replay():
    import psycopg
    from psycopg import sql
    url = os.getenv("TEST_DATA_SYNC_DATABASE_URL", "")
    if not url:
        pytest.skip("Explicit isolated PostgreSQL test database required")
    with psycopg.connect(url) as conn:
        database = conn.execute("select current_database()").fetchone()[0]
    assert database.startswith(("datagov_sync_fix_test_", "standard_sync_acceptance_"))
    schema = "relation_rid_" + uuid4().hex[:10]
    sink = PostgreSQLSink({"id": 1, "config": {"schema": schema, "ddl_mode": "auto"}}, connection_factory=lambda _: psycopg.connect(url))
    value = plan()
    try:
        await sink.open(PipelineRunContext("rid-test", 1, None, "rid-plan", "rid-v2", value))
        await sink.write_objects([{"class_name": "customer", "object_id": "C1", "values": {"id": 1}},
                                  {"class_name": "customer", "object_id": "C2", "values": {"id": 2}},
                                  {"class_name": "sales_order", "object_id": "O1", "values": {"customer_id": 123}}])
        records = [record("billing_customer"), record("shipping_customer", "C2"), record("order_liked_customer"), record("order_seen_customer", "C2")]
        await sink.write_relations(records)
        await sink.write_relations(records)
        assert sink.relation_count == 8
        with psycopg.connect(url) as conn:
            actual = conn.execute(sql.SQL("select customer_id,{},{} from {}.sales_order").format(
                sql.Identifier(relation_rid_column("billing_customer")), sql.Identifier(relation_rid_column("shipping_customer")), sql.Identifier(schema))).fetchone()
            assert actual == (123, "C1", "C2")
            for key, expected in [("order_liked_customer", "C1"), ("order_seen_customer", "C2")]:
                table = sink.model.relations[key].table
                assert conn.execute(sql.SQL("select sales_order_id,customer_id from {}.{}").format(sql.Identifier(schema), sql.Identifier(table))).fetchall() == [("O1", expected)]
            fks = conn.execute("select count(*) from information_schema.table_constraints where table_schema=%s and constraint_type='FOREIGN KEY'", (schema,)).fetchone()[0]
            assert fks == 6
        await sink.delete_relations([record("billing_customer"), record("order_liked_customer")])
        with psycopg.connect(url) as conn:
            assert conn.execute(sql.SQL("select customer_id,{},{} from {}.sales_order").format(
                sql.Identifier(relation_rid_column("billing_customer")), sql.Identifier(relation_rid_column("shipping_customer")), sql.Identifier(schema))).fetchone() == (123, None, "C2")
            assert conn.execute(sql.SQL("select count(*) from {}.{}").format(sql.Identifier(schema), sql.Identifier(sink.model.relations["order_liked_customer"].table))).fetchone()[0] == 0
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            await sink.write_relations([record("billing_customer", "not-a-real-object")])
        assert sink.relation_count == 8
    finally:
        await sink.abort(RuntimeError("owned RID test finished"))
        with psycopg.connect(url) as conn:
            conn.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(schema)))


@pytest.mark.asyncio
async def test_real_postgresql_canonical_bigint_object_and_array_create_native_types():
    import psycopg
    from psycopg import sql
    url = os.getenv("TEST_DATA_SYNC_DATABASE_URL", "")
    if not url:
        pytest.skip("Explicit isolated PostgreSQL test database required")
    with psycopg.connect(url) as conn:
        assert conn.execute("select current_database()").fetchone()[0].startswith(("datagov_sync_fix_test_", "standard_sync_acceptance_"))
    schema = "sql_alias_" + uuid4().hex[:10]
    sink = PostgreSQLSink({"id": 1, "config": {"schema": schema, "ddl_mode": "auto"}}, connection_factory=lambda _: psycopg.connect(url))
    value = {"ontology": {"classes": [{"class_name": "typed", "attributes": [
        {"field_name": "large_id", "canonical_type": "bigint"}, {"field_name": "payload", "canonical_type": "object"},
        {"field_name": "items", "canonical_type": "array"}]}], "relationships": []}}
    try:
        await sink.open(PipelineRunContext("alias-test", 1, None, "alias-plan", "alias-native", value))
        # Mapping IR's JSON wire contract is exact JSON text before staging.
        await sink.write_objects([{"class_name": "typed", "object_id": "A", "values": {"large_id": 9007199254740993, "payload": '{"key":"value"}', "items": '[1,"two"]'}}])
        with psycopg.connect(url) as conn:
            types = dict(conn.execute("select column_name,data_type from information_schema.columns where table_schema=%s and table_name='typed'", (schema,)).fetchall())
            assert types["large_id"] == "bigint" and types["payload"] == types["items"] == "jsonb"
            assert conn.execute(sql.SQL("select large_id,payload,items from {}.typed").format(sql.Identifier(schema))).fetchone() == (9007199254740993, {"key": "value"}, [1, "two"])
    finally:
        await sink.abort(RuntimeError("owned alias test finished"))
        with psycopg.connect(url) as conn:
            conn.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(schema)))

@pytest.mark.asyncio
async def test_postgres_long_bridge_foreign_keys_adopt_only_matching_legacy_endpoint():
    from app.targets.plugins.postgresql.identifiers import postgresql_physical_identifier
    from app.targets.sql.model import SQLForeignKey, SQLTable, SQLTargetModel

    table = SQLTable("house_vacancy_snapshot_meta_house_vacancy_snapshot_row_link")
    for column, target in (("from_id", "house_vacancy_snapshot_meta"), ("to_id", "house_vacancy_snapshot_row")):
        table.foreign_keys.append(SQLForeignKey(f"fk_{table.name}_{target}", column, (target, "object_id")))
    first, second = table.foreign_keys
    old = postgresql_physical_identifier(first.name)
    assert old == postgresql_physical_identifier(second.name)
    class Cursor:
        def execute(self, *args): pass
        def fetchall(self): return [(old,)]
        def close(self): pass
    class Connection:
        def cursor(self): return Cursor()
    class Sink(PostgreSQLSink):
        async def _fetch_foreign_key_dependencies(self):
            return [(table.name, first.column, old, first.target[0])]
    sink = Sink({"id": 1, "config": {}})
    sink.connection = Connection()
    sink.model = sink._prepare_model(SQLTargetModel({table.name: table}))
    names = [sink._constraint_name(fk.name) for fk in table.foreign_keys]
    assert len(set(names)) == 2 and all(len(n.encode()) <= 63 for n in names)
    existing = await sink._fetch_existing_foreign_keys()
    assert names[0] in existing and names[1] not in existing
    assert names[1] in sink._add_foreign_key_statement(table, second)


@pytest.mark.asyncio
@pytest.mark.parametrize("sink_type", [PostgreSQLSink, DMSink])
async def test_relation_readback_batches_exact_pairs_and_preserves_duplicates(sink_type):
    sink = sink_type({"id": 1, "config": {}})
    sink.model = compile_sql_target_model(plan())
    calls = []
    class Cursor:
        def execute(self, query, args):
            calls.append((query, list(args)))
        def fetchall(self):
            args = calls[-1][1]
            return [(a, b) for a, b in zip(args[::2], args[1::2]) if b != "missing"]
        def close(self): pass
    class Connection:
        def cursor(self): return Cursor()
    sink.connection = Connection()
    records = [dict(record("billing_customer", "C"), from_id=str(i)) for i in range(260)]
    records.extend([records[0], record("billing_customer", "missing")])
    assert await sink.read_relation_presence(records) == [True] * 261 + [False]
    assert len(calls) == 2
    assert all("FOR UPDATE" in query and len(args) <= 512 for query, args in calls)
    assert ("?" in calls[0][0]) == (sink_type is DMSink)

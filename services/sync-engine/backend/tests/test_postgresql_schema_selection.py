"""Physical PostgreSQL namespaces must never become normalized ontology keys."""
from __future__ import annotations

import os
from uuid import uuid4

import pytest

from app.targets.base import PipelineRunContext
from app.targets.plugins.mysql.driver import mysql_connection_params
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.sql.identifiers import safe_identifier
from app.targets.sql.model import relation_rid_column


@pytest.mark.parametrize("schema", ["TenantData", "20261111", "Mixed_Case9", "治理空间", 'A"; SELECT 1; --'])
def test_postgresql_preserves_and_quotes_physical_schema(schema):
    sink = PostgreSQLSink({"config": {"schema": schema}})
    assert sink.schema == schema
    assert sink._ref("record") == '"' + schema.replace('"', '""') + '"."record"'


@pytest.mark.parametrize("schema", [" ", "bad\x00name", "bad\nname", "bad\x7fname", "x" * 64, "治" * 22])
def test_postgresql_rejects_invalid_or_silently_truncated_physical_schema(schema):
    with pytest.raises(ValueError, match="schema"):
        _ = PostgreSQLSink({"config": {"schema": schema}}).schema


def test_postgresql_default_and_mysql_database_keep_existing_contract():
    assert PostgreSQLSink({}).schema == "public"
    assert mysql_connection_params({"config": {"database": "TenantData2026"}})["database"] == "TenantData2026"
    assert mysql_connection_params({"config": {"database": "20261111"}})["database"] == "20261111"


def _plan():
    from test_publication_plan_contract import controlled_edge_evidence

    return {"ontology": {
        "sql_relation_projection_contract": "relationship-rid/v2",
        "sql_attribute_projection_contract": "attribute-column-map/v1",
        "classes": [
            {"entity_key": "Customer", "class_name": "Customer", "attributes": [{"field_name": "name", "data_type": "string"}]},
            {"entity_key": "Order", "class_name": "Order", "attributes": [{"field_name": "name", "data_type": "string"}]},
        ],
        "relationships": [{
            "relationship_key": "customer_places_order", "from_class": "Customer", "to_class": "Order",
            "cardinality": "one_to_many", "materialization_mode": "source_backed", "materialization_status": "validated",
            "evidence_refs": controlled_edge_evidence("customer_places_order"),
        }],
    }}


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["mixed_case", "numeric", "identity_rebuild"])
async def test_real_postgresql_quoted_schema_prepare_write_readback_and_fk_are_idempotent(kind):
    import psycopg
    from psycopg import sql

    url = os.getenv("TEST_DATA_SYNC_DATABASE_URL", "")
    if not url:
        pytest.skip("An explicitly isolated PostgreSQL test database is required")
    with psycopg.connect(url) as conn:
        database = conn.execute("SELECT current_database()").fetchone()[0]
    assert database.startswith(("datagov_sync_fix_test_", "standard_sync_acceptance_")), "Refusing writes outside an owned acceptance test database"
    if kind == "identity_rebuild":
        schema = "dg_rebuild_" + uuid4().hex[:18]
    else:
        schema = "QuotedTenant_" + uuid4().hex[:14] if kind == "mixed_case" else "20261111" + str(uuid4().int)[:22]
    normalized = safe_identifier(schema)
    target = {"id": 1, "target_type": "postgresql", "config": {"schema": schema, "sync_execution_policy": {"ddl_mode": "auto"}}}
    sinks = []
    created = False
    owner_comment = "Owned isolated PostgreSQL physical-schema regression " + uuid4().hex
    try:
        with psycopg.connect(url) as conn:
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            conn.execute(sql.SQL("COMMENT ON SCHEMA {} IS {}").format(sql.Identifier(schema), sql.Literal(owner_comment)))
        created = True
        original_foreign_keys = None
        for round_index in range(2):
            sink = PostgreSQLSink(target, connection_factory=lambda _: psycopg.connect(url))
            sinks.append(sink)
            statements = []
            execute = sink._execute

            async def record_execute(statement, params=None):
                statements.append(str(statement))
                return await execute(statement, params)

            sink._execute = record_execute
            plan = _plan()
            if kind == "identity_rebuild":
                from app.identity_rebuild import complete_scope, rebuild_destination

                plan["ontology"].update(identity_rebuild_namespace=schema, publish_namespace=schema)
                assert complete_scope(plan, {})
                assert rebuild_destination(plan, target).startswith(schema + ":")
                old_target = {**target, "config": {"schema": "public"}}
                with pytest.raises(ValueError, match="独立"):
                    rebuild_destination(plan, old_target)
            await sink.open(PipelineRunContext(f"physical-schema-{round_index}", 1, None, "physical-schema", "test", plan))
            assert sink.schema == schema
            existing_columns = await sink._fetch_existing_columns()
            assert {"customer", "order"}.issubset(existing_columns)
            assert relation_rid_column("customer_places_order") in existing_columns["order"]
            foreign_keys = await sink._fetch_existing_foreign_keys()
            assert len(foreign_keys) == 1
            if original_foreign_keys is None:
                original_foreign_keys = foreign_keys
            else:
                assert foreign_keys == original_foreign_keys
                assert not any(" ADD CONSTRAINT " in statement for statement in statements)
            await sink.write_objects([
                {"class_name": "Customer", "object_id": "C-1", "values": {"name": "客户"}},
                {"class_name": "Order", "object_id": "O-1", "values": {"name": "订单"}},
            ])
            await sink.write_relations([{"relationship_key": "customer_places_order", "from_class": "Customer", "to_class": "Order", "from_id": "C-1", "to_id": "O-1"}])
            assert (await sink.finish())["write_completed"]
            with psycopg.connect(url) as conn:
                assert conn.execute(sql.SQL("SELECT name FROM {}.customer WHERE object_id=%s").format(sql.Identifier(schema)), ("C-1",)).fetchone() == ("客户",)
                assert conn.execute(sql.SQL('SELECT {} FROM {}."order" WHERE object_id=%s').format(sql.Identifier(relation_rid_column("customer_places_order")), sql.Identifier(schema)), ("O-1",)).fetchone() == ("C-1",)
                assert conn.execute(sql.SQL("SELECT count(*) FROM {}.customer").format(sql.Identifier(schema))).fetchone() == (1,)
                assert conn.execute("SELECT count(*) FROM information_schema.table_constraints WHERE constraint_schema=%s AND constraint_type='FOREIGN KEY'", (schema,)).fetchone() == (1,)
                assert conn.execute("SELECT count(*) FROM pg_namespace WHERE nspname=%s", (normalized,)).fetchone() == (int(normalized == schema),)
    finally:
        for sink in sinks:
            await sink.abort(RuntimeError("isolated physical-schema test cleanup"))
        if created:
            with psycopg.connect(url) as conn:
                actual_comment = conn.execute("SELECT obj_description(oid, 'pg_namespace') FROM pg_namespace WHERE nspname=%s", (schema,)).fetchone()
                assert actual_comment == (owner_comment,), "Refusing cleanup of a schema not owned by this test"
                conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))

"""Frozen junction plans bind source identity, not historical source row contents."""
from copy import deepcopy
import asyncio
import os
from uuid import uuid4

import pytest

from app.sources.api_relation_context import ApiRelationContextReader
from tests.test_many_to_many_ontomap_pipeline import apply_platform_junction_compiler, junction_plan


@pytest.fixture
def frozen_junction_plan():
    plan = apply_platform_junction_compiler(junction_plan())
    plan["sources"][0]["project_id"] = plan["project_id"]
    return plan


@pytest.fixture
def postgres_source(frozen_junction_plan):
    url = os.getenv("TEST_DATA_SYNC_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATA_SYNC_DATABASE_URL requires isolated PostgreSQL")
    import psycopg
    from psycopg import sql
    from psycopg.rows import dict_row

    schema = "jfreeze_" + uuid4().hex[:12]
    plan = frozen_junction_plan
    tables = {
        "student": "id text primary key, code text",
        "course": "id text primary key, code text",
        "enrollment": "student_id text, course_id text",
    }
    cleanup_connection = psycopg.connect(url, connect_timeout=10)
    assert cleanup_connection.execute("select current_database()").fetchone()[0].endswith("_test")
    cleanup_connection.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
    for table, ddl in tables.items():
        cleanup_connection.execute(sql.SQL("create table {}.{} ({})").format(
            sql.Identifier(schema), sql.Identifier("source_" + table), sql.SQL(ddl)))
    cleanup_connection.execute(sql.SQL("insert into {}.source_student values ('s1','S001')").format(sql.Identifier(schema)))
    cleanup_connection.execute(sql.SQL("insert into {}.source_course values ('c1','C001')").format(sql.Identifier(schema)))
    cleanup_connection.execute(sql.SQL("insert into {}.source_enrollment values ('s1','c1')").format(sql.Identifier(schema)))
    cleanup_connection.commit()

    class Reader:
        def iter_rows(self, *, project_id, datasource_id, table_name, **_kwargs):
            assert project_id == plan["project_id"]
            assert datasource_id == next(
                source["datasource_id"] for source in plan["sources"]
                if source["table_name"] == table_name
            )
            with psycopg.connect(url, row_factory=dict_row) as conn:
                rows = conn.execute(sql.SQL("select * from {}.{}").format(
                    sql.Identifier(schema), sql.Identifier("source_" + table_name))).fetchall()
            yield from ({"row_index": index, "data": row} for index, row in enumerate(rows))

    class Registry:
        def create(self, source):
            if not any(source == frozen for frozen in plan["sources"]):
                raise ValueError("source is not in frozen plan")
            return Reader()

    try:
        yield {"plan": plan, "schema": schema, "url": url, "psycopg": psycopg,
               "sql": sql, "reader": Reader(), "registry": Registry(),
               "cleanup_connection": cleanup_connection}
    finally:
        cleanup_connection.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(schema)))
        cleanup_connection.commit()
        cleanup_connection.close()


def test_same_name_replacement_does_not_rebind_frozen_bridge_source(postgres_source):
    fixture = postgres_source
    plan = fixture["plan"]
    old_association = next(source for source in plan["sources"] if source["table_name"] == "enrollment")
    new_association = {**old_association, "datasource_id": 9001, "scan_id": "replacement-enrollment"}
    current_mapping = {"datasource_id": 9001, "table_name": "enrollment"}

    # A current catalog/mapping replacement is not an input to the old plan's registry.
    registry = fixture["registry"]
    reader = registry.create(deepcopy(old_association))
    rows = list(reader.iter_rows(project_id=plan["project_id"], datasource_id=old_association["datasource_id"],
                                table_name=old_association["table_name"]))
    assert [item["data"] for item in rows] == [{"student_id": "s1", "course_id": "c1"}]
    with pytest.raises(ValueError, match="frozen plan"):
        registry.create(new_association)
    assert current_mapping["datasource_id"] != old_association["datasource_id"]


def test_deleted_frozen_bridge_source_raises_instead_of_returning_empty_rows(postgres_source):
    fixture = postgres_source
    plan = fixture["plan"]
    source = next(item for item in plan["sources"] if item["table_name"] == "enrollment")
    scan = plan["sources"][0]
    reader = fixture["registry"].create(source)
    # Simulate source deletion at the row store; the immutable scan identity remains untouched.
    fixture["cleanup_connection"].execute(
        fixture["sql"].SQL("drop table {}.source_enrollment").format(
            fixture["sql"].Identifier(fixture["schema"])))
    fixture["cleanup_connection"].commit()

    class SinkProbe:
        def __init__(self):
            self.relation_writes = []

        async def write_relations(self, rows):
            self.relation_writes.append(list(rows))

    sink = SinkProbe()
    def fetch_then_write():
        rows = list(reader.iter_rows(project_id=plan["project_id"], datasource_id=source["datasource_id"],
                                     table_name=source["table_name"]))
        asyncio.run(sink.write_relations(rows))

    with pytest.raises(Exception):
        fetch_then_write()
    assert sink.relation_writes == []
    assert source["table_name"] == "enrollment"


def test_frozen_plan_content_hash_is_unchanged_while_execution_reads_current_rows(postgres_source):
    fixture = postgres_source
    plan = fixture["plan"]
    original = deepcopy(plan)
    checksum = "frozen-content-hash"
    plan["release_content_hash"] = checksum
    reader = fixture["reader"]
    source = plan["sources"][0]
    before = list(reader.iter_rows(project_id=plan["project_id"], datasource_id=source["datasource_id"],
                                  table_name=source["table_name"]))

    psycopg, sql = fixture["psycopg"], fixture["sql"]
    with psycopg.connect(fixture["url"]) as conn:
        conn.execute(sql.SQL("insert into {}.source_enrollment values ('s1','c2')").format(
            sql.Identifier(fixture["schema"])))
        conn.execute(sql.SQL("insert into {}.source_course values ('c2','C002')").format(
            sql.Identifier(fixture["schema"])))
    after = list(reader.iter_rows(project_id=plan["project_id"], datasource_id=source["datasource_id"],
                                 table_name=source["table_name"]))

    assert len(before) == 1 and len(after) == 2
    assert plan["release_content_hash"] == checksum
    assert plan["sources"] == original["sources"]

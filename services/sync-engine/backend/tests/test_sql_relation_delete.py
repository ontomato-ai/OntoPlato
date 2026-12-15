"""数据库目标关系数据删除契约测试。

锁死 sink 的关系删除行为：多对多 link 表 DELETE、一对多外键置空、
类型冲突（无外键）时跳过。
"""
from __future__ import annotations

import pytest

from app.targets.base import PipelineRunContext
from app.sync_io_metrics import collect_sync_io, io_snapshot
from app.targets.plugins.mysql.sink import MySQLSink
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.sql.model import relation_rid_column


class RecordingConnection:
    def __init__(self, existing_columns=None):
        self.existing_columns = list(existing_columns or [])
        self.sql = []
        self.params = []
        self._fetch = []

    def cursor(self):
        return self

    def execute(self, statement, params=None):
        self.sql.append(str(statement))
        self.params.append(params)
        if "information_schema.columns" in statement:
            self._fetch = list(self.existing_columns)
        else:
            self._fetch = []

    def fetchall(self):
        return self._fetch

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def plan_with_relation(cardinality):
    return {
        "project_id": 42,
        "plan_id": "plan-1",
        "plan_checksum": "a" * 64,
        "ontology": {
            "sql_relation_projection_contract": "relationship-rid/v2",
            "classes": [
                {"entity_key": "customer", "class_name": "customer", "attributes": []},
                {"entity_key": "order", "class_name": "order", "attributes": []},
            ],
            "relationships": [
                {"relationship_key": "customer_places_order", "from_class": "customer",
                 "to_class": "order", "cardinality": cardinality, "edge_name": "places",
                 # 平台只物化「已验证」的关系（publication/context.py 对未带状态的
                 # source_backed 关系直接报错）；该字段后来成为必需项，fixture 补齐。
                 "materialization_mode": "source_backed",
                 "materialization_status": "validated",
                 "evidence_refs": [{"evidence_type": "relationship_source_validation",
                                    "contract": "relationship_source_validation/v2", "status": "validated",
                                    "relation_fetch": {"available": True, "endpoint_presence_verified": True}}]},
            ],
        },
    }


def ctx(p):
    return PipelineRunContext("run", 42, 3, "plan-1", "a" * 64, p)


def mysql_target():
    return {"id": 9, "target_type": "mysql", "endpoint": "mysql.example.com:3306",
            "auth_config": {"username": "writer", "password": "secret"},
            "config": {"database": "analytics", "sync_execution_policy": {"delete_mode": "soft_delete"}}}


def pg_target():
    return {"id": 9, "target_type": "postgresql", "endpoint": "pg.example.com:5432",
            "auth_config": {"username": "writer", "password": "secret"},
            "config": {"database": "analytics", "schema": "public",
                       "sync_execution_policy": {"delete_mode": "soft_delete"}}}


def relation_record():
    return {"relationship_key": "customer_places_order", "from_class": "customer",
            "to_class": "order", "from_id": "CU-1", "to_id": "O-1"}


@pytest.mark.asyncio
async def test_mysql_sink_deletes_link_table_relation():
    conn = RecordingConnection()
    sink = MySQLSink(mysql_target(), connection_factory=lambda _t: conn)
    await sink.open(ctx(plan_with_relation("many_to_many")))
    await sink.delete_relations([relation_record()])
    await sink.finish()
    joined = "\n".join(conn.sql)
    assert "DELETE FROM `customer_order_link`" in joined


@pytest.mark.asyncio
async def test_mysql_sink_clears_fk_on_relation_delete():
    conn = RecordingConnection()
    sink = MySQLSink(mysql_target(), connection_factory=lambda _t: conn)
    await sink.open(ctx(plan_with_relation("one_to_many")))
    await sink.delete_relations([relation_record()])
    await sink.finish()
    joined = "\n".join(conn.sql)
    assert f"UPDATE `order` SET `{relation_rid_column('customer_places_order')}`=NULL" in joined


@pytest.mark.asyncio
async def test_postgresql_sink_clears_fk_on_relation_delete():
    conn = RecordingConnection()
    sink = PostgreSQLSink(pg_target(), connection_factory=lambda _t: conn)
    await sink.open(ctx(plan_with_relation("one_to_many")))
    await sink.delete_relations([relation_record()])
    await sink.finish()
    joined = "\n".join(conn.sql)
    assert f'UPDATE "public"."order" SET "{relation_rid_column("customer_places_order")}"=NULL' in joined


@pytest.mark.asyncio
@pytest.mark.parametrize("sink_class,target", [(PostgreSQLSink, pg_target), (MySQLSink, mysql_target)])
@pytest.mark.parametrize("cardinality", ["many_to_many", "one_to_many"])
async def test_relation_delete_uses_exact_pairs_in_bounded_statements(sink_class, target, cardinality):
    conn = RecordingConnection()
    sink = sink_class(target(), connection_factory=lambda _: conn)
    await sink.open(ctx(plan_with_relation(cardinality)))
    edges = [dict(relation_record(), from_id=f"C{i}", to_id=f"O{i}") for i in range(500)]
    conn.sql.clear()
    conn.params.clear()
    with collect_sync_io():
        await sink.delete_relations(edges + edges[:2])
        metrics = io_snapshot()
    assert {k: metrics[k]["calls"] for k in ("target_write", "target_readback", "target_commit")} == {
        "target_write": 2, "target_readback": 2, "target_commit": 1,
    }
    writes = [(s, p) for s, p in zip(conn.sql, conn.params) if not s.startswith("SELECT")]
    assert all(") IN (" in s and len(p) <= 512 for s, p in writes)
    assert sum(len(p) for _, p in writes) == 1000

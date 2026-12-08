"""数据库目标结构漂移收敛（ALTER TABLE ADD COLUMN）契约测试。

数据库目标的一键同步不单独走「本体结构」步骤，建表只在 sink.open 的
``CREATE TABLE IF NOT EXISTS`` 里发生。本体新增属性后，已有表不会自动补列，
写新字段会报 Unknown column。本测试锁死：sink.open 回读目标库已有列，对缺失列
逐列 ``ALTER TABLE ADD COLUMN``。
"""
from __future__ import annotations

import pytest

from app.targets.base import PipelineRunContext
from app.targets.plugins.mysql.sink import MySQLSink
from app.targets.plugins.postgresql.sink import PostgreSQLSink


class ReconcileConnection:
    def __init__(self, existing_columns):
        # existing_columns: list[(table_name, column_name)]
        self.existing_columns = list(existing_columns)
        self.sql = []
        self._fetch = []

    def cursor(self):
        return self

    def execute(self, statement, params=None):
        self.sql.append(str(statement))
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


def plan():
    return {
        "project_id": 42,
        "plan_id": "plan-1",
        "plan_checksum": "a" * 64,
        "ontology": {
            "classes": [
                {
                    "entity_key": "Customer",
                    "class_name": "Customer",
                    "name_zh": "客户",
                    "attributes": [
                        {"field_name": "name", "data_type": "string"},
                        {"field_name": "level", "data_type": "int"},
                    ],
                },
            ],
            "relationships": [],
        },
    }


def plan_with_rename():
    p = plan()
    p["ontology"]["attribute_renames"] = {"Customer": {"level": "level_no"}}
    return p


def context():
    return PipelineRunContext("run", 42, 3, "plan-1", "a" * 64, plan())


def mysql_target():
    return {"id": 9, "target_type": "mysql", "endpoint": "mysql.example.com:3306",
            "auth_config": {"username": "writer", "password": "secret"},
            "config": {"database": "analytics"}}


def pg_target():
    return {"id": 9, "target_type": "postgresql", "endpoint": "pg.example.com:5432",
            "auth_config": {"username": "writer", "password": "secret"},
            "config": {"database": "analytics", "schema": "public"}}


@pytest.mark.asyncio
async def test_mysql_sink_adds_missing_column_on_drift():
    conn = ReconcileConnection([("customer", "object_id"), ("customer", "name")])
    sink = MySQLSink(mysql_target(), connection_factory=lambda _t: conn)
    await sink.open(context())
    assert any("ALTER TABLE" in s and "ADD COLUMN" in s and "level" in s for s in conn.sql)


@pytest.mark.asyncio
async def test_mysql_sink_skips_reconcile_when_columns_exist():
    conn = ReconcileConnection([("customer", "object_id"), ("customer", "name"), ("customer", "level")])
    sink = MySQLSink(mysql_target(), connection_factory=lambda _t: conn)
    await sink.open(context())
    assert not any("ALTER TABLE" in s and "ADD COLUMN" in s for s in conn.sql)


@pytest.mark.asyncio
async def test_postgresql_sink_adds_missing_column_on_drift():
    conn = ReconcileConnection([("customer", "object_id"), ("customer", "name")])
    sink = PostgreSQLSink(pg_target(), connection_factory=lambda _t: conn)
    await sink.open(context())
    assert any("ALTER TABLE" in s and "ADD COLUMN" in s and "level" in s for s in conn.sql)


def test_add_column_statement_uses_column_definition():
    from app.targets.sql.model import SQLColumn

    mysql_stmt = MySQLSink._add_column_statement(
        MySQLSink(mysql_target()), "customer", SQLColumn(name="level", data_type="int", comment="等级")
    )
    assert mysql_stmt == "ALTER TABLE `customer` ADD COLUMN `level` BIGINT COMMENT '等级'"

    pg_stmt = PostgreSQLSink._add_column_statement(
        PostgreSQLSink(pg_target()), "customer", SQLColumn(name="level", data_type="int", comment="等级")
    )
    assert pg_stmt == 'ALTER TABLE "public"."customer" ADD COLUMN "level" BIGINT'

    pg_required_stmt = PostgreSQLSink._add_column_statement(
        PostgreSQLSink(pg_target()),
        "customer",
        SQLColumn(name="needs_review", data_type="boolean", nullable=False),
    )
    assert pg_required_stmt == 'ALTER TABLE "public"."customer" ADD COLUMN "needs_review" BOOLEAN'


@pytest.mark.asyncio
async def test_mysql_sink_renames_column_when_plan_declares_rename():
    conn = ReconcileConnection([("customer", "object_id"), ("customer", "level")])
    sink = MySQLSink(mysql_target(), connection_factory=lambda _t: conn)
    ctx = PipelineRunContext("run", 42, 3, "plan-1", "a" * 64, plan_with_rename())
    await sink.open(ctx)
    assert any("RENAME COLUMN" in s and "level" in s and "level_no" in s for s in conn.sql)


def test_rename_column_statement_uses_shared_contract():
    from app.targets.sql.base import SQLTargetBase

    class _Probe(SQLTargetBase):
        target_type = "probe"

    assert _Probe({"id": 1})._rename_column_statement("customer", "level", "level_no") == \
        "ALTER TABLE customer RENAME COLUMN level TO level_no"
    assert _Probe({"id": 1})._rename_table_statement("customer", "client") == \
        "ALTER TABLE customer RENAME TO client"


def test_m3_side_rename_table_builder_not_applicable():
    # SQL 侧才有 RENAME TABLE；M3 侧对象重命名不支持（硬边界），走删旧建新。
    import inspect
    from app.targets.sql.base import SQLTargetBase

    source = inspect.getsource(SQLTargetBase._reconcile_schema)
    assert "_rename_table_statement" in source
    assert "object_renames" in source



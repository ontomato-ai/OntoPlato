"""数据库目标破坏性结构 DDL 的 ddl_mode 门禁契约测试。

锁死：删表/删列/类型变更三类破坏性变更在 ddl_mode 下的行为——
auto 执行、block 阻断、review/ddl_only 只记录不执行。
"""
from __future__ import annotations

import pytest

from app.targets.base import PipelineRunContext
from app.targets.plugins.mysql.sink import MySQLSink


class ReconcileConnection:
    def __init__(self, existing_columns, previous_classes=(), previous_fields=()):
        # existing_columns: list[(table_name, column_name, column_type)]
        # previous_classes: list[str]，上次数据同步发布的类
        # previous_fields: list[(table_name, column_name)]，上次数据同步发布的列
        self.existing_columns = list(existing_columns)
        self.previous_classes = list(previous_classes)
        self.previous_fields = list(previous_fields)
        self.sql = []
        self._fetch = []

    def cursor(self):
        return self

    def execute(self, statement, params=None):
        self.sql.append(str(statement))
        if "information_schema.columns" in statement:
            self._fetch = list(self.existing_columns)
        elif "_datagov_ontology_classes" in statement:
            self._fetch = [(c,) for c in self.previous_classes]
        elif "_datagov_ontology_fields" in statement:
            self._fetch = [(f"{t}.{c}",) for t, c in self.previous_fields]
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
                {"entity_key": "customer", "class_name": "customer", "attributes": [
                    {"field_name": "name", "data_type": "string"},
                    {"field_name": "level", "data_type": "int"},
                ]},
            ],
            "relationships": [],
        },
    }


def ctx():
    return PipelineRunContext("run", 42, 3, "plan-1", "a" * 64, plan())


def target(ddl_mode):
    return {"id": 9, "target_type": "mysql", "endpoint": "mysql.example.com:3306",
            "auth_config": {"username": "writer", "password": "secret"},
            "config": {"database": "analytics", "sync_execution_policy": {"ddl_mode": ddl_mode}}}


# 目标库已有列：customer 有 name(string) + level(varchar，与 model int 冲突) + old_col(上次发布的列，本次已删)。
# 上次同步：发布了 old_table 类 + customer.old_col 列（本次 model 已删除）。
EXISTING = [
    ("customer", "object_id", "varchar(255)"),
    ("customer", "name", "varchar(255)"),
    ("customer", "level", "varchar(255)"),
    ("customer", "old_col", "varchar(255)"),
    ("old_table", "legacy_col", "varchar(255)"),
]
PREVIOUS_CLASSES = ["customer", "old_table"]
PREVIOUS_FIELDS = [("customer", "object_id"), ("customer", "name"), ("customer", "old_col")]


def make_conn():
    return ReconcileConnection(EXISTING, PREVIOUS_CLASSES, PREVIOUS_FIELDS)


@pytest.mark.asyncio
async def test_auto_mode_executes_destructive_ddl():
    conn = make_conn()
    sink = MySQLSink(target("auto"), connection_factory=lambda _t: conn)
    await sink.open(ctx())
    joined = "\n".join(conn.sql)
    assert "DROP TABLE `old_table`" in joined
    assert "DROP COLUMN `old_col`" in joined
    assert "MODIFY COLUMN" in joined and "level" in joined


@pytest.mark.asyncio
async def test_block_mode_raises_with_diff_summary():
    conn = make_conn()
    sink = MySQLSink(target("block"), connection_factory=lambda _t: conn)
    with pytest.raises(RuntimeError) as excinfo:
        await sink.open(ctx())
    message = str(excinfo.value)
    assert "结构差异" in message
    assert "old_table" in message and "old_col" in message and "level" in message
    joined = "\n".join(conn.sql)
    assert "DROP TABLE" not in joined


@pytest.mark.asyncio
async def test_review_mode_records_plan_without_executing():
    conn = make_conn()
    sink = MySQLSink(target("review"), connection_factory=lambda _t: conn)
    await sink.open(ctx())
    kinds = {item["kind"] for item in sink.destructive_ddl_plan}
    assert kinds == {"drop_table", "drop_column", "type_change"}
    joined = "\n".join(conn.sql)
    assert "DROP TABLE" not in joined and "DROP COLUMN" not in joined and "MODIFY COLUMN" not in joined

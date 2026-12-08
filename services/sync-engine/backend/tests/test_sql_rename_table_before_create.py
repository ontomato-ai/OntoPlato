"""回归：SQL 目标的「对象重命名」必须在建表之前执行。

真机缺陷（2026-09-20，P1-4 对象重命名，MySQL 56 / 项目 196）：
`process_route` → `process_route_v3` 后同步，目标端出现**新建的空表** + 旧表残留，
数据写入报 1364（Field 'id' doesn't have a default value）。

根因：`open()` 的顺序是 `_ensure_schema()`（对模型里每张表 CREATE TABLE IF NOT EXISTS，
包含改名后的新表名）→ `_reconcile_schema()`（才按 `object_renames` 做 RENAME TABLE）。
先建表后改名，新表已存在 → RENAME 失败/被跳过，旧表留着。

修复：`_apply_object_renames()` 提前到 `_ensure_schema()` 之前。本测试锁「顺序」与
「仍然会改名」两件事。
"""
import asyncio
import inspect

from app.targets.base import PipelineRunContext
from app.targets.plugins.mysql.sink import MySQLSink
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.sql.base import SQLTargetBase


class ReconcileConnection:
    def __init__(self, existing_columns):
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


def plan_with_rename():
    """模型里只有改名后的类 process_route_v3；计划里带 object_renames。"""

    return {
        "project_id": 42,
        "plan_id": "plan-1",
        "plan_checksum": "a" * 64,
        "ontology": {
            "classes": [
                {"entity_key": "process_route_v3", "class_name": "process_route_v3", "name_zh": "工艺路线",
                 "attributes": [{"field_name": "process_id", "data_type": "string"}]},
            ],
            "relationships": [],
            "object_renames": {"process_route": "process_route_v3"},
        },
    }


def target(target_type):
    return {
        "id": 9,
        "target_type": target_type,
        "endpoint": "db.example.com:5432",
        "auth_config": {"username": "writer", "password": "secret"},
        "config": {"database": "analytics", "schema": "public"},
    }


def _open_and_collect(sink_cls, target_type):
    connection = ReconcileConnection([
        ("process_route", "object_id"), ("process_route", "process_id"),
    ])
    sink = sink_cls(target(target_type), connection_factory=lambda _t: connection)
    context = PipelineRunContext("run", 42, 3, "plan-1", "a" * 64, plan_with_rename())
    asyncio.run(sink.open(context))
    return sink, connection


def _is_rename_statement(statement: str) -> bool:
    upper = statement.upper()
    return "RENAME TABLE" in upper or "RENAME TO" in upper


def _assert_rename_precedes_create(sink_cls, target_type):
    sink, connection = _open_and_collect(sink_cls, target_type)

    rename_index = next(
        (index for index, statement in enumerate(connection.sql) if _is_rename_statement(statement)),
        None,
    )
    create_index = next(
        (
            index
            for index, statement in enumerate(connection.sql)
            if "CREATE TABLE" in statement.upper() and "process_route_v3" in statement
        ),
        None,
    )
    assert rename_index is not None, f"没有执行表重命名：{connection.sql}"
    assert create_index is not None, f"没有为新类建表：{connection.sql}"
    assert rename_index < create_index, (
        "对象重命名跑在建表之后：目标端会先出现改名后的空表，RENAME 失败/被跳过，旧表残留：\n"
        + "\n".join(connection.sql)
    )
    assert "process_route" in connection.sql[rename_index]


def test_mysql_renames_object_before_creating_tables():
    _assert_rename_precedes_create(MySQLSink, "mysql")


def test_postgresql_renames_object_before_creating_tables():
    _assert_rename_precedes_create(PostgreSQLSink, "postgresql")


def test_rename_is_skipped_when_old_table_absent():
    """旧表不存在时不该发 RENAME（否则目标库报 1146 table doesn't exist）。"""

    connection = ReconcileConnection([("process_route_v3", "object_id")])
    sink = MySQLSink(target("mysql"), connection_factory=lambda _t: connection)
    context = PipelineRunContext("run", 42, 3, "plan-1", "a" * 64, plan_with_rename())
    asyncio.run(sink.open(context))

    assert not [statement for statement in connection.sql if _is_rename_statement(statement)]


def test_open_applies_object_renames_before_ensure_schema():
    """按真实调用顺序比较（注释里也会提到方法名，不能直接 index 字符串）。"""

    import re

    source = inspect.getsource(SQLTargetBase.open)
    calls = [match.group(1) for match in re.finditer(r"await self\.(\w+)\(", source)]
    assert "_apply_object_renames" in calls, calls
    assert "_ensure_schema" in calls, calls
    assert calls.index("_apply_object_renames") < calls.index("_ensure_schema"), calls

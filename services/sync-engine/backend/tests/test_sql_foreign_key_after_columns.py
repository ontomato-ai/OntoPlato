"""回归：SQL 目标「补列」必须先于「补外键」。

真机缺陷（2026-09-20，PostgreSQL 目标 64 / 项目 217）：关系列此前被
``ddl_mode=auto`` 真删（`agent.service_session_id`），再次同步要把它恢复时整跑失败：

    column "service_session_id" referenced in foreign key constraint does not exist

根因：建外键阶段原本写在两个插件的 ``_ensure_schema()`` 里，而 ``open()`` 的顺序是
``_ensure_schema()`` → ``_reconcile_schema()``（补列）；外键跑在补列之前，目标库已有表
缺这一列时必然失败（MySQL 同序报 1072 `Key column ... doesn't exist in table`）。

修复：外键补建上移到 ``SQLTargetBase._ensure_foreign_keys()``，在 ``_reconcile_schema()``
之后调用。本测试同时锁「顺序」与「仍然会补外键」两件事。
"""
import asyncio
import inspect

from app.targets.base import PipelineRunContext
from app.targets.plugins.mysql.sink import MySQLSink
from app.targets.plugins.postgresql.sink import PostgreSQLSink


class ReconcileConnection:
    """回读 information_schema 的最小连接替身：记录执行过的 SQL（与既有 SQL sink 测试同款）。"""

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


def plan_relation_only_fk():
    """Order 侧**没有** customer_id 属性列：外键列完全由关系派生（模型编译时会补进列集合）。"""

    return {
        "project_id": 42,
        "plan_id": "plan-1",
        "plan_checksum": "a" * 64,
        "ontology": {
            "sql_relation_projection_contract": "relationship-rid/v2",
            "classes": [
                {"entity_key": "Customer", "class_name": "Customer", "name_zh": "客户",
                 "attributes": [{"field_name": "name", "data_type": "string"}]},
                {"entity_key": "Order", "class_name": "Order", "name_zh": "订单",
                 "attributes": [{"field_name": "amount", "data_type": "decimal"}]},
            ],
            "relationships": [{
                "relationship_key": "customer_places_order", "from_class": "Customer",
                "to_class": "Order", "cardinality": "one_to_many",
                "predicate_zh": "下单", "edge_name": "places",
                "materialization_mode": "source_backed",
                # 平台只物化「已验证」的关系（publication/context.py 会拒绝未校验关系）。
                "materialization_status": "validated",
                "evidence_refs": [{"evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v2",
                    "status": "validated", "relation_fetch": {"available": True, "endpoint_presence_verified": True}}],
            }],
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
    # 目标库已有 customer / order 表，但**缺关系外键列**（= 关系列曾被删的场景）。
    connection = ReconcileConnection([
        ("customer", "object_id"), ("customer", "name"),
        ("order", "object_id"), ("order", "amount"),
    ])
    sink = sink_cls(target(target_type), connection_factory=lambda _t: connection)
    context = PipelineRunContext("run", 42, 3, "plan-1", "a" * 64, plan_relation_only_fk())
    asyncio.run(sink.open(context))
    return sink, connection


def _assert_add_column_precedes_foreign_key(sink_cls, target_type):
    sink, connection = _open_and_collect(sink_cls, target_type)
    assert sink.model is not None
    foreign_keys = sink.model.tables["order"].foreign_keys
    assert foreign_keys, f"模型未派生关系外键：{sink.model.tables['order']}"
    column = foreign_keys[0].column

    add_column = [
        index for index, statement in enumerate(connection.sql)
        if "ADD COLUMN" in statement and column in statement
    ]
    add_foreign_key = [
        index for index, statement in enumerate(connection.sql)
        if "FOREIGN KEY" in statement and column in statement
    ]
    assert add_column, f"没有为关系外键列补列：{connection.sql}"
    assert add_foreign_key, f"没有补建外键约束：{connection.sql}"
    assert add_column[0] < add_foreign_key[0], (
        "补外键跑在补列之前，目标库缺该列时会整跑失败：\n" + "\n".join(connection.sql)
    )
    return connection, column


def test_mysql_adds_foreign_key_column_before_constraint():
    _assert_add_column_precedes_foreign_key(MySQLSink, "mysql")


def test_postgresql_adds_foreign_key_column_before_constraint():
    _assert_add_column_precedes_foreign_key(PostgreSQLSink, "postgresql")


def test_foreign_key_phase_is_not_inside_ensure_schema():
    """插件不得再在 _ensure_schema 里建外键（否则顺序又会颠倒）。

    只检查「有没有真的调建外键语句」，不检查方法名——注释里会提到方法名。
    """

    for sink_cls in (MySQLSink, PostgreSQLSink):
        source = inspect.getsource(sink_cls._ensure_schema)
        assert "_add_foreign_key_statement(" not in source, sink_cls.__name__


def test_open_calls_reconcile_before_foreign_keys():
    from app.targets.sql.base import SQLTargetBase

    source = inspect.getsource(SQLTargetBase.open)
    assert source.index("_reconcile_schema()") < source.index("_ensure_foreign_keys()")
    assert source.index("_ensure_foreign_keys()") < source.index("_apply_comments()")

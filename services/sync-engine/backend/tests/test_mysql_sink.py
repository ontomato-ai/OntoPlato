import asyncio
import re

import pytest

from app.targets.base import PipelineRunContext
from app.targets.plugins.mysql.sink import MySQLSink
from app.targets.sql.model import relation_rid_column


class RecordingMysqlConnection:
    def __init__(self):
        self.sql = []
        self.params = []
        self.commit_called = False
        self.rollback_called = False
        self.closed = False

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, statement, params=None):
        self.sql.append(str(statement))
        self.params.append(params)

    def fetchall(self):
        # 生产契约要求元数据回读失败必须上抛（见 `targets/sql/base.py`），
        # 所以替身必须实现 `fetchall`；不认识的回读按"目标库暂无表"返回空。
        return []

    def executemany(self, statement, rows):
        self.sql.append(str(statement))
        self.params.extend(rows)

    def close(self):
        self.closed = True

    def commit(self):
        self.commit_called = True

    def rollback(self):
        self.rollback_called = True


def mysql_target():
    return {
        "id": 9,
        "target_type": "mysql",
        "endpoint": "mysql.example.com:3306",
        "auth_config": {"username": "writer", "password": "secret"},
        "config": {"database": "analytics"},
    }


def plan():
    return {
        "project_id": 42,
        "plan_id": "plan-1",
        "plan_checksum": "a" * 64,
        "ontology": {
            "sql_relation_projection_contract": "relationship-rid/v2",
            "classes": [
                {"entity_key": "Customer", "class_name": "Customer", "name_zh": "客户", "attributes": [{"field_name": "name", "data_type": "string"}]},
                {"entity_key": "Order", "class_name": "Order", "name_zh": "订单", "attributes": [{"field_name": "amount", "data_type": "decimal"}]},
            ],
            "relationships": [{
                "relationship_key": "customer_places_order",
                "from_class": "Customer",
                "to_class": "Order",
                "cardinality": "one_to_many",
                "predicate_zh": "下单",
                "edge_name": "places",
                # 发布只接受「已校验」的 source_backed 关系（publication/context.py）。
                "materialization_mode": "source_backed",
                "materialization_status": "validated", "evidence_refs": [{"evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v2", "status": "validated", "relation_fetch": {"available": True, "endpoint_presence_verified": True}}],
            }],
        },
    }


def context():
    return PipelineRunContext("run", 42, 3, "plan-1", "a" * 64, plan())


@pytest.mark.asyncio
async def test_mysql_sink_creates_schema_and_uses_idempotent_upsert():
    connection = RecordingMysqlConnection()
    sink = MySQLSink(mysql_target(), connection_factory=lambda _target: connection)

    await sink.open(context())
    await sink.write_objects([{"class_name": "Customer", "object_id": "C-1", "values": {"name": "Ada"}}])
    result = await sink.finish()

    assert any("CREATE TABLE" in statement for statement in connection.sql)
    assert any("COMMENT" in statement for statement in connection.sql)
    assert any("FOREIGN KEY" in statement for statement in connection.sql)
    assert any("ON DUPLICATE KEY UPDATE" in statement for statement in connection.sql)
    assert MySQLSink._type("string") == "VARCHAR(255)"
    assert result["target_type"] == "mysql"
    assert connection.commit_called is True


@pytest.mark.asyncio
async def test_mysql_sink_batches_object_rows_into_one_multi_value_insert():
    connection = RecordingMysqlConnection()
    sink = MySQLSink(mysql_target(), connection_factory=lambda _target: connection)

    await sink.open(context())
    await sink.write_objects([
        {"class_name": "Customer", "object_id": f"C-{index}", "values": {"name": f"name-{index}"}}
        for index in range(3)
    ])

    inserts = [
        statement
        for statement in connection.sql
        if "INSERT INTO `customer`" in statement
    ]
    assert len(inserts) == 1
    assert inserts[0].count("(%s, %s)") == 3
    assert inserts[0].count("ON DUPLICATE KEY UPDATE") == 1


@pytest.mark.asyncio
async def test_mysql_sink_executes_ddl_without_params_so_percent_literals_survive():
    """与 PostgreSQL sink 同口径：无参数语句不能传空 params（pymysql 会做 `query % args`），
    否则注释里的 `%` 会把整批打断（真机缺陷见 postgresql 侧同名测试）。"""
    connection = RecordingMysqlConnection()
    sink = MySQLSink(mysql_target(), connection_factory=lambda _target: connection)
    context_value = context()
    context_value.plan["ontology"]["classes"][0]["attributes"] = [
        {"field_name": "probability", "data_type": "string", "comment": "赢单概率(%) / probability"}
    ]

    await sink.open(context_value)

    comment_calls = [
        (statement, params)
        for statement, params in zip(connection.sql, connection.params)
        if "COMMENT" in statement
    ]
    assert comment_calls, "应当下发 COMMENT 语句"
    assert all(params is None for _statement, params in comment_calls)


@pytest.mark.asyncio
async def test_mysql_sink_writes_foreign_key_relation_and_rolls_back_on_abort():
    connection = RecordingMysqlConnection()
    sink = MySQLSink(mysql_target(), connection_factory=lambda _target: connection)

    await sink.open(context())
    await sink.write_relations([{
        "relationship_key": "customer_places_order",
        "from_class": "Customer",
        "to_class": "Order",
        "from_id": "C-1",
        "to_id": "O-1",
    }])
    await sink.abort(RuntimeError("write failed"))

    assert any("UPDATE" in statement and relation_rid_column("customer_places_order") in statement for statement in connection.sql)
    assert connection.rollback_called is True
    assert connection.closed is True


@pytest.mark.asyncio
async def test_mysql_fk_batch_keeps_owner_peer_pairs_across_chunks():
    connection = RecordingMysqlConnection()
    sink = MySQLSink(mysql_target(), connection_factory=lambda _: connection)
    await sink.open(context())
    edges = [dict(relationship_key="customer_places_order", from_class="Customer", to_class="Order",
                  from_id=f"C{i}", to_id=f"O{i}") for i in range(501)]
    await sink.write_relations(edges + edges[:3])
    updates = [(s,p) for s,p in zip(connection.sql,connection.params) if "CASE `object_id` WHEN" in s]
    assert [s.count("WHEN") for s, _ in updates] == [500, 1]
    for s, params in updates:
        n = s.count("WHEN")
        pairs = dict(zip(params[:2*n:2], params[1:2*n:2], strict=True))
        assert pairs == {owner: "C" + owner[1:] for owner in params[2*n:]}


@pytest.mark.asyncio
async def test_mysql_sink_executes_native_delete_when_policy_allows_it():
    connection = RecordingMysqlConnection()
    configured = mysql_target()
    configured["config"]["sync_execution_policy"] = {
        "enabled": True,
        "delete_mode": "soft_delete",
    }
    sink = MySQLSink(configured, connection_factory=lambda _target: connection)

    await sink.open(context())
    await sink.delete_objects([{"class_name": "Customer", "object_id": "C-9"}])
    await sink.finish()

    assert any("DELETE FROM" in statement and "object_id" in statement for statement in connection.sql)


@pytest.mark.asyncio
async def test_mysql_sink_executes_tombstone_when_policy_allows_it():
    connection = RecordingMysqlConnection()
    configured = mysql_target()
    configured["config"]["sync_execution_policy"] = {
        "enabled": True,
        "delete_mode": "tombstone",
    }
    sink = MySQLSink(configured, connection_factory=lambda _target: connection)

    await sink.open(context())
    await sink.tombstone_objects([{
        "class_name": "Customer",
        "object_id": "C-9",
        "values": {"name": "removed"},
    }])
    await sink.finish()

    assert any("_datagov_tombstones" in statement for statement in connection.sql)


class ExistingForeignKeyMysqlConnection(RecordingMysqlConnection):
    """模拟目标库已存在外键约束（数据同步重跑场景）。"""

    def __init__(self, existing_foreign_keys=()):
        super().__init__()
        self.existing_foreign_keys = {str(item) for item in existing_foreign_keys}
        self._last_statement = ""

    def execute(self, statement, params=None):
        self._last_statement = str(statement)
        super().execute(statement, params)

    def fetchall(self):
        if "table_constraints" in self._last_statement.lower():
            return [(name,) for name in sorted(self.existing_foreign_keys)]
        return []


def _added_foreign_key_names(connection):
    return {
        name
        for statement in connection.sql
        if "ADD CONSTRAINT" in statement
        for name in re.findall(r"ADD CONSTRAINT\s+`?([A-Za-z0-9_$]+)`?", statement)
    }


@pytest.mark.asyncio
async def test_mysql_sink_skips_foreign_keys_that_already_exist():
    """重跑同一目标库时不得重复 ADD CONSTRAINT（MySQL 1826 外键重名，非幂等）。"""
    first = ExistingForeignKeyMysqlConnection()
    sink = MySQLSink(mysql_target(), connection_factory=lambda _target: first)
    await sink.open(context())
    generated = _added_foreign_key_names(first)
    assert generated, "首次同步应创建外键约束"

    # 第二次同步：目标库已经有这些外键
    second = ExistingForeignKeyMysqlConnection(generated)
    sink2 = MySQLSink(mysql_target(), connection_factory=lambda _target: second)
    await sink2.open(context())

    assert _added_foreign_key_names(second) == set(), (
        f"已存在的外键不应重复添加，实际重复发出：{sorted(_added_foreign_key_names(second))}"
    )
    # 业务表与元数据表仍要按幂等方式创建
    assert any("CREATE TABLE IF NOT EXISTS" in statement for statement in second.sql)


# ---------------------------------------------------------------------------
# 2026-10-09：「读不到」不等于「目标库没有表」（契约见 `targets/sql/base.py`）。
# 静默返回空会让对象改名被跳过，留下「空表 + 旧表两份」，且全程不报错。
# ---------------------------------------------------------------------------


class FailingMetadataMysqlConnection(RecordingMysqlConnection):
    """元数据回读直接抛错（权限 / 瞬时故障）。"""

    def execute(self, statement, params=None):
        if "information_schema.columns" in str(statement).lower():
            raise RuntimeError("SELECT command denied to user 'writer'")
        return super().execute(statement, params)


@pytest.mark.asyncio
async def test_mysql_sink_raises_when_existing_columns_read_fails():
    sink = MySQLSink(
        mysql_target(),
        connection_factory=lambda _t: FailingMetadataMysqlConnection(),
    )
    with pytest.raises(RuntimeError, match="读取目标库现有表结构失败"):
        await sink.open(context())

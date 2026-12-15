"""达梦（DM8）目标 sink 的方言契约测试。

覆盖的都是「写错真机会报语法错/写错地方」的点（真机实测口径见
`docs/architecture/2026-09-25-达梦目标系统写入方案.md`）：
- 占位符必须是 `?`（dmPython qmark），任何 `%s` 都会在真机语法错；
- 标识符一律双引号（不加引号会被达梦折叠成大写）；
- upsert 只能 MERGE（达梦没有 ON DUPLICATE KEY UPDATE / INSERT IGNORE）；
- 元数据只能用 user_* 视图（达梦没有 information_schema）；
- 批量写走 executemany（真机实测 ~27× 吞吐差距）。
"""

import sys
import types

import pytest

from app.targets.base import PipelineRunContext
from app.targets.plugins.dm.driver import connect_dm, dm_connection_params
from app.targets.plugins.dm.sink import DMSink


class RecordingDMConnection:
    def __init__(self, metadata_rows=None):
        self.sql = []
        self.params = []
        self.many = []
        self.metadata_rows = metadata_rows or {}
        self.commit_count = 0
        self.rollback_count = 0
        self.closed = False

    def cursor(self):
        return self

    def execute(self, statement, params=None):
        self.sql.append(str(statement))
        self.params.append(params)

    def executemany(self, statement, rows):
        self.many.append((str(statement), [list(row) for row in rows]))

    def fetchall(self):
        # 让元数据回读拿到脚本化结果：按最近一条语句里命中的**最长**关键字匹配
        # （依赖回读的 SQL 同时含 user_constraints / user_cons_columns，短关键字会误配）。
        statement = self.sql[-1] if self.sql else ""
        matched = [keyword for keyword in self.metadata_rows if keyword in statement]
        if not matched:
            return []
        return self.metadata_rows[max(matched, key=len)]

    def fetchone(self):
        rows = self.fetchall()
        return rows[0] if rows else None

    def close(self):
        self.closed = True

    def commit(self):
        self.commit_count += 1

    def rollback(self):
        self.rollback_count += 1


def target(schema="dmtgt_app"):
    return {
        "id": 77,
        "target_type": "dm",
        "endpoint": "dm.example.com:5236",
        "auth_config": {"username": "SYSDBA", "password": "secret"},
        "config": {"database": "DAMENG", "schema": schema},
    }


def plan(*, with_relationship=False):
    relationships = []
    if with_relationship:
        relationships = [
            {
                "relationship_key": "customer_places_order",
                "from_class": "customer",
                "to_class": "order",
                "predicate_en": "places",
                "predicate_zh": "下单",
                "edge_name": "places",
                "materialization_mode": "source_backed",
                "materialization_status": "validated", "evidence_refs": [{"evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v2", "status": "validated", "relation_fetch": {"available": True, "endpoint_presence_verified": True}}],
            }
        ]
    return {
        "project_id": 42,
        "plan_id": "plan-dm",
        "plan_checksum": "b" * 64,
        "ontology": {
            "sql_relation_projection_contract": "relationship-rid/v2",
            "classes": [
                {
                    "entity_key": "customer",
                    "class_name": "customer",
                    "name_zh": "客户",
                    "attributes": [
                        {"field_name": "name", "data_type": "string"},
                        {"field_name": "amount", "data_type": "decimal"},
                    ],
                },
                {
                    "entity_key": "order",
                    "class_name": "order",
                    "name_zh": "订单",
                    "attributes": [{"field_name": "code", "data_type": "string"}],
                },
            ],
            "relationships": relationships,
            "attribute_renames": {},
            "object_renames": {},
        },
    }


def context(**kwargs):
    return PipelineRunContext("run-dm", 42, 3, "plan-dm", "b" * 64, plan(**kwargs))


async def _opened_sink(connection=None, **plan_kwargs):
    connection = connection or RecordingDMConnection()
    sink = DMSink(target(), connection_factory=lambda _target: connection)
    await sink.open(context(**plan_kwargs))
    return sink, connection


@pytest.mark.asyncio
async def test_dm_sink_uses_qmark_placeholders_and_double_quoted_identifiers():
    sink, connection = await _opened_sink()
    await sink.write_objects([{"class_name": "customer", "object_id": "C-1", "values": {"name": "Ada", "amount": 12.5}}])

    joined = "\n".join(connection.sql)
    # 达梦 dmPython 是 qmark：出现 %s 就是真机语法错（最容易从 MySQL/PG 抄错的地方）。
    assert "%s" not in joined
    assert '"customer"' in joined
    assert '`' not in joined  # 反引号是 MySQL 方言，达梦不认
    # upsert 只能 MERGE
    assert "merge into \"customer\"" in joined.lower()
    assert connection.params[-1] == ["C-1", "Ada", 12.5]


@pytest.mark.asyncio
async def test_dm_sink_batches_same_shape_records_with_executemany():
    """真机实测：逐行 execute 3.8ms/行，executemany 0.03ms/行 → 必须走批量。"""

    sink, connection = await _opened_sink()
    records = [
        {"class_name": "customer", "object_id": f"C-{index}", "values": {"name": f"n{index}", "amount": index}}
        for index in range(50)
    ]
    commits_before_write = connection.commit_count
    await sink.write_objects(records)

    assert connection.many, "同形状记录必须合并成一次 executemany"
    statement, rows = connection.many[0]
    assert "merge into \"customer\"" in statement.lower()
    assert len(rows) == 50
    assert connection.commit_count - commits_before_write == 1


@pytest.mark.asyncio
async def test_dm_merge_template_uses_the_reopened_model_column_types():
    sink, _ = await _opened_sink()
    record = {"class_name": "customer", "object_id": "C1", "values": {"name": "甲"}}
    original, _ = sink._object_merge_plan(record)
    assert "cast(? as clob)" not in original
    await sink.finish()
    next_context = context()
    next_context.plan["ontology"]["classes"][0]["attributes"][0]["data_type"] = "text"
    await sink.open(next_context)
    try:
        updated, params = sink._object_merge_plan(record)
        assert "cast(? as clob)" in updated and "甲" in params
    finally:
        await sink.finish()


@pytest.mark.asyncio
async def test_dm_initial_array_insert_replays_duplicate_batch_and_keeps_merging():
    class DuplicateKey(Exception):
        code = -6602

    class Collision(RecordingDMConnection):
        def executemany(self, statement, rows):
            super().executemany(statement, rows)
            if statement.startswith("insert into"):
                raise RuntimeError(DuplicateKey())

    sink, connection = await _opened_sink(Collision())
    records = [dict(class_name="customer", object_id=str(i), values={"name": "甲"}) for i in range(128)]
    marker = connection.commit_count
    await sink.write_objects(records)
    await sink.write_objects(records)
    assert [sql.split()[0] for sql, rows in connection.many[-3:]] == ["insert", "merge", "merge"]
    assert connection.sql.count("rollback to savepoint datagov_initial_load") == 1
    assert connection.commit_count == marker + 2 and sink.object_count == 256


@pytest.mark.asyncio
async def test_dm_sink_does_not_mix_different_column_shapes_in_one_batch():
    """列集合不同的记录不能混进同一批，否则会用 NULL 覆盖未提供的列。"""

    sink, connection = await _opened_sink()
    await sink.write_objects([
        {"class_name": "customer", "object_id": "C-1", "values": {"name": "Ada"}},
        {"class_name": "customer", "object_id": "C-2", "values": {"name": "Bob", "amount": 3}},
    ])

    batches = [rows for _statement, rows in connection.many]
    singles = [params for params in connection.params if isinstance(params, list) and params]
    # 两种形状：一条只有 name，一条有 name+amount → 各自成批/成单，绝不合并且补 NULL
    assert len(batches) + len(singles) >= 2
    statements = [statement for statement, _rows in connection.many] + connection.sql
    assert any('"amount"' in statement for statement in statements)
    assert any('"amount"' not in statement for statement in statements if "merge into" in statement.lower())


@pytest.mark.asyncio
async def test_dm_sink_writes_relations_via_merge_link_table_and_fk_update():
    sink, connection = await _opened_sink(with_relationship=True)
    # 连接表写法（多对多）
    await sink.write_relations([{
        "from_class": "customer",
        "to_class": "order",
        "from_id": "C-1",
        "to_id": "O-1",
    }])

    joined = "\n".join(connection.sql)
    assert "insert ignore" not in joined.lower()  # 达梦不支持
    assert any("merge into" in statement.lower() for statement in connection.sql) or connection.many


@pytest.mark.asyncio
async def test_dm_sink_delete_and_tombstone_use_dm_syntax():
    sink, connection = await _opened_sink()
    await sink.delete_objects([{"class_name": "customer", "object_id": "C-1"}])
    await sink.tombstone_objects([{"class_name": "customer", "object_id": "C-9", "values": {"名称": "张三", "n": 1}}])

    joined = "\n".join(connection.sql)
    assert 'delete from "customer" where "object_id"=?' in joined
    assert "_datagov_tombstones" in joined
    assert "merge into \"_datagov_tombstones\"" in joined.lower()
    assert "on duplicate key update" not in joined.lower()
    # 中文 JSON 载荷需原样可读（达梦 CLOB 往返一致，真机核实）
    tombstone_params = [
        params for params in connection.params
        if isinstance(params, list) and len(params) >= 2 and "名称" in str(params[-2])
    ]
    assert tombstone_params


@pytest.mark.asyncio
async def test_dm_sink_reads_metadata_from_user_views_only():
    """达梦没有 information_schema；类型签名要带长度/精度，供精确对比。"""

    connection = RecordingDMConnection(metadata_rows={
        "all_tab_columns": [
            ("customer", "object_id", "VARCHAR", 255, None, 0),
            ("customer", "name", "VARCHAR", 64, None, 0),
            ("customer", "amount", "DECIMAL", 22, 38, 10),
            ("customer", "payload", "CLOB", 2147483647, None, 0),
            ("customer", "flag", "BIT", 1, None, 0),
        ],
        "all_constraints": [("fk_customer_order",)],
        "all_cons_columns": [("customer", "order_id", "fk_customer_order", "order")],
    })
    sink, _connection = await _opened_sink(connection)

    columns = await sink._fetch_existing_columns()
    assert columns["customer"]["name"] == "varchar(64)"
    assert columns["customer"]["object_id"] == "varchar(255)"
    assert columns["customer"]["amount"] == "decimal(38,10)"
    assert columns["customer"]["payload"] == "clob"
    assert columns["customer"]["flag"] == "tinyint"

    foreign_keys = await sink._fetch_existing_foreign_keys()
    assert foreign_keys == {"fk_customer_order"}

    dependencies = await sink._fetch_foreign_key_dependencies()
    assert dependencies == [("customer", "order_id", "fk_customer_order", "order")]
    # 全部走 all_*/user_* 字典视图，不得出现 information_schema
    assert not any("information_schema" in statement for statement in connection.sql)
    # 配了 schema 就必须按 owner 过滤：达梦里多个 schema 同属一个登录用户，
    # 不过滤会把别的 schema 的同名表当成"已存在"→跳过建表。
    assert any("upper(owner)=upper(?)" in statement for statement in connection.sql)
    assert any("upper(c.owner)=upper(?)" in statement for statement in connection.sql)


@pytest.mark.asyncio
async def test_dm_sink_metadata_readback_without_schema_uses_current_user_views():
    """没配 schema 时退回 user_* 视图（当前登录用户的默认 schema）。"""

    connection = RecordingDMConnection(metadata_rows={"user_tab_columns": [("customer", "name", "VARCHAR", 32, None, 0)]})
    sink = DMSink({**target(), "config": {}}, connection_factory=lambda _t: connection)
    await sink.open(context())
    columns = await sink._fetch_existing_columns()
    assert columns["customer"]["name"] == "varchar(32)"
    assert any("user_tab_columns" in statement for statement in connection.sql)
    assert not any("all_tab_columns" in statement for statement in connection.sql)


@pytest.mark.asyncio
async def test_dm_sink_type_mismatch_rules():
    sink, _connection = await _opened_sink()
    assert sink._type_mismatch("string", "varchar(255)") is False
    assert sink._type_mismatch("string", "varchar(64)") is True
    assert sink._type_mismatch("decimal", "decimal(38,10)") is True
    assert sink._type_mismatch("decimal", "decimal") is False
    assert sink._type_mismatch("decimal", "decimal(12,2)") is True
    # CLOB 只放宽：期望大文本时任何文本列都算一致，避免无谓的类型变更 DDL
    assert sink._type_mismatch("text", "varchar(255)") is False
    assert sink._type_mismatch("bool", "bit") is False
    assert sink._type_mismatch("bool", "tinyint") is False
    assert sink._type_mismatch("int", "bigint") is False
    # 回读不到类型（老版本/权限受限）不能误判成破坏性变更
    assert sink._type_mismatch("string", "") is False


@pytest.mark.asyncio
async def test_dm_sink_destructive_ddl_statements():
    sink, _connection = await _opened_sink()
    assert sink._destructive_ddl_statement({"kind": "drop_table", "table": "customer"}) == 'drop table "customer"'
    assert (
        sink._destructive_ddl_statement({"kind": "drop_column", "table": "customer", "column": "note"})
        == 'alter table "customer" drop column "note"'
    )
    assert (
        sink._destructive_ddl_statement({
            "kind": "type_change", "table": "customer", "column": "amount", "to": "decimal",
        })
        == 'alter table "customer" modify "amount" decimal'
    )
    assert "drop constraint" in sink._drop_foreign_key_statement("customer", "fk_customer_order")


def test_connect_dm_pins_utf8_local_code(monkeypatch):
    """2026-10-19：data-sync 写达梦同样要固定 UTF-8，不能依赖容器 LANG。"""

    calls = []

    class FakeConnection:
        pass

    fake_driver = types.SimpleNamespace(
        connect=lambda **kwargs: calls.append(kwargs) or FakeConnection(),
        PG_UTF8=1,
    )
    monkeypatch.setitem(sys.modules, "dmPython", fake_driver)

    connect_dm(
        {
            "endpoint": "dm.example.com:5236",
            "auth_config": {"username": "u", "password": "p"},
        },
        auto_commit=True,
    )

    assert calls and calls[0]["local_code"] == 1


def test_dm_connection_params_defaults_and_schema():
    params = dm_connection_params({
        "endpoint": "dm.example.com",
        "auth_config": {"username": "SYSDBA", "password": "pwd"},
        "config": {"schema": "dmtgt_app"},
    })
    assert params["port"] == 5236
    assert params["schema"] == "dmtgt_app"
    assert params["user"] == "SYSDBA"

    # 端口显式写在 endpoint 里时以 endpoint 为准
    params = dm_connection_params({"endpoint": "dm.example.com:5237", "auth_config": {"username": "u"}})
    assert params["port"] == 5237


# ---------------------------------------------------------------------------
# 2026-10-09：「读不到」不等于「目标库没有表」
#
# `_fetch_existing_columns` 原先吞掉异常返回 `{}`，上层据此认为"目标库什么都没有"：
# 对象改名会被静默跳过（`_ensure_schema` 随后建出新空表，留下「空表 + 旧表两份」，
# 数据留在旧表），补列与类型差异判断也全部失真，而全程不报错。
# ---------------------------------------------------------------------------


class FailingMetadataDMConnection(RecordingDMConnection):
    """元数据回读直接抛错（权限 / 方言差异 / 瞬时故障）。"""

    def execute(self, statement, params=None):
        if "tab_columns" in str(statement).lower():
            raise RuntimeError("Invalid schema name [INFORMATION_SCHEMA]")
        return super().execute(statement, params)


@pytest.mark.asyncio
async def test_dm_sink_raises_when_existing_columns_read_fails():
    sink = DMSink(target(), connection_factory=lambda _t: FailingMetadataDMConnection())
    with pytest.raises(RuntimeError, match="读取目标库现有表结构失败"):
        await sink.open(context())

def test_dm_datetime_parameters_are_normalized_before_binding():
    """真机 2026-10-21：ISO-8601 的 T 分隔在 MERGE USING 子查询里报 -6118 Invalid datetime value。"""

    assert DMSink._normalize_time_parameter("2024-01-01T10:00:00", "datetime") == "2024-01-01 10:00:00"
    assert DMSink._normalize_time_parameter("2024-01-01T10:00:00+08:00", "timestamp") == "2024-01-01 10:00:00"
    assert DMSink._normalize_time_parameter("2024-01-01T10:00:00.123456Z", "datetime") == "2024-01-01 10:00:00.123456"
    assert DMSink._normalize_time_parameter("2024-01-01T10:00:00", "date") == "2024-01-01"
    # 非时间列/已符合达梦格式的值不受影响（避免误改普通字符串）。
    assert DMSink._normalize_time_parameter("2024-01-01 10:00:00", "text") == "2024-01-01 10:00:00"
    assert DMSink._normalize_time_parameter("A-TEXT", "string") == "A-TEXT"
    assert DMSink._normalize_time_parameter(123, "datetime") == 123

def test_dm_decimal_parameters_are_bound_as_decimal_not_int():
    """真机 2026-10-21：executemany 把 int 绑定到 DECIMAL(38,10) 会写成 0.0。"""

    from decimal import Decimal

    assert DMSink._normalize_parameter(3, "decimal") == Decimal("3")
    assert DMSink._normalize_parameter(1.5, "decimal") == Decimal("1.5")
    assert DMSink._normalize_parameter("88.50", "decimal") == "88.50"
    assert DMSink._normalize_parameter(True, "decimal") is True
    assert DMSink._normalize_parameter(3, "integer") == 3
    assert DMSink._normalize_parameter("2024-01-01T10:00:00", "datetime") == "2024-01-01 10:00:00"

def _prefixed_target(prefix):
    value = target()
    value["config"] = {**value["config"], "table_prefix": prefix}
    return value


@pytest.mark.asyncio
async def test_dm_sink_table_prefix_applies_to_objects_metadata_and_writes():
    connection = RecordingDMConnection(metadata_rows={})
    sink = DMSink(_prefixed_target("P42_"), connection_factory=lambda _target: connection)
    await sink.open(context())

    joined = "\n".join(connection.sql)
    assert 'create table if not exists "p42_customer"' in joined
    assert 'create table if not exists "p42_order"' in joined
    assert 'create table if not exists "p42__datagov_ontology_classes"' in joined
    assert 'create table if not exists "p42__datagov_tombstones"' in joined
    assert sink.table_prefix == "p42_"

    await sink.write_objects([{"class_name": "customer", "object_id": "C-1", "values": {"name": "Ada"}}])
    assert any('merge into "p42_customer"' in statement for statement in connection.sql)


@pytest.mark.asyncio
async def test_dm_sink_prefix_isolates_two_projects_in_same_schema():
    first_connection = RecordingDMConnection(metadata_rows={})
    second_connection = RecordingDMConnection(metadata_rows={})
    first = DMSink(_prefixed_target("p1_"), connection_factory=lambda _target: first_connection)
    second = DMSink(_prefixed_target("p2_"), connection_factory=lambda _target: second_connection)
    await first.open(context())
    await second.open(context())

    assert first._ref("customer") == '"p1_customer"'
    assert second._ref("customer") == '"p2_customer"'
    assert first._ref("_datagov_tombstones") != second._ref("_datagov_tombstones")


@pytest.mark.asyncio
async def test_dm_sink_prefix_strips_existing_physical_names_for_reconcile():
    connection = RecordingDMConnection(metadata_rows={
        "all_tab_columns": [
            ("p42_customer", "object_id", "VARCHAR", 255, None, 0),
            ("p42_customer", "name", "VARCHAR", 64, None, 0),
            ("other_project_table", "name", "VARCHAR", 64, None, 0),
        ],
    })
    sink = DMSink(_prefixed_target("p42_"), connection_factory=lambda _target: connection)
    await sink.open(context())

    columns = await sink._fetch_existing_columns()
    assert "customer" in columns
    assert columns["customer"]["name"] == "varchar(64)"
    assert "other_project_table" not in columns


def test_normalize_dm_table_prefix_validates_and_normalizes_user_input():
    from app.targets.plugins.dm.sink import normalize_dm_table_prefix

    assert normalize_dm_table_prefix("") == ""
    assert normalize_dm_table_prefix("P42") == "p42_"
    assert normalize_dm_table_prefix("p42_") == "p42_"
    with pytest.raises(ValueError, match="字母"):
        normalize_dm_table_prefix("p42-")
    with pytest.raises(ValueError, match="字母"):
        normalize_dm_table_prefix("42_")
    with pytest.raises(ValueError, match="下划线"):
        normalize_dm_table_prefix("___")
    with pytest.raises(ValueError, match="32"):
        normalize_dm_table_prefix("a" * 33)


def test_dm_constraint_names_are_prefixed_and_bounded():
    sink = DMSink(_prefixed_target("p42_"), connection_factory=lambda _target: None)
    assert sink._constraint_name("fk_customer_order") == "p42_fk_customer_order"
    very_long = "x" * 200
    fitted = sink._constraint_name(very_long)
    assert len(fitted) <= 128
    assert fitted != very_long

def test_dm_target_save_validates_and_normalizes_table_prefix(monkeypatch):
    from fastapi import HTTPException

    from app import main

    monkeypatch.setattr(main.target_plugin_registry, "publishable", lambda _target_type: True)
    validate_publish_target_endpoint = main.validate_publish_target_endpoint

    normalized = validate_publish_target_endpoint(
        "dm",
        "dm.example.com:5236",
        {"host": "dm.example.com", "port": 5236, "schema": "DEMO", "table_prefix": "P42"},
    )
    assert normalized["table_prefix"] == "p42_"

    with pytest.raises(HTTPException) as invalid:
        validate_publish_target_endpoint(
            "dm",
            "dm.example.com:5236",
            {"host": "dm.example.com", "port": 5236, "schema": "DEMO", "table_prefix": "p42-"},
        )
    assert invalid.value.status_code == 400
    assert "前缀" in str(invalid.value.detail)

def test_dm_physical_names_are_bounded_and_reversible():
    sink = DMSink(_prefixed_target("p42_"), connection_factory=lambda _target: None)
    logical = "customer_" + ("x" * 200)
    physical = sink._physical_table_name(logical)
    assert len(physical) <= 128
    assert physical.startswith("p42_customer")
    assert sink._logical_table_name(physical) == logical

@pytest.mark.asyncio
async def test_dm_sink_prefix_applies_to_many_to_many_link_table():
    plan_value = plan(with_relationship=True)
    plan_value["ontology"]["relationships"][0]["cardinality"] = "many_to_many"
    connection = RecordingDMConnection(metadata_rows={})
    sink = DMSink(_prefixed_target("p7_"), connection_factory=lambda _target: connection)
    await sink.open(PipelineRunContext("run-dm", 42, 3, "plan-dm", "b" * 64, plan_value))

    assert any('"p7_customer_order_link"' in statement for statement in connection.sql)
    await sink.write_relations([
        {
            "relationship_key": "customer_places_order",
            "from_class": "customer",
            "to_class": "order",
            "from_id": "C-1",
            "to_id": "O-1",
        }
    ])
    assert any('merge into "p7_customer_order_link"' in statement for statement in connection.sql)


@pytest.mark.asyncio
async def test_dm_repair_batches_prefixed_endpoints_and_verifies_before_commit():
    from app.sync_io_metrics import collect_sync_io, io_snapshot

    connection = RecordingDMConnection(metadata_rows={})
    sink = DMSink(_prefixed_target("p7_"), connection_factory=lambda _: connection)
    edges = [dict(relationship_key="customer_places_order", from_class="customer", to_class="order",
                  from_id="C", to_id=f"O{i}") for i in range(500)]
    run_context = context(with_relationship=True)
    run_context.plan["ontology"]["relationships"][0]["cardinality"] = "many_to_many"
    with collect_sync_io():
        assert await sink.open_reference_recheck(run_context, edges)
        checks = [(s, p) for s, p in zip(connection.sql, connection.params) if "wanted_id" in s]
        assert len(checks) == 3
        assert sum(len(p) for _, p in checks) == 501
        assert all("FROM dual" in s and '"p7_' in s for s, _ in checks)
        # No edge exists in the simulated database, even though both ends exist.
        with pytest.raises(RuntimeError, match="回读未通过"):
            await sink.write_relations(edges)
        assert connection.rollback_count == 1 and connection.commit_count == 0
        assert io_snapshot()["target_readback"]["calls"] == 5

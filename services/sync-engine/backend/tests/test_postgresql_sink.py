import json
import uuid

import pytest

from app.targets.base import PipelineRunContext
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.sql.model import relation_rid_column


@pytest.mark.asyncio
@pytest.mark.parametrize("frozen_format", ["legacy", "compiled"])
async def test_pg_managed_fields_retry_update_delete_restore(frozen_format):
    import psycopg
    from postgres_test_support import DATABASE_URL
    from app.targets.sql.model import compile_sql_target_model

    schema = "qa_managed_" + uuid.uuid4().hex
    target = PostgreSQLSink({"id": 203, "config": {"schema": schema}})
    attrs = [
        {"field_name": name, "data_type": kind, "constraint_spec": {"physical": {"postgresql_write_role": role}}}
        for name, kind, role in (("rid", "varchar", "stable_uuid"), ("rev", "int", "sync_revision"),
                                 ("removed", "boolean", "logical_delete"), ("origin", "text", "write_origin"))
    ]
    attrs.append({"field_name": "label", "data_type": "text"})
    plan = {"release_scope": {"api_source_sync": {"policy_id": 58}},
            "ontology": {"classes": [{"class_name": "event", "attributes": attrs}]}}
    if frozen_format == "compiled":
        fields = {attr["field_name"]: {"operation": attr.pop("constraint_spec")["physical"]["postgresql_write_role"]}
                  for attr in attrs if "constraint_spec" in attr}
        plan["mapping"] = {"system_field_writers": {"contract": "system-field-writers/v1", "classes": {"event": fields}}}
    target.model = compile_sql_target_model(plan, target_type="postgresql")
    target.context = PipelineRunContext("qa", 89, None, "qa", "qa", plan)
    record = {"class_name": "event", "object_id": "event:1", "values": {"label": "A"}}
    with psycopg.connect(DATABASE_URL) as conn:
        target.connection = conn
        conn.execute(f'CREATE SCHEMA "{schema}"')
        conn.execute(f'CREATE TABLE "{schema}".event (object_id text primary key, rid text not null, rev bigint not null, '
                     'removed boolean not null, origin text not null, label text)')
        def state():
            return conn.execute(f'SELECT rid,rev,removed,origin FROM "{schema}".event').fetchone()
        try:
            await target._write_object(record)
            key, *_ = state()
            assert uuid.UUID(key).version == 5
            await target._write_object(record)
            assert state() == (key, 1, False, "api")
            record["values"]["label"] = "B"
            await target._write_object(record)
            assert state() == (key, 2, False, "api")
            await target._delete_object(record)
            await target._delete_object(record)
            assert state() == (key, 3, True, "api")
            await target._write_object(record)
            assert state() == (key, 4, False, "api")
        finally:
            conn.rollback()


class RecordingPostgresConnection:
    def __init__(self):
        self.sql = []
        self.params = []
        self.commit_called = False
        self.commit_count = 0
        self.rollback_called = False
        self.rollback_count = 0
        self.closed = False

    def cursor(self):
        return self

    def execute(self, statement, params=None):
        self.sql.append(str(statement))
        self.params.append(params)

    def fetchall(self):
        # 生产契约要求元数据回读失败必须上抛（见 `targets/sql/base.py`），
        # 所以替身必须实现 `fetchall`；不认识的回读按"目标库暂无表"返回空。
        return []

    def close(self):
        self.closed = True

    def commit(self):
        self.commit_called = True
        self.commit_count += 1

    def rollback(self):
        self.rollback_called = True
        self.rollback_count += 1


def target():
    return {
        "id": 10,
        "target_type": "postgresql",
        "endpoint": "postgres.example.com:5432",
        "auth_config": {"username": "writer", "password": "secret"},
        "config": {"database": "analytics", "schema": "ai_data"},
    }


def plan():
    return {
        "project_id": 42,
        "plan_id": "plan-1",
        "plan_checksum": "a" * 64,
        "ontology": {
            "sql_relation_projection_contract": "relationship-rid/v2",
            "classes": [{"entity_key": "Customer", "class_name": "Customer", "name_zh": "客户", "attributes": [{"field_name": "name", "data_type": "string"}]}],
            "relationships": [],
        },
    }


def context():
    return PipelineRunContext("run", 42, 3, "plan-1", "a" * 64, plan())


@pytest.mark.asyncio
async def test_reference_repair_checks_endpoints_without_full_table_identity_scan():
    class ExistingEndpoints(RecordingPostgresConnection):
        def fetchone(self):
            assert "NOT EXISTS" in self.sql[-1]
            return (1,) if set(self.params[-1]) - {"C1", "C2"} else None
    connection = ExistingEndpoints()
    sink = PostgreSQLSink(target(),connection_factory=lambda _: connection)
    async def forbidden_scan():
        raise AssertionError('single reference repair must not scan full object tables')
    sink.detect_legacy_identity_prefixes = forbidden_scan
    edge = {'from_class':'Customer','to_class':'Customer','from_id':'C1','to_id':'C2'}
    assert await sink.open_reference_recheck(context(), [edge] * 500)
    checks = [p for s, p in zip(connection.sql, connection.params) if "NOT EXISTS" in s]
    assert len(checks) == 1 and set(checks[0]) == {"C1", "C2"}
    result = await sink.finish()
    assert result['write_completed'] and connection.commit_called and connection.closed
    assert result['verified'] is False
    assert result['verification_scope'] == 'write_acknowledgements'
    assert not await sink.open_reference_recheck(context(), [dict(edge, to_id='absent')])
    await sink.abort(RuntimeError("missing endpoint"))


@pytest.mark.asyncio
async def test_postgresql_sink_creates_comments_and_uses_on_conflict():
    connection = RecordingPostgresConnection()
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: connection)

    await sink.open(context())
    setup_commits = connection.commit_count
    await sink.write_objects([{"class_name": "Customer", "object_id": "C-1", "values": {"name": "Ada"}}])
    assert connection.commit_count == setup_commits + 1
    result = await sink.finish()

    assert any("CREATE TABLE" in statement for statement in connection.sql)
    assert any("COMMENT ON TABLE" in statement for statement in connection.sql)
    assert any("ON CONFLICT" in statement for statement in connection.sql)
    assert result["target_type"] == "postgresql"
    assert connection.commit_called is True
    assert connection.commit_count == setup_commits + 2


@pytest.mark.asyncio
async def test_postgresql_sink_replaces_lookup_array_with_empty_array():
    import os
    from uuid import uuid4

    import psycopg
    from psycopg import sql

    url = os.getenv('TEST_DATA_SYNC_DATABASE_URL')
    if not url:
        pytest.skip('需要显式的 PostgreSQL 测试库')
    schema = f'lookup_target_{uuid4().hex[:10]}'
    context_value = context()
    context_value.plan['ontology']['classes'][0]['attributes'].append({'field_name': 'tags', 'data_type': 'array'})
    target_value = {**target(), 'config': {'schema': schema, 'ddl_mode': 'auto'}}
    with psycopg.connect(url, autocommit=True) as db:
        assert 'test' in db.execute('select current_database()').fetchone()[0]
        sink = PostgreSQLSink(target_value, connection_factory=lambda _: psycopg.connect(url))
        try:
            await sink.open(context_value)
            query = sql.SQL('select tags, pg_typeof(tags)::text from {}.customer where object_id = %s').format(sql.Identifier(schema))
            for tags, expected in [('"tag"', ['tag']), ('', [])]:
                await sink.write_objects([{'class_name': 'Customer', 'object_id': 'C-1', 'values': {'tags': f'[{tags}]'}}])
                assert db.execute(query, ('C-1',)).fetchone() == (expected, 'jsonb')
            await sink.finish()
        finally:
            await sink.abort(RuntimeError('test cleanup'))
            db.execute(sql.SQL('drop schema if exists {} cascade').format(sql.Identifier(schema)))


@pytest.mark.asyncio
async def test_postgresql_sink_executes_ddl_without_params_so_percent_literals_survive():
    """真机缺陷（2026-09-21，项目 129 批次 289）：注释里带 `%` 就整批失败。

    psycopg 一旦收到 params（**哪怕是空元组**）就会把整条语句当占位符模板解析，
    `COMMENT ON COLUMN ... IS '赢单概率(%) / probability'` 直接报
    ``only '%s', '%b', '%t' are allowed as placeholders, got '%)'``。
    无参数语句必须只传语句本身。
    """
    connection = RecordingPostgresConnection()
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: connection)
    context_value = context()
    context_value.plan["ontology"]["classes"][0]["attributes"] = [
        {
            "field_name": "probability",
            "data_type": "string",
            "comment": "赢单概率(%) / probability",
        }
    ]
    context_value.plan["ontology"]["classes"][0]["comment"] = "机会(%) 明细"

    await sink.open(context_value)

    comment_calls = [
        (statement, params)
        for statement, params in zip(connection.sql, connection.params)
        if "COMMENT ON" in statement
    ]
    assert comment_calls, "应当下发 COMMENT 语句"
    assert any("赢单概率(%)" in statement for statement, _params in comment_calls)
    assert all(params is None for _statement, params in comment_calls)


class MetadataRecordingConnection(RecordingPostgresConnection):
    """带元数据读回能力的记录连接：SELECT 返回预置行，DELETE 记录下来。"""

    def __init__(self, metadata_rows):
        super().__init__()
        self.metadata_rows = list(metadata_rows)
        self.deleted = []

    def execute(self, statement, params=None):
        text = str(statement)
        self.sql.append(text)
        self.params.append(params)
        if params:
            self.deleted.append((text, tuple(params)))

    def fetchall(self):
        return list(self.metadata_rows)


@pytest.mark.asyncio
async def test_postgresql_sink_reconciles_renamed_relation_metadata_only():
    """关系改名后旧登记行要收敛，但**破坏性 DDL 栅栏行必须保留**（真机 MySQL 56 残留）。

    - 旧键 `fk_process_route_schedule_executes_process` 与当前键指向同一 (table, column)
      → 只是改名，删旧行；
    - `fk_process_route_v3_...`（表 process_route_v3 已不在当前模型）→ 栅栏，必须留着，
      否则 review 下被跳过的删表以后切 auto 再也认不出来。
    """
    connection = MetadataRecordingConnection([
        ("fk_production_schedule_executes_process", json.dumps({
            "table": "production_schedule", "column": relation_rid_column("follows_process"),
            "target_table": "process_route", "target_column": "object_id",
        })),
        ("fk_process_route_v3_production_schedule_follows_process", json.dumps({
            "table": "process_route_v3", "column": "production_schedule_id",
            "target_table": "production_schedule", "target_column": "object_id",
        })),
    ])
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: connection)
    context_value = context()
    context_value.plan["ontology"] = {
        "sql_relation_projection_contract": "relationship-rid/v2",
        "classes": [
            {
                "entity_key": "process_route",
                "class_name": "process_route",
                "name_zh": "工艺路线",
                "attributes": [{"field_name": "route_code", "data_type": "string"}],
            },
            {
                "entity_key": "production_schedule",
                "class_name": "production_schedule",
                "name_zh": "排产计划",
                "attributes": [{"field_name": "plan_code", "data_type": "string"}],
            },
        ],
        "relationships": [
            {
                "relationship_key": "follows_process",
                "from_class": "process_route",
                "to_class": "production_schedule",
                "predicate_en": "follows process",
                "predicate_zh": "执行",
                "edge_name": "follows_process",
                "materialization_mode": "source_backed",
                "materialization_status": "validated", "evidence_refs": [{"evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v2", "status": "validated", "relation_fetch": {"available": True, "endpoint_presence_verified": True}}],
            }
        ],
        "attribute_renames": {},
        "object_renames": {},
    }

    await sink.open(context_value)
    result = await sink.finish()

    deleted_keys = [params[0] for statement, params in connection.deleted if "DELETE FROM" in statement]
    assert "fk_production_schedule_executes_process" in deleted_keys
    assert "fk_process_route_v3_production_schedule_follows_process" not in deleted_keys
    assert result["metadata_reconciled"] == ["fk_production_schedule_executes_process"]


class IdentityRecordingConnection(RecordingPostgresConnection):
    """按查询内容返回身份前缀计数，供"双身份残留"巡检测试使用。"""

    def __init__(self, prefix_rows):
        super().__init__()
        self.prefix_rows = list(prefix_rows)
        self._next_rows = []

    def execute(self, statement, params=None):
        text = str(statement)
        self.sql.append(text)
        self.params.append(params)
        self._next_rows = list(self.prefix_rows) if "split_part" in text else []

    def fetchall(self):
        return list(self._next_rows)


@pytest.mark.asyncio
async def test_postgresql_sink_reports_coexisting_object_identity_prefixes():
    """对象改名后旧身份行与新身份行共存 → 巡检必须报出来，**但不改数据**。

    真机 P1-4：`process_route` 一度 40 行（20 旧 `..._ProcessRouteV4:` + 20 当前）。
    收敛方式（迁移 vs 清理）属产品口径，这里只报告。
    """
    connection = IdentityRecordingConnection([
        ("project_1_ProcessRouteV4", 20),
        ("project_1_ProcessRoute", 20),
    ])
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: connection)

    await sink.open(context())
    result = await sink.finish()

    reported = result["legacy_identity_tables"]
    assert len(reported) == 1
    assert reported[0]["table"] == "customer"
    assert {item["prefix"] for item in reported[0]["prefixes"]} == {
        "project_1_ProcessRouteV4",
        "project_1_ProcessRoute",
    }
    # 只报告，不发任何 DELETE/UPDATE
    assert not any(
        statement.upper().startswith(("DELETE", "UPDATE")) for statement in connection.sql
    )


@pytest.mark.asyncio
async def test_postgresql_sink_keeps_quiet_when_identity_prefix_is_unique():
    connection = IdentityRecordingConnection([("project_1_Customer", 3)])
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: connection)

    await sink.open(context())
    result = await sink.finish()

    assert result["legacy_identity_tables"] == []


@pytest.mark.asyncio
async def test_postgresql_sink_migrates_legacy_identity_prefix_for_renamed_class():
    """改名类的表在"只有旧前缀"时把身份迁移成新前缀（写对象之前，避免目标端留两份）。

    安全前提：表里还没有新前缀行（否则 UPDATE 可能撞 object_id 主键）→ 混合状态不动。
    """
    connection = IdentityRecordingConnection([("project_1_ProcessRouteV4", 20)])
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: connection)
    context_value = context()
    context_value.plan["ontology"]["object_renames"] = {"process_route": "customer"}

    await sink.open(context_value)
    migrated = await sink.migrate_renamed_identity_prefixes([
        {"class_name": "customer", "object_id": "project_1_ProcessRoute:PR-1", "values": {"name": "Ada"}},
    ])
    result = await sink.finish()

    updates = [statement for statement in connection.sql if statement.upper().startswith("UPDATE")]
    assert len(updates) == 1
    assert "project_1_ProcessRoute" in updates[0]
    assert migrated == [{
        "table": "customer",
        "from_prefix": "project_1_ProcessRouteV4",
        "to_prefix": "project_1_ProcessRoute",
        "rows": 20,
    }]
    assert result["identity_migrated"] == migrated


@pytest.mark.asyncio
async def test_postgresql_sink_skips_identity_migration_in_mixed_state():
    """新前缀已经存在（混存）时不动数据：UPDATE 可能与已写入行主键冲突，交人工决定。"""
    connection = IdentityRecordingConnection([
        ("project_1_ProcessRouteV4", 20),
        ("project_1_ProcessRoute", 20),
    ])
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: connection)
    context_value = context()
    context_value.plan["ontology"]["object_renames"] = {"process_route": "customer"}

    await sink.open(context_value)
    migrated = await sink.migrate_renamed_identity_prefixes([
        {"class_name": "customer", "object_id": "project_1_ProcessRoute:PR-1", "values": {"name": "Ada"}},
    ])

    assert migrated == []
    assert not any(statement.upper().startswith("UPDATE") for statement in connection.sql)


@pytest.mark.asyncio
async def test_postgresql_sink_skips_identity_migration_without_declared_rename():
    """没有声明对象改名时绝不改身份（避免误改正常写入的对象行）。"""
    connection = IdentityRecordingConnection([("project_1_CustomerV1", 5)])
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: connection)

    await sink.open(context())
    migrated = await sink.migrate_renamed_identity_prefixes([
        {"class_name": "customer", "object_id": "project_1_Customer:C-1", "values": {"name": "Ada"}},
    ])

    assert migrated == []
    assert not any(statement.upper().startswith("UPDATE") for statement in connection.sql)


@pytest.mark.asyncio
async def test_postgresql_sink_migrates_identity_with_inbound_foreign_key(monkeypatch):
    """有关系指向被改名表时：先摘外键 → 改父表 object_id → 改子表引用列 → 重建外键。

    真机实验证据：直接 `update activity set object_id=...` 会报
    `fk_user_user_performs_activity` 违反（子表列里存的是身份字符串）。
    """
    connection = IdentityRecordingConnection([("project_1_ProcessRouteV4", 20)])
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: connection)
    context_value = context()
    context_value.plan["ontology"]["object_renames"] = {"process_route": "customer"}

    async def fake_dependencies():
        return [("user", "user_performs_activity_id", "fk_user_user_performs_activity", "customer")]

    monkeypatch.setattr(sink, "_fetch_foreign_key_dependencies", fake_dependencies)
    await sink.open(context_value)
    migrated = await sink.migrate_renamed_identity_prefixes([
        {"class_name": "customer", "object_id": "project_1_ProcessRoute:PR-1", "values": {}},
    ])

    statements = [statement.upper() for statement in connection.sql]
    drop_index = next(
        index for index, item in enumerate(statements)
        if item.startswith("ALTER TABLE") and "DROP CONSTRAINT" in item
    )
    update_indexes = [index for index, item in enumerate(statements) if item.startswith("UPDATE")]
    assert update_indexes and all(index > drop_index for index in update_indexes)
    assert any("user_performs_activity_id" in statement for statement in connection.sql)
    assert [item["table"] for item in migrated] == ["customer", "user"]
    assert migrated[1]["column"] == "user_performs_activity_id"


@pytest.mark.asyncio
async def test_postgresql_sink_rolls_back_only_the_failed_checkpoint_batch():
    connection = RecordingPostgresConnection()
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: connection)

    await sink.open(context())
    setup_commit_count = connection.commit_count
    await sink.write_objects([
        {"class_name": "Customer", "object_id": "C-1", "values": {"name": "Ada"}},
    ])

    async def fail_write(_record):
        raise RuntimeError("target batch failed")

    sink._write_object = fail_write
    with pytest.raises(RuntimeError, match="target batch failed"):
        await sink.write_objects([
            {"class_name": "Customer", "object_id": "C-2", "values": {"name": "Grace"}},
        ])

    assert setup_commit_count >= 1  # 结构与回读检查完成后结束事务，不长时间 idle in transaction。
    assert connection.commit_count == setup_commit_count + 1
    assert connection.rollback_count == 1
    await sink.abort(RuntimeError("target batch failed"))


@pytest.mark.asyncio
async def test_postgresql_sink_rolls_back_and_closes_connection():
    connection = RecordingPostgresConnection()
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: connection)

    await sink.open(context())
    await sink.abort(RuntimeError("write failed"))

    assert connection.rollback_called is True
    assert connection.closed is True


@pytest.mark.asyncio
async def test_postgresql_sink_executes_native_delete_when_policy_allows_it():
    connection = RecordingPostgresConnection()
    configured = target()
    configured["config"]["sync_execution_policy"] = {
        "enabled": True,
        "delete_mode": "soft_delete",
    }
    sink = PostgreSQLSink(configured, connection_factory=lambda _target: connection)

    await sink.open(context())
    await sink.delete_objects([{"class_name": "Customer", "object_id": "C-9"}])
    await sink.finish()

    assert any("DELETE FROM" in statement and "object_id" in statement for statement in connection.sql)


@pytest.mark.asyncio
async def test_postgresql_sink_executes_tombstone_when_policy_allows_it():
    connection = RecordingPostgresConnection()
    configured = target()
    configured["config"]["sync_execution_policy"] = {
        "enabled": True,
        "delete_mode": "tombstone",
    }
    sink = PostgreSQLSink(configured, connection_factory=lambda _target: connection)

    await sink.open(context())
    await sink.tombstone_objects([{
        "class_name": "Customer",
        "object_id": "C-9",
        "values": {"name": "removed"},
    }])
    await sink.finish()

    assert any("_datagov_tombstones" in statement for statement in connection.sql)


class ExistingForeignKeyPostgresConnection(RecordingPostgresConnection):
    """模拟目标 schema 已存在外键约束（数据同步重跑场景）。"""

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


def relation_plan():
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
                "materialization_mode": "source_backed",
                "materialization_status": "validated", "evidence_refs": [{"evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v2", "status": "validated", "relation_fetch": {"available": True, "endpoint_presence_verified": True}}],
            }],
        },
    }


def relation_context():
    return PipelineRunContext("run", 42, 3, "plan-1", "a" * 64, relation_plan())


@pytest.mark.asyncio
@pytest.mark.parametrize("cardinality", ["one_to_many", "many_to_many"])
async def test_large_postgres_batch_roundtrips_shapes_nulls_and_idempotent_edges(cardinality):
    import uuid
    from decimal import Decimal
    import psycopg
    from psycopg import sql
    from postgres_test_support import DATABASE_URL

    schema = "batch_" + uuid.uuid4().hex[:12]
    config = target()
    config["config"]["schema"] = schema
    sink = PostgreSQLSink(config, connection_factory=lambda _: psycopg.connect(DATABASE_URL))
    ctx = relation_context()
    ctx.plan["ontology"]["relationships"][0]["cardinality"] = cardinality
    ctx.plan["ontology"]["classes"][1]["attributes"].append({"field_name": "note", "data_type": "string"})
    order_ids = [f"订单,{i}" for i in range(256)]
    amount = Decimal("12345678901234567890.0123456789")
    edges = [dict(relationship_key="customer_places_order", from_class="Customer", from_id="C",
                  to_class="Order", to_id=key) for key in order_ids]
    with psycopg.connect(DATABASE_URL, autocommit=True) as inspection:
        try:
            await sink.open(ctx)
            await sink.write_objects([{"class_name": "Customer", "object_id": "C"}])
            await sink.write_objects([dict(class_name="Order", object_id=k, values={"amount": amount, "note": "甲,乙"})
                                      for k in order_ids])
            await sink.write_objects([dict(class_name="Order", object_id=k, values={"note": None}) for k in order_ids])
            await sink.write_relations(edges)
            await sink.write_relations(edges)
            p = sink.model.relations["customer_places_order"]
            row = inspection.execute(sql.SQL("select count(*),count(note),min(amount),max(amount) from {}.{}")
                                     .format(sql.Identifier(schema), sql.Identifier("order"))).fetchone()
            assert row == (256, 0, amount, amount)
            column = p.from_column if p.kind == "link" else p.column
            assert inspection.execute(sql.SQL("select count(*) from {}.{} where {}=%s").format(
                sql.Identifier(schema), sql.Identifier(p.table), sql.Identifier(column)), ("C",)).fetchone() == (256,)
        finally:
            await sink.abort(RuntimeError("test cleanup"))
            inspection.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(schema)))


@pytest.mark.asyncio
@pytest.mark.parametrize("cardinality", ["one_to_many", "one_to_one"])
async def test_real_postgresql_rejects_conflicting_fk_without_overwriting_and_allows_exact_retry(cardinality):
    import uuid

    import psycopg
    from psycopg import sql

    from app.targets.sql.base import SQLRelationCardinalityConflict
    from postgres_test_support import DATABASE_URL

    schema = f"relation_guard_{uuid.uuid4().hex[:10]}"
    configured = target()
    configured["config"]["schema"] = schema
    sink = PostgreSQLSink(configured, connection_factory=lambda _: psycopg.connect(DATABASE_URL))
    key = "customer_places_order"
    first = {"relationship_key": key, "from_class": "Customer", "from_id": "C1", "to_class": "Order", "to_id": "O1"}
    conflicting = {**first, "from_id": "C2"}
    readback = sql.SQL('SELECT {} FROM {}.{} WHERE object_id=%s').format(
        sql.Identifier(relation_rid_column(key)), sql.Identifier(schema), sql.Identifier("order"),
    )
    with psycopg.connect(DATABASE_URL, autocommit=True) as inspection:
        try:
            context_value = relation_context()
            context_value.plan["ontology"]["relationships"][0]["cardinality"] = cardinality
            await sink.open(context_value)
            await sink.write_objects([
                {"class_name": "Customer", "object_id": "C1"}, {"class_name": "Customer", "object_id": "C2"},
                {"class_name": "Order", "object_id": "O1"}, {"class_name": "Order", "object_id": "O2"},
            ])
            with pytest.raises(SQLRelationCardinalityConflict):
                await sink.write_relations([first, conflicting])
            assert sink.relation_count == 0
            assert inspection.execute(readback, ("O1",)).fetchone() == (None,)

            await sink.write_relations([first, first])
            assert sink.relation_count == 1
            await sink.write_relations([first])  # 同一提交的确切重试
            with pytest.raises(SQLRelationCardinalityConflict):
                await sink.write_relations([{**first, "to_id": "O2"}, conflicting])
            assert sink.relation_count == 2
            assert inspection.execute(readback, ("O1",)).fetchone() == ("C1",)
            assert inspection.execute(readback, ("O2",)).fetchone() == (None,)
            if cardinality == "one_to_one":
                with pytest.raises(SQLRelationCardinalityConflict) as inverse_error:
                    await sink.write_relations([{**first, "to_id": "O2"}])
                assert inverse_error.value.details["constrained_side"] == "from"
                assert inspection.execute(readback, ("O2",)).fetchone() == (None,)

            await sink.delete_relations([first])
            await sink.write_relations([conflicting])
            assert inspection.execute(readback, ("O1",)).fetchone() == ("C2",)
            await sink.finish()

            # 来源全量通过只证明本批端点唯一。目标已有赋值必须通过明确的旧关系删除来替换。
            from dataclasses import replace

            await sink.open(replace(context_value, cardinality_checked_relationships=frozenset({key})))
            with pytest.raises(SQLRelationCardinalityConflict):
                await sink.write_relations([first])
            assert inspection.execute(readback, ("O1",)).fetchone() == ("C2",)
            await sink.delete_relations([conflicting])
            await sink.write_relations([first])
            assert inspection.execute(readback, ("O1",)).fetchone() == ("C1",)
            await sink.finish()
        finally:
            if sink.connection is not None:
                await sink.abort(RuntimeError("test cleanup"))
            inspection.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))


def _pg_added_foreign_key_names(connection):
    import re

    return {
        name
        for statement in connection.sql
        if "ADD CONSTRAINT" in statement
        for name in re.findall(r"ADD CONSTRAINT\s+\"?([A-Za-z0-9_$]+)\"?", statement)
    }


@pytest.mark.asyncio
async def test_postgresql_sink_skips_foreign_keys_that_already_exist():
    """重跑同一目标 schema 时不得重复 ADD CONSTRAINT（约束名重复会报已存在）。"""
    first = ExistingForeignKeyPostgresConnection()
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: first)
    await sink.open(relation_context())
    generated = _pg_added_foreign_key_names(first)
    assert generated, "首次同步应创建外键约束"

    second = ExistingForeignKeyPostgresConnection(generated)
    sink2 = PostgreSQLSink(target(), connection_factory=lambda _target: second)
    await sink2.open(relation_context())

    assert _pg_added_foreign_key_names(second) == set(), (
        f"已存在的外键不应重复添加，实际重复发出：{sorted(_pg_added_foreign_key_names(second))}"
    )


# ---------------------------------------------------------------------------
# 2026-10-09：「读不到」不等于「目标库没有表」（契约见 `targets/sql/base.py`）。
# 静默返回空会让对象改名被跳过，留下「空表 + 旧表两份」，且全程不报错。
# ---------------------------------------------------------------------------


class FailingMetadataPostgresConnection(RecordingPostgresConnection):
    """元数据回读直接抛错（权限 / 瞬时故障）。"""

    def execute(self, statement, params=None):
        if "information_schema.columns" in str(statement).lower():
            raise RuntimeError('permission denied for schema ai_data')
        return super().execute(statement, params)


@pytest.mark.asyncio
async def test_postgresql_sink_raises_when_existing_columns_read_fails():
    sink = PostgreSQLSink(
        target(),
        connection_factory=lambda _t: FailingMetadataPostgresConnection(),
    )
    with pytest.raises(RuntimeError, match="读取目标库现有表结构失败"):
        await sink.open(context())


class _FailingCreateConnection(RecordingPostgresConnection):
    def execute(self, statement, params=None):
        if "CREATE TABLE" in str(statement) and '"bad_table"' in str(statement):
            raise RuntimeError("unsupported type for bad_table")
        return super().execute(statement, params)


@pytest.mark.asyncio
async def test_postgresql_sink_isolates_single_table_create_failure():
    plan_value = plan()
    plan_value["ontology"]["classes"].append({
        "entity_key": "BadTable", "class_name": "BadTable", "attributes": [],
    })
    conn = _FailingCreateConnection()
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: conn)
    context_value = PipelineRunContext("run", 42, 3, "plan-1", "a" * 64, plan_value)

    await sink.open(context_value)

    assert "bad_table" in sink.failed_tables
    assert any(item.get("table") == "bad_table" for item in sink.schema_errors)
    assert any(str(statement).startswith("SAVEPOINT datagov_isolated_") for statement in conn.sql)
    assert any(str(statement).startswith("ROLLBACK TO SAVEPOINT datagov_isolated_") for statement in conn.sql)

@pytest.mark.asyncio
async def test_postgresql_sink_writes_objects_as_one_multi_row_insert():
    connection = RecordingPostgresConnection()
    sink = PostgreSQLSink(target(), connection_factory=lambda _target: connection)

    await sink.open(context())
    setup_commits = connection.commit_count
    await sink.write_objects([
        {"class_name": "Customer", "object_id": "C-1", "values": {"name": "Ada"}},
        {"class_name": "Customer", "object_id": "C-2", "values": {"name": "Grace"}},
        {"class_name": "Customer", "object_id": "C-3", "values": {"name": "Linus"}},
    ])

    inserts = [statement for statement in connection.sql if statement.startswith("INSERT INTO") and '"customer"' in statement]
    assert len(inserts) == 1
    assert inserts[0].count("(%s, %s)") == 3
    assert len(connection.params[-1]) == 6
    assert connection.commit_count == setup_commits + 1


@pytest.mark.asyncio
@pytest.mark.parametrize("preprovisioned", [False, True])
async def test_preprovisioned_schema_does_not_require_database_create(preprovisioned):
    class ScopedWriter(RecordingPostgresConnection):
        def fetchall(self):
            if "pg_catalog.pg_namespace" in self.sql[-1]:
                assert self.params[-1] == ("ai_data",)
                return [(1,)] if preprovisioned else []
            return super().fetchall()

    conn = ScopedWriter()
    sink = PostgreSQLSink(target(), connection_factory=lambda _: conn)
    await sink.open(context())
    assert any(sql.startswith("CREATE SCHEMA") for sql in conn.sql) == (not preprovisioned)
    assert any(sql.startswith("CREATE TABLE") for sql in conn.sql)

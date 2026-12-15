import os
import sys
import uuid
from pathlib import Path

import pytest
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import PostgresRuntime, SchemaContractError, convert_qmark_placeholders
from app.migrations import MIGRATIONS


DATABASE_URL = os.getenv(
    "TEST_DATA_SYNC_DATABASE_URL",
    "postgresql://datagov:datagov@127.0.0.1:15432/datagov_test",
)


def test_qmark_placeholder_conversion_preserves_string_literals():
    sql = "select * from release_batches where project_id=? and name='why?' and status=?"
    assert convert_qmark_placeholders(sql) == (
        "select * from release_batches where project_id=%s and name='why?' and status=%s"
    )


def test_runtime_rejects_non_postgresql_urls():
    with pytest.raises(ValueError, match="PostgreSQL"):
        PostgresRuntime("unsupported:///tmp/runtime.db", schema="data_sync_test")


def test_postgresql_runtime_preserves_server_temp_limit_when_configured_with_minus_one():
    class RecordingConnection:
        def __init__(self):
            self.calls = []

        def execute(self, statement, params):
            self.calls.append((statement, params))

    runtime = object.__new__(PostgresRuntime)
    runtime.statement_timeout_ms = 1_000
    runtime.idle_in_transaction_timeout_ms = 2_000
    runtime.temp_file_limit_kb = -1
    connection = RecordingConnection()

    runtime._apply_transaction_guardrails(connection)

    assert len(connection.calls) == 1
    statement, params = connection.calls[0]
    assert "temp_file_limit" not in statement
    assert params == ("1000ms", "2000ms")


def test_postgres_runtime_factory_wires_configured_control_database_limits(monkeypatch):
    from app.persistence import runtime as runtime_module

    captured = {}

    class RecordingRuntime:
        def __init__(self, database_url, **kwargs):
            captured.update({"database_url": database_url, **kwargs})

        def close(self):
            captured["closed"] = True

    runtime_module.close_postgres_runtime()
    monkeypatch.setattr(runtime_module, "PostgresRuntime", RecordingRuntime)
    monkeypatch.setattr(
        runtime_module.settings,
        "DATA_SYNC_CONTROL_STATEMENT_TIMEOUT_SECONDS",
        37,
    )
    monkeypatch.setattr(
        runtime_module.settings,
        "DATA_SYNC_CONTROL_IDLE_IN_TRANSACTION_TIMEOUT_SECONDS",
        43,
    )
    monkeypatch.setattr(runtime_module.settings, "DATA_SYNC_CONTROL_TEMP_FILE_LIMIT_KB", -1)
    try:
        created = runtime_module.postgres_runtime()
        assert runtime_module.postgres_runtime() is created
        assert captured == {
            "database_url": runtime_module.settings.DATA_SYNC_DATABASE_URL,
            "schema": runtime_module.settings.DATA_SYNC_DB_SCHEMA,
            "statement_timeout_ms": 37_000,
            "idle_in_transaction_timeout_ms": 43_000,
            "temp_file_limit_kb": -1,
        }
    finally:
        runtime_module.close_postgres_runtime()

    assert captured["closed"] is True


def test_postgresql_runtime_applies_transaction_local_resource_guardrails():
    schema = f"data_sync_test_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(
        DATABASE_URL,
        schema=schema,
        statement_timeout_ms=37_001,
        idle_in_transaction_timeout_ms=43_001,
        temp_file_limit_kb=65_537,
    )
    try:
        runtime.reset_schema()
        runtime.initialize()

        with runtime.connection() as conn:
            settings = conn.execute(
                """
                select
                  (extract(epoch from current_setting('statement_timeout')::interval) * 1000)::bigint
                    as statement_timeout_ms,
                  (extract(epoch from current_setting('idle_in_transaction_session_timeout')::interval) * 1000)::bigint
                    as idle_timeout_ms,
                  (pg_size_bytes(current_setting('temp_file_limit')) / 1024)::bigint
                    as temp_file_limit_kb
                """
            ).fetchone()
            conn.execute("set local statement_timeout='0'")

        assert settings == {
            "statement_timeout_ms": 37_001,
            "idle_timeout_ms": 43_001,
            "temp_file_limit_kb": 65_537,
        }
        with runtime.connection() as conn:
            restored = conn.execute(
                """
                select
                  (extract(epoch from current_setting('statement_timeout')::interval) * 1000)::bigint
                    as statement_timeout_ms
                """
            ).fetchone()
        assert restored["statement_timeout_ms"] == 37_001
    finally:
        runtime.drop_schema()
        runtime.close()


def test_postgresql_runtime_preserves_ids_rows_and_rollbacks():
    schema = f"data_sync_test_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(DATABASE_URL, schema=schema)
    try:
        runtime.reset_schema()
        runtime.initialize()

        with runtime.connection() as conn:
            cursor = conn.execute(
                """
                insert into publish_targets
                (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,last_test_status,created_at,updated_at)
                values (?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (1, "m3", "M3", "m3", "http://m3", "basic", "{}", "{}", 1, 1, "unknown", "now", "now"),
            )
            inserted_id = cursor.lastrowid

        assert inserted_id > 0
        with runtime.connection() as conn:
            row = conn.execute("select * from publish_targets where id=?", (inserted_id,)).fetchone()
        assert row["target_key"] == "m3"

        with pytest.raises(RuntimeError, match="rollback"):
            with runtime.connection() as conn:
                conn.execute(
                    """
                    insert into publish_targets
                    (project_id,target_key,name,target_type,endpoint,auth_type,auth_config,config,is_primary,is_active,last_test_status,created_at,updated_at)
                    values (?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (1, "rolled_back", "Rollback", "m3", "http://m3", "basic", "{}", "{}", 0, 1, "unknown", "now", "now"),
                )
                raise RuntimeError("rollback")

        with runtime.connection() as conn:
            row = conn.execute(
                "select * from publish_targets where project_id=? and target_key=?",
                (1, "rolled_back"),
            ).fetchone()
        assert row is None
    finally:
        runtime.drop_schema()
        runtime.close()


def test_postgresql_runtime_applies_each_migration_once_and_verifies_the_contract():
    schema = f"data_sync_test_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(DATABASE_URL, schema=schema)
    try:
        runtime.reset_schema()
        runtime.initialize()
        runtime.initialize()
        runtime.verify_schema()

        with runtime.connection() as conn:
            rows = conn.execute(
                "select version from schema_migrations order by applied_at, version"
            ).fetchall()

        assert {row["version"] for row in rows} == {
            migration.version for migration in MIGRATIONS
        }
        assert len(rows) == len(MIGRATIONS)
        # 计划表必须进入结构契约；否则真实升级会因 unmanaged table 回滚。
        with runtime.connection() as conn:
            assert conn.execute("select count(*) as count from execution_schedules").fetchone()["count"] == 0
    finally:
        runtime.drop_schema()
        runtime.close()


def test_publication_plan_identity_uses_plan_columns_only():
    schema = f"data_sync_test_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(DATABASE_URL, schema=schema)
    try:
        runtime.reset_schema()
        runtime.initialize()
        with runtime.connection() as conn:
            columns = {
                row["column_name"]
                for row in conn.execute(
                    """
                    select column_name
                    from information_schema.columns
                    where table_schema=? and table_name='release_batches'
                    """,
                    (schema,),
                ).fetchall()
            }
        assert {"plan_id", "plan_checksum"} <= columns
        assert not {"manifest_id", "manifest_checksum"} & columns
    finally:
        runtime.drop_schema()
        runtime.close()


def test_postgresql_runtime_reports_drift_instead_of_repairing_it():
    schema = f"data_sync_test_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(DATABASE_URL, schema=schema)
    try:
        runtime.reset_schema()
        runtime.initialize()
        with runtime.connection() as conn:
            conn.execute("drop index idx_cache_lookup")
            conn.execute("alter table publish_targets add column retired_status text")

        with pytest.raises(SchemaContractError) as exc_info:
            runtime.initialize()

        message = str(exc_info.value)
        assert "idx_cache_lookup" in message
        assert "publish_targets.retired_status" in message
    finally:
        runtime.drop_schema()
        runtime.close()


def test_postgresql_runtime_refuses_nonempty_unversioned_schema():
    schema = f"data_sync_test_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(DATABASE_URL, schema=schema)
    try:
        runtime.reset_schema()
        with runtime._pool.connection() as connection:
            connection.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
            connection.execute(sql.SQL("create table {}.legacy_state(id bigint)").format(sql.Identifier(schema)))
            connection.commit()

        with pytest.raises(SchemaContractError, match="non-empty"):
            runtime.initialize()
    finally:
        runtime.drop_schema()
        runtime.close()


def _insert_legacy_sink_checkpoint(connection):
    connection.execute(
        """
        insert into pipeline_runs (run_id, project_id, plan_id, plan_checksum, status)
        values ('legacy-run', 1, 'legacy-plan', 'legacy-checksum', 'sinking')
        """
    )
    connection.execute(
        """
        insert into pipeline_sink_checkpoints
            (run_id, target_key, record_kind, last_key, processed_rows, status)
        values ('legacy-run', 'm3:1', 'object', '["Customer", "17"]', 17, 'running')
        """
    )


def _assert_legacy_sink_checkpoint(connection):
    checkpoint = connection.execute(
        """
        select last_key, processed_rows, status, succeeded_rows, failed_rows, accounting_contract
        from pipeline_sink_checkpoints
        where run_id='legacy-run' and target_key='m3:1' and record_kind='object'
        """
    ).fetchone()
    # 十一月迁移保留续跑进度，旧计数不代表新契约确认的写入结果。
    assert checkpoint == {
        "last_key": '["Customer", "17"]',
        "processed_rows": 17,
        "status": "running",
        "succeeded_rows": 0,
        "failed_rows": 0,
        "accounting_contract": "legacy-processed/v1",
    }


def test_postgresql_runtime_upgrades_legacy_sink_outcomes_history():
    """A production schema upgraded by the historical M3 image remains upgradeable."""

    schema = f"data_sync_test_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(DATABASE_URL, schema=schema)
    legacy_head = "20260805_drop_redundant_pipeline_relation_index"
    try:
        runtime.reset_schema()
        with runtime._pool.connection() as connection:
            connection.execute(sql.SQL("create schema {} ").format(sql.Identifier(schema)))
            connection.execute(sql.SQL("set search_path to {}, public").format(sql.Identifier(schema)))
            connection.execute(
                "create table schema_migrations (version text primary key, applied_at timestamptz not null default now())"
            )
            for migration in MIGRATIONS:
                for statement in migration.statements:
                    connection.execute(statement)
                connection.execute(
                    "insert into schema_migrations(version) values (%s)",
                    (migration.version,),
                )
                if migration.version == legacy_head:
                    break

            # 模拟历史 M3 镜像：旧结果列已有计数，源游标和对象状态列尚未加入。
            connection.execute("alter table pipeline_checkpoints drop column last_row_key")
            connection.execute("alter table pipeline_objects drop column row_state")
            connection.execute(
                "alter table pipeline_sink_checkpoints "
                "add column succeeded_rows bigint not null default 0, "
                "add column failed_rows bigint not null default 0"
            )
            _insert_legacy_sink_checkpoint(connection)
            connection.execute(
                "update pipeline_sink_checkpoints set succeeded_rows=15, failed_rows=2 "
                "where run_id='legacy-run'"
            )
            connection.execute(
                "insert into schema_migrations(version) values (%s)",
                ("20260830_pipeline_sink_checkpoint_outcomes",),
            )
            connection.commit()

        runtime.initialize()

        with runtime.connection() as connection:
            rows = connection.execute(
                "select version from schema_migrations order by applied_at, version"
            ).fetchall()
            _assert_legacy_sink_checkpoint(connection)
            columns = {
                (row["table_name"], row["column_name"])
                for row in connection.execute(
                    """
                    select table_name, column_name
                    from information_schema.columns
                    where table_schema=?
                    """,
                    (schema,),
                ).fetchall()
            }

        versions = {row["version"] for row in rows}
        assert "20260830_pipeline_sink_checkpoint_outcomes" in versions
        assert {"20260903_pipeline_checkpoint_row_cursor", "20260904_drop_pipeline_sink_checkpoint_outcomes"} <= versions
        assert ("pipeline_checkpoints", "last_row_key") in columns
        assert ("pipeline_objects", "row_state") in columns
        assert "20261111_sink_commit_counts" in versions
    finally:
        runtime.drop_schema()
        runtime.close()


def test_postgresql_runtime_upgrades_old_v313_without_historical_migrations():
    """旧 v3.1.3-0904 库（无历史 20260830/20260903_checkpoint）仍可升级到新 head。

    0b379d20 把历史迁移 20260830 和 20260903_pipeline_checkpoint_row_cursor
    补回列表中间；旧 v3.1.3-0904 库 applied 集合因此不再是连续前缀。迁移执行器
    必须按「子序列 + 补执行缺失迁移」处理，而不是严格前缀匹配，否则已升级到旧
    v3.1.3-0904 的现场无法再次升级。
    """

    schema = f"data_sync_test_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(DATABASE_URL, schema=schema)
    # 旧 v3.1.3-0904 代码没有这两个历史迁移；模拟现场时跳过它们。
    historical_skipped = {
        "20260830_pipeline_sink_checkpoint_outcomes",
        "20260903_pipeline_checkpoint_row_cursor",
    }
    legacy_head = "20260903_pipeline_relation_row_state"
    try:
        runtime.reset_schema()
        with runtime._pool.connection() as connection:
            connection.execute(sql.SQL("create schema {} ").format(sql.Identifier(schema)))
            connection.execute(sql.SQL("set search_path to {}, public").format(sql.Identifier(schema)))
            connection.execute(
                "create table schema_migrations (version text primary key, applied_at timestamptz not null default now())"
            )
            for migration in MIGRATIONS:
                if migration.version in historical_skipped:
                    continue  # 旧 v3.1.3-0904 没有这些历史迁移
                for statement in migration.statements:
                    connection.execute(statement)
                connection.execute(
                    "insert into schema_migrations(version) values (%s)",
                    (migration.version,),
                )
                if migration.version == legacy_head:
                    break
            _insert_legacy_sink_checkpoint(connection)
            connection.commit()

        runtime.initialize()

        with runtime.connection() as connection:
            rows = connection.execute(
                "select version from schema_migrations order by applied_at, version"
            ).fetchall()
            _assert_legacy_sink_checkpoint(connection)
            columns = {
                (row["table_name"], row["column_name"])
                for row in connection.execute(
                    """
                    select table_name, column_name
                    from information_schema.columns
                    where table_schema=?
                    """,
                    (schema,),
                ).fetchall()
            }

        versions = {row["version"] for row in rows}
        assert "20260830_pipeline_sink_checkpoint_outcomes" in versions
        assert "20260903_pipeline_checkpoint_row_cursor" in versions
        assert "20260904_drop_pipeline_sink_checkpoint_outcomes" in versions
        assert ("pipeline_checkpoints", "last_row_key") in columns
        assert ("pipeline_objects", "row_state") in columns
        assert ("pipeline_relations", "row_state") in columns
        assert "20261111_sink_commit_counts" in versions
    finally:
        runtime.drop_schema()
        runtime.close()

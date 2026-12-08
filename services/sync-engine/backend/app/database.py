from __future__ import annotations

import logging
import os
import re
import time
from contextlib import contextmanager
from typing import Any, Iterator

from psycopg import sql
from psycopg.errors import IntegrityError
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

logger = logging.getLogger("db.diagnostics")

# 从池里取连接超过这个耗时说明并发打满或存在长事务占用。
SLOW_DB_WAIT_MS = float(os.getenv("SLOW_DB_WAIT_MS", "1500"))

from .migrations import (
    CURRENT_MIGRATION_VERSION,
    EXPECTED_INDEX_COLUMNS,
    EXPECTED_NULLABLE_COLUMNS,
    EXPECTED_TABLE_COLUMNS,
    MIGRATIONS,
)


_SCHEMA_PATTERN = re.compile(r"^[a-z_][a-z0-9_]*$")
_DEFAULT_STATEMENT_TIMEOUT_MS = 30 * 60 * 1_000
_DEFAULT_IDLE_IN_TRANSACTION_TIMEOUT_MS = 5 * 60 * 1_000
_DEFAULT_TEMP_FILE_LIMIT_KB = 1_024 * 1_024
_ID_TABLES = {
    "publish_targets",
    "release_batches",
    "release_logs",
    "release_tasks",
    "release_artifacts",
    "release_results",
    "class_progress",
    "sync_rules",
    "namespaces",
    "manual_export_records",
    "manual_export_artifacts",
    "remote_operations",
    "onn_sync_runs",
    "onn_sync_run_steps",
    "llm_structuring_cache_entries",
    "llm_structuring_cache_runs",
    "release_jobs",
    "sync_event_outbox",
    "mql_import_records",
    "target_structure_migrations",
}


class SchemaContractError(RuntimeError):
    pass


class CompatRow(dict):
    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def convert_qmark_placeholders(statement: str) -> str:
    result: list[str] = []
    in_single = False
    in_double = False
    index = 0
    while index < len(statement):
        char = statement[index]
        if char == "'" and not in_double:
            result.append(char)
            if in_single and index + 1 < len(statement) and statement[index + 1] == "'":
                result.append("'")
                index += 2
                continue
            in_single = not in_single
        elif char == '"' and not in_single:
            in_double = not in_double
            result.append(char)
        elif char == "?" and not in_single and not in_double:
            result.append("%s")
        else:
            result.append(char)
        index += 1
    return "".join(result)


def _insert_table(statement: str) -> str | None:
    match = re.match(r"\s*insert\s+into\s+([a-z_][a-z0-9_]*)", statement, flags=re.IGNORECASE)
    return match.group(1).lower() if match else None


class CursorProxy:
    def __init__(self, cursor, *, buffered_rows: list[CompatRow] | None = None, lastrowid: int | None = None):
        self._cursor = cursor
        self._buffered_rows = list(buffered_rows or [])
        self.lastrowid = lastrowid

    @property
    def rowcount(self) -> int:
        return int(self._cursor.rowcount or 0)

    def fetchone(self):
        if self._buffered_rows:
            return self._buffered_rows.pop(0)
        row = self._cursor.fetchone()
        return CompatRow(row) if row is not None else None

    def fetchall(self):
        rows = self._buffered_rows
        self._buffered_rows = []
        rows.extend(CompatRow(row) for row in self._cursor.fetchall())
        return rows

    def __iter__(self):
        return iter(self.fetchall())


class ConnectionProxy:
    def __init__(self, connection):
        self._connection = connection

    def execute(self, statement: str, params: Any = None) -> CursorProxy:
        normalized = convert_qmark_placeholders(statement)
        table = _insert_table(normalized)
        add_returning = bool(table in _ID_TABLES and " returning " not in normalized.lower())
        if add_returning:
            normalized = normalized.rstrip().rstrip(";") + " returning id"
        cursor = self._connection.cursor(row_factory=dict_row)
        cursor.execute(normalized, params or ())
        if add_returning:
            row = cursor.fetchone()
            compat = CompatRow(row) if row is not None else None
            return CursorProxy(cursor, buffered_rows=[compat] if compat else [], lastrowid=int(compat["id"]) if compat else None)
        return CursorProxy(cursor)

    def executemany(self, statement: str, params_seq: Any) -> CursorProxy:
        normalized = convert_qmark_placeholders(statement)
        cursor = self._connection.cursor(row_factory=dict_row)
        cursor.executemany(normalized, params_seq)
        return CursorProxy(cursor)

    def stream_pages(self, statement: str, params, size: int):
        """Read one result set in bounded pages, retaining the source transaction."""
        with self._connection.cursor(name="pipeline_page_read", row_factory=dict_row) as cursor:
            cursor.execute(convert_qmark_placeholders(statement), params)
            while rows := cursor.fetchmany(size):
                yield rows

    def copy_rows(self, statement: str, rows: Any) -> int:
        """Stream a bounded row batch through PostgreSQL COPY."""

        normalized = convert_qmark_placeholders(statement)
        cursor = self._connection.cursor()
        copied = 0
        with cursor.copy(normalized) as copy:
            for row in rows:
                copy.write_row(row)
                copied += 1
        return copied


class PostgresRuntime:
    def __init__(
        self,
        database_url: str,
        *,
        schema: str = "data_sync",
        statement_timeout_ms: int = _DEFAULT_STATEMENT_TIMEOUT_MS,
        idle_in_transaction_timeout_ms: int = _DEFAULT_IDLE_IN_TRANSACTION_TIMEOUT_MS,
        temp_file_limit_kb: int = _DEFAULT_TEMP_FILE_LIMIT_KB,
    ):
        if not str(database_url or "").startswith(("postgresql://", "postgres://")):
            raise ValueError("Data sync service requires a PostgreSQL database URL")
        if not _SCHEMA_PATTERN.fullmatch(str(schema or "")):
            raise ValueError("Invalid PostgreSQL schema name")
        if int(statement_timeout_ms) < 0:
            raise ValueError("statement_timeout_ms must be zero or positive")
        if int(idle_in_transaction_timeout_ms) < 0:
            raise ValueError("idle_in_transaction_timeout_ms must be zero or positive")
        if int(temp_file_limit_kb) < -1:
            raise ValueError("temp_file_limit_kb must be -1, zero, or positive")
        self.database_url = database_url
        self.schema = schema
        self.statement_timeout_ms = int(statement_timeout_ms)
        self.idle_in_transaction_timeout_ms = int(idle_in_transaction_timeout_ms)
        self.temp_file_limit_kb = int(temp_file_limit_kb)
        self._pool = ConnectionPool(
            conninfo=database_url,
            min_size=1,
            max_size=16,
            timeout=15,
            kwargs={"row_factory": dict_row},
            open=False,
        )
        self._pool.open()
        self._pool.wait(timeout=15)

    def _apply_transaction_guardrails(self, connection) -> None:
        timeout_values = (
            f"{self.statement_timeout_ms}ms",
            f"{self.idle_in_transaction_timeout_ms}ms",
        )
        if self.temp_file_limit_kb == -1:
            connection.execute(
                """
                select set_config('statement_timeout', %s, true),
                       set_config('idle_in_transaction_session_timeout', %s, true)
                """,
                timeout_values,
            )
            return
        connection.execute(
            """
            select set_config('statement_timeout', %s, true),
                   set_config('idle_in_transaction_session_timeout', %s, true),
                   set_config('temp_file_limit', %s, true)
            """,
            (*timeout_values, f"{self.temp_file_limit_kb}kB"),
        )

    @contextmanager
    def connection(self) -> Iterator[ConnectionProxy]:
        # 池里取连接可能一直在等：并发打满时接口只是「慢」，日志里看不出是等连接。
        wait_started = time.perf_counter()
        with self._pool.connection() as connection:
            wait_ms = (time.perf_counter() - wait_started) * 1000
            if wait_ms >= SLOW_DB_WAIT_MS:
                logger.warning(
                    "slow_db_checkout wait_ms=%.1f pool=%s", wait_ms, self._pool_stats()
                )
            try:
                self._apply_transaction_guardrails(connection)
                connection.execute(sql.SQL("set search_path to {}, public").format(sql.Identifier(self.schema)))
                yield ConnectionProxy(connection)
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def _pool_stats(self) -> str:
        try:
            stats = self._pool.get_stats()
            return (
                f"size={stats.get('pool_size')} available={stats.get('pool_available')} "
                f"requests={stats.get('requests_waiting')}"
            )
        except Exception:
            return "size=? available=? requests=?"

    def initialize(self) -> None:
        with self._pool.connection() as connection:
            try:
                self._apply_transaction_guardrails(connection)
                connection.execute(sql.SQL("create schema if not exists {}").format(sql.Identifier(self.schema)))
                connection.execute(sql.SQL("set search_path to {}, public").format(sql.Identifier(self.schema)))
                connection.execute(
                    "select pg_advisory_xact_lock(hashtext(%s)::bigint)",
                    (f"data-sync-schema:{self.schema}",),
                )
                self._prepare_migration_table(connection)
                self._apply_pending_migrations(connection)
                self._assert_schema_current(connection)
                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def verify_schema(self) -> None:
        with self._pool.connection() as connection:
            self._apply_transaction_guardrails(connection)
            connection.execute(sql.SQL("set search_path to {}, public").format(sql.Identifier(self.schema)))
            self._assert_schema_current(connection)

    def _schema_tables(self, connection) -> set[str]:
        rows = connection.execute(
            """
            select table_name
            from information_schema.tables
            where table_schema=%s and table_type='BASE TABLE'
            """,
            (self.schema,),
        ).fetchall()
        return {str(row["table_name"]) for row in rows}

    def _prepare_migration_table(self, connection) -> None:
        tables = self._schema_tables(connection)
        if "schema_migrations" in tables:
            return
        if tables:
            raise SchemaContractError(
                "Data-sync schema is non-empty but has no schema_migrations table: "
                + ", ".join(sorted(tables))
            )
        connection.execute(
            """
            create table schema_migrations (
              version text primary key,
              applied_at timestamptz not null default now()
            )
            """
        )

    def _applied_versions(self, connection) -> tuple[str, ...]:
        rows = connection.execute(
            "select version from schema_migrations order by applied_at, version"
        ).fetchall()
        return tuple(str(row["version"]) for row in rows)

    def _apply_pending_migrations(self, connection) -> None:
        known_versions = tuple(migration.version for migration in MIGRATIONS)
        applied_versions = self._applied_versions(connection)
        unknown_versions = sorted(set(applied_versions) - set(known_versions))
        if unknown_versions:
            raise SchemaContractError(
                "Data-sync schema contains unknown migration versions: "
                + ", ".join(unknown_versions)
            )

        # applied 集合必须是 known 的子集（上面的 unknown_versions 已保证）。
        # 补执行所有缺失迁移，按 MIGRATIONS 顺序保证依赖正确。这里不再要求
        # applied 是 known 的连续前缀：历史迁移补回（如 20260830）会插入列表
        # 中间，旧 v3.1.3-0904 库的 applied 集合因此不等于已知前缀，但它仍是
        # 合法来源，应补执行缺失迁移而非拒绝。schema_migrations 按 applied_at
        # 排序，其顺序与 MIGRATIONS 列表顺序并不等价，因此集合比较才是正确口径。
        applied_set = set(applied_versions)
        pending = [
            migration
            for migration in MIGRATIONS
            if migration.version not in applied_set
        ]
        for migration in pending:
            for statement in migration.statements:
                connection.execute(statement)
            connection.execute(
                "insert into schema_migrations(version) values (%s)",
                (migration.version,),
            )

    def _schema_issues(self, connection) -> list[str]:
        issues: list[str] = []
        actual_tables = self._schema_tables(connection)
        expected_tables = set(EXPECTED_TABLE_COLUMNS)
        for table_name in sorted(expected_tables - actual_tables):
            issues.append(f"missing table: {table_name}")
        for table_name in sorted(actual_tables - expected_tables):
            issues.append(f"unmanaged table: {table_name}")

        rows = connection.execute(
            """
            select table_name, column_name, is_nullable
            from information_schema.columns
            where table_schema=%s
            """,
            (self.schema,),
        ).fetchall()
        actual_columns: dict[str, set[str]] = {}
        actual_nullable: dict[str, set[str]] = {}
        for row in rows:
            table_name = str(row["table_name"])
            column_name = str(row["column_name"])
            actual_columns.setdefault(table_name, set()).add(column_name)
            if row["is_nullable"] == "YES":
                actual_nullable.setdefault(table_name, set()).add(column_name)

        for table_name, expected_columns in EXPECTED_TABLE_COLUMNS.items():
            table_columns = actual_columns.get(table_name, set())
            for column_name in sorted(expected_columns - table_columns):
                issues.append(f"missing column: {table_name}.{column_name}")
            for column_name in sorted(table_columns - expected_columns):
                issues.append(f"unmanaged column: {table_name}.{column_name}")
            expected_nullable = EXPECTED_NULLABLE_COLUMNS.get(table_name, frozenset())
            if table_columns == expected_columns:
                for column_name in sorted(expected_columns):
                    expected_is_nullable = column_name in expected_nullable
                    actual_is_nullable = column_name in actual_nullable.get(table_name, set())
                    if expected_is_nullable != actual_is_nullable:
                        issues.append(
                            f"nullable mismatch: {table_name}.{column_name} "
                            f"expected={expected_is_nullable} actual={actual_is_nullable}"
                        )

        index_rows = connection.execute(
            """
            select index_class.relname as index_name,
                   table_class.relname as table_name,
                   array_agg(attribute.attname order by key_column.ordinality) as column_names
            from pg_index index_record
            join pg_class table_class on table_class.oid=index_record.indrelid
            join pg_namespace namespace on namespace.oid=table_class.relnamespace
            join pg_class index_class on index_class.oid=index_record.indexrelid
            cross join lateral unnest(index_record.indkey)
                with ordinality as key_column(attribute_number, ordinality)
            join pg_attribute attribute
              on attribute.attrelid=table_class.oid
             and attribute.attnum=key_column.attribute_number
            where namespace.nspname=%s
            group by index_class.relname, table_class.relname
            """,
            (self.schema,),
        ).fetchall()
        actual_indexes = {
            str(row["index_name"]): (
                str(row["table_name"]),
                tuple(str(value) for value in row["column_names"]),
            )
            for row in index_rows
        }
        for index_name, expected_signature in EXPECTED_INDEX_COLUMNS.items():
            actual_signature = actual_indexes.get(index_name)
            if actual_signature != expected_signature:
                issues.append(
                    f"index mismatch: {index_name} "
                    f"expected={expected_signature} actual={actual_signature}"
                )

        applied_versions = self._applied_versions(connection) if "schema_migrations" in actual_tables else ()
        expected_versions = tuple(migration.version for migration in MIGRATIONS)
        if set(applied_versions) != set(expected_versions):
            issues.append(
                "migration revision mismatch: "
                f"database={list(applied_versions)}, code_head={CURRENT_MIGRATION_VERSION}"
            )
        return issues

    def _assert_schema_current(self, connection) -> None:
        issues = self._schema_issues(connection)
        if issues:
            raise SchemaContractError(
                "Data-sync PostgreSQL schema does not match the current contract:\n- "
                + "\n- ".join(issues)
            )

    def reset_schema(self) -> None:
        with self._pool.connection() as connection:
            self._apply_transaction_guardrails(connection)
            connection.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(self.schema)))
            connection.commit()

    def drop_schema(self) -> None:
        self.reset_schema()

    def close(self) -> None:
        self._pool.close()


__all__ = [
    "CompatRow",
    "ConnectionProxy",
    "CursorProxy",
    "IntegrityError",
    "PostgresRuntime",
    "SchemaContractError",
    "convert_qmark_placeholders",
]

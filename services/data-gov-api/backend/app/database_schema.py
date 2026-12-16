"""PostgreSQL schema lifecycle and drift verification.

Alembic is the only upgrade path for an existing database.  A truly empty
database may be initialized from the current SQLAlchemy metadata because the
historical Alembic graph starts after the original product schema existed.
That baseline is stamped only after the physical schema passes the same strict
contract used for upgraded databases.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from sqlalchemy import ForeignKeyConstraint, UniqueConstraint, create_engine, inspect, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql.sqltypes import BigInteger, DateTime, Float, JSON, Numeric, SmallInteger, String
from sqlalchemy.engine import Connection, Engine

from app.config import settings
from app.database import Base
from services.source_value_binding_sql import DATA_SYNC_TRY_JSONB_SQL
from services.typed_values_sql import DATA_SYNC_TYPED_JSON_SQL


BACKEND_ROOT = Path(__file__).resolve().parents[1]

LANGGRAPH_RUNTIME_TABLES = frozenset(
    {
        "checkpoint_blobs",
        "checkpoint_migrations",
        "checkpoint_writes",
        "checkpoints",
        "store",
        "store_migrations",
    }
)

# These tables belonged to retired runtime, approval, archive, licensing or
# upgrade implementations.  Current application code has no model or reader
# for them; keeping them in public makes a stamped database look healthy while
# preserving an incompatible physical contract.
RETIRED_PUBLIC_TABLES = frozenset(
    {
        "approval_requests",
        "approval_rules",
        "data_policies",
        "data_scope_bindings",
        "knowledge_archive_records",
        "knowledge_review_items",
        "license_activation_logs",
        "license_records",
        "masking_rules",
        # 透传模式已下线（2026-10-10）：passthrough_records 由
        # 20261010_remove_passthrough_mode 删除；此处登记让「尚未跑迁移」的库
        # 报出明确的 retired 提示，而不是模糊的 unmanaged public table。
        "passthrough_records",
        "system_versions",
        "upgrade_tasks",
        "vector_store",
        "workspace_execution_tasks",
    }
)

REQUIRED_PUBLIC_VIEWS = frozenset({"data_sync_source_rows_v1", "data_sync_source_rows_v2"})

# The views deliberately omit ``security_barrier``: the data-sync reader always
# queries them with a keyset bound + ORDER BY + LIMIT, and a barrier prevents
# the planner from flattening the join, forcing a full Seq Scan + Sort of the
# (project, table) row set on every page read.  See the migration
# ``20260833_source_view_planner_flatten`` for the measured plan comparison.
# The view selects plain columns only, so flattening leaks nothing beyond the
# view's own granted columns.
_DATA_SYNC_SOURCE_ROWS_VIEW_SQL = """
CREATE VIEW public.data_sync_source_rows_v1
AS
SELECT source.project_id,
       source_row.datasource_id,
       source.type AS datasource_type,
       source_row.table_name,
       source_row.row_index,
       source_row.row_data
FROM public.datasource_rows AS source_row
JOIN public.data_sources AS source
  ON source.id = source_row.datasource_id
"""

_DATA_SYNC_SOURCE_ROWS_V2_VIEW_SQL = """
CREATE VIEW public.data_sync_source_rows_v2
AS
SELECT source.project_id,
       source_row.datasource_id,
       source.type AS datasource_type,
       source_row.table_name,
       source_row.row_key,
       source_row.row_index,
       source_row.row_data,
       source_row.row_hash,
       source_row.row_version,
       source_row.data_revision_id,
       source_row.row_state,
       source_row.source_row_ref
FROM public.datasource_rows AS source_row
JOIN public.data_sources AS source
  ON source.id = source_row.datasource_id
"""


@dataclass(frozen=True)
class SchemaInspection:
    revisions: tuple[str, ...]
    expected_heads: tuple[str, ...]
    issues: tuple[str, ...]

    @property
    def is_current(self) -> bool:
        return not self.issues


def _sync_database_url(database_url: str | None = None) -> str:
    url = str(database_url or settings.DATABASE_URL or "").strip()
    if not url.lower().startswith(("postgresql://", "postgresql+asyncpg://")):
        raise RuntimeError("DataGov database lifecycle requires PostgreSQL")
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def alembic_config(database_url: str | None = None) -> AlembicConfig:
    config = AlembicConfig(str(BACKEND_ROOT / "alembic.ini"))
    # The application already owns the process-wide console and file handlers.
    config.attributes["configure_logger"] = False
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", _sync_database_url(database_url))
    return config


def _load_all_models() -> None:
    import app.models  # noqa: F401
    import app.models.api_platform  # noqa: F401
    import app.models.notification_models  # noqa: F401
    import app.models.roles  # noqa: F401


def _engine(database_url: str | None = None) -> Engine:
    engine = create_engine(_sync_database_url(database_url), pool_pre_ping=True)
    if engine.dialect.name == "postgresql":
        from app.models.knowledge_v2 import ChunkVector

        # Register on this inspector's dialect without mutating other database engines.
        engine.dialect.ischema_names = {**engine.dialect.ischema_names, "vector": ChunkVector}
    return engine


def ensure_required_extensions(database_url: str | None = None) -> None:
    engine = _engine(database_url)
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    finally:
        engine.dispose()


def _create_empty_baseline_objects(connection: Connection) -> None:
    connection.execute(text(_DATA_SYNC_SOURCE_ROWS_VIEW_SQL))
    connection.execute(text("REVOKE ALL ON public.data_sync_source_rows_v1 FROM PUBLIC"))
    connection.execute(text(_DATA_SYNC_SOURCE_ROWS_V2_VIEW_SQL))
    connection.execute(text("REVOKE ALL ON public.data_sync_source_rows_v2 FROM PUBLIC"))
    connection.execute(text(DATA_SYNC_TRY_JSONB_SQL))
    connection.execute(text(DATA_SYNC_TYPED_JSON_SQL))


def _ensure_alembic_version_table(connection: Connection) -> None:
    connection.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS alembic_version (
                version_num VARCHAR(64) NOT NULL,
                CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)
            )
            """
        )
    )


def _database_revisions(connection: Connection) -> tuple[str, ...]:
    inspector = inspect(connection)
    if "alembic_version" not in inspector.get_table_names():
        return ()
    return tuple(
        sorted(
            str(value)
            for value in connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalars()
            if value
        )
    )


def _expected_heads(database_url: str | None = None) -> tuple[str, ...]:
    script = ScriptDirectory.from_config(alembic_config(database_url))
    return tuple(sorted(script.get_heads()))


def _index_signatures(inspector, table_name: str) -> set[tuple[tuple[str, ...], bool]]:
    return {
        (tuple(index.get("column_names") or ()), bool(index.get("unique")))
        for index in inspector.get_indexes(table_name)
        if all(index.get("column_names") or ())
    }


def _equivalent_column_type(expected, actual) -> bool:
    """Compare PostgreSQL storage semantics rather than rendered type names."""

    if "ChunkVector" in {type(expected).__name__, type(actual).__name__}:
        return type(expected) is type(actual) and expected.dimensions == actual.dimensions

    if isinstance(expected, (JSON, JSONB)) and isinstance(actual, (JSON, JSONB)):
        return True
    if isinstance(expected, BigInteger) or isinstance(actual, BigInteger):
        return isinstance(expected, BigInteger) and isinstance(actual, BigInteger)
    if isinstance(expected, SmallInteger) or isinstance(actual, SmallInteger):
        return isinstance(expected, SmallInteger) and isinstance(actual, SmallInteger)
    if isinstance(expected, String) and isinstance(actual, String):
        return getattr(expected, "length", None) == getattr(actual, "length", None)
    if isinstance(expected, Float) and isinstance(actual, Float):
        return True
    if isinstance(expected, Numeric) and isinstance(actual, Numeric):
        return (
            getattr(expected, "precision", None),
            getattr(expected, "scale", None),
        ) == (
            getattr(actual, "precision", None),
            getattr(actual, "scale", None),
        )
    if isinstance(expected, DateTime) and isinstance(actual, DateTime):
        return bool(expected.timezone) == bool(actual.timezone)
    if expected._type_affinity is actual._type_affinity:
        return True
    return False


def _expected_unique_constraints(table) -> set[tuple[str, ...]]:
    signatures = {
        tuple(column.name for column in constraint.columns)
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    signatures.update(
        tuple(column.name for column in index.columns)
        for index in table.indexes
        if index.unique
    )
    return signatures


def _actual_unique_constraints(inspector, table_name: str) -> set[tuple[str, ...]]:
    signatures = {
        tuple(constraint.get("column_names") or ())
        for constraint in inspector.get_unique_constraints(table_name)
    }
    signatures.update(
        tuple(index.get("column_names") or ())
        for index in inspector.get_indexes(table_name)
        if index.get("unique")
    )
    return signatures


def _expected_foreign_keys(table) -> set[tuple[tuple[str, ...], str, tuple[str, ...], str | None]]:
    signatures = set()
    for constraint in table.constraints:
        if not isinstance(constraint, ForeignKeyConstraint):
            continue
        elements = list(constraint.elements)
        signatures.add(
            (
                tuple(element.parent.name for element in elements),
                elements[0].column.table.name,
                tuple(element.column.name for element in elements),
                str(constraint.ondelete).upper() if constraint.ondelete else None,
            )
        )
    return signatures


def _actual_foreign_keys(inspector, table_name: str) -> set[tuple[tuple[str, ...], str, tuple[str, ...], str | None]]:
    return {
        (
            tuple(constraint.get("constrained_columns") or ()),
            str(constraint.get("referred_table")),
            tuple(constraint.get("referred_columns") or ()),
            str((constraint.get("options") or {}).get("ondelete")).upper()
            if (constraint.get("options") or {}).get("ondelete")
            else None,
        )
        for constraint in inspector.get_foreign_keys(table_name)
    }


def inspect_database_schema(database_url: str | None = None) -> SchemaInspection:
    _load_all_models()
    engine = _engine(database_url)
    expected_heads = _expected_heads(database_url)
    issues: list[str] = []
    try:
        with engine.connect() as connection:
            inspector = inspect(connection)
            actual_tables = set(inspector.get_table_names())
            actual_views = set(inspector.get_view_names(schema="public"))
            model_tables = set(Base.metadata.tables)
            revisions = _database_revisions(connection)

            if revisions != expected_heads:
                issues.append(
                    "Alembic revision mismatch: "
                    f"database={list(revisions) or ['missing']}, code={list(expected_heads)}"
                )

            for table_name in sorted(model_tables - actual_tables):
                issues.append(f"missing table: {table_name}")

            for view_name in sorted(REQUIRED_PUBLIC_VIEWS - actual_views):
                issues.append(f"missing view: {view_name}")

            if not connection.scalar(text("SELECT to_regprocedure('public.data_sync_try_jsonb(text)') IS NOT NULL")):
                issues.append("missing function: public.data_sync_try_jsonb(text)")

            for table_name in sorted(model_tables & actual_tables):
                table = Base.metadata.tables[table_name]
                actual_columns = {
                    column["name"]: column
                    for column in inspector.get_columns(table_name)
                }
                model_columns = set(table.columns.keys())

                for column_name in sorted(model_columns - set(actual_columns)):
                    issues.append(f"missing column: {table_name}.{column_name}")
                for column_name in sorted(set(actual_columns) - model_columns):
                    issues.append(f"retired column still present: {table_name}.{column_name}")

                for column in table.columns:
                    actual = actual_columns.get(column.name)
                    if actual is None:
                        continue
                    if not _equivalent_column_type(column.type, actual["type"]):
                        issues.append(
                            f"type mismatch: {table_name}.{column.name} "
                            f"model={column.type} database={actual['type']}"
                        )
                    if bool(column.nullable) != bool(actual["nullable"]):
                        issues.append(
                            f"nullable mismatch: {table_name}.{column.name} "
                            f"model={bool(column.nullable)} database={bool(actual['nullable'])}"
                        )

                actual_indexes = _index_signatures(inspector, table_name)
                for index in table.indexes:
                    expected_columns = tuple(column.name for column in index.columns)
                    expected_unique = bool(index.unique)
                    covered = any(
                        actual_columns == expected_columns
                        and (not expected_unique or actual_unique)
                        for actual_columns, actual_unique in actual_indexes
                    )
                    if not covered:
                        issues.append(
                            f"missing index coverage: {table_name}.{index.name}"
                        )

                expected_primary_key = tuple(column.name for column in table.primary_key.columns)
                actual_primary_key = tuple(
                    inspector.get_pk_constraint(table_name).get("constrained_columns") or ()
                )
                if expected_primary_key != actual_primary_key:
                    issues.append(
                        f"primary key mismatch: {table_name} "
                        f"model={expected_primary_key} database={actual_primary_key}"
                    )

                expected_unique = _expected_unique_constraints(table)
                actual_unique = _actual_unique_constraints(inspector, table_name)
                # 用 key=str 兜底：签名元组可能含 None（可空列/异常约束），
                # 直接用 sorted 比较 None 与 str 会抛 TypeError。
                for signature in sorted(expected_unique - actual_unique, key=str):
                    issues.append(f"missing unique constraint: {table_name}{signature}")
                for signature in sorted(actual_unique - expected_unique, key=str):
                    issues.append(f"unmanaged unique constraint: {table_name}{signature}")

                expected_foreign_keys = _expected_foreign_keys(table)
                actual_foreign_keys = _actual_foreign_keys(inspector, table_name)
                for signature in sorted(expected_foreign_keys - actual_foreign_keys, key=str):
                    issues.append(f"missing foreign key: {table_name}{signature}")
                for signature in sorted(actual_foreign_keys - expected_foreign_keys, key=str):
                    issues.append(f"unmanaged foreign key: {table_name}{signature}")

            unexpected_tables = (
                actual_tables
                - model_tables
                - LANGGRAPH_RUNTIME_TABLES
                - {"alembic_version", "spatial_ref_sys"}
            )
            for table_name in sorted(unexpected_tables):
                if table_name in RETIRED_PUBLIC_TABLES:
                    issues.append(f"retired table still present: {table_name}")
                else:
                    issues.append(f"unmanaged public table: {table_name}")
    finally:
        engine.dispose()

    return SchemaInspection(
        revisions=revisions,
        expected_heads=expected_heads,
        issues=tuple(issues),
    )


def assert_database_schema_current(database_url: str | None = None) -> SchemaInspection:
    report = inspect_database_schema(database_url)
    if report.issues:
        detail = "\n".join(f"- {issue}" for issue in report.issues)
        raise RuntimeError(
            "Database schema does not match the current code contract:\n" + detail
        )
    return report


def _public_tables(database_url: str | None = None) -> set[str]:
    engine = _engine(database_url)
    try:
        with engine.connect() as connection:
            return set(inspect(connection).get_table_names())
    finally:
        engine.dispose()


_SCHEMA_PREPARE_LOCK_KEY = "datagov_prepare_database_schema"


def prepare_database_schema(database_url: str | None = None) -> str:
    """Upgrade an existing database or initialize a verified empty baseline."""

    lock_engine = _engine(database_url)
    try:
        with lock_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as lock_conn:
            lock_conn.execute(
                text("SELECT pg_advisory_lock(hashtext(:key))"),
                {"key": _SCHEMA_PREPARE_LOCK_KEY},
            )
            try:
                ensure_required_extensions(database_url)
                config = alembic_config(database_url)
                tables = _public_tables(database_url)
                has_revision_table = "alembic_version" in tables

                if has_revision_table:
                    command.upgrade(config, "head")
                    mode = "upgraded"
                else:
                    nonempty_tables = tables - LANGGRAPH_RUNTIME_TABLES - {"spatial_ref_sys"}
                    if nonempty_tables:
                        raise RuntimeError(
                            "Refusing to stamp a non-empty database without alembic_version. "
                            "Unmanaged tables: " + ", ".join(sorted(nonempty_tables))
                        )
                    _load_all_models()
                    engine = _engine(database_url)
                    try:
                        with engine.begin() as connection:
                            Base.metadata.create_all(connection)
                            _create_empty_baseline_objects(connection)
                            _ensure_alembic_version_table(connection)
                    finally:
                        engine.dispose()
                    command.stamp(config, "head")
                    mode = "initialized"

                assert_database_schema_current(database_url)
                return mode
            finally:
                lock_conn.execute(
                    text("SELECT pg_advisory_unlock(hashtext(:key))"),
                    {"key": _SCHEMA_PREPARE_LOCK_KEY},
                )
    finally:
        lock_engine.dispose()

"""Projection-only streaming of identity inputs from one consistent external table snapshot."""

from contextlib import asynccontextmanager

from services.connector_manager import connector_manager
from services.connectors.source_sampling_sql import (
    build_projection,
    dialect_for_source_type,
    quote_identifier,
)
from services.datasource_secret_service import hydrate_datasource_config
from services.source_data_reader import SourceDataReader
from services.source_read_limiter import source_read_slot
from services.source_row_scope import (
    build_keep_sql_where,
    resolve_row_scope_from_config,
)
from services.source_scan_sessions import NativeSourceScan

SNAPSHOT_SOURCES = {"postgres", "postgresql", "mysql", "polardb", "mariadb", "oracle"}


@asynccontextmanager
async def open_identity_scan(db, datasource, table_name, fields, *, schema_name=None, table_ref=None):
    reader = SourceDataReader(db)
    schema = await reader._get_table_schema(datasource.id, table_name, **({"schema_name": schema_name, "table_ref": table_ref} if schema_name or table_ref else {}))
    if schema is None or not fields:
        raise ValueError("identity_scan_schema_missing")
    allowed = {
        str(column.get("name") or column.get("field_name"))
        for column in schema.columns or []
        if isinstance(column, dict) and not column.get("synthetic")
    }
    if set(fields) - allowed:
        raise ValueError("identity_scan_fields_missing")
    runtime = await hydrate_datasource_config(
        db,
        project_id=datasource.project_id,
        connector_key=datasource.type,
        config=datasource.config,
        datasource_id=datasource.id,
    )
    config, name, namespace = reader._database_connector_read_target(
        datasource_type=datasource.type,
        datasource_config=runtime,
        table_name=schema.table_name,
        resolved_table_ref=schema.table_ref or schema.table_name,
        schema_name=schema.schema_name,
    )
    dialect = dialect_for_source_type(datasource.type)
    ref = f"{namespace}.{name}" if namespace and "." not in name else name
    query = f"SELECT {build_projection(dialect, fields, allowed)} FROM {quote_identifier(dialect, ref)}"
    scope = resolve_row_scope_from_config(datasource.config)
    if scope:
        predicate = build_keep_sql_where(
            scope["exclusions"], allowed, match_mode=scope["match_mode"]
        )
        if predicate:
            query += f" WHERE {predicate}"
    scan = NativeSourceScan(
        connector_manager.get_connector(datasource.type, config), datasource.type, query
    )
    async with source_read_slot():
        try:
            await scan.open()
            if scan.consistency != "source_transaction_snapshot":
                raise ValueError("consistent_identity_snapshot_required")
            yield scan
        finally:
            await scan.close()

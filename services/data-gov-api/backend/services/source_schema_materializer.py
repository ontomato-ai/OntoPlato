"""Project-local projection of accepted source snapshots into Schema caches."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sqlalchemy import select

from app.api.data_access.support.physical_assets import _upsert_physical_asset
from app.models import DataSource, PhysicalAsset, SchemaSnapshot, TableSchema


def _table_ref(raw: Mapping[str, Any]) -> str:
    return str(raw.get("table_ref") or raw.get("table_name") or "").strip()


def table_schema_from_snapshot(raw: Mapping[str, Any]) -> TableSchema:
    """Build an ORM row from one canonical ``source-schema/v1`` table."""
    table_name = str(raw.get("table_name") or _table_ref(raw)).strip()
    return TableSchema(
        schema_name=str(raw.get("schema_name") or "").strip() or None,
        table_name=table_name,
        table_ref=_table_ref(raw) or table_name,
        table_comment=str(raw.get("table_comment") or raw.get("comment") or "").strip() or None,
        columns=[dict(column) for column in raw.get("columns") or [] if isinstance(column, Mapping)],
        primary_key=list(raw.get("primary_key") or []),
        foreign_keys=[dict(value) for value in raw.get("foreign_keys") or [] if isinstance(value, Mapping)],
        indexes=[dict(value) for value in raw.get("indexes") or [] if isinstance(value, Mapping)],
        semantic_metadata=dict(raw.get("semantic_metadata") or {}),
        row_count=raw.get("row_count"),
    )


def active_table_refs(current_tables: list[Mapping[str, Any]], previous_refs: list[str]) -> dict[str, bool]:
    current = {_table_ref(table) for table in current_tables if _table_ref(table)}
    return {str(ref): str(ref) in current for ref in previous_refs if str(ref).strip()}


async def materialize_accepted_snapshot(
    db,
    *,
    datasource: DataSource,
    snapshot: SchemaSnapshot,
) -> dict[str, Any]:
    """Upsert accepted tables and physical assets, retiring removed tables.

    Accepted snapshots are the authoritative current schema, so a table missing
    from the accepted snapshot must be removed from the live TableSchema cache
    too——otherwise its fields linger as permanent "unhandled" coverage gaps.
    This mirrors ``persist_connector_table_schemas``, which deletes stale rows.
    Physical-asset audit history is preserved (no PhysicalAsset rows deleted).
    """
    content = snapshot.content if isinstance(snapshot.content, Mapping) else {}
    current_tables = [value for value in content.get("tables") or [] if isinstance(value, Mapping)]
    existing_result = await db.execute(
        select(TableSchema).where(TableSchema.data_source_id == int(datasource.id))
    )
    existing = {
        str(row.table_ref or row.table_name): row
        for row in existing_result.scalars().all()
    }
    materialized = 0
    created = 0
    for raw in current_tables:
        ref = _table_ref(raw)
        if not ref:
            continue
        row = existing.pop(ref, None)
        if row is None:
            row = table_schema_from_snapshot(raw)
            row.data_source_id = int(datasource.id)
            db.add(row)
            created += 1
        else:
            fresh = table_schema_from_snapshot(raw)
            row.schema_name = fresh.schema_name
            row.table_name = fresh.table_name
            row.table_ref = fresh.table_ref
            row.table_comment = fresh.table_comment
            row.columns = fresh.columns
            row.primary_key = fresh.primary_key
            row.foreign_keys = fresh.foreign_keys
            row.indexes = fresh.indexes
            row.semantic_metadata = fresh.semantic_metadata
            row.row_count = fresh.row_count
        await db.flush()
        await _upsert_physical_asset(
            db,
            datasource_id=int(datasource.id),
            asset_type="table",
            asset_path=f"{datasource.type}://{datasource.id}/{ref}",
            display_name=str(raw.get("table_comment") or raw.get("table_name") or ref),
            native_name=str(raw.get("table_name") or ref),
            schema_name=str(raw.get("schema_name") or "").strip() or None,
            table_name=str(raw.get("table_name") or ref),
            ordinal=materialized,
            raw_metadata={
                "table_ref": ref,
                "snapshot_id": int(snapshot.id),
                "column_count": len(raw.get("columns") or []),
            },
        )
        materialized += 1
    # 快照里已不存在的表：从实时 Schema 缓存删除（保留 PhysicalAsset 审计历史）。
    removed_tables = 0
    for stale_row in existing.values():
        await db.delete(stale_row)
        removed_tables += 1
    return {
        "snapshot_id": int(snapshot.id),
        "materialized_tables": materialized,
        "created_tables": created,
        "removed_tables": removed_tables,
        "tree_refresh_required": bool(materialized or created or removed_tables),
    }


__all__ = ["active_table_refs", "materialize_accepted_snapshot", "table_schema_from_snapshot"]

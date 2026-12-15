"""Shared schema-cache persistence helpers for data-access workflows."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Tuple

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, DatasourceRow, TableSchema
from app.time_utils import utc_now
from services.connectors.base import TableSchema as ConnectorTableSchema
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES
from services.field_semantic_enrichment import require_complete_schema_field_semantics
from services.schema_field_semantics import (
    is_datasource_schema_recognition_incomplete,
    is_platform_synthetic_field,
    schema_semantic_field_counts,
)
from services.synthetic_row_identity import with_row_key_column


def _is_local_structured_datasource(datasource: Any) -> bool:
    """文件/托管源：平台自己持久化行，因而有 `datasource_rows.row_key`。

    在线关系型数据源只有元数据 + 受控采样，没有持久行身份，不能补行键列
    （补了会诱导用户拿一个读不到的列去写身份规则）。
    """

    source_type = str(getattr(datasource, "type", "") or "").strip().lower()
    return source_type in {str(item).strip().lower() for item in LOCAL_STRUCTURED_SOURCE_TYPES}


async def persisted_row_counts_by_datasource(
    db: AsyncSession,
    datasource_ids: Iterable[int],
) -> dict[int, int]:
    """每个数据源已落库的业务行数（文件源「数据是否导入」的权威信号）。

    只统计 `row_state != 'deleted'`：软删除的行不该让「已导入」成立。
    """
    ids = sorted({int(item) for item in datasource_ids if item is not None})
    if not ids:
        return {}
    rows = await db.execute(
        select(DatasourceRow.datasource_id, func.count(DatasourceRow.id))
        .where(
            DatasourceRow.datasource_id.in_(ids),
            DatasourceRow.row_state != "deleted",
        )
        .group_by(DatasourceRow.datasource_id)
    )
    return {int(datasource_id): int(count or 0) for datasource_id, count in rows.all()}


async def local_datasources_with_rows(db: AsyncSession, datasources: Iterable[DataSource]) -> set[int]:
    """Return file sources with at least one live row, without counting all rows."""
    ids = sorted({
        int(source.id) for source in datasources
        if source.id is not None and _is_local_structured_datasource(source)
    })
    if not ids:
        return set()
    result = await db.scalars(text("""
        SELECT source.id FROM unnest(CAST(:ids AS integer[])) AS source(id)
        WHERE EXISTS (
            SELECT 1 FROM datasource_rows AS r
            WHERE r.datasource_id = source.id AND r.row_state <> 'deleted'
        )
    """), {"ids": ids})
    return set(result.all())


def _schema_cache_key(schema_name: Any, table_name: Any, table_ref: Any = None) -> str:
    ref = str(table_ref or "").strip()
    if ref:
        return ref
    schema = str(schema_name or "").strip()
    table = str(table_name or "").strip()
    return f"{schema}.{table}" if schema else table


def _connector_schema_key(table: ConnectorTableSchema) -> str:
    return _schema_cache_key(table.schema_name, table.table_name, table.table_ref)


def _normalize_primary_key(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    return [str(item) for item in value or [] if str(item).strip()]


def mark_datasource_schema_recognized(datasource: DataSource, *, table_count: int) -> None:
    """Keep datasource connection and ingestion states consistent after recognition."""
    # 时间口径（2026-10-15 拍板）：**库里统一 UTC 朴素值**（与模型 `created_at` 的
    # `utc_now` 同源），本地时间只在出口渲染。此前这里用 `datetime.now()`（本地）写
    # `updated_at`，和 `created_at` 在同一行差 8 小时（真机 ds 494/495 实测）。
    now = utc_now()
    datasource.status = "connected"
    config = dict(datasource.config or {})
    if (
        config.get("resource_purpose") == "structure_material"
        or config.get("schema_recognition_outcome") == "semantic_material_only"
    ):
        # A later successful business-table refresh supersedes a stale
        # material-only classification. Keep the material source reference so
        # its field/table evidence can still enrich the business schemas.
        config.update({
            "resource_purpose": "data_source",
            "catalog_visibility": "visible",
            "catalog_hidden_reason": None,
        })
        if config.get("structure_material_source_id"):
            config["structure_material_classification"] = "mixed"
        else:
            config.pop("structure_material_classification", None)
        config.pop("schema_recognition_outcome", None)
        config.pop("schema_recognition_acceptance_not_applicable", None)
    datasource.config = {
        **config,
        "ingestion_status": "schema_recognized",
        "recognized_table_count": int(table_count),
    }
    datasource.connected_at = datasource.connected_at or now
    datasource.updated_at = now


def is_schema_recognition_structure_incomplete(
    config: dict[str, Any],
    *,
    tables: Iterable[Any] | None = None,
) -> bool:
    """结构识别「布局/语义」是否未完成（不含行数据物化状态）。

    `schema_recognition_acceptance_passed` 会把「行数据 pending/failed」也算成 false
    （该标志 = 语义 ∧ 来源覆盖 ∧ 行持久化 ∧ 物理契约），导致结构其实已识别却误报
    「尚未完成全量结构识别」——项目 46 ds70 行物化失败/待对账，但语义字段已 138/138。
    这里只按 `schema_recognition_state` 的 layout/semantic 阶段判定；旧数据无该 state
    时退回旧标志（口径略粗）。
    """
    return is_datasource_schema_recognition_incomplete(config, tables=tables)


__all__ = [
    "is_platform_synthetic_field",
    "schema_semantic_field_counts",
    "is_datasource_schema_recognition_incomplete",
    "is_schema_recognition_structure_incomplete",
    "mark_datasource_schema_recognized",
    "persist_connector_table_schemas",
    "update_schema_recognition_state",
]


def update_schema_recognition_state(
    datasource: DataSource,
    *,
    layout_status: str,
    data_status: str,
    layout_fingerprint: str,
    fields_total: int,
    semantic_fields_complete: int,
    semantic_error: str | None = None,
    fields_with_display_name: int | None = None,
    fields_with_description: int | None = None,
) -> dict[str, Any]:
    """Persist the durable, independently retryable recognition stages.

    `semantic_fields_complete` 的口径是**中文业务名 + 业务说明都齐**
    （见 `schema_field_semantics.schema_field_semantics_breakdown`）。为了让
    "中文名齐、说明缺"不被读成"什么都没做"，可选地把两个维度分别落库
    （`display_name_fields_complete` / `description_fields_complete`）。
    """
    total = max(0, int(fields_total or 0))
    complete = min(total, max(0, int(semantic_fields_complete or 0)))
    missing = total - complete
    if not missing and not semantic_error:
        semantic_status = "complete"
    elif complete:
        semantic_status = "partial"
    else:
        semantic_status = "pending"
    state = {
        "contract": "schema_recognition_state/v1",
        "layout_status": str(layout_status),
        "data_status": str(data_status),
        "semantic_status": semantic_status,
        "layout_fingerprint": str(layout_fingerprint),
        "fields_total": total,
        "semantic_fields_complete": complete,
        "semantic_fields_missing": missing,
        # 口径自描述：避免下一个人以为"语义"只是中文名或只是说明
        "semantic_basis": "display_name+description",
        # 时间口径（2026-10-15 统一）：库里一律 UTC 朴素值，本地时间只在出口渲染
        "updated_at": utc_now().isoformat(),
    }
    if fields_with_display_name is not None:
        named = min(total, max(0, int(fields_with_display_name or 0)))
        state["display_name_fields_complete"] = named
        state["display_name_fields_missing"] = total - named
    if fields_with_description is not None:
        described = min(total, max(0, int(fields_with_description or 0)))
        state["description_fields_complete"] = described
        state["description_fields_missing"] = total - described
    if semantic_error:
        state["last_semantic_error"] = str(semantic_error)[:500]
    datasource.config = {
        **dict(datasource.config or {}),
        "schema_recognition_state": state,
    }
    return state


async def persist_connector_table_schemas(
    db: AsyncSession,
    *,
    datasource: DataSource,
    table_list: Iterable[ConnectorTableSchema],
    mark_connected: bool = True,
    allow_incomplete_semantics: bool = False,
) -> Tuple[List[TableSchema], Dict[str, int]]:
    """Persist connector schemas idempotently and clean historical duplicates.

    PostgreSQL unique indexes allow multiple NULL values, so the historical
    ``(data_source_id, schema_name, table_name)`` index cannot prevent duplicate
    rows for MySQL-style schemas where ``schema_name`` is empty. The stable
    cache identity is therefore the resolved ``table_ref``.
    """
    recognized_tables = list(table_list)
    if not allow_incomplete_semantics:
        require_complete_schema_field_semantics(recognized_tables)

    existing_result = await db.execute(
        select(TableSchema)
        .where(TableSchema.data_source_id == datasource.id)
        .order_by(TableSchema.id.asc())
    )
    existing_rows = list(existing_result.scalars().all())
    existing_map: Dict[str, TableSchema] = {}
    duplicate_rows: List[TableSchema] = []
    for row in existing_rows:
        key = _schema_cache_key(row.schema_name, row.table_name, row.table_ref)
        if key in existing_map:
            duplicate_rows.append(row)
        else:
            existing_map[key] = row

    deduped_fetched: Dict[str, ConnectorTableSchema] = {}
    for table in recognized_tables:
        key = _connector_schema_key(table)
        if key:
            deduped_fetched[key] = table

    schemas: List[TableSchema] = []
    new_tables = 0
    updated_tables = 0
    changed_tables = 0

    for duplicate in duplicate_rows:
        await db.delete(duplicate)

    for key, table in deduped_fetched.items():
        table_ref = table.table_ref or _schema_cache_key(table.schema_name, table.table_name)
        existing = existing_map.pop(key, None)
        # 平台行键保留列（P0-2，2026-10-10）：文件/托管源的行身份要能被本体身份规则引用，
        # 否则「无主键表」没有确定性身份、只能退化成不同步的纯语义对象。
        # 只在本地结构化源上补；在线关系型没有持久行、也没有 row_key。
        columns_for_persist = (
            with_row_key_column(table.columns)
            if _is_local_structured_datasource(datasource)
            else table.columns
        )
        if existing:
            # 源侧事实合并（2026-11-01）：`source_object_kind` / `physical_id` 这类只由在线库
            # 连接器写的键，**这次识别拿不到时不能把旧值冲掉**。此前用
            # `dict(table.semantic_metadata)` 整块覆盖，于是一次不带该键的刷新（旧连接器、
            # 文件型来源、结构识别未完成）就把"这是视图"抹成了未知。
            merged_semantic_metadata = {
                **(existing.semantic_metadata or {}),
                **(table.semantic_metadata or {}),
            }
            before = (
                existing.schema_name,
                existing.table_name,
                existing.table_ref,
                existing.table_comment,
                existing.columns or [],
                existing.primary_key or [],
                existing.foreign_keys or [],
                existing.indexes or [],
                existing.semantic_metadata or {},
                existing.row_count,
            )
            after = (
                table.schema_name,
                table.table_name,
                table_ref,
                table.comment,
                columns_for_persist or [],
                _normalize_primary_key(table.primary_key),
                table.foreign_keys or [],
                table.indexes or [],
                merged_semantic_metadata,
                table.row_count,
            )
            if before != after:
                changed_tables += 1
            existing.schema_name = table.schema_name
            existing.table_name = table.table_name
            existing.table_ref = table_ref
            existing.table_comment = table.comment
            existing.columns = columns_for_persist
            # 身份键口径（2026-11-01）：用户确认的业务键**优先于**连接器声明主键。
            # 文件型源刷新返回空主键时，直接覆盖会把人工确认的业务键冲掉
            # （conv_6115f5f237e6 的 8 张表就是这样"配置了又消失"）。
            # merge 内部还会把确认字段写成列级 business_key 标记，供直映射/质量评估读取。
            from services.table_identity import merge_identity_on_schema_refresh

            merge_identity_on_schema_refresh(
                existing,
                incoming_primary_key=table.primary_key or [],
                config=datasource.config if isinstance(datasource.config, dict) else {},
            )
            existing.foreign_keys = table.foreign_keys
            existing.indexes = table.indexes
            existing.semantic_metadata = merged_semantic_metadata
            existing.row_count = table.row_count
            existing.updated_at = utc_now()
            schemas.append(existing)
            updated_tables += 1
        else:
            schema = TableSchema(
                data_source_id=datasource.id,
                schema_name=table.schema_name,
                table_name=table.table_name,
                table_ref=table_ref,
                table_comment=table.comment,
                columns=columns_for_persist,
                primary_key=_normalize_primary_key(table.primary_key),
                foreign_keys=table.foreign_keys,
                indexes=table.indexes,
                semantic_metadata=dict(table.semantic_metadata or {}),
                row_count=table.row_count,
            )
            db.add(schema)
            schemas.append(schema)
            new_tables += 1

    for stale in existing_map.values():
        await db.delete(stale)

    if mark_connected:
        mark_datasource_schema_recognized(datasource, table_count=len(deduped_fetched))

    return schemas, {
        "new_tables": new_tables,
        "updated_tables": updated_tables,
        "changed_tables": changed_tables,
        "removed_tables": len(existing_map) + len(duplicate_rows),
        "table_count": len(deduped_fetched),
    }

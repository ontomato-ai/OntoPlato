# -*- coding: utf-8 -*-
"""SQL dump 确定性导入：单遍流式写结构 + 行。

给 Harness 的 ``import_sql_dump`` 工具用。设计取舍：

- **单遍**：DDL 与数据行在同一次文件遍历里处理（老链路对同一文件扫 3 遍）；
- **流式落库**：每 ``batch_size`` 行插一批，内存与批大小同阶，不随文件行数增长；
- **不静默丢数据**：无列定义的表、不支持的构造（COPY / INSERT…SELECT / CTAS）
  全部进 ``issues`` 返回给 Agent，由它决定补声明还是让用户重导。
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import delete as sa_delete
from sqlalchemy import func, insert as sa_insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from app.models import DataSource, DatasourceRow, TableSchema
from services.source_type_profile_refresh import invalidate_local_source_type_profiles
from services.connectors.base import TableSchema as ConnectorTableSchema
from services.data_access_schema_cache import (
    mark_datasource_schema_recognized,
    persist_connector_table_schemas,
    update_schema_recognition_state,
)
from services.datasource_types import FILE_SOURCE_TYPES
from services.managed_file_data_service import build_row_key, canonical_row_hash
from services.sql_dump import SqlDumpScan, SqlTable, iter_scan_events

logger = get_logger(__name__)


def _coerce_row(row: List[Any], columns: List[str]) -> Dict[str, Any]:
    """把位置值列表对齐成 ``{列名: 值}``（缺列补 None，多列截断）。"""
    width = len(columns)
    values = list(row or [])[:width]
    if len(values) < width:
        values.extend([None] * (width - len(values)))
    return {name: value for name, value in zip(columns, values)}


def build_connector_schemas(
    scan: SqlDumpScan,
    *,
    primary_keys: Optional[Dict[str, List[str]]] = None,
) -> List[ConnectorTableSchema]:
    """把扫描结果转成连接器表结构（含表级主键/唯一键/外键与中文注释）。"""
    overrides = {
        str(name).strip(): [str(col).strip() for col in (cols or []) if str(col).strip()]
        for name, cols in (primary_keys or {}).items()
    }
    schemas: List[ConnectorTableSchema] = []
    for table in scan.tables:
        declared = overrides.get(table.name, table.primary_key)
        columns = []
        for column in table.columns:
            columns.append({
                "name": column.name,
                "type": column.type or "varchar",
                "data_type": column.type or "varchar",
                "comment": column.comment,
                "display_name": column.comment,
                "semantic_description": column.comment,
                "nullable": bool(column.nullable),
                "primary_key": column.name in declared,
                "auto_increment": bool(column.auto_increment),
            })
        schemas.append(
            ConnectorTableSchema(
                table_name=table.name,
                schema_name=None,
                table_ref=table.name,
                comment=table.comment,
                columns=columns,
                primary_key=declared or None,
                foreign_keys=list(table.foreign_keys or []),
                row_count=int(table.row_count),
                indexes=[],
            )
        )
    return schemas


async def import_sql_dump(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    file_path: str,
    primary_keys: Optional[Dict[str, List[str]]] = None,
    batch_size: int = 500,
    dry_run: bool = False,
    object_key: Optional[str] = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> Dict[str, Any]:
    """把 SQL dump 导入到已登记的文件型数据源（结构 + 行）。

    ``on_progress(statement_count, table_count)``：导入同样要全量扫一遍（GB 级是分钟级
    作业），把扫描进展透传给调用方用于进度回报。
    """
    datasource = (
        await db.execute(
            select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )
    ).scalar_one_or_none()
    if datasource is None:
        return {"success": False, "error": f"数据源不存在或不属于当前项目：{datasource_id}"}
    if str(datasource.type or "").lower() not in {str(item).lower() for item in FILE_SOURCE_TYPES}:
        return {"success": False, "error": "import_sql_dump 仅支持文件型数据源"}

    existing = int(
        await db.scalar(
            select(func.count(DatasourceRow.id)).where(
                DatasourceRow.datasource_id == int(datasource_id),
                DatasourceRow.row_state != "deleted",
            )
        )
        or 0
    )
    if existing and not dry_run:
        return {
            "success": False,
            "error_code": "managed_rows_exist",
            "error": (
                f"该数据源已有 {existing} 行托管数据。请先通过「重导入对账」确认冲突，"
                "或删除该数据源后重新上传再导入。"
            ),
        }

    batch_size = max(1, int(batch_size or 500))
    tables: Dict[str, SqlTable] = {}
    issues: List[Dict[str, Any]] = []
    unsupported: List[Dict[str, Any]] = []
    row_counts: Dict[str, int] = {}
    key_occurrences: Dict[str, Dict[str, int]] = {}
    inserted = 0
    skipped_rows = 0

    if dry_run:
        scan: Optional[SqlDumpScan] = None
        for event in iter_scan_events(
            file_path, sample_rows=0, parse_rows=False, on_progress=on_progress
        ):
            if event[0] == "done":
                scan = event[1]
        assert scan is not None
        schemas = build_connector_schemas(scan, primary_keys=primary_keys)
        return {
            "success": True,
            "dry_run": True,
            "datasource_id": int(datasource_id),
            "table_count": len(scan.tables),
            "total_rows": scan.total_rows,
            "tables": [
                {
                    "table_name": schema.table_name,
                    "column_count": len(schema.columns or []),
                    "primary_key": list(schema.primary_key or []),
                    "row_count": int(schema.row_count or 0),
                }
                for schema in schemas
            ],
            "unsupported_constructs": scan.unsupported_constructs,
        }

    pending: List[Dict[str, Any]] = []

    async def flush() -> None:
        nonlocal pending, inserted
        if not pending:
            return
        await db.execute(sa_insert(DatasourceRow), pending)
        inserted += len(pending)
        pending = []

    scan = None
    for event in iter_scan_events(
        file_path, batch_size=batch_size, parse_rows=True, on_progress=on_progress
    ):
        kind = event[0]
        if kind == "table":
            table = event[1]
            if table.name in tables:
                # 同一个表多条 CREATE（极少见）：合并列定义
                merged = {column.name for column in tables[table.name].columns}
                for column in table.columns:
                    if column.name not in merged:
                        tables[table.name].columns.append(column)
            else:
                tables[table.name] = table
            continue
        if kind == "unsupported":
            unsupported.append(event[1])
            continue
        if kind == "done":
            scan = event[1]
            continue
        if kind == "rows":
            table_name, rows = event[1], event[2]
            table = tables.get(table_name)
            columns = table.column_names() if table is not None else []
            if not columns:
                skipped_rows += len(rows)
                issues.append({
                    "code": "table_has_no_columns",
                    "table": table_name,
                    "row_count": len(rows),
                    "message": (
                        f"表「{table_name}」没有解析出列定义（CREATE TABLE 可能缺失或写法不支持），"
                        "这些行未导入。请让用户提供含 CREATE TABLE 的完整 dump。"
                    ),
                })
                continue
            declared = {
                str(name).strip(): [str(col).strip() for col in (cols or []) if str(col).strip()]
                for name, cols in (primary_keys or {}).items()
            }
            key_fields = declared.get(table_name, list(table.primary_key or []))
            seen = key_occurrences.setdefault(table_name, {})
            for row in rows:
                row_data = _coerce_row(row, columns)
                index = int(row_counts.get(table_name) or 0)
                source_row_ref = {
                    "contract": "source_row_ref/v1",
                    "source_kind": "sql_dump_import",
                    "table_ref": table_name,
                    "row_index": index,
                    "row_number": index + 1,
                    "physical_key": f"{table_name}:row:{index + 1}",
                }
                base_key = build_row_key(
                    row_data, key_fields=key_fields, source_row_ref=source_row_ref
                )
                occurrence = int(seen.get(base_key) or 0)
                seen[base_key] = occurrence + 1
                row_key = base_key if occurrence == 0 else f"{base_key}:duplicate:{occurrence}"
                row_counts[table_name] = index + 1
                pending.append({
                    "datasource_id": int(datasource_id),
                    "table_name": table_name,
                    "row_key": row_key,
                    "row_index": index,
                    "row_data": row_data,
                    "row_hash": canonical_row_hash(row_data),
                    "row_version": 1,
                    "row_state": "active",
                    "source_row_ref": source_row_ref,
                })
                if len(pending) >= batch_size:
                    await flush()
    await flush()
    assert scan is not None
    unsupported.extend(scan.unsupported_constructs)

    schemas = build_connector_schemas(scan, primary_keys=primary_keys)
    await persist_connector_table_schemas(
        db,
        datasource=datasource,
        table_list=schemas,
        allow_incomplete_semantics=True,
    )

    table_names = [schema.table_name for schema in schemas]
    config = dict(datasource.config or {})
    config["sheet_names"] = table_names
    if object_key:
        # 让预览 / 重导入能顺着数据源找到解析用的工作区文件（与模板导入同一约定）。
        config["file_path"] = str(object_key)
        config["object_key"] = str(object_key)
    datasource.config = config
    mark_datasource_schema_recognized(datasource, table_count=len(table_names))
    # 语义维度统一用同一份口径（中文业务名 / 业务说明分开计数），与其它写入路径一致
    from services.schema_field_semantics import schema_field_semantics_breakdown

    fields_breakdown = schema_field_semantics_breakdown(schemas)
    update_schema_recognition_state(
        datasource,
        layout_status="complete",
        data_status="complete",
        layout_fingerprint="",
        fields_total=fields_breakdown["business_fields"],
        semantic_fields_complete=fields_breakdown["with_both"],
        fields_with_display_name=fields_breakdown["with_display_name"],
        fields_with_description=fields_breakdown["with_description"],
    )
    processing = dict((datasource.config or {}).get("excel_processing") or {})
    processing.update({
        "stage": "completed",
        "rows_ready": True,
        "completion_pending": False,
        "processed_rows": inserted,
        "total_rows": inserted,
        "current_table": None,
        "error": None,
    })
    datasource.config = {**dict(datasource.config or {}), "excel_processing": processing}
    await invalidate_local_source_type_profiles(db, datasource_id=datasource_id, table_names=[schema.table_name for schema in schemas])
    await db.flush()

    logger.info(
        "sql dump imported datasource=%s tables=%s rows=%s unsupported=%s",
        datasource_id,
        len(schemas),
        inserted,
        len(unsupported),
    )
    return {
        "success": True,
        "dry_run": False,
        "datasource_id": int(datasource_id),
        "table_count": len(schemas),
        "imported_rows": inserted,
        "skipped_rows": skipped_rows,
        "tables": [
            {
                "table_name": schema.table_name,
                "column_count": len(schema.columns or []),
                "primary_key": list(schema.primary_key or []),
                "row_count": int(row_counts.get(schema.table_name) or 0),
                "comment": schema.comment or "",
            }
            for schema in schemas
        ],
        "issues": issues,
        "unsupported_constructs": unsupported,
    }


async def clear_sql_dump_rows(
    db: AsyncSession, *, project_id: int, datasource_id: int
) -> int:
    """清空某数据源已导入的行（供重试/返工；结构保留）。"""
    datasource = (
        await db.execute(
            select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )
    ).scalar_one_or_none()
    if datasource is None:
        return 0
    result = await db.execute(
        sa_delete(DatasourceRow).where(DatasourceRow.datasource_id == int(datasource_id))
    )
    removed = int(result.rowcount or 0)
    if removed:
        table_names = (await db.scalars(select(TableSchema.table_name).where(TableSchema.data_source_id == int(datasource_id)))).all()
        await invalidate_local_source_type_profiles(db, datasource_id=datasource_id, table_names=table_names)
    return removed

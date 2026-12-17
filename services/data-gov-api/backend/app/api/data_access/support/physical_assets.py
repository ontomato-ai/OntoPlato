"""数据接入物理资产与快照辅助函数。"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, PhysicalAsset, SchemaSnapshot, TableSchema


async def _upsert_physical_asset(
    db: AsyncSession,
    *,
    datasource_id: int,
    asset_type: str,
    asset_path: str,
    parent_asset_id: Optional[int] = None,
    display_name: Optional[str] = None,
    native_name: Optional[str] = None,
    schema_name: Optional[str] = None,
    table_name: Optional[str] = None,
    sheet_name: Optional[str] = None,
    file_path: Optional[str] = None,
    ordinal: Optional[int] = None,
    raw_metadata: Optional[Dict[str, Any]] = None,
) -> PhysicalAsset:
    """按路径创建或更新物理对象。"""
    result = await db.execute(
        select(PhysicalAsset).where(
            PhysicalAsset.data_source_id == datasource_id,
            PhysicalAsset.asset_path == asset_path,
        )
    )
    asset = result.scalar_one_or_none()
    if asset is None:
        asset = PhysicalAsset(
            data_source_id=datasource_id,
            asset_type=asset_type,
            asset_path=asset_path,
        )
        db.add(asset)
    asset.parent_asset_id = parent_asset_id
    asset.display_name = display_name
    asset.native_name = native_name
    asset.schema_name = schema_name
    asset.table_name = table_name
    asset.sheet_name = sheet_name
    asset.file_path = file_path
    asset.ordinal = ordinal
    asset.raw_metadata = raw_metadata or {}
    asset.last_seen_at = datetime.now()
    asset.is_active = True
    await db.flush()
    return asset


async def _persist_schema_snapshot_row(
    db: AsyncSession,
    *,
    datasource_id: int,
    snapshot_type: str,
    snapshot_version: str,
    source_run_id: Optional[str],
    summary: Optional[Dict[str, Any]],
    content: Dict[str, Any],
    generated_by: Optional[int],
) -> SchemaSnapshot:
    """写入结构快照归档。"""
    snapshot = SchemaSnapshot(
        data_source_id=datasource_id,
        snapshot_type=snapshot_type,
        snapshot_version=snapshot_version,
        source_run_id=source_run_id,
        summary=summary or {},
        content=content,
        generated_by=generated_by,
        generated_at=datetime.now(),
    )
    db.add(snapshot)
    await db.flush()
    return snapshot


async def _sync_file_physical_assets(
    db: AsyncSession,
    *,
    datasource: DataSource,
    analysis_result: Dict[str, Any],
) -> Dict[str, int]:
    """同步文件类数据源的 file/sheet 物理对象。"""
    config = datasource.config or {}
    file_path = config.get("file_path") or ""
    root_asset = await _upsert_physical_asset(
        db,
        datasource_id=datasource.id,
        asset_type="file",
        asset_path=file_path or f"datasource:{datasource.id}:file",
        display_name=datasource.name,
        native_name=file_path.split("/")[-1] if file_path else datasource.name,
        file_path=file_path or None,
        raw_metadata={
            "datasource_type": datasource.type,
            "sheet_names": analysis_result.get("sheet_names") or [],
        },
    )
    sheet_names = analysis_result.get("sheet_names") or []
    asset_map: Dict[str, int] = {}
    for index, sheet_name in enumerate(sheet_names):
        asset = await _upsert_physical_asset(
            db,
            datasource_id=datasource.id,
            parent_asset_id=root_asset.id,
            asset_type="file_sheet",
            asset_path=f"{root_asset.asset_path}#sheet:{sheet_name}",
            display_name=sheet_name,
            native_name=sheet_name,
            sheet_name=sheet_name,
            file_path=file_path or None,
            ordinal=index,
            raw_metadata={"sheet_name": sheet_name, "sheet_index": index},
        )
        asset_map[sheet_name] = asset.id
    return asset_map


async def _sync_relational_physical_assets(
    db: AsyncSession,
    *,
    datasource: DataSource,
    schema_rows: List[TableSchema],
) -> Dict[str, int]:
    """同步关系型数据源的 table/view 物理对象。"""
    asset_map: Dict[str, int] = {}
    for index, row in enumerate(schema_rows):
        asset = await _upsert_physical_asset(
            db,
            datasource_id=datasource.id,
            asset_type="table",
            asset_path=f"{datasource.type}://{datasource.id}/{row.table_ref or row.table_name}",
            display_name=row.table_comment or row.table_name,
            native_name=row.table_name,
            schema_name=row.schema_name,
            table_name=row.table_name,
            ordinal=index,
            raw_metadata={
                "table_ref": row.table_ref,
                "table_comment": row.table_comment,
                "row_count": row.row_count,
                "column_count": len(row.columns or []),
                "foreign_key_count": len(row.foreign_keys or []),
            },
        )
        asset_map[row.table_ref or row.table_name] = asset.id
    return asset_map

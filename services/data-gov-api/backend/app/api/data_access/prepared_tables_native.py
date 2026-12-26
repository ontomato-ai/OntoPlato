"""Thin native bridge to the existing prepared-table streaming importer."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas_base import BaseResponse
from services.file_storage import file_storage
from services.prepared_table_import import import_prepared_table

from .helpers import verify_project_access

router = APIRouter()
_ALLOWED_SUFFIXES = {".parquet", ".csv", ".tsv", ".xlsx"}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _text(item: dict[str, Any], key: str, *, required: bool = False) -> str | None:
    value = item.get(key)
    if value is None:
        if required:
            raise ValueError(f"缺少 {key}")
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} 必须是非空字符串")
    return value.strip()


def _column_metadata(raw: Any) -> dict[str, dict[str, str]]:
    """Keep business annotations accepted by the legacy importer.

    Agents often include ``data_type``/``type`` hints copied from their parser.
    Column types must come from the normalized Parquet/CSV file itself, so such
    extra annotations are ignored instead of rejecting every table in a batch.
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("column_metadata 必须是对象")
    cleaned: dict[str, dict[str, str]] = {}
    for name, labels in raw.items():
        if not isinstance(name, str) or not isinstance(labels, dict):
            raise ValueError("column_metadata 每列必须是对象")
        entry: dict[str, str] = {}
        for key in ("display_name", "description"):
            value = labels.get(key)
            if value is not None:
                if not isinstance(value, str):
                    raise ValueError(f"column_metadata.{name}.{key} 必须是字符串")
                entry[key] = value
        cleaned[name] = entry
    return cleaned


@router.post("/prepared-tables/import", response_model=BaseResponse)
async def import_prepared_tables_native(
    project_id: int = Query(..., gt=0),
    payload: dict[str, Any] = Body(default={}),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Import Agent-normalized tables through streaming prepared-table readers.

    Reuses ``import_prepared_table`` for schema inference, batched row writes,
    count reconciliation, source provenance and idempotent receipts. The JSON
    body only carries manifest metadata; rows remain in the uploaded Parquet/
    CSV/TSV/XLSX files.
    """
    await verify_project_access(project_id, current_user, db)
    tables = payload.get("tables") if isinstance(payload, dict) else None
    if not isinstance(tables, list) or not tables:
        raise HTTPException(status_code=422, detail="tables 至少需要一张表")
    if len(tables) > 200:
        raise HTTPException(status_code=422, detail="单次最多导入 200 张表，请拆分后重试")
    receipts: list[dict[str, Any]] = []
    user_id = int(current_user.id)
    for position, raw in enumerate(tables, 1):
        table_name = str(raw.get("table_name") or f"#{position}") if isinstance(raw, dict) else f"#{position}"
        try:
            if not isinstance(raw, dict):
                raise ValueError("tables 每项必须是对象")
            table_name = _text(raw, "table_name", required=True) or table_name
            storage_path = _text(raw, "storage_path", required=True) or ""
            try:
                path = Path(file_storage.resolve_file_path(storage_path))
            except Exception as exc:
                raise ValueError("整理后的表文件不在项目文件存储中") from exc
            if not path.is_file():
                raise ValueError("整理后的表文件不存在")
            if path.suffix.lower() not in _ALLOWED_SUFFIXES:
                raise ValueError(f"不支持的表文件格式 {path.suffix!r}，请使用 Parquet/CSV/TSV/XLSX")
            expected_rows = raw.get("expected_rows")
            if expected_rows is not None:
                if isinstance(expected_rows, bool) or not isinstance(expected_rows, int) or expected_rows < 0:
                    raise ValueError("expected_rows 必须是非负整数")
            datasource_id = raw.get("datasource_id")
            if datasource_id is not None and (isinstance(datasource_id, bool) or not isinstance(datasource_id, int) or datasource_id <= 0):
                raise ValueError("datasource_id 必须是正整数")
            metadata = raw.get("column_metadata")
            if metadata is not None and not isinstance(metadata, dict):
                raise ValueError("column_metadata 必须是对象")
            source_paths_raw = raw.get("source_paths")
            if source_paths_raw is not None and (
                not isinstance(source_paths_raw, list)
                or any(not isinstance(value, str) or not value.strip() for value in source_paths_raw)
            ):
                raise ValueError("source_paths 必须是非空字符串数组")
            source_paths = [value.strip() for value in source_paths_raw] if source_paths_raw else [storage_path]
            receipt = await import_prepared_table(
                db,
                project_id=project_id,
                user_id=user_id,
                conversation_id=f"native-prepared-{user_id}",
                table_name=table_name,
                datasource_name=_text(raw, "datasource_name") or table_name,
                file_path=path,
                workspace_path=storage_path,
                source_paths=source_paths,
                datasource_id=datasource_id,
                sheet_name=_text(raw, "sheet_name"),
                expected_rows=expected_rows,
                column_metadata=_column_metadata(metadata),
                source_fingerprint=_sha256_file(path),
                source_group=_text(raw, "source_group"),
                table_comment=_text(raw, "table_comment"),
            )
            receipts.append(receipt)
        except Exception as exc:  # keep successful tables and report per-table failures
            await db.rollback()
            receipts.append({"success": False, "table_name": table_name, "error": str(exc)[:1000]})
    completed = [receipt for receipt in receipts if receipt.get("success")]
    failed = [receipt["table_name"] for receipt in receipts if not receipt.get("success")]
    verified_rows = sum(int(receipt.get("row_count") or 0) for receipt in completed)
    datasource_ids = sorted({int(receipt["datasource_id"]) for receipt in completed if receipt.get("datasource_id")})
    return BaseResponse.ok(
        message=(f"已导入 {len(completed)}/{len(receipts)} 张表，核对 {verified_rows:,} 行" if not failed
                 else f"部分导入：成功 {len(completed)}/{len(receipts)} 张表，失败 {len(failed)} 张，详见 receipts"),
        data={
            "success": not failed,
            "receipts": receipts,
            "failed_tables": failed,
            "verified_rows": verified_rows,
            "datasource_ids": datasource_ids,
        },
    )

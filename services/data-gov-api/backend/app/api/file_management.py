"""统一文件管理 API"""
import re
from typing import Any, Optional
from urllib.parse import quote
from fastapi import APIRouter, Depends, UploadFile as FastAPIUploadFile, File as FastAPIFile, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.deps import get_current_user
from app.models import User, File
from app.exceptions import NotFoundException, ForbiddenException
from app.schemas_base import BaseResponse
from services.file_service import file_service
from services.ooxml_preview_compat import normalize_ooxml_for_preview
import io

router = APIRouter(prefix="/files", tags=["统一文件管理"])
_FILE_ID_PATTERN = re.compile(r"file_[0-9A-Za-z]{8,64}(?=[^0-9A-Za-z]|$)")


def _extract_file_ids_from_value(value: Any) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, str):
        return set(_FILE_ID_PATTERN.findall(value))
    if isinstance(value, dict):
        file_ids: set[str] = set()
        direct_file_id = value.get("file_id")
        if isinstance(direct_file_id, str):
            file_ids.update(_extract_file_ids_from_value(direct_file_id))
        for key in (
            "file",
            "files",
            "file_path",
            "object_key",
            "source_uri",
            "original_filename",
            "file_name",
            "path",
        ):
            file_ids.update(_extract_file_ids_from_value(value.get(key)))
        return file_ids
    if isinstance(value, list):
        file_ids: set[str] = set()
        for item in value:
            file_ids.update(_extract_file_ids_from_value(item))
        return file_ids
    return set()


def _knowledge_source_file_ids(source: Any) -> set[str]:
    metadata = source.metadata_json or {}
    file_ids = _extract_file_ids_from_value(source.source_uri)
    file_ids.update(_extract_file_ids_from_value(metadata))
    return file_ids


async def _load_historical_knowledge_material_sources(
    db: AsyncSession,
    *,
    project_id: int,
    file_ids: set[str],
) -> dict[str, Any]:
    if not file_ids:
        return {}

    from app.models.knowledge_v2 import KnowledgeSource

    result = await db.execute(
        select(KnowledgeSource).where(
            KnowledgeSource.project_id == project_id,
            KnowledgeSource.source_kind == "document",
        ).order_by(KnowledgeSource.id.asc())
    )
    source_by_file_id: dict[str, Any] = {}
    for source in result.scalars().all():
        for file_id in _knowledge_source_file_ids(source).intersection(file_ids):
            source_by_file_id.setdefault(file_id, source)
    return source_by_file_id


def _serialize_file_record(file_record: File, knowledge_source_by_file_id: dict[str, Any]) -> dict[str, Any]:
    extra_data = dict(file_record.extra_data or {})
    historical_source = knowledge_source_by_file_id.get(file_record.file_id)
    if historical_source is not None:
        extra_data["knowledge_material"] = True
        extra_data.setdefault("knowledge_material_source", "knowledge_source")
        extra_data.setdefault("knowledge_source_id", historical_source.id)
        extra_data.setdefault("knowledge_source_name", historical_source.source_name)

    return {
        "file_id": file_record.file_id,
        "file_name": file_record.file_name,
        "file_path": file_record.file_path,
        "file_type": file_record.file_type,
        "file_size": file_record.file_size,
        "module": file_record.module,
        "entity_type": file_record.entity_type,
        "entity_id": file_record.entity_id,
        "uploaded_at": file_record.uploaded_at,
        "uploader_id": file_record.uploader_id,
        "metadata": extra_data,
        "extra_data": extra_data,
        "knowledge_material": bool(extra_data.get("knowledge_material")),
    }


@router.post("/upload")
async def upload_file(
    project_id: int = Query(..., description="项目 ID"),
    module: str = Query(..., description="所属模块"),
    entity_type: Optional[str] = Query(None, description="关联实体类型"),
    entity_id: Optional[str] = Query(None, description="关联实体 ID"),
    file: FastAPIUploadFile = FastAPIFile(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    统一文件上传接口
    
    所有文件上传都应使用此接口，而不是各模块自己的上传接口。
    """
    file_record = await file_service.upload(
        file=file,
        project_id=project_id,
        module=module,
        entity_type=entity_type,
        entity_id=entity_id,
        current_user=current_user,
        db=db,
        metadata={"original_filename": file.filename, "content_type": file.content_type},
    )
    from services.file_intake_service import build_intake_plan, store_plan

    entry = "knowledge_asset" if module in {"knowledge_extraction", "knowledge", "support"} else (
        "data_source" if module == "data_access" else "generic"
    )
    intake_plan = build_intake_plan(
        file_id=file_record.file_id,
        file_name=file_record.file_name,
        file_type=file_record.file_type or "",
        size_bytes=int(file_record.file_size or 0),
        entry=entry,
        project_id=project_id,
    )
    store_plan(file_record, intake_plan)
    await db.commit()

    return BaseResponse.ok(
        message="文件上传成功",
        data={
            "file_id": file_record.file_id,
            "file_name": file_record.file_name,
            "file_path": file_record.file_path,
            "file_type": file_record.file_type,
            "file_size": file_record.file_size,
            "module": file_record.module,
            "entity_type": file_record.entity_type,
            "uploaded_at": file_record.uploaded_at,
            "intake_plan": intake_plan,
        },
    )


@router.get("")
async def list_files(
    project_id: int = Query(..., description="项目 ID"),
    module: Optional[str] = Query(None, description="模块过滤"),
    entity_type: Optional[str] = Query(None, description="实体类型过滤"),
    entity_id: Optional[str] = Query(None, description="实体 ID 过滤"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    列出文件
    
    支持按模块、实体类型、实体 ID 过滤
    """
    files = await file_service.list_files(
        project_id=project_id,
        module=module,
        entity_type=entity_type,
        entity_id=entity_id,
        current_user=current_user,
        db=db,
    )
    knowledge_source_by_file_id = await _load_historical_knowledge_material_sources(
        db,
        project_id=project_id,
        file_ids={f.file_id for f in files if f.file_id},
    )
    
    return BaseResponse.ok(
        message="文件列表已查询",
        data={
            "files": [_serialize_file_record(f, knowledge_source_by_file_id) for f in files],
            "total": len(files),
        },
    )


@router.get("/{file_id}")
async def get_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    获取文件详情
    """
    file_record = await file_service.get_file(
        file_id=file_id,
        current_user=current_user,
        db=db,
    )
    
    return BaseResponse.ok(
        message="文件详情已查询",
        data={
            "file_id": file_record.file_id,
            "file_name": file_record.file_name,
            "file_path": file_record.file_path,
            "file_type": file_record.file_type,
            "file_size": file_record.file_size,
            "checksum": file_record.checksum,
            "module": file_record.module,
            "entity_type": file_record.entity_type,
            "entity_id": file_record.entity_id,
            "uploaded_at": file_record.uploaded_at,
            "uploader_id": file_record.uploader_id,
            "metadata": file_record.extra_data,
        },
    )


@router.get("/{file_id}/download")
async def download_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    下载文件
    
    返回文件二进制流
    """
    file_stream = await file_service.download(
        file_id=file_id,
        current_user=current_user,
        db=db,
    )
    
    # 获取文件记录以确定 MIME 类型
    file_record = await file_service.get_file(file_id, current_user, db)
    
    return Response(
        content=file_stream.getvalue(),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(str(file_record.file_name))}",
        },
    )


@router.get("/{file_id}/preview")
async def preview_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    预览文件（内联字节，供前端的受控预览器读取）

    与 download 的差别：
    1. `Content-Disposition: inline`，前端 fetch 成 Blob 后交给按格式分派的预览器；
    2. 工作簿预**览专用归一化**：部分写入器会产出「OOXML 合法但 exceljs 解析不了」的 xlsx
       （元素名带命名空间前缀、关系 Target 用包绝对路径），这里改成预览器能读的形态；
       **下载始终返回原始字节**，用户拿到的文件不受影响。
    """
    file_stream = await file_service.download(
        file_id=file_id,
        current_user=current_user,
        db=db,
    )
    file_record = await file_service.get_file(file_id, current_user, db)
    original = file_stream.getvalue()
    normalized = normalize_ooxml_for_preview(original, str(file_record.file_name or ""))
    return Response(
        content=normalized if normalized is not None else original,
        media_type=str(file_record.file_type or "application/octet-stream"),
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(str(file_record.file_name))}",
            # 返回的字节可能被归一化过，禁止浏览器按内容嗅探类型
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/{file_id}/preview-table")
async def preview_file_table(
    file_id: str,
    limit: int = Query(default=200, ge=1, le=1000),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """把表格文件解析成行列给前端直接渲染。

    前端不引第三方表格解析器：它们对 OOXML 的分支判断不稳，遇到不同写入器产出的
    xlsx 会走到错误的解析器（表现为与文件内容无关的报错）。这里用 openpyxl/xlrd
    统一转成 JSON 行，前端只负责画表格。
    """
    file_stream = await file_service.download(file_id=file_id, current_user=current_user, db=db)
    file_record = await file_service.get_file(file_id, current_user, db)
    name = str(file_record.file_name or "")
    suffix = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    raw = file_stream.getvalue()
    sheets: list[dict] = []
    if suffix in {"xlsx", "xlsm", "xltx", "xltm"}:
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        for sheet in workbook.worksheets:
            rows: list[list[str]] = []
            for index, row in enumerate(sheet.iter_rows(values_only=True)):
                if index >= limit:
                    break
                rows.append(["" if value is None else str(value)[:500] for value in row][:100])
            sheets.append({"name": sheet.title, "rows": rows})
            if len(sheets) >= 10:
                break
        workbook.close()
    elif suffix == "xls":
        import xlrd

        book = xlrd.open_workbook(file_contents=raw)
        for sheet in book.sheets()[:10]:
            rows = []
            for index in range(min(sheet.nrows, limit)):
                rows.append([str(sheet.cell_value(index, col))[:500] for col in range(min(sheet.ncols, 100))])
            sheets.append({"name": sheet.name, "rows": rows})
    elif suffix in {"csv", "tsv"}:
        import csv
        import codecs

        text = raw.decode("utf-8-sig", errors="replace")
        dialect = csv.excel_tab if suffix == "tsv" else csv.excel
        rows = []
        for index, row in enumerate(csv.reader(io.StringIO(text), dialect=dialect)):
            if index >= limit:
                break
            rows.append([cell[:500] for cell in row][:100])
        sheets.append({"name": name or "Sheet1", "rows": rows})
    else:
        raise NotFoundException("该文件不是表格，无法按表格预览")

    return BaseResponse.ok(data={"file_id": file_id, "file_name": name, "sheets": sheets})


@router.delete("/{file_id}")
async def delete_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    删除文件
    
    软删除：标记 is_active=False，同时删除物理文件
    """
    deleted = await file_service.delete(
        file_id=file_id,
        current_user=current_user,
        db=db,
    )
    
    if deleted:
        return BaseResponse.ok(message="文件已删除")
    else:
        return BaseResponse.error(message="文件删除失败")

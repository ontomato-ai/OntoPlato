"""我的文件 API — 跨项目文件管理"""
import csv
import io
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import select, func, and_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import User, File
from app.exceptions import NotFoundException, ForbiddenException
from app.schemas_base import BaseResponse
from services.file_storage import file_storage

router = APIRouter(prefix="/my-files", tags=["我的文件"])

# 工作区显式登记的输出属于 AI 产物；其余 File 记录均来自用户或项目接入流程。
_AI_GENERATED_MODULES = ("workspace_script", "workspace_output")


def _file_source(module: Optional[str]) -> str:
    return "ai_generated" if module in _AI_GENERATED_MODULES else "uploaded"


def _get_sort_clause(sort: str):
    """根据排序参数返回 SQLAlchemy order_by 子句"""
    sort_map = {
        "created_at_desc": File.created_at.desc(),
        "created_at_asc": File.created_at.asc(),
        "file_size_desc": File.file_size.desc(),
        "file_size_asc": File.file_size.asc(),
        "file_name_asc": File.file_name.asc(),
        "file_name_desc": File.file_name.desc(),
    }
    return sort_map.get(sort, File.created_at.desc())


@router.get("")
async def list_my_files(
    source: str = Query("all", description="来源筛选: all/uploaded/ai_generated"),
    project_id: Optional[int] = Query(None, description="项目 ID 过滤"),
    file_type: Optional[str] = Query(None, description="文件类型过滤"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(20, ge=1, le=100, description="每页数量"),
    sort: str = Query("created_at_desc", description="排序方式"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出当前用户的所有文件（跨项目）"""
    # 基础条件
    conditions = [
        File.uploader_id == current_user.id,
        File.is_active == True,
    ]

    # source 筛选
    if source == "uploaded":
        conditions.append(File.module.notin_(_AI_GENERATED_MODULES))
    elif source == "ai_generated":
        conditions.append(File.module.in_(_AI_GENERATED_MODULES))

    # 可选过滤
    if project_id is not None:
        conditions.append(File.project_id == project_id)
    if file_type is not None:
        conditions.append(File.file_type == file_type)

    where_clause = and_(*conditions)

    # 总数
    total = (await db.execute(select(func.count()).where(where_clause).select_from(File))).scalar() or 0

    # 分页查询
    offset = (page - 1) * page_size
    stmt = (
        select(File)
        .where(where_clause)
        .order_by(_get_sort_clause(sort))
        .offset(offset)
        .limit(page_size)
    )
    result = await db.execute(stmt)
    files = result.scalars().all()

    items = [
        {
            "file_id": f.file_id,
            "file_name": f.file_name,
            "file_type": f.file_type,
            "file_size": f.file_size,
            "module": f.module,
            "source": _file_source(f.module),
            "project_id": f.project_id,
            "entity_type": f.entity_type,
            "created_at": f.created_at.isoformat() if f.created_at else None,
        }
        for f in files
    ]

    return BaseResponse.ok(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.get("/stats")
async def my_files_stats(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """文件统计"""
    base_cond = and_(File.uploader_id == current_user.id, File.is_active == True)

    # 总文件数 & 总大小
    row = (await db.execute(
        select(func.count(), func.coalesce(func.sum(File.file_size), 0))
        .where(base_cond)
        .select_from(File)
    )).one()
    total_files, total_size = row[0], row[1]

    # 按来源统计
    uploaded_count = (await db.execute(
        select(func.count())
        .where(and_(base_cond, File.module.notin_(_AI_GENERATED_MODULES)))
        .select_from(File)
    )).scalar() or 0

    ai_generated_count = (await db.execute(
        select(func.count())
        .where(and_(base_cond, File.module.in_(_AI_GENERATED_MODULES)))
        .select_from(File)
    )).scalar() or 0

    return BaseResponse.ok(data={
        "total_files": total_files,
        "total_size": total_size,
        "by_source": {
            "uploaded_count": uploaded_count,
            "ai_generated_count": ai_generated_count,
        },
    })


@router.get("/recycle-bin")
async def list_recycle_bin(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """回收站文件列表"""
    conditions = [
        File.uploader_id == current_user.id,
        File.is_active == False,
        File.deleted_at.isnot(None),
    ]
    where_clause = and_(*conditions)

    total = (await db.execute(
        select(func.count()).where(where_clause).select_from(File)
    )).scalar() or 0

    offset = (page - 1) * page_size
    stmt = (
        select(File)
        .where(where_clause)
        .order_by(File.deleted_at.desc())
        .offset(offset)
        .limit(page_size)
    )
    result = await db.execute(stmt)
    files = result.scalars().all()

    items = [
        {
            "file_id": f.file_id,
            "file_name": f.file_name,
            "file_type": f.file_type,
            "file_size": f.file_size,
            "module": f.module,
            "project_id": f.project_id,
            "deleted_at": f.deleted_at.isoformat() if f.deleted_at else None,
            "created_at": f.created_at.isoformat() if f.created_at else None,
        }
        for f in files
    ]

    return BaseResponse.ok(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.post("/recycle-bin/{file_id}/restore")
async def restore_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """从回收站恢复文件"""
    file_record = (await db.execute(
        select(File).where(File.file_id == file_id)
    )).scalar_one_or_none()

    if not file_record:
        raise NotFoundException(detail="文件不存在")
    if file_record.uploader_id != current_user.id:
        raise ForbiddenException(detail="无权操作该文件")
    if file_record.is_active:
        return BaseResponse.ok(data={"message": "文件未被删除"})

    file_record.is_active = True
    file_record.deleted_at = None
    await db.commit()

    return BaseResponse.ok(data={"message": "已恢复"})


@router.delete("/recycle-bin/{file_id}")
async def permanent_delete_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """永久删除文件（从回收站彻底删除）"""
    file_record = (await db.execute(
        select(File).where(File.file_id == file_id)
    )).scalar_one_or_none()

    if not file_record:
        raise NotFoundException(detail="文件不存在")
    if file_record.uploader_id != current_user.id:
        raise ForbiddenException(detail="无权操作该文件")
    if file_record.is_active:
        raise ForbiddenException(detail="请先将文件移至回收站")

    await file_storage.delete_file(file_record.file_path)
    await db.delete(file_record)
    await db.commit()

    return BaseResponse.ok(data={"message": "已永久删除"})


@router.delete("/{file_id}")
async def soft_delete_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除文件（移至回收站）"""
    file_record = (await db.execute(
        select(File).where(File.file_id == file_id)
    )).scalar_one_or_none()

    if not file_record:
        raise NotFoundException(detail="文件不存在")
    if file_record.uploader_id != current_user.id:
        raise ForbiddenException(detail="无权操作该文件")
    if not file_record.is_active:
        return BaseResponse.ok(data={"message": "文件已在回收站中"})

    file_record.is_active = False
    file_record.deleted_at = datetime.now(timezone.utc)
    await db.commit()

    return BaseResponse.ok(data={"message": "已移至回收站"})


@router.post("/cleanup-ai-generated")
async def cleanup_ai_generated_files(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """一键清理 AI 生成的工作区中间产物（软删除到回收站）"""
    now = datetime.now(timezone.utc)
    result = await db.execute(
        update(File)
        .where(
            File.uploader_id == current_user.id,
            File.is_active == True,
            File.module.in_(_AI_GENERATED_MODULES),
        )
        .values(is_active=False, deleted_at=now)
    )
    await db.commit()
    return BaseResponse.ok(data={"cleaned_count": result.rowcount})


@router.post("/empty-recycle-bin")
async def empty_recycle_bin(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """一键清空回收站（永久删除回收站中的所有文件）"""
    result = await db.execute(
        select(File).where(
            File.uploader_id == current_user.id,
            File.is_active == False,
        )
    )
    files = result.scalars().all()
    for file_record in files:
        await file_storage.delete_file(file_record.file_path)
        await db.delete(file_record)
    await db.commit()
    return BaseResponse.ok(data={"cleaned_count": len(files)})


@router.get("/{file_id}/preview")
async def preview_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """文件预览"""
    file_record = (await db.execute(
        select(File).where(File.file_id == file_id)
    )).scalar_one_or_none()

    if not file_record:
        raise NotFoundException(detail="文件不存在")
    if file_record.uploader_id != current_user.id:
        raise ForbiddenException(detail="无权访问该文件")

    file_name = file_record.file_name or ""
    ext = file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""

    # CSV 预览
    if ext == "csv":
        content_bytes = await file_storage.read_file(file_record.file_path)
        if content_bytes is None:
            raise NotFoundException(detail="文件内容不存在")
        text = content_bytes.decode("utf-8", errors="replace")
        reader = csv.reader(io.StringIO(text))
        rows = []
        headers = []
        for i, row in enumerate(reader):
            if i == 0:
                headers = row
            elif i <= 50:
                rows.append(row)
            else:
                break
        return BaseResponse.ok(data={"type": "table", "headers": headers, "rows": rows})

    # 代码/文本预览
    if ext in ("py", "txt", "md", "json"):
        content_bytes = await file_storage.read_file(file_record.file_path)
        if content_bytes is None:
            raise NotFoundException(detail="文件内容不存在")
        text = content_bytes.decode("utf-8", errors="replace")
        lines = text.split("\n")[:500]
        language_map = {"py": "python", "txt": "text", "md": "markdown", "json": "json"}
        return BaseResponse.ok(data={
            "type": "code",
            "content": "\n".join(lines),
            "language": language_map.get(ext, "text"),
        })

    # 其他类型：返回基本信息
    return BaseResponse.ok(data={
        "type": "info",
        "file_name": file_record.file_name,
        "file_size": file_record.file_size,
        "file_type": file_record.file_type,
    })


@router.get("/{file_id}/download")
async def download_file(
    file_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """下载文件"""
    file_record = (await db.execute(
        select(File).where(File.file_id == file_id)
    )).scalar_one_or_none()

    if not file_record:
        raise NotFoundException(detail="文件不存在")
    if file_record.uploader_id != current_user.id:
        raise ForbiddenException(detail="无权访问该文件")

    content = await file_storage.read_file(file_record.file_path)
    if content is None:
        raise NotFoundException(detail="文件内容不存在")

    return Response(
        content=content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(str(file_record.file_name))}",
        },
    )


@router.post("/{file_id}/run")
async def run_script(
    file_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """旧脚本运行入口已下线。"""
    file_record = (await db.execute(
        select(File).where(File.file_id == file_id)
    )).scalar_one_or_none()

    if not file_record:
        raise NotFoundException(detail="文件不存在")
    if file_record.uploader_id != current_user.id:
        raise ForbiddenException(detail="无权访问该文件")

    raise ForbiddenException(detail="脚本运行入口已迁移到 AI 工作台 DeepAgents 工作区执行能力")

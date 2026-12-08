"""统一文件摄取计划 API。

上传入口（AI 对话 / 数据源 / 知识资产）只上传文件；本接口按入口 + 文件类型
生成/读取 intake plan，供前端展示分类、用途、索引策略，并持久化到 File.extra_data。
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import File, User
from app.schemas_base import BaseResponse
from app.services.authz.project_access import verify_project_access
from services.file_intake_service import (
    ENTRY_GENERIC,
    build_intake_plan,
    resolve_file_plan,
    store_plan,
)
from services.file_intake_executor import execute_intake_plan
from services.file_storage import file_storage

router = APIRouter(prefix="/files", tags=["文件摄取"])


class IntakePlanRequest(BaseModel):
    project_id: int = Field(..., description="项目 ID")
    entry: str = Field(ENTRY_GENERIC, description="ai_conversation / data_source / knowledge_asset / generic")
    intent: Optional[str] = Field(None, description="temporary_attachment / knowledge_archive / knowledge_extraction / data_source")
    index_policy: Optional[str] = Field(None, description="full / selective / structured_only / none")
    persist: bool = Field(True, description="是否写回 File.extra_data")


async def _load_file(db: AsyncSession, *, project_id: int, file_id: str) -> Optional[File]:
    return (await db.execute(
        select(File).where(
            File.file_id == str(file_id),
            File.project_id == int(project_id),
            File.is_active.is_(True),
        )
    )).scalars().first()


def _physical_path(file_record: File) -> Optional[str]:
    try:
        return str(file_storage.resolve_file_path(file_record.file_path))
    except Exception:
        return None


async def _duplicate_file_ids(db: AsyncSession, file_record: File) -> list[str]:
    if not file_record.checksum:
        return []
    rows = (await db.execute(
        select(File.file_id).where(
            File.project_id == int(file_record.project_id),
            File.checksum == file_record.checksum,
            File.file_id != file_record.file_id,
            File.is_active.is_(True),
        ).limit(20)
    )).scalars().all()
    return [str(value) for value in rows]


@router.get("/{file_id}/intake-plan")
async def get_file_intake_plan(
    file_id: str,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(project_id, current_user, db)
    file_record = await _load_file(db, project_id=project_id, file_id=file_id)
    if file_record is None:
        return BaseResponse.ok(data={"found": False, "file_id": file_id}, message="未找到文件")
    plan = resolve_file_plan(file_record)
    duplicates = await _duplicate_file_ids(db, file_record)
    return BaseResponse.ok(data={
        "found": True,
        "file_id": file_record.file_id,
        "file_name": file_record.file_name,
        "file_size": file_record.file_size,
        "plan": plan,
        "duplicate_file_ids": duplicates,
        "plans": (file_record.extra_data or {}).get("intake_plans") if isinstance(file_record.extra_data, dict) else {},
    })


@router.post("/{file_id}/intake-plan")
async def build_file_intake_plan(
    file_id: str,
    payload: IntakePlanRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await verify_project_access(payload.project_id, current_user, db)
    file_record = await _load_file(db, project_id=payload.project_id, file_id=file_id)
    if file_record is None:
        return BaseResponse.ok(data={"found": False, "file_id": file_id}, message="未找到文件")
    plan = build_intake_plan(
        file_id=file_record.file_id,
        file_name=file_record.file_name,
        file_type=file_record.file_type or "",
        size_bytes=int(file_record.file_size or 0),
        physical_path=_physical_path(file_record),
        entry=payload.entry,
        intent=payload.intent,
        index_policy=payload.index_policy,
        project_id=payload.project_id,
    )
    if payload.persist:
        store_plan(file_record, plan)
        await db.commit()
    duplicates = await _duplicate_file_ids(db, file_record)
    return BaseResponse.ok(data={
        "found": True,
        "file_id": file_record.file_id,
        "file_name": file_record.file_name,
        "plan": plan,
        "duplicate_file_ids": duplicates,
    })


@router.post("/{file_id}/intake-plan/execute")
async def execute_file_intake_plan(
    file_id: str,
    payload: IntakePlanRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """执行 plan 中可确定性执行的部分（结构化解析/事实落库/策略应用）。"""
    await verify_project_access(payload.project_id, current_user, db)
    file_record = await _load_file(db, project_id=payload.project_id, file_id=file_id)
    if file_record is None:
        return BaseResponse.ok(data={"found": False, "file_id": file_id}, message="未找到文件")
    plan = resolve_file_plan(file_record, entry=payload.entry, fallback=False) or build_intake_plan(
        file_id=file_record.file_id,
        file_name=file_record.file_name,
        file_type=file_record.file_type or "",
        size_bytes=int(file_record.file_size or 0),
        physical_path=_physical_path(file_record),
        entry=payload.entry,
        intent=payload.intent,
        index_policy=payload.index_policy,
        project_id=payload.project_id,
    )
    if payload.index_policy:
        plan["index_policy"] = payload.index_policy
    if payload.intent:
        plan["roles"] = [payload.intent]
        plan["intent"] = payload.intent
    try:
        result = await execute_intake_plan(
            db,
            project_id=payload.project_id,
            file_record=file_record,
            plan=plan,
        )
        store_plan(file_record, plan)
        await db.commit()
    except Exception as exc:  # noqa: BLE001 - 执行失败要显式回报
        await db.rollback()
        return BaseResponse.fail(400, message=f"摄取计划执行失败：{exc}", error_code="intake_execute_failed")
    return BaseResponse.ok(data={
        "found": True,
        "file_id": file_record.file_id,
        "plan": plan,
        "result": result,
    })

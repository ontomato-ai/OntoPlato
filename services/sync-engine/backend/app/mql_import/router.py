"""MQL 导入 HTTP 边界：粘贴/上传 MQL 文本 → 解析排序 → 创建后台任务代执行到 M3。

执行采用「先创建记录（queued）→ worker 从断点执行」的异步模式，
支持大文件导入的断点续传与并发安全。预检接口同步返回解析统计，不落库、不执行。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.api.schemas import BaseResponse
from app.mql_import.parser import extract_statements, is_readonly_statement, sort_statements, stage_summary
from app.mql_import.service import create_record, get_record, list_records


router = APIRouter(prefix="/api/v1/application/mql-import", tags=["mql-import"])


class MQLImportPreviewPayload(BaseModel):
    mql_text: str = Field(..., min_length=1)


class MQLImportExecutePayload(BaseModel):
    mql_text: str = Field(..., min_length=1)
    target_id: int | None = Field(default=None, gt=0)


def _resolve_target(project_id: int, target_id: int | None) -> dict[str, Any]:
    from app.main import get_project_m3_target, get_target_detail

    if target_id is not None:
        target = get_target_detail(project_id, int(target_id))
        if target is None:
            raise HTTPException(status_code=404, detail="M3 目标不存在")
        if not target.get("is_active", True):
            raise HTTPException(status_code=400, detail="M3 目标未启用")
        return target
    target = get_project_m3_target(project_id)
    if not target:
        raise HTTPException(status_code=400, detail="当前项目没有可用的 ONN/M3 目标")
    return target


def _public_record(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "id": row["id"],
        "project_id": row["project_id"],
        "target_id": row.get("target_id"),
        "status": row["status"],
        "progress_percent": row["progress_percent"],
        "last_success_index": row.get("last_success_index", 0),
        "error_message": row.get("error_message"),
        "started_at": row.get("started_at"),
        "completed_at": row.get("completed_at"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


@router.post("/preview")
async def mql_import_preview(project_id: int, payload: MQLImportPreviewPayload):
    """解析 MQL 文本并返回语句条数与执行阶段统计（不执行）。"""
    statements = extract_statements(payload.mql_text)
    if not statements:
        raise HTTPException(status_code=400, detail="未从输入中提取到任何 MQL 语句")
    sorted_statements = sort_statements(statements)
    readonly_count = sum(1 for item in sorted_statements if is_readonly_statement(item.text))
    return BaseResponse(
        message="MQL 语句解析完成",
        data={
            "statement_count": len(sorted_statements),
            "readonly_statement_count": readonly_count,
            "stage_summary": stage_summary(sorted_statements),
            "sorted_stages": [item.stage for item in sorted_statements],
        },
    )


@router.post("/execute", status_code=202)
async def mql_import_execute(project_id: int, payload: MQLImportExecutePayload):
    """解析、排序并创建后台导入任务（异步执行，支持断点续传）。"""
    _resolve_target(project_id, payload.target_id)
    statements = extract_statements(payload.mql_text)
    if not statements:
        raise HTTPException(status_code=400, detail="未从输入中提取到任何 MQL 语句")
    sorted_statements = sort_statements(statements)

    record_id = create_record(
        project_id=project_id,
        target_id=payload.target_id,
        mql_text=payload.mql_text,
        statements=sorted_statements,
    )
    return BaseResponse(
        message="MQL 导入任务已创建，正在后台执行",
        data={
            "record_id": record_id,
            "statement_count": len(sorted_statements),
            "stage_summary": stage_summary(sorted_statements),
        },
    )


@router.get("/records/{record_id}")
async def mql_import_record(record_id: int, project_id: int):
    record = get_record(record_id, project_id)
    if not record:
        raise HTTPException(status_code=404, detail="MQL 导入记录不存在")
    data = _public_record(record)
    if record.get("result_json"):
        import json

        try:
            data["result"] = json.loads(record["result_json"])
        except (TypeError, ValueError):
            data["result"] = {}
    return BaseResponse(message="MQL 导入记录", data=data)


@router.get("/history")
async def mql_import_history(project_id: int, limit: int = 50):
    records = list_records(project_id, limit=limit)
    return BaseResponse(
        message="MQL 导入历史",
        data={"items": [_public_record(r) for r in records], "total": len(records)},
    )


__all__ = ["router"]
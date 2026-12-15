"""System Settings log viewer APIs."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query

from app.deps import require_permission
from app.models import User
from app.schemas_base import BaseResponse
from app.services.container_log_service import build_log_catalog, read_logs


router = APIRouter(prefix="/system/logs", tags=["日志管理"])


@router.get("/catalog", response_model=BaseResponse)
async def get_log_catalog(
    _current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
):
    return BaseResponse.ok(data=build_log_catalog())


@router.get("", response_model=BaseResponse)
async def list_system_logs(
    service: str = Query("all", max_length=120),
    level: str = Query("all", pattern="^(all|info|warning|error)$"),
    start: datetime | None = Query(None),
    end: datetime | None = Query(None),
    keyword: str = Query("", max_length=200),
    role: str = Query("", max_length=120),
    hide_noise: bool = Query(True),
    limit: int = Query(300, ge=50, le=1000),
    _current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
):
    try:
        data = read_logs(
            service=service,
            level=level,
            start=start,
            end=end,
            keyword=keyword,
            role=role,
            hide_noise=hide_noise,
            limit=limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return BaseResponse.ok(data=data)

"""运行时性能调度 API（系统管理员）。

- GET  /system/runtime-performance        查看配置、宿主能力与推荐值
- PUT  /system/runtime-performance        修改模式/覆盖值（即时生效）
- GET  /internal/runtime-performance/data-sync  data-sync 服务拉取生效配置
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.config import settings
from app.deps import get_current_user
from app.log_config import get_logger
from app.models import User
from services.runtime_performance import (
    collect_host_capacity,
    effective_settings,
    load_document,
    recommended_settings,
    save_document,
)
from services.runtime_performance_reference import config_reference_payload

router = APIRouter(tags=["运行时性能调度"])
logger = get_logger(__name__)


class RuntimePerformanceUpdate(BaseModel):
    mode: str = Field(default="auto", description="auto=自适应；manual=手动覆盖")
    overrides: dict[str, Any] = Field(default_factory=dict)


async def _require_admin(current_user: User) -> None:
    if not getattr(current_user, "is_superuser", False):
        raise HTTPException(status_code=403, detail="仅系统管理员可以调整运行时性能配置")


def _data_sync_keys(effective: dict[str, int]) -> dict[str, int]:
    keys = (
        "data_sync_pipeline_max_concurrent_runs",
        "release_worker_concurrency",
        "manual_export_concurrency",
        "m3_write_max_concurrency",
        "m3_write_max_inflight_rows",
        "llm_structuring_auto_max_concurrency",
        "data_sync_source_database_pool_size",
        # 关系上下文预算已内部固定（2026-10-22 终态），不再下发/可调。
    )
    return {key: int(effective[key]) for key in keys if key in effective}


@router.get("/system/runtime-performance")
async def get_runtime_performance(
    current_user: User = Depends(get_current_user),
):
    """查看当前运行时性能配置、宿主能力与推荐值。"""
    await _require_admin(current_user)
    document = await load_document()
    capacity = collect_host_capacity()
    recommended = recommended_settings(capacity)
    return {
        "mode": document.get("mode") or "auto",
        "overrides": document.get("overrides") or {},
        "revision": document.get("revision") or 0,
        "updated_at": document.get("updated_at"),
        "updated_by": document.get("updated_by"),
        "host": capacity,
        "recommended": recommended,
        "effective": document.get("effective") or recommended,
        "config_reference": config_reference_payload(),
    }


@router.put("/system/runtime-performance")
async def update_runtime_performance(
    payload: RuntimePerformanceUpdate,
    current_user: User = Depends(get_current_user),
):
    """修改运行时性能配置，保存后立即在当前进程生效并通知 data-sync。"""
    await _require_admin(current_user)
    try:
        document = await save_document(
            mode=payload.mode,
            overrides=payload.overrides,
            updated_by=getattr(current_user, "username", None) or str(getattr(current_user, "id", "")),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "mode": document.get("mode"),
        "overrides": document.get("overrides") or {},
        "revision": document.get("revision"),
        "updated_at": document.get("updated_at"),
        "effective": document.get("effective"),
    }


@router.get("/internal/runtime-performance/data-sync")
async def internal_data_sync_runtime_performance(
    x_data_sync_token: str = Header(default=""),
    revision: int = Query(default=0),
):
    """data-sync 服务拉取生效配置（内部令牌保护，支持按 revision 增量）。"""
    expected_token = str(getattr(settings, "DATA_SYNC_INTERNAL_TOKEN", "") or "")
    if not expected_token:
        raise HTTPException(status_code=503, detail="DATA_SYNC_INTERNAL_TOKEN 未配置")
    if x_data_sync_token != expected_token:
        raise HTTPException(status_code=403, detail="DATA_SYNC_INTERNAL_TOKEN 不一致")
    document = await load_document(force=True)
    current_revision = int(document.get("revision") or 0)
    if current_revision and int(revision or 0) >= current_revision:
        return {"revision": current_revision, "unchanged": True, "settings": {}}
    return {
        "revision": current_revision,
        "unchanged": False,
        "settings": _data_sync_keys(document.get("effective") or {}),
    }


__all__ = ["router"]

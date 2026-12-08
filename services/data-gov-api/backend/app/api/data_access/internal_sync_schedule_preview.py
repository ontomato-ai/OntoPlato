"""Internal sync-schedule preview consumed by data-sync.

数据同步模块需要在同步记录列表旁展示「下次定时执行」的预期排期。定时执行的
事实源分散在主服务：API 源定时增量策略（``api_source_sync_policies.next_run_at``）
与项目级下游同步策略（``syncExecution``，trigger=scheduled 时按
``last_scheduled_at + schedule_interval_seconds`` 推算下次执行）。本接口把这些
零散事实汇总成统一排期清单，供 data-sync 通过内部令牌调用后展示。
"""

from __future__ import annotations

import hmac
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models import Project
from app.models.api_source_sync import ApiSourceSyncPolicy
from app.schemas_base import BaseResponse
from services.sync_execution_policy import normalize_sync_execution_policy

router = APIRouter(prefix="/internal/sync-schedule-preview", tags=["内部同步排期预览"])


def _as_utc_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@router.get("", response_model=BaseResponse)
async def sync_schedule_preview(
    project_id: int,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
    db: AsyncSession = Depends(get_db),
):
    expected = str(settings.DATA_SYNC_INTERNAL_TOKEN or "")
    if not expected or not hmac.compare_digest(x_data_sync_token, expected):
        raise HTTPException(status_code=403, detail="数据同步内部令牌不一致")

    items: list[dict[str, Any]] = []

    # 1. API 源定时增量策略：next_run_at 已由调度器持久化。
    policies = (
        await db.execute(
            select(ApiSourceSyncPolicy)
            .where(ApiSourceSyncPolicy.project_id == int(project_id))
            .order_by(ApiSourceSyncPolicy.id)
        )
    ).scalars().all()
    for policy in policies:
        items.append({
            "kind": "api_source_policy",
            "policy_id": policy.id,
            "name": policy.name,
            "status": policy.status,
            "cron": policy.cron_expression,
            "timezone": policy.timezone,
            "next_run_at": policy.next_run_at.isoformat() if policy.next_run_at else None,
            "read_mode": policy.read_mode,
            "target_ids": list(policy.target_ids or []),
            "namespace_id": policy.namespace_id,
            "blocked_reason": policy.blocked_reason,
        })

    # 2. 项目级下游同步策略：trigger=scheduled 时推算下次执行。
    project = await db.get(Project, int(project_id))
    config = dict(project.config or {}) if project else {}
    stored_policy = dict(config.get("project_policy") or {})
    sync_execution = (
        stored_policy.get("syncExecution")
        or stored_policy.get("sync_execution")
        or {}
    )
    normalized, _revision = normalize_sync_execution_policy(sync_execution)
    if normalized["trigger"] == "scheduled":
        runtime = dict(stored_policy.get("syncExecutionRuntime") or {})
        last = _as_utc_datetime(runtime.get("last_scheduled_at"))
        interval = int(normalized["schedule_interval_seconds"])
        now = datetime.now(timezone.utc)
        if last is not None:
            next_run_at = last + _timedelta_seconds(interval)
            # 若上次执行是很久以前（例如服务重启后），下次执行至少是「现在」，
            # 避免展示一个明显过期的历史时间。
            if next_run_at < now:
                next_run_at = now
        else:
            # 首次启用（从未执行过）：下次执行应是「现在 + 间隔」的未来时间，
            # 而不是「现在」，否则「下次执行时间」看起来像立即过期。
            next_run_at = now + _timedelta_seconds(interval)
        items.append({
            "kind": "project_sync_policy",
            "name": "项目级下游同步",
            "status": "enabled" if normalized["enabled"] else "paused",
            "trigger": normalized["trigger"],
            "schedule_interval_seconds": interval,
            "next_run_at": next_run_at.isoformat(),
            "mode": normalized["mode"],
            "target_keys": list(normalized["target_keys"] or []),
            "blocked_reason": None if normalized["enabled"] else "项目级下游同步未启用",
        })

    return BaseResponse.ok(
        message="同步排期预览已查询",
        data={"items": items},
    )


def _timedelta_seconds(seconds: int):
    from datetime import timedelta

    return timedelta(seconds=max(1, int(seconds)))


__all__ = ["router"]

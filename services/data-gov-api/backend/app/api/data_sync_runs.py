"""数据同步任务（ReleaseBatch）只读查询 API。

背景（用户 2026-10-11）：主系统左栏「数据同步」行右侧要挂一个「同步任务」胶囊，
像「数据源」行右侧的「后台任务」那样 —— 有进行中的同步时显示计数，点开就能看到
同步任务并直接进详情。同步任务的事实源在 data-sync-service（ReleaseBatch / ReleaseTask），
浏览器那条链路只对插件 iframe 自己的 nginx 可见，所以这里由主服务代理一层。

口径：
- 只读聚合，不创建/重跑/取消任何批次；
- 走插件的 `/application/releases/active-summary`，汇总批次和 ONN 一键同步。进行中的批次附带当前任务阶段与暂存计数，轮询可省略冻结来源表清单。
- 项目越权在平台侧用 `verify_project_access` 拦掉，再带服务令牌请求插件。
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas_base import BaseResponse
from app.services.authz.project_access import verify_project_access
from services.data_sync_plugin_client import DataSyncPluginClient

router = APIRouter(prefix="/data-sync", tags=["数据同步任务"])


@router.get("/runs", response_model=BaseResponse)
async def list_sync_runs(
    project_id: int = Query(...),
    limit: int = Query(default=6, ge=1, le=20),
    include_source_tables: bool = True,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """当前项目的同步任务轻量摘要：进行中/失败计数 + 最近若干批次。

    插件不可用（未启用/网络失败）时**返回空摘要而不是报错**：它是左栏的一个提示胶囊，
    插件不可用不该把整个项目壳打成错误态。
    """

    await verify_project_access(project_id, current_user, db)
    try:
        data = await DataSyncPluginClient().list_active_release_batches(
            project_id=int(project_id),
            limit=int(limit),
            include_source_tables=include_source_tables,
        )
    except Exception as exc:  # noqa: BLE001 - 提示型只读聚合，失败不该影响项目壳
        return BaseResponse.ok(
            message="数据同步服务不可用，暂无法读取同步任务",
            data={
                "items": [],
                "active_count": 0,
                "failed_count": 0,
                "status_counts": {},
                "total": 0,
                "unavailable": True,
                "unavailable_reason": str(exc)[:200],
            },
        )
    return BaseResponse.ok(data=data)


__all__ = ["router"]

"""Token 使用统计 API"""
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas_base import BaseResponse
from services.token_usage_statistics import token_usage_stats

router = APIRouter(prefix="/token-usage", tags=["Token 使用统计"])


@router.get("/project/{project_id}")
async def get_project_token_usage(
    project_id: int,
    start_date: Optional[date] = Query(None, description="开始日期"),
    end_date: Optional[date] = Query(None, description="结束日期"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取项目级 Token 使用统计"""
    
    # 默认最近 30 天
    if not start_date:
        start_date = date.today() - timedelta(days=30)
    if not end_date:
        end_date = date.today()
    
    stats = await token_usage_stats.get_project_usage(
        project_id=project_id,
        start_date=start_date,
        end_date=end_date,
        db=db,
    )
    
    return BaseResponse.ok(
        message="项目 Token 使用统计已查询",
        data={
            "project_id": stats.project_id,
            "date_range": {
                "start": stats.date_range[0].isoformat(),
                "end": stats.date_range[1].isoformat(),
            },
            "total_tokens": stats.total_tokens,
            "total_requests": stats.total_requests,
            "total_cost_usd": float(stats.total_cost_usd),
            "daily_breakdown": stats.daily_breakdown,
            "model_breakdown": stats.model_breakdown,
        }
    )


@router.get("/system")
async def get_system_token_usage(
    start_date: Optional[date] = Query(None, description="开始日期"),
    end_date: Optional[date] = Query(None, description="结束日期"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取系统级 Token 使用统计（仅管理员）"""
    
    # TODO: 添加管理员权限校验
    # if not current_user.is_superuser:
    #     raise ForbiddenException("仅管理员可查看系统级统计")
    
    # 默认最近 30 天
    if not start_date:
        start_date = date.today() - timedelta(days=30)
    if not end_date:
        end_date = date.today()
    
    stats = await token_usage_stats.get_system_usage(
        start_date=start_date,
        end_date=end_date,
        db=db,
    )
    
    return BaseResponse.ok(
        message="系统 Token 使用统计已查询",
        data={
            "date_range": {
                "start": stats.date_range[0].isoformat(),
                "end": stats.date_range[1].isoformat(),
            },
            "total_tokens": stats.total_tokens,
            "total_projects": stats.total_projects,
            "total_requests": stats.total_requests,
            "total_cost_usd": float(stats.total_cost_usd),
            "daily_breakdown": stats.daily_breakdown,
            "top_projects": stats.top_projects,
            "top_models": stats.top_models,
        }
    )


@router.post("/aggregate/{target_date}")
async def aggregate_daily_stats(
    target_date: date,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动触发每日统计聚合（管理员）"""
    
    # TODO: 添加管理员权限校验
    # if not current_user.is_superuser:
    #     raise ForbiddenException("仅管理员可触发聚合")
    
    await token_usage_stats.aggregate_daily_stats(
        target_date=target_date,
        db=db,
    )
    
    return BaseResponse.ok(
        message=f"{target_date} 的统计数据已聚合"
    )

"""API 用量查询 - 供 API 客户自己查看配额使用"""
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from app.database import get_db
from app.models.api_platform import APIClient, APIKey, APIUsageLog
from app.schemas.api_platform import UsageResponse
from app.middleware.api_platform import verify_api_key, TenantContext
from datetime import datetime, timedelta

router = APIRouter(prefix="/usage", tags=["API 用量"])


@router.get("/me", response_model=UsageResponse)
async def get_my_usage(
    client_and_key: tuple[APIClient, APIKey] = Depends(verify_api_key),
    db: AsyncSession = Depends(get_db),
):
    """获取当前 API Key 的用量统计"""
    client, api_key = client_and_key
    current_period = datetime.now().strftime("%Y-%m")

    # 获取每日明细
    result = await db.execute(
        select(
            func.date(APIUsageLog.created_at).label("date"),
            func.count(APIUsageLog.id).label("query_count"),
        )
        .where(
            APIUsageLog.client_id == client.id,
            APIUsageLog.endpoint.like("/api/v1/query%"),
            APIUsageLog.created_at >= datetime.now() - timedelta(days=30),
        )
        .group_by(func.date(APIUsageLog.created_at))
        .order_by(func.date(APIUsageLog.created_at))
    )
    rows = result.all()

    daily_breakdown = [
        {
            "date": str(r.date),
            "query_count": r.query_count,
        }
        for r in rows
    ]

    return UsageResponse(
        current_period=current_period,
        query_usage=client.query_usage,
        query_quota=client.query_quota_monthly,
        daily_breakdown=daily_breakdown,
    )

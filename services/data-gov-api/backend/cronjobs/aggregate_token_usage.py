"""Token 使用统计定时任务

每日凌晨聚合前一天的统计数据
"""
import asyncio
from datetime import date, timedelta

from app.database import AsyncSessionLocal
from services.token_usage_statistics import token_usage_stats
from app.log_config import get_logger

logger = get_logger(__name__)


async def aggregate_yesterday_stats():
    """聚合昨天的统计数据"""
    yesterday = date.today() - timedelta(days=1)
    
    logger.info(f"Starting daily token usage aggregation for {yesterday}")
    
    try:
        async with AsyncSessionLocal() as db:
            await token_usage_stats.aggregate_daily_stats(
                target_date=yesterday,
                db=db,
            )
        
        logger.info(f"Successfully aggregated token usage for {yesterday}")
    except Exception as e:
        logger.error(f"Failed to aggregate token usage for {yesterday}: {e}")
        raise


if __name__ == "__main__":
    # 手动执行测试
    asyncio.run(aggregate_yesterday_stats())

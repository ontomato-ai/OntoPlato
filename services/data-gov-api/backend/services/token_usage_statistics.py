"""Token 使用统计服务（面向管理员）"""
from __future__ import annotations

from datetime import date
from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, select, func, case
from sqlalchemy.dialects.postgresql import insert

from app.log_config import get_logger
from app.models import ProjectTokenUsage, SystemTokenUsage
from app.models.ai_observability import AIModelUsageLedger

logger = get_logger(__name__)


@dataclass
class ProjectUsageStats:
    """项目级使用统计"""
    project_id: int
    date_range: Tuple[date, date]
    total_tokens: int = 0
    total_requests: int = 0
    total_cost_usd: Decimal = Decimal('0')
    daily_breakdown: List[Dict[str, Any]] = field(default_factory=list)
    model_breakdown: List[Dict[str, Any]] = field(default_factory=list)
    user_breakdown: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class SystemUsageStats:
    """系统级使用统计"""
    date_range: Tuple[date, date]
    total_tokens: int = 0
    total_projects: int = 0
    total_requests: int = 0
    total_cost_usd: Decimal = Decimal('0')
    daily_breakdown: List[Dict[str, Any]] = field(default_factory=list)
    top_projects: List[Dict[str, Any]] = field(default_factory=list)
    top_models: List[Dict[str, Any]] = field(default_factory=list)


class TokenUsageStatistics:
    """Token 使用统计服务（面向管理员）"""
    
    async def get_project_usage(
        self,
        project_id: int,
        start_date: date,
        end_date: date,
        db: AsyncSession,
    ) -> ProjectUsageStats:
        """获取项目级 Token 使用统计。

        ``ProjectTokenUsage`` is a compatibility projection.  Reads must use
        the physical-request Ledger so cache/reasoning fields and Quality or
        offline calls cannot disappear between projection refreshes.
        """

        ledger_date = func.date(AIModelUsageLedger.created_at)
        cost = _ledger_cost_expression()
        daily_rows = (
            await db.execute(
                select(
                    ledger_date.label("date"),
                    func.sum(AIModelUsageLedger.billable_total_tokens).label("total_tokens"),
                    func.count(AIModelUsageLedger.id).label("request_count"),
                    func.sum(cost).label("estimated_cost"),
                )
                .where(
                    AIModelUsageLedger.project_id == project_id,
                    ledger_date >= start_date,
                    ledger_date <= end_date,
                )
                .group_by(ledger_date)
                .order_by(ledger_date)
            )
        ).all()
        daily_breakdown = [
            {
                "date": row.date.isoformat() if hasattr(row.date, "isoformat") else str(row.date),
                "total_tokens": int(row.total_tokens or 0),
                "request_count": int(row.request_count or 0),
                "estimated_cost": float(row.estimated_cost or 0),
            }
            for row in daily_rows
        ]

        model_rows = (
            await db.execute(
                select(
                    AIModelUsageLedger.provider,
                    AIModelUsageLedger.model_name,
                    func.sum(AIModelUsageLedger.billable_total_tokens).label("total_tokens"),
                    func.count(AIModelUsageLedger.id).label("request_count"),
                    func.sum(cost).label("estimated_cost"),
                )
                .where(
                    AIModelUsageLedger.project_id == project_id,
                    ledger_date >= start_date,
                    ledger_date <= end_date,
                )
                .group_by(AIModelUsageLedger.provider, AIModelUsageLedger.model_name)
                .order_by(func.sum(AIModelUsageLedger.billable_total_tokens).desc())
            )
        ).all()
        model_breakdown = [
            {
                "model_name": row.model_name or "未标记模型",
                "provider": row.provider,
                "total_tokens": int(row.total_tokens or 0),
                "request_count": int(row.request_count or 0),
                "estimated_cost": float(row.estimated_cost or 0),
            }
            for row in model_rows
        ]

        total_tokens = sum(item["total_tokens"] for item in daily_breakdown)
        total_requests = sum(item["request_count"] for item in daily_breakdown)
        total_cost = sum((Decimal(str(item["estimated_cost"])) for item in daily_breakdown), Decimal("0"))
        return ProjectUsageStats(
            project_id=project_id,
            date_range=(start_date, end_date),
            total_tokens=total_tokens,
            total_requests=total_requests,
            total_cost_usd=total_cost,
            daily_breakdown=daily_breakdown,
            model_breakdown=model_breakdown,
        )
    
    async def get_system_usage(
        self,
        start_date: date,
        end_date: date,
        db: AsyncSession,
    ) -> SystemUsageStats:
        """获取系统级 Token 使用统计，直接从物理请求 Ledger 聚合。"""

        ledger_date = func.date(AIModelUsageLedger.created_at)
        cost = _ledger_cost_expression()
        daily_rows = (
            await db.execute(
                select(
                    ledger_date.label("date"),
                    func.sum(AIModelUsageLedger.billable_total_tokens).label("total_tokens"),
                    func.count(AIModelUsageLedger.id).label("total_requests"),
                    func.count(func.distinct(AIModelUsageLedger.project_id)).label("total_projects"),
                    func.sum(cost).label("estimated_cost"),
                )
                .where(
                    AIModelUsageLedger.created_at.is_not(None),
                    ledger_date >= start_date,
                    ledger_date <= end_date,
                )
                .group_by(ledger_date)
                .order_by(ledger_date)
            )
        ).all()
        daily_breakdown = [
            {
                "date": row.date.isoformat() if hasattr(row.date, "isoformat") else str(row.date),
                "total_tokens": int(row.total_tokens or 0),
                "total_requests": int(row.total_requests or 0),
                "total_projects": int(row.total_projects or 0),
                "estimated_cost": float(row.estimated_cost or 0),
            }
            for row in daily_rows
        ]

        top_project_rows = (
            await db.execute(
                select(
                    AIModelUsageLedger.project_id,
                    func.sum(AIModelUsageLedger.billable_total_tokens).label("total_tokens"),
                    func.count(AIModelUsageLedger.id).label("request_count"),
                    func.sum(cost).label("estimated_cost"),
                )
                .where(
                    AIModelUsageLedger.created_at.is_not(None),
                    ledger_date >= start_date,
                    ledger_date <= end_date,
                )
                .group_by(AIModelUsageLedger.project_id)
                .order_by(func.sum(AIModelUsageLedger.billable_total_tokens).desc())
                .limit(10)
            )
        ).all()
        top_projects = [
            {
                "project_id": row.project_id,
                "total_tokens": int(row.total_tokens or 0),
                "request_count": int(row.request_count or 0),
                "estimated_cost": float(row.estimated_cost or 0),
            }
            for row in top_project_rows
        ]

        top_model_rows = (
            await db.execute(
                select(
                    AIModelUsageLedger.provider,
                    AIModelUsageLedger.model_name,
                    func.sum(AIModelUsageLedger.billable_total_tokens).label("total_tokens"),
                    func.count(AIModelUsageLedger.id).label("request_count"),
                    func.sum(cost).label("estimated_cost"),
                )
                .where(
                    AIModelUsageLedger.created_at.is_not(None),
                    ledger_date >= start_date,
                    ledger_date <= end_date,
                )
                .group_by(AIModelUsageLedger.provider, AIModelUsageLedger.model_name)
                .order_by(func.sum(AIModelUsageLedger.billable_total_tokens).desc())
                .limit(5)
            )
        ).all()
        top_models = [
            {
                "provider": row.provider,
                "model_name": row.model_name or "未标记模型",
                "total_tokens": int(row.total_tokens or 0),
                "request_count": int(row.request_count or 0),
                "estimated_cost": float(row.estimated_cost or 0),
            }
            for row in top_model_rows
        ]

        total_projects = int(
            (
                await db.execute(
                    select(func.count(func.distinct(AIModelUsageLedger.project_id))).where(
                        AIModelUsageLedger.created_at.is_not(None),
                        ledger_date >= start_date,
                        ledger_date <= end_date,
                    )
                )
            ).scalar_one()
            or 0
        )
        total_tokens = sum(item["total_tokens"] for item in daily_breakdown)
        total_requests = sum(item["total_requests"] for item in daily_breakdown)
        total_cost = sum((Decimal(str(item["estimated_cost"])) for item in daily_breakdown), Decimal("0"))
        return SystemUsageStats(
            date_range=(start_date, end_date),
            total_tokens=total_tokens,
            total_projects=total_projects,
            total_requests=total_requests,
            total_cost_usd=total_cost,
            daily_breakdown=daily_breakdown,
            top_projects=top_projects,
            top_models=top_models,
        )
    
    async def record_usage(
        self,
        project_id: int,
        llm_config_id: Optional[int],
        request_tokens: int,
        response_tokens: int,
        db: AsyncSession,
    ):
        """Reject the retired write path instead of creating a second ledger."""
        raise RuntimeError(
            "Legacy token usage writes are disabled; record the physical model request in AIModelUsageLedger."
        )
    
    async def aggregate_daily_stats(self, target_date: date, db: AsyncSession):
        """Refresh the two legacy daily tables from the physical Ledger."""

        ledger_date = func.date(AIModelUsageLedger.created_at)
        cost = _ledger_cost_expression()
        project_rows = (
            await db.execute(
                select(
                    AIModelUsageLedger.project_id,
                    AIModelUsageLedger.model_config_id,
                    func.count(AIModelUsageLedger.id).label("request_count"),
                    func.sum(AIModelUsageLedger.input_tokens).label("request_tokens"),
                    func.sum(AIModelUsageLedger.output_tokens).label("response_tokens"),
                    func.sum(AIModelUsageLedger.billable_total_tokens).label("total_tokens"),
                    func.sum(cost).label("estimated_cost"),
                )
                .where(
                    AIModelUsageLedger.project_id.is_not(None),
                    ledger_date == target_date,
                )
                .group_by(AIModelUsageLedger.project_id, AIModelUsageLedger.model_config_id)
            )
        ).all()

        await db.execute(delete(ProjectTokenUsage).where(ProjectTokenUsage.date == target_date))
        await db.execute(delete(SystemTokenUsage).where(SystemTokenUsage.date == target_date))
        for row in project_rows:
            db.add(
                ProjectTokenUsage(
                    project_id=row.project_id,
                    date=target_date,
                    llm_config_id=row.model_config_id,
                    request_count=int(row.request_count or 0),
                    request_tokens=int(row.request_tokens or 0),
                    response_tokens=int(row.response_tokens or 0),
                    total_tokens=int(row.total_tokens or 0),
                    estimated_cost_usd=Decimal(str(row.estimated_cost or 0)),
                )
            )

        if not project_rows:
            await db.commit()
            logger.info("Refreshed token usage projection for %s: no Ledger rows", target_date)
            return

        totals = (
            await db.execute(
                select(
                    func.count(func.distinct(AIModelUsageLedger.project_id)).label("total_projects"),
                    func.count(AIModelUsageLedger.id).label("total_requests"),
                    func.sum(AIModelUsageLedger.billable_total_tokens).label("total_tokens"),
                    func.sum(cost).label("total_cost"),
                ).where(ledger_date == target_date)
            )
        ).one()
        top_model_rows = (
            await db.execute(
                select(
                    AIModelUsageLedger.model_config_id,
                    AIModelUsageLedger.provider,
                    AIModelUsageLedger.model_name,
                    func.sum(AIModelUsageLedger.billable_total_tokens).label("tokens"),
                )
                .where(ledger_date == target_date)
                .group_by(
                    AIModelUsageLedger.model_config_id,
                    AIModelUsageLedger.provider,
                    AIModelUsageLedger.model_name,
                )
                .order_by(func.sum(AIModelUsageLedger.billable_total_tokens).desc())
                .limit(5)
            )
        ).all()
        top_project_rows = (
            await db.execute(
                select(
                    AIModelUsageLedger.project_id,
                    func.sum(AIModelUsageLedger.billable_total_tokens).label("tokens"),
                )
                .where(ledger_date == target_date)
                .group_by(AIModelUsageLedger.project_id)
                .order_by(func.sum(AIModelUsageLedger.billable_total_tokens).desc())
                .limit(10)
            )
        ).all()
        top_models = [
            {
                "model_id": row.model_config_id,
                "provider": row.provider,
                "model_name": row.model_name or "未标记模型",
                "tokens": int(row.tokens or 0),
            }
            for row in top_model_rows
        ]
        top_projects = [
            {"project_id": row.project_id, "tokens": int(row.tokens or 0)}
            for row in top_project_rows
        ]
        stmt = insert(SystemTokenUsage).values(
            date=target_date,
            total_projects=int(totals.total_projects or 0),
            total_requests=int(totals.total_requests or 0),
            total_tokens=int(totals.total_tokens or 0),
            estimated_cost_usd=Decimal(str(totals.total_cost or 0)),
            top_models=top_models,
            top_projects=top_projects,
        )
        await db.execute(stmt)
        await db.commit()
        logger.info(
            "Refreshed token usage projection for %s: %s tokens",
            target_date,
            int(totals.total_tokens or 0),
        )


def _ledger_cost_expression():
    return case(
        (AIModelUsageLedger.total_cost != 0, AIModelUsageLedger.total_cost),
        else_=AIModelUsageLedger.estimated_cost_usd,
    )


# 全局实例
token_usage_stats = TokenUsageStatistics()

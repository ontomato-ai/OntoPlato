"""AI Runtime debug trace endpoints for administrators."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import ForbiddenException
from app.models import User
from app.models.ai_runtime import TraceEvent
from app.schemas_base import BaseResponse

router = APIRouter(prefix="/ai-governance/debug-traces", tags=["AI治理调试追踪"])


def _ensure_admin(user: User) -> None:
    if not getattr(user, "is_superuser", False):
        raise ForbiddenException("仅管理员可查看 AI 调试追踪")


def _serialize_trace(event: TraceEvent) -> dict:
    return {
        "event_id": event.event_id,
        "event_type": event.event_type,
        "project_id": event.project_id,
        "conversation_id": event.conversation_id,
        "session_id": event.session_id,
        "stage": event.stage,
        "entity_type": event.entity_type,
        "entity_id": event.entity_id,
        "summary": event.summary,
        "payload": event.payload or {},
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }


@router.get("")
async def list_debug_traces(
    project_id: Optional[int] = Query(None),
    conversation_id: Optional[str] = Query(None),
    event_type: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List recent internal/debug trace events for AI governance admins."""
    _ensure_admin(current_user)
    stmt = select(TraceEvent)
    if project_id is not None:
        stmt = stmt.where(TraceEvent.project_id == project_id)
    if conversation_id:
        stmt = stmt.where(TraceEvent.conversation_id == conversation_id)
    if event_type:
        stmt = stmt.where(TraceEvent.event_type == event_type)
    stmt = stmt.order_by(desc(TraceEvent.created_at), desc(TraceEvent.id)).limit(limit)
    result = await db.execute(stmt)
    items = [_serialize_trace(event) for event in result.scalars().all()]
    return BaseResponse.ok(message="AI 调试追踪已查询", data={"items": items, "total": len(items)})

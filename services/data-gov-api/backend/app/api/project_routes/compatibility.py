"""Optional project compatibility status and scheduling endpoints."""
import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_identity
from app.models import Project, User
from app.schemas_base import BaseResponse
from services import project_compatibility as compatibility

from .common import _visible_project_ids_query

logger = logging.getLogger(__name__)
router = APIRouter()


async def _project_access(db, project_id, user):
    query = select(Project.id).where(Project.id == project_id)
    if not user.is_superuser:
        query = query.where(Project.id.in_(_visible_project_ids_query(user)))
    if await db.scalar(query) is None:
        raise HTTPException(status_code=404, detail="项目不存在")


async def _status_call(db, operation, project_id, **kwargs):
    try:
        await db.execute(text("SET LOCAL statement_timeout = '500ms'"))
        await db.execute(text("SET LOCAL lock_timeout = '250ms'"))
        result = await operation(db, project_id, **kwargs)
        await db.commit()
    except SQLAlchemyError:
        await db.rollback()
        logger.warning("Optional compatibility status unavailable project=%s", project_id, exc_info=True)
        result = {"status": "unavailable"}
    return BaseResponse.ok(data=result)


@router.get("/{project_id}/compatibility", response_model=BaseResponse)
async def get_status(project_id: int, user: User = Depends(get_current_identity), db: AsyncSession = Depends(get_db)):
    await _project_access(db, project_id, user)
    return await _status_call(db, compatibility.read_status, project_id, admin=user.is_superuser)


@router.post("/{project_id}/compatibility/retry", response_model=BaseResponse)
async def retry_status(project_id: int, user: User = Depends(get_current_identity), db: AsyncSession = Depends(get_db)):
    if not user.is_superuser:
        raise HTTPException(status_code=403, detail="仅系统管理员可重试项目兼容任务")
    await _project_access(db, project_id, user)
    return await _status_call(db, compatibility.retry, project_id)

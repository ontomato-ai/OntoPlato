from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.deps import require_permission
from app.models import User
from app.exceptions import NotFoundException
from app.schemas_base import BaseResponse
from app.services.project_settings_snapshot_service import project_settings_snapshot_service

router = APIRouter(prefix="/projects/{project_id}/settings/snapshot", tags=["项目设置快照"])

@router.get("", response_model=BaseResponse)
async def get_project_settings_snapshot(
    project_id: int,
    current_user: User = Depends(require_permission("project.settings.view")),
    db: AsyncSession = Depends(get_db),
):
    """获取项目设置聚合快照"""
    snapshot = await project_settings_snapshot_service.get_snapshot(db, project_id)
    if not snapshot:
        raise NotFoundException("Project", project_id)
    return BaseResponse.ok(data=snapshot)

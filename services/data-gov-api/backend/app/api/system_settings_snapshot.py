from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.deps import require_permission
from app.models import User
from app.schemas_base import BaseResponse
from app.services.system_settings_snapshot_service import system_settings_snapshot_service

router = APIRouter(prefix="/system/settings/snapshot", tags=["系统设置快照"])

@router.get("", response_model=BaseResponse)
async def get_system_settings_snapshot(
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """获取系统设置聚合快照"""
    snapshot = await system_settings_snapshot_service.get_snapshot(db)
    return BaseResponse.ok(data=snapshot)

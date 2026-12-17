from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_, func
from app.database import get_db
from app.deps import require_permission
from app.models import User, AuditLog
from app.schemas_base import BaseResponse
from typing import Optional

router = APIRouter(prefix="/projects/{project_id}/setting-audits", tags=["项目设置审计"])

@router.get("", response_model=BaseResponse)
async def list_project_setting_audits(
    project_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    module: Optional[str] = None,
    current_user: User = Depends(require_permission("project.settings.audit.view")),
    db: AsyncSession = Depends(get_db),
):
    """获取项目设置审计日志"""
    conditions = [
        AuditLog.resource_id == project_id,
        AuditLog.resource_type == "project"  # 或细分 resource_type
    ]
    if module:
        conditions.append(AuditLog.module == module)
        
    where_clause = and_(*conditions)
    
    total = await db.scalar(select(func.count(AuditLog.id)).where(where_clause))
    
    offset = (page - 1) * page_size
    result = await db.execute(
        select(AuditLog).where(where_clause).order_by(AuditLog.created_at.desc()).offset(offset).limit(page_size)
    )
    
    items = [
        {
            "id": item.id,
            "user_id": item.user_id,
            "action": item.action,
            "module": item.module,
            "resource_type": item.resource_type,
            "resource_id": item.resource_id,
            "old_value": item.old_value,
            "new_value": item.new_value,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        }
        for item in result.scalars().all()
    ]
    
    return BaseResponse.ok(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size
    })

"""审计日志 API"""
from typing import List, Optional
from datetime import datetime
from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_
from app.database import get_db
from app.models import AuditLog, User
from app.schemas.roles import AuditLogResponse
from app.schemas import PaginatedResponse
from app.deps import get_current_user, require_permission
from app.exceptions import ForbiddenException, NotFoundException
from app.models.roles import Role, UserRole
from app.schemas_base import BaseResponse

router = APIRouter(prefix="/audit-logs", tags=["审计日志"])


async def require_audit_access_when_three_admin_mode(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    """用户 2026-09-30：**三员分立**开启时，审计日志只归「审计管理员」。

    - 开关**默认关闭**：关闭时本依赖**直接放行**，系统行为与以前完全一致；
    - 开启时：即使持有 `audit.view`（例如系统管理员）也**必须**额外具备 `audit_admin` 角色，
      实现"审计独立、三员相互制约"（等保「安全审计」）；超管同样受约束，保证职责分离。
    - 用**鉴权层**而不是删权限实现 —— 因为启动播种会把"删掉的权限"当成期望状态固化，关掉开关就回不来。
    """
    from services.security_policy import is_three_admin_mode

    if not await is_three_admin_mode(db):
        return

    result = await db.execute(
        select(Role.code)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == current_user.id)
    )
    role_codes = {str(code) for code in result.scalars().all()}
    if "audit_admin" not in role_codes:
        raise ForbiddenException("三员分立已启用：审计日志仅「审计管理员」可查看")


@router.get("", response_model=PaginatedResponse)
async def list_audit_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    user_id: int = None,
    action: str = None,
    module: str = None,
    resource_type: str = None,
    resource_id: int = None,
    start_date: datetime = None,
    end_date: datetime = None,
    current_user: User = Depends(require_permission("audit.view", ("system", None))),
    # 用户 2026-09-30：三员分立开启时，仅「审计管理员」可读审计（开关关闭时此依赖直接放行）。
    _three_admin_gate: None = Depends(require_audit_access_when_three_admin_mode),
    db: AsyncSession = Depends(get_db),
):
    """获取审计日志列表（分页）"""
    conditions = []
    if user_id:
        conditions.append(AuditLog.user_id == user_id)
    if action:
        conditions.append(AuditLog.action == action)
    if module:
        conditions.append(AuditLog.module == module)
    if resource_type:
        conditions.append(AuditLog.resource_type == resource_type)
    if resource_id:
        conditions.append(AuditLog.resource_id == resource_id)
    if start_date:
        conditions.append(AuditLog.created_at >= start_date)
    if end_date:
        conditions.append(AuditLog.created_at <= end_date)

    where_clause = and_(*conditions) if conditions else True

    count_result = await db.execute(
        select(func.count(AuditLog.id)).where(where_clause)
    )
    total = count_result.scalar() or 0

    offset = (page - 1) * page_size
    result = await db.execute(
        select(AuditLog)
        .where(where_clause)
        .options()
        .order_by(AuditLog.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )
    logs = result.scalars().all()

    user_ids = list(set(l.user_id for l in logs if l.user_id))
    user_map = {}
    if user_ids:
        user_result = await db.execute(select(User).where(User.id.in_(user_ids)))
        for u in user_result.scalars().all():
            user_map[u.id] = u

    items = []
    for log in logs:
        user = user_map.get(log.user_id)
        items.append(AuditLogResponse(
            id=log.id,
            user_id=log.user_id,
            action=log.action,
            module=log.module,
            resource_type=log.resource_type,
            resource_id=log.resource_id,
            old_value=log.old_value,
            new_value=log.new_value,
            ip_address=log.ip_address,
            user_agent=log.user_agent,
            created_at=log.created_at,
            user_username=user.username if user else None,
            user_full_name=user.full_name if user else None,
        ))

    return PaginatedResponse(
        total=total,
        page=page,
        page_size=page_size,
        items=items,
    )


@router.get("/{log_id}", response_model=AuditLogResponse)
async def get_audit_log(
    log_id: int,
    current_user: User = Depends(require_permission("audit.view", ("system", None))),
    # 用户 2026-09-30：三员分立开启时，仅「审计管理员」可读审计（开关关闭时此依赖直接放行）。
    _three_admin_gate: None = Depends(require_audit_access_when_three_admin_mode),
    db: AsyncSession = Depends(get_db),
):
    """获取审计日志详情"""
    result = await db.execute(select(AuditLog).where(AuditLog.id == log_id))
    log = result.scalar_one_or_none()
    if not log:
        raise NotFoundException("AuditLog", log_id)

    user = None
    if log.user_id:
        user_result = await db.execute(select(User).where(User.id == log.user_id))
        user = user_result.scalar_one_or_none()

    return AuditLogResponse(
        id=log.id,
        user_id=log.user_id,
        action=log.action,
        module=log.module,
        resource_type=log.resource_type,
        resource_id=log.resource_id,
        old_value=log.old_value,
        new_value=log.new_value,
        ip_address=log.ip_address,
        user_agent=log.user_agent,
        created_at=log.created_at,
        user_username=user.username if user else None,
        user_full_name=user.full_name if user else None,
    )


@router.get("/stats/summary")
async def get_audit_summary(
    days: int = Query(7, ge=1, le=90),
    current_user: User = Depends(require_permission("audit.view", ("system", None))),
    # 用户 2026-09-30：三员分立开启时，仅「审计管理员」可读审计（开关关闭时此依赖直接放行）。
    _three_admin_gate: None = Depends(require_audit_access_when_three_admin_mode),
    db: AsyncSession = Depends(get_db),
):
    """获取审计统计摘要"""
    from datetime import timedelta

    start_date = datetime.now() - timedelta(days=days)

    action_result = await db.execute(
        select(AuditLog.action, func.count(AuditLog.id))
        .where(AuditLog.created_at >= start_date)
        .group_by(AuditLog.action)
        .order_by(func.count(AuditLog.id).desc())
        .limit(20)
    )

    module_result = await db.execute(
        select(AuditLog.module, func.count(AuditLog.id))
        .where(AuditLog.created_at >= start_date, AuditLog.module.isnot(None))
        .group_by(AuditLog.module)
        .order_by(func.count(AuditLog.id).desc())
    )

    user_result = await db.execute(
        select(AuditLog.user_id, func.count(AuditLog.id))
        .where(AuditLog.created_at >= start_date, AuditLog.user_id.isnot(None))
        .group_by(AuditLog.user_id)
        .order_by(func.count(AuditLog.id).desc())
        .limit(10)
    )

    total_result = await db.execute(
        select(func.count(AuditLog.id)).where(AuditLog.created_at >= start_date)
    )
    total = total_result.scalar() or 0

    return BaseResponse.ok(data={
        "total": total,
        "period_days": days,
        "by_action": [{"action": r[0], "count": r[1]} for r in action_result.all()],
        "by_module": [{"module": r[0], "count": r[1]} for r in module_result.all()],
    })

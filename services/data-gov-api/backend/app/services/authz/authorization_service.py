"""统一功能授权服务"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import ForbiddenException
from app.models import Domain, ProjectMember, User
from app.services.authz.casbin_service import CasbinService
from app.services.authz.constants import DEFAULT_ACTION, DOMAIN_SCOPE, PROJECT_SCOPE, canonical_permission_code
from app.services.authz.scope_resolver import normalize_scope


class AuthorizationService:
    """统一封装 membership 校验与 Casbin 判定"""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.casbin_service = CasbinService(db)

    async def is_project_member(self, user_id: int, project_id: int) -> bool:
        result = await self.db.execute(
            select(ProjectMember.id).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user_id,
            )
        )
        return result.scalar_one_or_none() is not None

    async def resolve_domain_project_id(self, domain_id: int) -> int | None:
        result = await self.db.execute(select(Domain.project_id).where(Domain.id == domain_id))
        return result.scalar_one_or_none()

    async def ensure_scope_membership(self, user: User, scope_type: str, scope_id: int | None) -> None:
        """项目和域权限必须依附于项目 membership"""
        if user.is_superuser or scope_type == "system" or scope_id is None:
            return
        if scope_type == PROJECT_SCOPE:
            if not await self.is_project_member(user.id, scope_id):
                raise ForbiddenException("当前用户不是该项目成员")
            return
        if scope_type == DOMAIN_SCOPE:
            project_id = await self.resolve_domain_project_id(scope_id)
            if project_id is None:
                raise ForbiddenException("目标域不存在")
            if not await self.is_project_member(user.id, project_id):
                raise ForbiddenException("当前用户不是该域所属项目的成员")

    async def has_permission(
        self,
        user: User,
        permission_code: str,
        scope_type: str | None = None,
        scope_id: int | None = None,
        action: str = DEFAULT_ACTION,
    ) -> bool:
        """统一权限判断入口"""
        scope_type, scope_id = normalize_scope(scope_type, scope_id)
        permission_code = canonical_permission_code(permission_code)
        if user.is_superuser:
            return True
        await self.ensure_scope_membership(user, scope_type, scope_id)
        return await self.casbin_service.enforce(
            user_id=user.id,
            permission_code=permission_code,
            scope_type=scope_type,
            scope_id=scope_id,
            action=action,
        )

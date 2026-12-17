"""Casbin 授权服务"""

from pathlib import Path
import casbin
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Permission, Role, RolePermission, UserRole
from app.services.authz.constants import DEFAULT_ACTION, SYSTEM_SCOPE
from app.services.authz.scope_resolver import build_domain_key


class CasbinService:
    """基于数据库事实源的内存授权判定服务"""

    def __init__(self, db: AsyncSession):
        self.db = db
        model_path = Path(__file__).with_suffix("").parent / "models" / "rbac_domain_model.conf"
        self.enforcer = casbin.Enforcer(str(model_path))
        self.enforcer.enable_auto_save(False)

    async def reload_from_db(self) -> None:
        """从数据库重建策略"""
        self.enforcer.clear_policy()

        role_permissions_result = await self.db.execute(
            select(Role.code, Role.level, Permission.code, Permission.action)
            .join(RolePermission, RolePermission.role_id == Role.id)
            .join(Permission, Permission.id == RolePermission.permission_id)
            .where(Role.is_active == True, Permission.is_active == True)
        )
        for role_code, role_level, permission_code, action in role_permissions_result.all():
            domain = SYSTEM_SCOPE if role_level == SYSTEM_SCOPE else role_level
            resolved_action = action or DEFAULT_ACTION
            self.enforcer.add_policy(
                f"role:{role_code}",
                domain,
                permission_code,
                resolved_action,
            )
            # 兼容当前主线接口普遍只按 permission_code 判定、未显式传 action 的情况。
            if resolved_action != DEFAULT_ACTION:
                self.enforcer.add_policy(
                    f"role:{role_code}",
                    domain,
                    permission_code,
                    DEFAULT_ACTION,
                )

        user_roles_result = await self.db.execute(
            select(UserRole.user_id, UserRole.scope_type, UserRole.scope_id, Role.code)
            .join(Role, UserRole.role_id == Role.id)
            .where(Role.is_active == True)
        )
        for user_id, scope_type, scope_id, role_code in user_roles_result.all():
            self.enforcer.add_grouping_policy(
                f"user:{user_id}",
                f"role:{role_code}",
                build_domain_key(scope_type, scope_id),
            )

    async def enforce(
        self,
        user_id: int,
        permission_code: str,
        scope_type: str | None,
        scope_id: int | None,
        action: str = DEFAULT_ACTION,
    ) -> bool:
        """执行功能权限判定"""
        await self.reload_from_db()
        subject = f"user:{user_id}"
        domain = build_domain_key(scope_type, scope_id)
        return bool(self.enforcer.enforce(subject, domain, permission_code, action))

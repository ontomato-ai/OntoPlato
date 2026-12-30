"""前端权限快照服务"""

from collections import defaultdict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Permission, ProjectMember, Role, RolePermission, User, UserRole
from app.services.authz.constants import with_permission_aliases


class SnapshotService:
    """生成前端可直接消费的权限快照"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def build_for_user(self, user: User) -> dict:
        bindings_result = await self.db.execute(
            select(UserRole.scope_type, UserRole.scope_id, Permission.code)
            .join(Role, UserRole.role_id == Role.id)
            .join(RolePermission, RolePermission.role_id == Role.id)
            .join(Permission, Permission.id == RolePermission.permission_id)
            .where(UserRole.user_id == user.id, Role.is_active == True, Permission.is_active == True)
        )

        system_permissions: set[str] = set()
        project_permissions: dict[str, set[str]] = defaultdict(set)
        domain_permissions: dict[str, set[str]] = defaultdict(set)

        for scope_type, scope_id, permission_code in bindings_result.all():
            if scope_type == "system" or scope_type is None:
                system_permissions.add(permission_code)
            elif scope_type == "project" and scope_id is not None:
                project_permissions[str(scope_id)].add(permission_code)
            elif scope_type == "domain" and scope_id is not None:
                domain_permissions[str(scope_id)].add(permission_code)

        project_members_result = await self.db.execute(
            select(ProjectMember.project_id).where(ProjectMember.user_id == user.id)
        )
        memberships = [row[0] for row in project_members_result.all()]

        return {
            "current_user": {
                "id": user.id,
                "username": user.username,
                "full_name": user.full_name,
                "email": user.email,
                "is_superuser": user.is_superuser,
                "status": user.status,
                "must_change_password": user.must_change_password,
                "department_id": user.department_id,
                "token_version": user.token_version,
            },
            "system_permissions": sorted(with_permission_aliases(system_permissions)),
            "project_permissions": {key: sorted(with_permission_aliases(value)) for key, value in project_permissions.items()},
            "domain_permissions": {key: sorted(with_permission_aliases(value)) for key, value in domain_permissions.items()},
            "memberships": {
                "projects": memberships,
                "domains": sorted(int(key) for key in domain_permissions.keys()),
            },
            "data_access_summary": {
                "project_ids": memberships,
                "domain_ids": sorted(int(key) for key in domain_permissions.keys()),
            },
            "meta": {
                "policy_version": 1,
            },
        }


async def resolve_harness_tool_authorization(
    db: AsyncSession,
    *,
    user_id: int | None,
    project_id: int | None,
) -> dict[str, object]:
    """Resolve the canonical RBAC sets used by the Harness tool registry."""
    empty = {
        "system_permissions": set(),
        "project_permissions": set(),
        "is_superuser": False,
    }
    if not user_id:
        return empty
    try:
        user = await db.get(User, int(user_id))
        if user is None:
            return empty
        snapshot = await SnapshotService(db).build_for_user(user)
        project_permissions = {}
        if project_id is not None:
            project_permissions = (
                snapshot.get("project_permissions", {}).get(str(int(project_id)), {})
            )
        return {
            "system_permissions": set(snapshot.get("system_permissions") or []),
            "project_permissions": set(project_permissions or []),
            "is_superuser": bool(user.is_superuser),
        }
    except Exception:
        return empty

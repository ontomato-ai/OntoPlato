"""Namespace validation and project-binding orchestration for SSO entries."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import (
    BadRequestException,
    ConflictException,
    ForbiddenException,
    NotFoundException,
    UnauthorizedException,
)
from app.models import (
    AuditLog,
    ExternalNamespaceBinding,
    Project,
    ProjectMember,
    SsoTicket,
    User,
)
from app.services.authz.authorization_service import AuthorizationService
from app.time_utils import utc_now


@dataclass(frozen=True)
class EntryResolution:
    status: str
    target_path: str
    namespace: str
    class_path: str | None = None
    class_name: str | None = None
    binding_id: int | None = None
    binding_version: int | None = None
    binding_status: str | None = None
    project_id: int | None = None
    project_name: str | None = None
    can_bind: bool = False
    can_rebind: bool = False
    can_change_status: bool = False
    can_view_history: bool = False


def normalize_root_namespace(value: str | None) -> str:
    """Normalize an upstream namespace without imposing its naming convention.

    Wenshu owns the namespace vocabulary. We only trim transport padding and
    reject values that cannot be safely persisted or displayed. The trimmed
    value is also the exact matching key, so case and all other inner
    characters remain significant.
    """
    namespace = str(value or "").strip()
    if not namespace:
        raise BadRequestException("命名空间不能为空")
    if len(namespace) > 100:
        raise BadRequestException("命名空间长度不能超过 100 个字符")
    if any(ord(character) < 32 or ord(character) == 127 for character in namespace):
        raise BadRequestException("命名空间不能包含控制字符")
    return namespace


def validate_class_context(
    namespace: str,
    class_path: str | None,
    class_name: str | None,
) -> tuple[str | None, str | None]:
    """Validate optional locator data while keeping namespace authoritative."""
    resolved_path = str(class_path).strip() if class_path is not None else None
    resolved_name = str(class_name).strip() if class_name is not None else None
    resolved_path = resolved_path or None
    resolved_name = resolved_name or None
    if resolved_path and not (
        resolved_path == namespace or resolved_path.startswith(f"{namespace}/")
    ):
        return None, None
    return resolved_path, resolved_name


class ExternalNamespaceBindingService:
    """Resolve authenticated entry contexts against authoritative bindings."""

    def __init__(self, db: AsyncSession):
        self.db = db

    @staticmethod
    def _entry_page_path(ticket: SsoTicket) -> str:
        return (
            "/integrations/wenshu/ontology-modeling"
            f"?entry_context={ticket.entry_context_id}"
        )

    async def _binding_for_ticket(
        self,
        ticket: SsoTicket,
    ) -> tuple[ExternalNamespaceBinding | None, Project | None]:
        result = await self.db.execute(
            select(ExternalNamespaceBinding, Project)
            .join(Project, Project.id == ExternalNamespaceBinding.project_id)
            .where(
                ExternalNamespaceBinding.provider == ticket.provider,
                ExternalNamespaceBinding.normalized_namespace
                == ticket.normalized_namespace,
            )
        )
        row = result.one_or_none()
        return row if row is not None else (None, None)

    async def _can_access_project(self, user: User, project_id: int) -> bool:
        if user.is_superuser:
            return True
        member_id = await self.db.scalar(
            select(ProjectMember.id).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user.id,
            )
        )
        return member_id is not None

    async def _has_permission(
        self,
        user: User,
        permission_code: str,
        scope_type: str,
        scope_id: int | None,
    ) -> bool:
        try:
            return await AuthorizationService(self.db).has_permission(
                user=user,
                permission_code=permission_code,
                scope_type=scope_type,
                scope_id=scope_id,
            )
        except ForbiddenException:
            return False

    async def _can_manage_project(self, user: User, project_id: int) -> bool:
        if await self._has_permission(
            user,
            "system.notification.manage",
            "system",
            None,
        ):
            return True
        return await self._has_permission(user, "project.edit", "project", project_id)

    async def _require_system_manager(self, user: User) -> None:
        if not await self._has_permission(
            user,
            "system.notification.manage",
            "system",
            None,
        ):
            raise ForbiddenException("缺少系统集成管理权限")

    async def _capabilities(
        self,
        user: User,
        binding: ExternalNamespaceBinding | None,
    ) -> dict[str, bool]:
        system_manager = await self._has_permission(
            user,
            "system.notification.manage",
            "system",
            None,
        )
        can_bind = False
        if binding is None:
            can_bind = system_manager
            if not can_bind:
                project_ids = (await self.db.scalars(
                    select(Project.id)
                    .join(ProjectMember, ProjectMember.project_id == Project.id)
                    .where(
                        Project.status == "active",
                        ProjectMember.user_id == user.id,
                    )
                )).all()
                for project_id in project_ids:
                    if await self._has_permission(
                        user,
                        "project.edit",
                        "project",
                        project_id,
                    ):
                        can_bind = True
                        break
        return {
            "can_bind": can_bind,
            "can_rebind": bool(binding is not None and system_manager),
            "can_change_status": bool(binding is not None and system_manager),
            "can_view_history": bool(binding is not None and system_manager),
        }

    async def _project_or_404(self, project_id: int) -> Project:
        project = await self.db.get(Project, project_id)
        if project is None or project.status != "active":
            raise NotFoundException("Project", project_id)
        return project

    def _add_audit(
        self,
        *,
        action: str,
        user: User,
        binding: ExternalNamespaceBinding,
        old_value: dict | None,
        new_value: dict,
    ) -> None:
        self.db.add(AuditLog(
            user_id=user.id,
            action=action,
            module="系统设置",
            resource_type="external_namespace_binding",
            resource_id=binding.id,
            old_value=old_value,
            new_value=new_value,
        ))

    async def resolve_entry(self, ticket: SsoTicket, user: User) -> EntryResolution:
        if ticket.local_user_id != user.id:
            raise ForbiddenException("入口上下文不属于当前登录用户")
        if not ticket.entry_context_id:
            raise UnauthorizedException("入口上下文无效或已过期")

        binding, project = await self._binding_for_ticket(ticket)
        capabilities = await self._capabilities(user, binding)
        if binding is None or project is None:
            return EntryResolution(
                status="unbound",
                target_path=self._entry_page_path(ticket),
                namespace=str(ticket.namespace or ""),
                class_path=ticket.class_path,
                class_name=ticket.class_name,
                **capabilities,
            )

        common = {
            "target_path": self._entry_page_path(ticket),
            "namespace": str(ticket.namespace or ""),
            "class_path": ticket.class_path,
            "class_name": ticket.class_name,
            "binding_id": binding.id,
            "binding_version": binding.version,
            "binding_status": binding.status,
            "project_id": project.id,
            "project_name": project.name,
            **capabilities,
        }
        if binding.status == "disabled":
            return EntryResolution(status="disabled", **common)
        if not await self._can_access_project(user, project.id):
            return EntryResolution(status="forbidden", **common)
        return EntryResolution(
            status="ready",
            target_path=(
                f"/project/{project.id}/workbench?view=ontology"
                f"&entry_context={ticket.entry_context_id}"
            ),
            **{key: value for key, value in common.items() if key != "target_path"},
        )

    async def get_entry_context(
        self,
        entry_context_id: str,
        user: User,
    ) -> EntryResolution:
        ticket = await self.db.scalar(
            select(SsoTicket).where(SsoTicket.entry_context_id == entry_context_id)
        )
        if (
            ticket is None
            or ticket.used_at is None
            or ticket.entry_context_expires_at is None
            or ticket.entry_context_expires_at < utc_now()
        ):
            raise UnauthorizedException("入口上下文无效或已过期")
        return await self.resolve_entry(ticket, user)

    async def list_eligible_projects(
        self,
        entry_context_id: str,
        user: User,
    ) -> list[dict]:
        await self.get_entry_context(entry_context_id, user)
        return await self.list_manageable_projects(user)

    async def list_manageable_projects(self, user: User) -> list[dict]:
        """当前用户可进入的项目（超管=全部 active；其他人=成员且有编辑权限）。

        问数跳转落点用它：一个人可能有多个项目，此时不猜，交给「选择项目」页。
        """

        if await self._has_permission(
            user,
            "system.notification.manage",
            "system",
            None,
        ):
            projects = (await self.db.scalars(
                select(Project).where(Project.status == "active").order_by(Project.name)
            )).all()
        else:
            projects = (await self.db.scalars(
                select(Project)
                .join(ProjectMember, ProjectMember.project_id == Project.id)
                .where(
                    Project.status == "active",
                    ProjectMember.user_id == user.id,
                )
                .order_by(Project.name)
            )).all()
            projects = [
                project
                for project in projects
                if await self._has_permission(
                    user,
                    "project.edit",
                    "project",
                    project.id,
                )
            ]
        return [{"id": project.id, "name": project.name} for project in projects]

    async def bind(
        self,
        entry_context_id: str,
        user: User,
        project_id: int,
        metadata: dict | None,
    ) -> EntryResolution:
        context = await self.get_entry_context(entry_context_id, user)
        if context.status != "unbound":
            raise ConflictException("命名空间已绑定，请刷新后重试")
        if not await self._can_manage_project(user, project_id):
            raise ForbiddenException("缺少目标项目的编辑权限")
        project = await self._project_or_404(project_id)
        ticket = await self.db.scalar(
            select(SsoTicket).where(SsoTicket.entry_context_id == entry_context_id)
        )
        binding = ExternalNamespaceBinding(
            provider=ticket.provider,
            namespace=ticket.namespace,
            normalized_namespace=ticket.normalized_namespace,
            project_id=project.id,
            status="active",
            bound_by=user.id,
            updated_by=user.id,
            metadata_json=dict(metadata or {}),
        )
        self.db.add(binding)
        await self.db.flush()
        self._add_audit(
            action="external_namespace_binding.bind",
            user=user,
            binding=binding,
            old_value=None,
            new_value={
                "provider": binding.provider,
                "namespace": binding.namespace,
                "project_id": binding.project_id,
                "status": binding.status,
                "version": binding.version,
                "metadata": binding.metadata_json,
            },
        )
        await self.db.flush()
        return await self.resolve_entry(ticket, user)

    async def rebind(
        self,
        entry_context_id: str,
        user: User,
        project_id: int,
        version: int,
        reason: str,
        confirmed: bool,
    ) -> EntryResolution:
        await self.get_entry_context(entry_context_id, user)
        await self._require_system_manager(user)
        reason = str(reason or "").strip()
        if not confirmed or not reason:
            raise BadRequestException("改绑需要确认并填写原因")
        await self._project_or_404(project_id)
        ticket = await self.db.scalar(
            select(SsoTicket).where(SsoTicket.entry_context_id == entry_context_id)
        )
        binding, _project = await self._binding_for_ticket(ticket)
        if binding is None:
            raise ConflictException("命名空间尚未绑定")
        old_value = {
            "project_id": binding.project_id,
            "status": binding.status,
            "version": binding.version,
        }
        result = await self.db.execute(
            update(ExternalNamespaceBinding)
            .where(
                ExternalNamespaceBinding.id == binding.id,
                ExternalNamespaceBinding.version == version,
            )
            .values(
                project_id=project_id,
                updated_by=user.id,
                updated_at=utc_now(),
                version=version + 1,
            )
        )
        if result.rowcount != 1:
            raise ConflictException("绑定版本已变化，请刷新后重试")
        await self.db.refresh(binding)
        self._add_audit(
            action="external_namespace_binding.rebind",
            user=user,
            binding=binding,
            old_value=old_value,
            new_value={
                "project_id": binding.project_id,
                "status": binding.status,
                "version": binding.version,
                "reason": reason,
            },
        )
        await self.db.flush()
        return await self.resolve_entry(ticket, user)

    async def change_status(
        self,
        entry_context_id: str,
        user: User,
        status: str,
        version: int,
        reason: str,
    ) -> EntryResolution:
        await self.get_entry_context(entry_context_id, user)
        await self._require_system_manager(user)
        if status not in {"active", "disabled"}:
            raise BadRequestException("绑定状态无效")
        reason = str(reason or "").strip()
        if not reason:
            raise BadRequestException("状态变更原因不能为空")
        ticket = await self.db.scalar(
            select(SsoTicket).where(SsoTicket.entry_context_id == entry_context_id)
        )
        binding, _project = await self._binding_for_ticket(ticket)
        if binding is None:
            raise ConflictException("命名空间尚未绑定")
        old_value = {"status": binding.status, "version": binding.version}
        result = await self.db.execute(
            update(ExternalNamespaceBinding)
            .where(
                ExternalNamespaceBinding.id == binding.id,
                ExternalNamespaceBinding.version == version,
            )
            .values(
                status=status,
                updated_by=user.id,
                updated_at=utc_now(),
                version=version + 1,
            )
        )
        if result.rowcount != 1:
            raise ConflictException("绑定版本已变化，请刷新后重试")
        await self.db.refresh(binding)
        self._add_audit(
            action="external_namespace_binding.status_change",
            user=user,
            binding=binding,
            old_value=old_value,
            new_value={
                "status": binding.status,
                "version": binding.version,
                "reason": reason,
            },
        )
        await self.db.flush()
        return await self.resolve_entry(ticket, user)

    async def get_binding_history(
        self,
        entry_context_id: str,
        user: User,
    ) -> list[dict]:
        await self.get_entry_context(entry_context_id, user)
        await self._require_system_manager(user)
        ticket = await self.db.scalar(
            select(SsoTicket).where(SsoTicket.entry_context_id == entry_context_id)
        )
        binding, _project = await self._binding_for_ticket(ticket)
        if binding is None:
            return []
        logs = (await self.db.scalars(
            select(AuditLog)
            .where(
                AuditLog.resource_type == "external_namespace_binding",
                AuditLog.resource_id == binding.id,
            )
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        )).all()
        return [
            {
                "id": log.id,
                "action": log.action,
                "user_id": log.user_id,
                "old_value": log.old_value,
                "new_value": log.new_value,
                "created_at": log.created_at,
            }
            for log in logs
        ]

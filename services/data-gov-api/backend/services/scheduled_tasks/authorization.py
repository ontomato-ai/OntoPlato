"""Current authorization and resource checks for unattended plan execution."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, File, OntologyModel, Project, User
from app.models.business_question import BusinessQuestion
from app.models.knowledge_v2 import KnowledgeSource
from app.models.scheduled_task import (
    ScheduledTaskAuthorizationRevision,
    ScheduledTaskPlan,
)
from app.exceptions import ForbiddenException
from app.services.authz.authorization_service import AuthorizationService
from services.scheduled_tasks.templates import (
    HIGH_RISK_CAPABILITIES,
    get_template,
)


RESOURCE_PERMISSIONS = {
    "project": "project.view",
    "ontology": "ontology.view",
    "datasource": "datasource.manage",
    "document": "datasource.manage",
    "knowledge_source": "datasource.manage",
    "business_question": "ontology.view",
}

CAPABILITY_PERMISSIONS = {
    "delete_project_resources": "project.edit",
    "modify_existing_structure": "ontology.model.edit",
    "confirm_ontology_version": "ontology.version.confirm",
    "publish_ontology": "ontology.publish",
    "run_external_sync": "release.batch.run",
}


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    code: str | None = None
    reason: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


def _blocked(
    code: str,
    reason: str,
    **details: Any,
) -> AuthorizationDecision:
    return AuthorizationDecision(
        allowed=False,
        code=code,
        reason=reason,
        details=details,
    )


async def validate_plan_execution(
    db: AsyncSession,
    plan: ScheduledTaskPlan,
    *,
    authorization_service: AuthorizationService | None = None,
) -> AuthorizationDecision:
    owner_id = getattr(plan, "owner_user_id", None)
    owner = await db.get(User, owner_id) if owner_id is not None else None
    if owner is None:
        return _blocked("owner_missing", "计划责任人不存在或已被删除。")
    if not bool(getattr(owner, "is_active", False)) or str(
        getattr(owner, "status", "") or ""
    ) not in {"active", "pending_initial_password"}:
        return _blocked("owner_inactive", "计划责任人当前不可用。")

    project_id = int(plan.project_id)
    authz = authorization_service or AuthorizationService(db)
    if not await authz.is_project_member(int(owner.id), project_id):
        return _blocked(
            "project_membership_missing",
            "计划责任人已不是当前项目成员。",
        )

    try:
        template = get_template(str(plan.template_key or ""))
    except ValueError:
        return _blocked("template_invalid", "计划引用的任务模板已失效。")

    revision_id = getattr(plan, "authorization_revision_id", None)
    revision = (
        await db.get(ScheduledTaskAuthorizationRevision, revision_id)
        if revision_id is not None
        else None
    )
    if revision is None:
        return _blocked(
            "authorization_revision_missing",
            "计划缺少可审计的无人值守授权版本。",
        )

    expected_revision_id = getattr(plan, "authorization_revision_id", None)
    if int(getattr(revision, "id", -1)) != int(expected_revision_id or -1):
        return _blocked(
            "authorization_revision_stale",
            "运行绑定的无人值守授权版本已失效。",
        )

    raw_planned_capabilities = _raw_capabilities(
        getattr(plan, "authorized_capabilities", None)
    )
    raw_revision_capabilities = _raw_capabilities(
        getattr(revision, "authorized_capabilities", None)
    )
    invalid_capabilities = sorted(
        (raw_planned_capabilities | raw_revision_capabilities) - HIGH_RISK_CAPABILITIES
    )
    if invalid_capabilities:
        capability = invalid_capabilities[0]
        return _blocked(
            "authorization_capability_invalid",
            f"计划包含未登记的无人值守授权项 {capability}。",
            capability=capability,
        )
    planned_capabilities = raw_planned_capabilities
    revision_capabilities = raw_revision_capabilities
    if (
        int(getattr(revision, "plan_id", -1)) != int(plan.id)
        or int(getattr(revision, "project_id", -1)) != project_id
        or revision_capabilities != planned_capabilities
    ):
        return _blocked(
            "authorization_revision_stale",
            "计划配置与当前无人值守授权版本不一致。",
        )

    requested_capabilities = set(template.risk_capabilities)
    entry_context = (
        plan.entry_context
        if isinstance(getattr(plan, "entry_context", None), dict)
        else {}
    )
    for key in (
        "required_capabilities",
        "requested_capabilities",
        "high_risk_capabilities",
    ):
        requested_capabilities.update(_normalized_capabilities(entry_context.get(key)))
    requested_capabilities.intersection_update(HIGH_RISK_CAPABILITIES)
    missing_capabilities = sorted(requested_capabilities - revision_capabilities)
    if missing_capabilities:
        capability = missing_capabilities[0]
        return _blocked(
            "explicit_authorization_missing",
            f"高风险操作 {capability} 未获得逐项预授权。",
            capability=capability,
        )

    permissions = list(template.required_permissions)
    permissions.extend(
        RESOURCE_PERMISSIONS.get(str(ref.get("resource_type") or "").strip())
        for ref in _resource_refs(plan)
    )
    permissions.extend(
        CAPABILITY_PERMISSIONS.get(capability)
        for capability in sorted(planned_capabilities)
    )
    for permission_code in _unique_non_empty(permissions):
        try:
            allowed = await authz.has_permission(
                user=owner,
                permission_code=permission_code,
                scope_type="project",
                scope_id=project_id,
            )
        except ForbiddenException:
            return _blocked(
                "project_membership_missing",
                "计划责任人在校验期间失去项目成员资格。",
            )
        if not allowed:
            return _blocked(
                "permission_missing",
                f"计划责任人缺少当前权限 {permission_code}。",
                permission_code=permission_code,
            )

    for ref in _resource_refs(plan):
        resource_type = str(ref.get("resource_type") or "").strip()
        resource_id = str(ref.get("resource_id") or "").strip()
        resource = await _load_resource(
            db,
            resource_type=resource_type,
            resource_id=resource_id,
            project_id=project_id,
        )
        if resource is None:
            return _blocked(
                "resource_missing",
                f"计划引用的资源 {resource_type}:{resource_id} 不存在。",
                resource_type=resource_type,
                resource_id=resource_id,
            )
        resource_project_id = (
            getattr(resource, "id", None)
            if resource_type == "project"
            else getattr(resource, "project_id", None)
        )
        if int(resource_project_id or -1) != project_id:
            return _blocked(
                "resource_project_mismatch",
                f"计划引用的资源 {resource_type}:{resource_id} 不属于当前项目。",
                resource_type=resource_type,
                resource_id=resource_id,
            )
        if resource_type == "document" and (
            not bool(getattr(resource, "is_active", False))
            or getattr(resource, "deleted_at", None) is not None
        ):
            return _blocked(
                "resource_missing",
                f"计划引用的资源 {resource_type}:{resource_id} 已失效。",
                resource_type=resource_type,
                resource_id=resource_id,
            )

    return AuthorizationDecision(allowed=True)


def _resource_refs(plan: ScheduledTaskPlan) -> list[dict[str, Any]]:
    raw = getattr(plan, "resource_refs", None)
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def _normalized_capabilities(values: Any) -> set[str]:
    return _raw_capabilities(values) & HIGH_RISK_CAPABILITIES


def _raw_capabilities(values: Any) -> set[str]:
    if not isinstance(values, (list, tuple, set, frozenset)):
        return set()
    return {str(value or "").strip() for value in values if str(value or "").strip()}


def _unique_non_empty(values: list[str | None]) -> list[str]:
    return list(
        dict.fromkeys(
            str(value or "").strip() for value in values if str(value or "").strip()
        )
    )


async def _load_resource(
    db: AsyncSession,
    *,
    resource_type: str,
    resource_id: str,
    project_id: int,
) -> Any | None:
    if resource_type == "project":
        try:
            referenced_project_id = int(resource_id)
        except (TypeError, ValueError):
            return None
        return await db.get(Project, referenced_project_id)

    model = {
        "ontology": OntologyModel,
        "datasource": DataSource,
        "knowledge_source": KnowledgeSource,
    }.get(resource_type)
    if model is not None:
        identity = _integer_identity(resource_id)
        return await db.get(model, identity) if identity is not None else None

    if resource_type == "document":
        identity = _integer_identity(resource_id)
        if identity is not None:
            resource = await db.get(File, identity)
            if resource is not None:
                return resource
        return await db.scalar(select(File).where(File.file_id == resource_id))

    if resource_type == "business_question":
        identity = _integer_identity(resource_id)
        if identity is not None:
            resource = await db.get(BusinessQuestion, identity)
            if resource is not None:
                return resource
        return await db.scalar(
            select(BusinessQuestion).where(BusinessQuestion.question_id == resource_id)
        )
    return None


def _integer_identity(value: str) -> int | None:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


__all__ = [
    "AuthorizationDecision",
    "CAPABILITY_PERMISSIONS",
    "RESOURCE_PERMISSIONS",
    "validate_plan_execution",
]

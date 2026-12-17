"""项目管理路由"""
from dataclasses import dataclass
from datetime import datetime
from typing import List

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel
from sqlalchemy import String, and_, cast, delete, func, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.database import get_db
from app.deps import get_current_identity
from app.exceptions import ConflictException, ForbiddenException, NotFoundException
from app.models import (
    AuditLog,
    DataSource,
    Domain,
    ExternalNamespaceBinding,
    ModelIndustry,
    OntologyAttribute,
    OntologyDomain,
    OntologyEntity,
    OntologyModel,
    OntologyMappingRuleVersion,
    OntologyRelationship,
    Project,
    ProjectMember,
    SyncTask,
    TableSchema,
    User,
    UserRole,
    Role,
)
from app.schemas import (
    ProjectCreate,
    ProjectUpdate,
    ProjectResponse,
    ProjectEntry,
    ProjectVisitResult,
    ProjectOverview,
    ProjectMemberCreate,
    ProjectMemberUpdate,
    ProjectMemberResponse,
    DomainCreate,
    DomainUpdate,
    DomainResponse,
    ProjectRoleBindingCreate,
    ProjectRoleBindingResponse,
)
from app.schemas_base import BaseResponse
from app.services.authz.authorization_service import AuthorizationService
from app.services.project_policy_service import get_project_policy, save_project_policy



class ProjectFavoriteToggle(BaseModel):
    is_favorite: bool


def _project_background_task(project: Project) -> dict | None:
    """项目上仍在后台执行的任务（目前只有迁移包导入后的映射规则编译）。

    用户 2026-10-20：不为导入编译新建任务中心，只在项目列表对应行显示转圈。
    状态写在 ``projects.config.post_import_compile``（JSON，无需迁移）：
    ``{"status": "running", "task_id": ..., "started_at": iso}``；
    后台任务结束时清除。超过 15 分钟视为过期（worker 被杀/丢失），不再显示转圈。
    """
    config = project.config if isinstance(project.config, dict) else {}
    state = config.get("post_import_compile")
    if not isinstance(state, dict):
        return None
    if str(state.get("status") or "") != "running":
        return None
    started_at = state.get("started_at")
    try:
        started = datetime.fromisoformat(str(started_at)) if started_at else None
    except (TypeError, ValueError):
        started = None
    if started is not None:
        if started.tzinfo is not None:
            started = started.replace(tzinfo=None)
        if (datetime.utcnow() - started).total_seconds() > 15 * 60:
            return None
    return {
        "kind": str(state.get("kind") or "import_compile"),
        "status": "running",
        "label": str(state.get("label") or "映射规则编译中"),
        "started_at": started_at,
    }


def _build_project_response(
    project: Project,
    is_favorite: bool = False,
    last_ontology_updated_at: datetime | None = None,
    card_statistics: "ProjectCardStatistics | None" = None,
    creator_name: str | None = None,
) -> ProjectResponse:
    template = getattr(project, "industry_template", None)
    statistics = card_statistics or ProjectCardStatistics()
    return ProjectResponse(
        id=project.id,
        name=project.name,
        description=project.description,
        work_dir=project.work_dir,
        status=project.status,
        industry_template_id=project.industry_template_id,
        industry_template_name=template.name if template else None,
        is_favorite=is_favorite,
        class_count=statistics.class_count,
        domain_count=statistics.domain_count,
        table_count=statistics.table_count,
        datasource_count=statistics.datasource_count,
        last_ontology_updated_at=last_ontology_updated_at,
        creator_name=creator_name,
        background_task=_project_background_task(project),
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


@dataclass
class ProjectCardStatistics:
    class_count: int = 0
    domain_count: int = 0
    table_count: int = 0
    datasource_count: int = 0


def _active_ontology_by_project_subquery(project_ids: List[int]):
    # 与本体工作台一致：优先使用项目的活动本体，指针缺失或无匹配时按更新时间回退。
    active_match = cast(OntologyModel.id, String) == Project.config["active_ontology_id"].as_string()
    ranked = (
        select(
            OntologyModel.id.label("ontology_id"),
            OntologyModel.project_id.label("project_id"),
            func.row_number()
            .over(
                partition_by=OntologyModel.project_id,
                order_by=(active_match.desc().nullslast(), OntologyModel.updated_at.desc(), OntologyModel.id.desc()),
            )
            .label("row_number"),
        )
        .join(Project, Project.id == OntologyModel.project_id)
        .where(OntologyModel.project_id.in_(project_ids))
        .subquery("ranked_project_ontologies")
    )
    return (
        select(ranked.c.project_id, ranked.c.ontology_id)
        .where(ranked.c.row_number == 1)
        .subquery("active_ontology_by_project")
    )


def _entity_source_table_count(source_refs) -> int:
    identity_rule = {}
    if isinstance(source_refs, dict):
        candidate = source_refs.get("identity_rule")
        if isinstance(candidate, dict):
            identity_rule = candidate
        refs = [source_refs]
    elif isinstance(source_refs, list):
        refs = source_refs
        for ref in refs:
            if isinstance(ref, dict) and isinstance(ref.get("identity_rule"), dict):
                identity_rule = ref["identity_rule"]
                break
    else:
        refs = []

    tables = []
    primary_table = identity_rule.get("primary_source_table")
    if primary_table:
        tables.append(str(primary_table))
    for ref in refs:
        if not isinstance(ref, dict):
            continue
        table_name = ref.get("table_name") or ref.get("table")
        if table_name:
            tables.append(str(table_name))
    return len(dict.fromkeys(table for table in tables if table))


async def _get_project_card_statistics(
    db: AsyncSession,
    project_ids: List[int],
) -> dict[int, ProjectCardStatistics]:
    normalized_ids = list(dict.fromkeys(int(project_id) for project_id in project_ids))
    statistics = {
        project_id: ProjectCardStatistics()
        for project_id in normalized_ids
    }
    if not normalized_ids:
        return statistics

    datasource_rows = (
        await db.execute(
            select(DataSource.project_id, func.count(DataSource.id))
            .where(DataSource.project_id.in_(normalized_ids))
            .group_by(DataSource.project_id)
        )
    ).all()
    for project_id, datasource_count in datasource_rows:
        statistics[project_id].datasource_count = int(datasource_count or 0)

    active_ontology = _active_ontology_by_project_subquery(normalized_ids)
    domain_rows = (
        await db.execute(
            select(active_ontology.c.project_id, func.count(OntologyDomain.id))
            .join(
                OntologyDomain,
                (OntologyDomain.ontology_id == active_ontology.c.ontology_id)
                & (OntologyDomain.project_id == active_ontology.c.project_id),
            )
            .group_by(active_ontology.c.project_id)
        )
    ).all()
    for project_id, domain_count in domain_rows:
        statistics[project_id].domain_count = domain_count

    entity_rows = (
        await db.execute(
            select(active_ontology.c.project_id, OntologyEntity.source_refs)
            .join(
                OntologyEntity,
                (OntologyEntity.ontology_id == active_ontology.c.ontology_id)
                & (OntologyEntity.project_id == active_ontology.c.project_id),
            )
        )
    ).all()
    for project_id, source_refs in entity_rows:
        project_statistics = statistics[project_id]
        project_statistics.class_count += 1
        project_statistics.table_count += _entity_source_table_count(source_refs)

    return statistics


def _ontology_activity_by_project_subquery():
    """聚合会改变本体业务语义的结构化事实更新时间。"""
    activity = union_all(
        select(
            OntologyModel.project_id.label("project_id"),
            func.max(OntologyModel.updated_at).label("updated_at"),
        ).group_by(OntologyModel.project_id),
        select(
            OntologyDomain.project_id.label("project_id"),
            func.max(OntologyDomain.updated_at).label("updated_at"),
        ).group_by(OntologyDomain.project_id),
        select(
            OntologyEntity.project_id.label("project_id"),
            func.max(OntologyEntity.updated_at).label("updated_at"),
        ).group_by(OntologyEntity.project_id),
        select(
            OntologyModel.project_id.label("project_id"),
            func.max(OntologyAttribute.updated_at).label("updated_at"),
        )
        .join(OntologyModel, OntologyModel.id == OntologyAttribute.ontology_id)
        .group_by(OntologyModel.project_id),
        select(
            OntologyRelationship.project_id.label("project_id"),
            func.max(OntologyRelationship.updated_at).label("updated_at"),
        ).group_by(OntologyRelationship.project_id),
    ).subquery("ontology_activity")
    return (
        select(
            activity.c.project_id,
            func.max(activity.c.updated_at).label("last_ontology_updated_at"),
        )
        .group_by(activity.c.project_id)
        .subquery("ontology_activity_by_project")
    )


async def _get_last_ontology_updated_at(
    db: AsyncSession,
    project_id: int,
) -> datetime | None:
    activity = _ontology_activity_by_project_subquery()
    return await db.scalar(
        select(activity.c.last_ontology_updated_at).where(activity.c.project_id == project_id)
    )


async def _build_project_response_with_activity(
    db: AsyncSession,
    project: Project,
    is_favorite: bool = False,
) -> ProjectResponse:
    statistics = await _get_project_card_statistics(db, [project.id])
    creators = await _get_project_creators(db, [project.id])
    return _build_project_response(
        project,
        is_favorite=is_favorite,
        card_statistics=statistics[project.id],
        last_ontology_updated_at=await _get_last_ontology_updated_at(db, project.id),
        creator_name=creators.get(project.id),
    )


async def _get_project_creators(
    db: AsyncSession,
    project_ids: List[int],
) -> dict[int, str | None]:
    """按项目批量返回创建者显示名（取最早加入的成员作为创建人）。"""
    normalized_ids = list(dict.fromkeys(int(pid) for pid in project_ids if pid is not None))
    if not normalized_ids:
        return {}
    ranked = (
        select(
            ProjectMember.project_id.label("project_id"),
            ProjectMember.user_id.label("user_id"),
            func.row_number()
            .over(
                partition_by=ProjectMember.project_id,
                order_by=(ProjectMember.id.asc(),),
            )
            .label("rn"),
        )
        .where(ProjectMember.project_id.in_(normalized_ids))
        .subquery("ranked_project_creators")
    )
    rows = (
        await db.execute(
            select(
                ranked.c.project_id,
                User.full_name,
                User.username,
            )
            .join(User, User.id == ranked.c.user_id)
            .where(ranked.c.rn == 1)
        )
    ).all()
    return {
        int(project_id): (full_name or username)
        for project_id, full_name, username in rows
    }


def _visible_projects_query(user: User):
    """返回与项目列表一致的当前用户可见项目查询。"""
    membership_join = and_(
        ProjectMember.project_id == Project.id,
        ProjectMember.user_id == user.id,
    )
    query = select(Project)
    if user.is_superuser:
        # 系统管理员的可见范围来自系统角色，不应依赖项目成员记录。
        # 外连接仅用于保留管理员本人已有的收藏偏好。
        return query.outerjoin(ProjectMember, membership_join)
    return query.join(ProjectMember, membership_join)


def _visible_project_ids_query(user: User):
    """返回当前用户可见项目 ID；系统管理员可见全部项目。"""
    membership_join = and_(
        ProjectMember.project_id == Project.id,
        ProjectMember.user_id == user.id,
    )
    query = select(Project.id)
    if user.is_superuser:
        return query
    return query.join(ProjectMember, membership_join)


def _project_list_order_by():
    """项目列表统一排序（左栏项目下拉与登录落点回退共用同一口径）。

    收藏优先 → 最新创建 → id 兜底。**不要用 `projects.updated_at`** —— 它会被 project.config、
    结构变更调度器、Harness 工具、其他用户等非"打开"写入抬高（2026-10-12 已因此把列表排序
    从 updated_at 改掉；用户 2026-10-19 报"重登落点漂移"就是登录入口又用了它）。
    """
    return (
        ProjectMember.is_favorite.desc().nullslast(),
        Project.created_at.desc(),
        Project.id.desc(),
    )


def _project_is_openable(project: Project | None) -> bool:
    """项目能否作为"当前项目"打开：存在且未归档。"""
    if not project:
        return False
    return str(getattr(project, "status", "") or "active") != "archived"


async def _get_project_or_404(db: AsyncSession, project_id: int) -> Project:
    """查询项目（预加载 industry_template 避免同步 _build_project_response 触发懒加载）"""
    result = await db.execute(
        select(Project)
        .options(selectinload(Project.industry_template))
        .where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise NotFoundException("Project", project_id)
    return project


async def _get_project_member(
    db: AsyncSession,
    project_id: int,
    user_id: int,
) -> ProjectMember | None:
    """查询项目成员关系"""
    result = await db.execute(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == user_id,
        )
    )
    return result.scalar_one_or_none()


async def _ensure_project_member(
    db: AsyncSession,
    project_id: int,
    user: User,
) -> ProjectMember:
    """校验用户是否为项目成员"""
    member = await _get_project_member(db, project_id, user.id)
    if not member and not user.is_superuser:
        raise NotFoundException("Project", project_id)
    return member


async def _has_project_permission(
    db: AsyncSession,
    user: User,
    project_id: int,
    permission_code: str,
) -> bool:
    """返回用户是否拥有项目级权限，用于权限兜底判断。"""
    authz = AuthorizationService(db)
    try:
        return await authz.has_permission(
            user=user,
            permission_code=permission_code,
            scope_type="project",
            scope_id=project_id,
        )
    except ForbiddenException:
        return False


async def _ensure_project_permission(
    db: AsyncSession,
    user: User,
    project_id: int,
    permission_code: str,
) -> None:
    """校验项目级功能权限"""
    allowed = await _has_project_permission(db, user, project_id, permission_code)
    if not allowed:
        raise ForbiddenException(f"缺少项目权限: {permission_code}")


async def _ensure_no_visible_project_name_conflict(
    db: AsyncSession,
    user: User,
    project_name: str,
    exclude_project_id: int | None = None,
) -> None:
    """同一用户可见项目内不允许出现同名未删除项目。"""
    normalized_name = " ".join(str(project_name or "").strip().split())
    if not normalized_name:
        raise ConflictException("项目名称不能为空")

    query = _visible_project_ids_query(user).where(
        func.lower(Project.name) == normalized_name.lower(),
        Project.status != "deleted",
    )
    if exclude_project_id is not None:
        query = query.where(Project.id != exclude_project_id)

    result = await db.execute(query.limit(1))
    if result.scalar_one_or_none():
        raise ConflictException(f"项目名称 '{normalized_name}' 已存在，请换一个名称")


async def _get_domain_or_404(db: AsyncSession, project_id: int, domain_id: int) -> Domain:
    """查询指定项目下的域。"""
    result = await db.execute(
        select(Domain).where(
            Domain.id == domain_id,
            Domain.project_id == project_id,
        )
    )
    domain = result.scalar_one_or_none()
    if not domain:
        raise NotFoundException("Domain", domain_id)
    return domain


async def _ensure_role_is_project_scoped(db: AsyncSession, role_id: int) -> Role:
    """校验角色是否为项目级角色"""
    result = await db.execute(select(Role).where(Role.id == role_id))
    role = result.scalar_one_or_none()
    if not role:
        raise NotFoundException("Role", role_id)
    if role.level != "project":
        raise ForbiddenException("只能在项目内分配项目级角色")
    return role


def _serialize_project_binding(binding: UserRole, role: Role, user: User | None = None) -> ProjectRoleBindingResponse:
    """序列化项目角色绑定"""
    return ProjectRoleBindingResponse(
        id=binding.id,
        user_id=binding.user_id,
        role_id=binding.role_id,
        role_name=role.name,
        role_code=role.code,
        scope_type=binding.scope_type,
        scope_id=binding.scope_id,
        granted_reason=binding.granted_reason,
        expires_at=binding.expires_at,
        created_at=binding.created_at,
        username=user.username if user else None,
        full_name=user.full_name if user else None,
    )

__all__ = [name for name in globals() if not name.startswith("__")]

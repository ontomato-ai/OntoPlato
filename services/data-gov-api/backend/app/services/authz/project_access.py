"""统一项目可见性校验。"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import NotFoundException
from app.models import Project, ProjectMember, User


async def verify_project_access(project_id: int, current_user: User, db: AsyncSession) -> Project:
    """返回可访问项目；系统管理员不依赖项目成员关系。

    平台融合用户带 ``external_identities.provider='ontoplato'``，其身份串为
    ``platform_domain_id:user_id``。域管理员的平台管理员标记不能成为跨域读取的通行证：
    即便该用户是治理库超级管理员，也只能访问自己所属平台域绑定的治理项目。
    """
    query = select(Project).where(Project.id == project_id)
    if not current_user.is_superuser:
        query = query.join(ProjectMember).where(ProjectMember.user_id == current_user.id)
    project = await db.scalar(query)
    if project is not None:
        owner_domain = str((project.config or {}).get("platform_domain_id") or "").strip()
        if owner_domain:
            from app.models import ExternalIdentity

            identities = (await db.execute(
                select(ExternalIdentity.external_user_id).where(
                    ExternalIdentity.provider == "ontoplato",
                    ExternalIdentity.local_user_id == current_user.id,
                )
            )).scalars().all()
            if identities:
                domains = {str(item).partition(":")[0] for item in identities if ":" in str(item)}
                if owner_domain not in domains:
                    project = None
    if project is None:
        # 不区分项目不存在和无访问权限，避免向普通用户泄露项目标识。
        raise NotFoundException("Project", project_id)
    return project

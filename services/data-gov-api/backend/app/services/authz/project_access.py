"""统一项目可见性校验。"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import NotFoundException
from app.models import Project, ProjectMember, User


async def verify_project_access(
    project_id: int,
    current_user: User,
    db: AsyncSession,
) -> Project:
    """返回可访问项目；系统管理员不依赖项目成员关系。"""
    query = select(Project).where(Project.id == project_id)
    if not current_user.is_superuser:
        query = query.join(ProjectMember).where(
            ProjectMember.user_id == current_user.id,
        )

    project = await db.scalar(query)
    if project is None:
        # 不区分项目不存在和无访问权限，避免向普通用户泄露项目标识。
        raise NotFoundException("Project", project_id)
    return project

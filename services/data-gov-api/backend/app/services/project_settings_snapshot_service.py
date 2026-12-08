from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_

from services.ai_runtime.skill_packages import SkillPackageResolver
from app.models import Project, ProjectMember, UserRole, PromptOverride
from app.time_utils import utc_now_iso


def _load_skills_count(project_id: int) -> int:
    """统计已注册技能数量。"""
    try:
        return len(SkillPackageResolver(project_id=project_id).list_packages())
    except Exception:
        return 0


class ProjectSettingsSnapshotService:
    @staticmethod
    async def get_snapshot(db: AsyncSession, project_id: int) -> dict:
        # 1. 项目基础信息
        project = await db.scalar(select(Project).where(Project.id == project_id))
        if not project:
            return None

        # 2. 成员与角色绑定
        member_count = await db.scalar(select(func.count(ProjectMember.id)).where(ProjectMember.project_id == project_id))
        role_binding_count = await db.scalar(select(func.count(UserRole.id)).where(UserRole.scope_type == "project", UserRole.scope_id == project_id))

        # 3. 项目级技能补充（底层暂复用 PromptOverride 持久化）
        skill_supplement_count = await db.scalar(
            select(func.count(PromptOverride.id)).where(
                PromptOverride.scope_type == "project",
                PromptOverride.scope_id == project_id,
            )
        )

        # 4. AI Assets 汇总
        skills_count = _load_skills_count(project_id)
        project_rule_pool_count = 0
        project_memory_count = 0

        # 5. 获取 dataAccessDefaults 与默认发布策略
        policy = project.config.get("project_policy", {}) if project.config else {}
        data_access_defaults = policy.get("dataAccessDefaults", {})
        default_publish_strategy = policy.get("defaultPublishStrategy", {})

        return {
            "meta": {
                "scope": "project",
                "scope_id": project_id,
                "updated_at": utc_now_iso()
            },
            "sections": {
                "project_profile": {
                    "name": project.name,
                    "status": project.status,
                    "collaboration_mode": project.collaboration_mode,
                    "owner_id": project.owner_id
                },
                "identity_and_auth": {
                    "member_count": member_count or 0,
                    "role_binding_count": role_binding_count or 0
                },
                "data_and_publish": {
                    "data_access_defaults": data_access_defaults,
                    "target_configuration_owner": "data_sync_plugin",
                    "default_publish_strategy": default_publish_strategy
                },
                "ai_assets": {
                    "skill_supplement_count": skill_supplement_count or 0,
                    "skills_enabled": skills_count > 0,
                    "skills_count": skills_count,
                    "rules_count": project_rule_pool_count or 0,
                    "project_memory_count": project_memory_count,
                    "project_memory_status": "enabled" if project_memory_count > 0 else "idle",
                }
            },
            "locks": ["system.data.masking.global_rule"],
            "overrides": [],
            "effective_config_summary": {}
        }

project_settings_snapshot_service = ProjectSettingsSnapshotService()

"""Project policy reader — extracts sync-relevant policy from Project.config."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Project

SYNC_POLICY_DEFAULTS = {
    "auto_incremental": True,
    "default_scope": "full",
    "scheduled_full_enabled": False,
    "scheduled_full_cron": "0 0 2 ? * SUN",
    "default_namespace": "",
    "batch_size": 500,
    "ddl_sync_policy": "manual",
}


class ProjectPolicyReader:
    """Reads project_policy from Project.config and applies sync defaults."""

    @staticmethod
    async def get_sync_policy(project_id: int, db: AsyncSession) -> dict:
        project = await db.get(Project, project_id)
        stored = {}
        if project and isinstance(project.config, dict):
            stored = project.config.get("project_policy", {}) or {}
        return {**SYNC_POLICY_DEFAULTS, **stored}

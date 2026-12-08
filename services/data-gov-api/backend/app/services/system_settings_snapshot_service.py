from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func

from services.ai_runtime.skill_packages import SkillPackageResolver
from app.models import User, Department, Role, LLMConfig, SystemSetting
from app.time_utils import utc_now_iso


def _load_skills_count() -> int:
    """统计当前已注册技能数，避免系统设置快照继续返回占位符。"""
    try:
        return len(SkillPackageResolver().list_packages())
    except Exception:
        return 0


class SystemSettingsSnapshotService:
    @staticmethod
    async def get_snapshot(db: AsyncSession) -> dict:
        # 1. 组织与权限摘要
        user_count = await db.scalar(select(func.count(User.id)))
        dept_count = await db.scalar(select(func.count(Department.id)))
        role_count = await db.scalar(select(func.count(Role.id)))

        # 2. 模型基线摘要
        llm_count = await db.scalar(select(func.count(LLMConfig.id)))

        # 3. 通知与集成摘要
        webhook_count = await db.scalar(select(func.count(SystemSetting.id)).where(SystemSetting.category == "webhook"))
        
        # 4. AI Assets 汇总
        skills_count = _load_skills_count()

        # 5. AI治理中心摘要
        now_iso = utc_now_iso()
        ai_governance = {
            "overview": {
                "status": "active",
                "updated_at": now_iso,
                "governance_domains": 5,
            },
            "skill_governance": {
                "skill_count": skills_count,
                "status": "active",
                "current_source": "backend/skills/<name>/SKILL.md + .data-gov/manifest.yaml",
            },
            "tool_governance": {
                "tool_count": 0,
                "status": "active",
                "current_source": "backend/tools/<tool_key>/TOOL.md + metadata.json + schema.json",
            },
            "runtime_governance": {
                "trace_count": 0,
                "event_type_count": 0,
                "status": "active",
                "current_source": "统一 Harness Agent 运行事件与审计追踪",
            },
            "memory_governance": {
                "memory_count": 0,
                "pinned_memory_count": 0,
                "policy_count": 0,
                "status": "active",
                "current_source": "DeepAgents MemoryMiddleware / 平台记忆服务",
            },
            "safety_governance": {
                "high_risk_tool_count": 0,
                "mutating_tool_count": 0,
                "harness_blocked_tool_count": 0,
                "status": "active",
                "current_source": "Tool 包安全元数据 + 工作区脚本沙箱",
            },
        }

        return {
            "meta": {
                "scope": "system",
                "scope_id": None,
                "updated_at": now_iso,
            },
            "sections": {
                "identity": {
                    "user_count": user_count or 0,
                    "dept_count": dept_count or 0,
                    "role_count": role_count or 0
                },
                "ai_baseline": {
                    "llm_config_count": llm_count or 0,
                },
                "rules_and_memory": {
                    "skills_count": skills_count,
                    "rules_count": 0,
                    "memory_count": 0,
                    "pinned_memory_count": 0,
                    "memory_status": "runtime_managed",
                },
                "notification_and_integration": {
                    "webhook_count": webhook_count or 0,
                },
                "security_and_audit": {
                    "hard_rules_enabled": True
                },
                "ai_governance": ai_governance,
            },
            "locks": [],
            "overrides": [],
            "effective_config_summary": {}
        }

system_settings_snapshot_service = SystemSettingsSnapshotService()

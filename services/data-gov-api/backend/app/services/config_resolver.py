from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.models import PromptConfig, PromptOverride

class ConfigResolver:
    @staticmethod
    async def resolve_prompt_pack(db: AsyncSession, project_id: int, prompt_key: str) -> dict:
        # 1. 找 System Active Version
        config_query = select(PromptConfig).where(PromptConfig.prompt_key == prompt_key)
        config = (await db.execute(config_query)).scalar_one_or_none()
        if not config:
            return None
            
        active_version = next((v for v in (config.versions or []) if v.is_active), None)
        base_payload = {
            "system_prompt_template": active_version.system_prompt_template if active_version else "",
            "user_prompt_template": active_version.user_prompt_template if active_version else "",
            "input_schema": active_version.input_schema if active_version else {},
            "output_contract": active_version.output_contract if active_version else {}
        }
        
        # 2. 找 Project Override
        override_query = select(PromptOverride).where(
            PromptOverride.prompt_config_id == config.id,
            PromptOverride.scope_type == "project",
            PromptOverride.scope_id == project_id,
            PromptOverride.status == "active"
        ).order_by(PromptOverride.id.desc()).limit(1)
        
        override = (await db.execute(override_query)).scalar_one_or_none()
        if override and override.override_mode == "replace":
            # 简化版：如果是完全替换，使用 payload 里的内容
            payload = override.override_payload or {}
            if "system_prompt_template" in payload:
                base_payload["system_prompt_template"] = payload["system_prompt_template"]
            if "user_prompt_template" in payload:
                base_payload["user_prompt_template"] = payload["user_prompt_template"]
                
        return base_payload

config_resolver = ConfigResolver()

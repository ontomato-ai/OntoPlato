"""Create the clean, idempotent product baseline used by offline deployments."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.database import AsyncSessionLocal, initialize_seed_data
from app.database_schema import prepare_database_schema
from app.config import settings
from app.models.industry_knowledge import IndustryKnowledgeAsset, IndustryKnowledgePack
from app.models.model_library import ModelIndustry
from scripts.build_ai_asset_index import publish_ai_asset_index
from scripts.sync_prompt_asset_digests import sync_prompt_asset_digests
from scripts.sync_prompt_assets import sync_prompt_assets
from services.ai_runtime.prompt_assets import PromptAssetSnapshot
from services.ai_runtime.runtime_store import bootstrap_langgraph_runtime_schema
from services.industry_knowledge_pack_service import industry_knowledge_pack_service


BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _publish_prompt_asset_snapshot() -> tuple[PromptAssetSnapshot, int]:
    # 多会话协作：先向前合并过期 content_digest，避免 publish_ai_asset_index
    # 因 manifest 摘要与内容不一致而硬失败（与 retry_publish_ai_assets 同口径；
    # 只改摘要字段，绝不动内容文件本身）。
    sync_prompt_asset_digests(BACKEND_ROOT / "prompt_assets")
    storage_root = Path(settings.FILE_STORAGE_PATH or "./storage").resolve()
    document = publish_ai_asset_index(
        root=BACKEND_ROOT / "prompt_assets",
        output_root=storage_root / ".runtime" / "ai_assets",
    )
    return PromptAssetSnapshot.from_index_document(document), len(
        document.get("assets") or []
    )


async def initialize_product_baseline() -> dict[str, Any]:
    schema_mode = await asyncio.to_thread(prepare_database_schema)
    await bootstrap_langgraph_runtime_schema()
    await initialize_seed_data()
    prompt_snapshot, prompt_asset_count = _publish_prompt_asset_snapshot()
    async with AsyncSessionLocal() as db:
        prompt_report = await sync_prompt_assets(
            db,
            snapshot=prompt_snapshot,
            dry_run=False,
        )
        await industry_knowledge_pack_service.ensure_builtin_seed_packs(db)
        await db.commit()
        counts = {
            "schema_mode": schema_mode,
            "model_industries": int(
                (await db.execute(select(func.count()).select_from(ModelIndustry))).scalar_one()
            ),
            "industry_knowledge_packs": int(
                (await db.execute(select(func.count()).select_from(IndustryKnowledgePack))).scalar_one()
            ),
            "industry_knowledge_assets": int(
                (await db.execute(select(func.count()).select_from(IndustryKnowledgeAsset))).scalar_one()
            ),
            "prompt_assets": prompt_asset_count,
            "prompt_assets_changed": prompt_report.changed_count,
            "prompt_registry_revision": prompt_snapshot.revision,
        }
    if counts["model_industries"] < 1:
        raise RuntimeError("内置模型库初始化失败")
    if counts["industry_knowledge_packs"] < 1 or counts["industry_knowledge_assets"] < 1:
        raise RuntimeError("内置行业素材库初始化失败")
    if counts["prompt_assets"] < 1:
        raise RuntimeError("内置 Prompt 资产发布失败")
    return counts


async def main() -> None:
    counts = await initialize_product_baseline()
    print(json.dumps({"status": "ok", **counts}, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    asyncio.run(main())

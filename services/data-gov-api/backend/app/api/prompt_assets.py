"""Read-only governance API for logical Prompt assets."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.models import PromptConfig
from app.schemas_base import BaseResponse
from services.ai_runtime.asset_index import default_prompt_snapshot_manager
from services.ai_runtime.prompt_assets import PromptAssetNotFoundError


router = APIRouter(prefix="/prompt-assets", tags=["Prompt 资产治理"])


@router.get("")
async def list_prompt_assets(
    domain: str | None = Query(default=None),
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    snapshot = default_prompt_snapshot_manager().snapshot_for_run()
    descriptors = [
        snapshot.resolve(key)
        for key in snapshot.prompt_keys
        if not domain or snapshot.resolve(key).domain == domain
    ]
    configs = await _load_configs(db, [item.prompt_key for item in descriptors])
    assets = [
        _asset_payload(item, configs.get(item.prompt_key)) for item in descriptors
    ]
    return {
        "assets": assets,
        "total": len(assets),
        "catalog_revision": snapshot.revision,
    }


@router.get("/{prompt_key:path}")
async def get_prompt_asset(
    prompt_key: str,
    current_user=Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    snapshot = default_prompt_snapshot_manager().snapshot_for_run()
    try:
        descriptor = snapshot.resolve(prompt_key)
    except PromptAssetNotFoundError:
        return BaseResponse.fail(code=404, message=f"Prompt 资产不存在：{prompt_key}")
    configs = await _load_configs(db, [prompt_key])
    return BaseResponse.ok(
        data={
            **_asset_payload(descriptor, configs.get(prompt_key)),
            "catalog_revision": snapshot.revision,
        }
    )


async def _load_configs(
    db: AsyncSession,
    prompt_keys: list[str],
) -> dict[str, PromptConfig]:
    if not prompt_keys:
        return {}
    result = await db.execute(
        select(PromptConfig).where(PromptConfig.prompt_key.in_(prompt_keys))
    )
    return {item.prompt_key: item for item in result.scalars().all()}


def _asset_payload(descriptor, config: PromptConfig | None) -> dict[str, Any]:
    record = descriptor.index_record()
    metadata = dict(config.metadata_json or {}) if config is not None else {}
    return {
        "prompt_key": descriptor.prompt_key,
        "name": descriptor.name or descriptor.prompt_key,
        "domain": descriptor.domain,
        "provider_id": descriptor.ref.provider_id,
        "source_scope": descriptor.source_scope,
        "source_type": "prompt_asset",
        "revision": descriptor.ref.revision,
        "content_digest": descriptor.content_digest,
        "renderer": descriptor.renderer,
        "variables": descriptor.variables.model_dump(),
        "legacy_selection": dict(descriptor.legacy_selection),
        "prompt_config_id": config.id if config is not None else None,
        "status": config.status if config is not None else "baseline",
        "metadata": {
            key: metadata[key]
            for key in ("override_count", "legacy_source_type", "legacy_source_path")
            if key in metadata
        },
        "asset_ref": record["asset_ref"],
    }

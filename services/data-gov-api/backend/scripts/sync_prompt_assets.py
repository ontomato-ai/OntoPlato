"""Explicitly synchronize governed Prompt assets into PromptConfig metadata."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.database import AsyncSessionLocal  # noqa: E402
from app.models import PromptConfig  # noqa: E402
from services.ai_runtime.prompt_assets import (  # noqa: E402
    BuiltinPromptProvider,
    PromptAssetDescriptor,
    PromptAssetSnapshot,
)


@dataclass
class PromptAssetSyncReport:
    """Machine-readable summary of one explicit synchronization attempt."""

    registry_revision: str
    added_count: int = 0
    updated_count: int = 0
    unchanged_count: int = 0
    tombstoned_count: int = 0
    conflict_keys: list[str] = field(default_factory=list)

    @property
    def changed_count(self) -> int:
        return self.added_count + self.updated_count + self.tombstoned_count

    @property
    def tombstone_count(self) -> int:
        return self.tombstoned_count

    def to_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["changed_count"] = self.changed_count
        result["tombstone_count"] = self.tombstone_count
        return result


async def sync_prompt_assets(
    db: AsyncSession,
    *,
    snapshot: PromptAssetSnapshot,
    dry_run: bool = False,
) -> PromptAssetSyncReport:
    """Synchronize one pinned snapshot without committing the caller's transaction."""

    await _acquire_advisory_lock(db)

    prompt_keys = list(snapshot.prompt_keys)
    existing_by_key: dict[str, PromptConfig] = {}
    if prompt_keys:
        result = await db.execute(
            select(PromptConfig).where(PromptConfig.prompt_key.in_(prompt_keys))
        )
        existing_by_key = {item.prompt_key: item for item in result.scalars().all()}

    report = PromptAssetSyncReport(registry_revision=snapshot.revision)
    for prompt_key in prompt_keys:
        descriptor = snapshot.resolve(prompt_key)
        config = existing_by_key.get(prompt_key)
        if config is None:
            if not dry_run:
                config = PromptConfig(
                    **_new_config_values(
                        descriptor, registry_revision=snapshot.revision
                    )
                )
                db.add(config)
            report.added_count += 1
            continue

        desired = _desired_config_values(
            config, descriptor, registry_revision=snapshot.revision
        )
        before = _config_values(config)
        changed = before != desired
        if changed and not dry_run:
            _apply_config_values(config, desired)
        if changed:
            report.updated_count += 1
        else:
            report.unchanged_count += 1

    # Keep historical PromptConfig rows but make removed baselines explicit.
    target_sources = {
        (
            snapshot.resolve(prompt_key).ref.provider_id,
            snapshot.resolve(prompt_key).source_scope,
        )
        for prompt_key in prompt_keys
    }
    managed_result = await db.execute(
        select(PromptConfig).where(PromptConfig.status.in_(["active", "inactive"]))
    )
    managed_configs = [
        item
        for item in managed_result.scalars().all()
        if str((item.metadata_json or {}).get("source_type") or "") == "prompt_asset"
        and item.prompt_key not in set(prompt_keys)
        and _metadata_source(item.metadata_json or {}) in target_sources
    ]
    for config in managed_configs:
        metadata = dict(config.metadata_json or {})
        tombstone = metadata.get("tombstone")
        expected_tombstone = {
            "deleted_revision": snapshot.revision,
            "reason": "manifest_removed",
        }
        if config.status == "inactive" and tombstone == expected_tombstone:
            continue
        report.tombstoned_count += 1
        if not dry_run:
            metadata["tombstone"] = expected_tombstone
            config.metadata_json = metadata
            config.status = "inactive"

    if not dry_run:
        await db.flush()
    return report


def _new_config_values(
    descriptor: PromptAssetDescriptor,
    *,
    registry_revision: str | None = None,
) -> dict[str, Any]:
    return {
        "prompt_key": descriptor.prompt_key,
        "name": descriptor.name or descriptor.prompt_key,
        "module": _selection_value(descriptor, "module") or descriptor.domain,
        "scene": _selection_value(descriptor, "scene") or "asset",
        "node_name": _selection_value(descriptor, "node_name"),
        "stage": _selection_value(descriptor, "stage"),
        "scope_type": "system",
        "owner_type": "platform",
        "status": "active",
        "description": descriptor.description or None,
        "metadata_json": _asset_metadata(
            descriptor, {}, registry_revision=registry_revision
        ),
    }


def _update_config_values(
    config: PromptConfig,
    descriptor: PromptAssetDescriptor,
    *,
    registry_revision: str | None = None,
) -> bool:
    before = _config_values(config)
    desired = _desired_config_values(
        config, descriptor, registry_revision=registry_revision
    )
    if before != desired:
        _apply_config_values(config, desired)
    return before != desired


def _config_values(config: PromptConfig) -> dict[str, Any]:
    return {
        "name": config.name,
        "module": config.module,
        "scene": config.scene,
        "node_name": config.node_name,
        "stage": config.stage,
        "scope_type": config.scope_type,
        "owner_type": config.owner_type,
        "status": config.status,
        "description": config.description,
        "metadata_json": dict(config.metadata_json or {}),
    }


def _desired_config_values(
    config: PromptConfig,
    descriptor: PromptAssetDescriptor,
    *,
    registry_revision: str | None = None,
) -> dict[str, Any]:
    current = _config_values(config)
    return {
        "name": descriptor.name or descriptor.prompt_key,
        "module": _selection_value(descriptor, "module") or descriptor.domain,
        "scene": _selection_value(descriptor, "scene") or "asset",
        "node_name": _selection_value(descriptor, "node_name"),
        "stage": _selection_value(descriptor, "stage"),
        "scope_type": config.scope_type or "system",
        "owner_type": "platform",
        "status": "active",
        "description": descriptor.description or config.description,
        "metadata_json": _asset_metadata(
            descriptor,
            current["metadata_json"],
            registry_revision=registry_revision,
        ),
    }


def _apply_config_values(config: PromptConfig, values: dict[str, Any]) -> None:
    config.name = values["name"]
    config.module = values["module"]
    config.scene = values["scene"]
    config.node_name = values["node_name"]
    config.stage = values["stage"]
    config.scope_type = values["scope_type"]
    config.owner_type = values["owner_type"]
    config.status = values["status"]
    config.description = values["description"]
    config.metadata_json = values["metadata_json"]


def _asset_metadata(
    descriptor: PromptAssetDescriptor,
    existing: dict[str, Any],
    *,
    registry_revision: str | None = None,
) -> dict[str, Any]:
    metadata = dict(existing)
    previous_source_type = str(metadata.get("source_type") or "").strip()
    previous_source_path = str(metadata.get("source_path") or "").strip()
    if previous_source_type and previous_source_type != "prompt_asset":
        metadata["legacy_source_type"] = previous_source_type
    if previous_source_path:
        metadata["legacy_source_path"] = previous_source_path
    metadata.update(
        {
            "source_type": "prompt_asset",
            "asset_ref": descriptor.ref.model_dump(),
            "domain": descriptor.domain,
            "content_digest": descriptor.content_digest,
            "renderer": descriptor.renderer,
            "provider_id": descriptor.ref.provider_id,
            "source_scope": descriptor.source_scope,
        }
    )
    if registry_revision:
        metadata["registry_revision"] = str(registry_revision)
    if descriptor.legacy_selection:
        metadata["legacy_selection"] = dict(descriptor.legacy_selection)
    metadata.pop("source_path", None)
    return metadata


def _selection_value(descriptor: PromptAssetDescriptor, key: str) -> str | None:
    value = descriptor.legacy_selection.get(key)
    if value is None:
        return None
    text_value = str(value).strip()
    return text_value or None


def _metadata_source(metadata: dict[str, Any]) -> tuple[str, str]:
    asset_ref = metadata.get("asset_ref")
    provider_id = str(
        metadata.get("provider_id")
        or (asset_ref.get("provider_id") if isinstance(asset_ref, dict) else "")
        or ""
    )
    source_scope = str(metadata.get("source_scope") or "")
    return provider_id, source_scope


async def _acquire_advisory_lock(db: AsyncSession) -> None:
    bind = db.get_bind()
    dialect_name = getattr(getattr(bind, "dialect", None), "name", "")
    if dialect_name != "postgresql":
        return
    lock_key = int.from_bytes(
        hashlib.sha256(b"data-gov:prompt-assets:sync").digest()[:8],
        byteorder="big",
        signed=True,
    )
    await db.execute(
        text("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": lock_key},
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="显式同步 Prompt 资产到 PromptConfig")
    parser.add_argument("--root", default=str(BACKEND_ROOT / "prompt_assets"))
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只生成迁移报告，不写入 PromptConfig",
    )
    return parser.parse_args(argv)


async def run(args: argparse.Namespace) -> PromptAssetSyncReport:
    provider = BuiltinPromptProvider.from_root(args.root)
    snapshot = PromptAssetSnapshot.build([provider])
    async with AsyncSessionLocal() as db:
        report = await sync_prompt_assets(db, snapshot=snapshot, dry_run=args.dry_run)
        if args.dry_run:
            await db.rollback()
        else:
            await db.commit()
        return report


def main(argv: list[str] | None = None) -> int:
    report = asyncio.run(run(parse_args(argv)))
    print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

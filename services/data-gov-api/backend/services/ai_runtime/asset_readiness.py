"""Read-only readiness checks for the pinned AI asset registry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PromptConfig

from .prompt_assets import PromptAssetSnapshot


@dataclass(frozen=True, slots=True)
class AssetReadinessResult:
    """Machine-readable readiness result without exposing prompt contents."""

    ready: bool
    snapshot_revision: str
    registry_revision: str | None
    reason_codes: tuple[str, ...]
    details: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "snapshot_revision": self.snapshot_revision,
            "registry_revision": self.registry_revision,
            "reason_codes": list(self.reason_codes),
            "details": dict(self.details),
        }


async def check_asset_readiness(
    db: AsyncSession,
    *,
    snapshot: PromptAssetSnapshot,
) -> AssetReadinessResult:
    """Ensure the active DB baseline exactly matches the immutable snapshot.

    User-authored versions and project overrides remain outside this check. The
    check only considers active ``prompt_asset`` baselines from providers in the
    pinned snapshot, so a user override cannot accidentally make an unsynced
    registry appear ready.
    """

    result = await db.execute(
        select(PromptConfig).where(PromptConfig.status == "active")
    )
    rows = result.scalars().all()
    provider_sources = {
        (str(item.get("provider_id") or ""), str(item.get("source_scope") or ""))
        for item in snapshot.index_document().get("providers", [])
    }
    managed: dict[str, PromptConfig] = {}
    for config in rows:
        metadata = dict(config.metadata_json or {})
        if str(metadata.get("source_type") or "") != "prompt_asset":
            continue
        source = (
            str(metadata.get("provider_id") or ""),
            str(metadata.get("source_scope") or ""),
        )
        if source not in provider_sources:
            continue
        managed[config.prompt_key] = config

    expected_keys = set(snapshot.prompt_keys)
    actual_keys = set(managed)
    missing = sorted(expected_keys - actual_keys)
    extra = sorted(actual_keys - expected_keys)
    reason_codes: list[str] = []
    if not expected_keys:
        reason_codes.append("snapshot_empty")
    if missing:
        reason_codes.append("missing_prompt_configs")
    if extra:
        reason_codes.append("stale_prompt_configs")

    revision_values = [
        str((config.metadata_json or {}).get("registry_revision") or "")
        for config in managed.values()
    ]
    missing_revision = any(not revision for revision in revision_values)
    revisions = {revision for revision in revision_values if revision}
    if missing_revision:
        reason_codes.append("registry_revision_missing")
    registry_revision = next(iter(revisions), None) if len(revisions) == 1 else None
    if registry_revision != snapshot.revision:
        reason_codes.append("registry_revision_mismatch")

    mismatches: list[str] = []
    for prompt_key in sorted(expected_keys & actual_keys):
        expected_ref = snapshot.resolve(prompt_key).ref.model_dump()
        actual_ref = (managed[prompt_key].metadata_json or {}).get("asset_ref")
        if actual_ref != expected_ref:
            mismatches.append(prompt_key)
    if mismatches:
        reason_codes.append("asset_ref_mismatch")

    # Preserve first-seen order while avoiding duplicate diagnostics.
    reason_codes = list(dict.fromkeys(reason_codes))
    return AssetReadinessResult(
        ready=not reason_codes,
        snapshot_revision=snapshot.revision,
        registry_revision=registry_revision,
        reason_codes=tuple(reason_codes),
        details={
            "expected_prompt_count": len(expected_keys),
            "active_prompt_config_count": len(actual_keys),
            "missing_prompt_keys": missing,
            "stale_prompt_keys": extra,
            "asset_ref_mismatch_keys": mismatches,
        },
    )

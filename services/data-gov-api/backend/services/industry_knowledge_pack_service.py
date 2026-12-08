"""行业知识素材包服务。"""
from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import (
    IndustryKnowledgeAsset,
    IndustryKnowledgeGenerationJob,
    IndustryKnowledgePack,
    KnowledgeFlow,
    KnowledgeObject,
    KnowledgeObjectAttribute,
    KnowledgeRelation,
    KnowledgeRule,
    KnowledgeTerm,
    Project,
    ProjectIndustryAssetAdoption,
    ProjectIndustryPackBinding,
)
from app.time_utils import utc_now
from services.industry_knowledge_seed import SEED_INDUSTRY_KNOWLEDGE_PACKS
from services.industry_knowledge_source_adapter import build_industry_pack_from_source_bundle


class IndustryKnowledgePackService:
    """行业知识素材包确定性服务。"""

    DEFAULT_PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "industry_knowledge_packs"
    RETIRED_PRODUCT_BUILTIN_PACK_KEYS = {
        "energy_asset_operation_basic",
        "government_service_basic",
        "healthcare_patient_encounter_basic",
        "logistics_shipment_basic",
        "manufacturing_device_basic",
        "fibo_foundations_sample",
        "gs1_webvoc_supply_chain_sample",
        "schema_org_core_sample",
    }

    PACK_MUTABLE_FIELDS = {
        "industry_id",
        "name",
        "description",
        "status",
        "license_type",
        "license_summary",
        "source_summary",
        "tags",
    }
    ALLOWED_PACK_STATUSES = {"draft", "published", "disabled"}
    ALLOWED_ASSET_STATUSES = {"active", "disabled"}
    DEEP_GENERATION_MIN_ASSET_COUNT = 480
    DEEP_GENERATION_VERSION = 3
    DEEP_GENERATION_TYPE_MINIMUMS = {
        "object": 42,
        "attribute": 120,
        "relation": 70,
        "rule": 45,
        "term": 50,
        "flow": 24,
        "metric": 40,
        "code_set": 25,
        "quality_constraint": 30,
        "scenario": 20,
    }
    DEEP_OBJECT_MIN_ATTRIBUTE_COUNT = 20

    async def ensure_builtin_seed_packs(
        self,
        db: AsyncSession,
        *,
        package_roots: list[str | Path] | None = None,
    ) -> None:
        package_defs = self.load_builtin_package_definitions(package_roots=package_roots)
        package_defs.extend(SEED_INDUSTRY_KNOWLEDGE_PACKS)
        package_defs = [
            pack_data
            for pack_data in package_defs
            if str(pack_data.get("pack_key") or "") not in self.RETIRED_PRODUCT_BUILTIN_PACK_KEYS
        ]
        seen: set[tuple[str, str]] = set()
        for pack_data in package_defs:
            key = (str(pack_data["pack_key"]), str(pack_data.get("version") or "1.0"))
            if key in seen:
                continue
            seen.add(key)
            pack = await db.scalar(
                select(IndustryKnowledgePack).where(
                    IndustryKnowledgePack.pack_key == pack_data["pack_key"],
                    IndustryKnowledgePack.version == pack_data["version"],
                )
            )
            if not pack:
                pack = IndustryKnowledgePack(
                    pack_key=pack_data["pack_key"],
                    industry_id=pack_data["industry_id"],
                    name=pack_data["name"],
                    version=pack_data["version"],
                    description=pack_data.get("description"),
                    status="published",
                    license_type=pack_data.get("license_type"),
                    license_summary=pack_data.get("license_summary"),
                    source_summary=pack_data.get("source_summary") or {
                        "source_type": "builtin_curated",
                        "usage_note": "行业素材只作为候选参考，最终以项目资料和数据为准。",
                    },
                    tags=pack_data.get("tags") or [],
                    published_at=utc_now(),
                )
                try:
                    async with db.begin_nested():
                        db.add(pack)
                        await db.flush()
                except IntegrityError:
                    pack = await db.scalar(
                        select(IndustryKnowledgePack).where(
                            IndustryKnowledgePack.pack_key == pack_data["pack_key"],
                            IndustryKnowledgePack.version == pack_data["version"],
                        )
                    )
                if not pack:
                    raise RuntimeError(f"行业知识素材包初始化失败: {pack_data['pack_key']}@{pack_data['version']}")
            else:
                if self._is_manually_deleted_pack(pack):
                    continue
                self._refresh_builtin_pack_metadata(pack, pack_data)
            existing_asset_keys = {
                item.asset_key
                for item in (
                    await db.execute(
                        select(IndustryKnowledgeAsset).where(IndustryKnowledgeAsset.pack_id == pack.id)
                    )
                ).scalars().all()
            }
            if self._is_builtin_pack_source(pack.source_summary):
                manually_deleted_asset_keys = set((pack.source_summary or {}).get("manual_deleted_asset_keys") or [])
                incoming_asset_keys = {
                    str(asset_data.get("asset_key") or "").strip()
                    for asset_data in pack_data.get("assets", [])
                    if str(asset_data.get("asset_key") or "").strip()
                    and str(asset_data.get("asset_key") or "").strip() not in manually_deleted_asset_keys
                }
                if incoming_asset_keys:
                    cleanup_source_kinds = ["builtin_curated", "builtin_package", "external_ontology"]
                    package_path = str((pack.source_summary or {}).get("package_path") or "")
                    is_default_builtin_package = (
                        package_path
                        and Path(package_path).resolve().is_relative_to(self.DEFAULT_PACKAGE_ROOT.resolve())
                    )
                    if package_path and not is_default_builtin_package:
                        cleanup_source_kinds.append("ai_generated_industry_pack")
                    await db.execute(
                        delete(IndustryKnowledgeAsset).where(
                            IndustryKnowledgeAsset.pack_id == pack.id,
                            IndustryKnowledgeAsset.source_kind.in_(cleanup_source_kinds),
                            IndustryKnowledgeAsset.asset_key.not_in(incoming_asset_keys),
                        )
                    )
                    existing_asset_keys = {
                        item.asset_key
                        for item in (
                            await db.execute(
                                select(IndustryKnowledgeAsset).where(IndustryKnowledgeAsset.pack_id == pack.id)
                            )
                        ).scalars().all()
                    }
            manually_deleted_asset_keys = set((pack.source_summary or {}).get("manual_deleted_asset_keys") or [])
            for asset_data in pack_data.get("assets", []):
                if str(asset_data.get("asset_key") or "").strip() in manually_deleted_asset_keys:
                    continue
                if asset_data["asset_key"] in existing_asset_keys:
                    await self._refresh_builtin_asset(db, pack, pack_data, asset_data)
                    continue
                source_type = pack_data.get("source_summary", {}).get("source_type") or "builtin_curated"
                asset = IndustryKnowledgeAsset(
                        pack_id=pack.id,
                        asset_key=asset_data["asset_key"],
                        asset_type=asset_data["asset_type"],
                        title=asset_data["title"],
                        canonical_name=asset_data.get("canonical_name") or asset_data["title"],
                        summary=asset_data.get("summary"),
                        payload_json=asset_data.get("payload_json") or {},
                        evidence_refs_json=asset_data.get("evidence_refs") or [
                            {
                                "source_type": source_type,
                                "pack_key": pack_data["pack_key"],
                                "license_type": pack_data.get("license_type"),
                            }
                        ],
                        confidence=asset_data.get("confidence", 0.78),
                        source_kind=asset_data.get("source_kind") or source_type,
                        source_ref=asset_data.get("source_ref") or pack_data["pack_key"],
                        license_ref=asset_data.get("license_ref") or pack_data.get("license_type"),
                        tags=asset_data.get("tags") or pack_data.get("tags") or [],
                        status="active",
                    )
                try:
                    async with db.begin_nested():
                        db.add(asset)
                        await db.flush()
                        existing_asset_keys.add(asset_data["asset_key"])
                except IntegrityError:
                    existing_asset_keys.add(asset_data["asset_key"])
        await self._retire_product_builtin_packs(db)
        await db.flush()

    async def _retire_product_builtin_packs(self, db: AsyncSession) -> None:
        packs = (
            await db.execute(
                select(IndustryKnowledgePack).where(
                    IndustryKnowledgePack.pack_key.in_(self.RETIRED_PRODUCT_BUILTIN_PACK_KEYS)
                )
            )
        ).scalars().all()
        for pack in packs:
            source_summary = dict(pack.source_summary or {})
            source_summary.update({
                "retired_builtin_resource": True,
                "retired_reason": "不再作为产品默认内置行业知识素材包展示。",
            })
            pack.source_summary = source_summary
            pack.status = "disabled"

    def _is_retired_product_builtin_pack(self, pack: IndustryKnowledgePack | None) -> bool:
        if not pack:
            return False
        if pack.pack_key in self.RETIRED_PRODUCT_BUILTIN_PACK_KEYS:
            return True
        return bool((pack.source_summary or {}).get("retired_builtin_resource"))

    def _is_manually_deleted_pack(self, pack: IndustryKnowledgePack | None) -> bool:
        if not pack:
            return False
        return bool((pack.source_summary or {}).get("manual_deleted"))

    def _is_hidden_pack(self, pack: IndustryKnowledgePack | None) -> bool:
        return self._is_retired_product_builtin_pack(pack) or self._is_manually_deleted_pack(pack)

    def _is_builtin_pack_source(self, source_summary: dict[str, Any] | None) -> bool:
        source_type = (source_summary or {}).get("source_type")
        return source_type in {None, "builtin_curated", "builtin_package", "external_ontology"}

    async def _ensure_deep_generated_pack_assets(
        self,
        db: AsyncSession,
        packs: list[IndustryKnowledgePack],
    ) -> bool:
        changed = False
        for pack in packs:
            source_summary = pack.source_summary or {}
            source_type = source_summary.get("source_type")
            generation_method = source_summary.get("generation_method")
            package_path = str(source_summary.get("package_path") or "")
            platform_builtin_expandable = source_type == "builtin_curated" or (
                source_type == "builtin_package"
                and package_path
                and Path(package_path).resolve().is_relative_to(self.DEFAULT_PACKAGE_ROOT.resolve())
            )
            if (
                source_type != "ai_generated_industry_pack"
                and generation_method not in {"ai_assisted_baseline", "skill_langgraph_pipeline"}
                and not platform_builtin_expandable
            ):
                continue
            manually_deleted_asset_keys = set((source_summary or {}).get("manual_deleted_asset_keys") or [])
            assets = list(pack.assets or [])
            needs_regeneration = source_summary.get("deep_generation_version") != self.DEEP_GENERATION_VERSION
            if needs_regeneration:
                await db.execute(
                    delete(IndustryKnowledgeAsset).where(
                        IndustryKnowledgeAsset.pack_id == pack.id,
                        IndustryKnowledgeAsset.source_kind == "ai_generated_industry_pack",
                    )
                )
                assets = [
                    asset
                    for asset in assets
                    if asset.source_kind != "ai_generated_industry_pack"
                ]
            needs_asset_expansion = self._needs_deep_generation_expansion([
                {"asset_type": asset.asset_type, "asset_key": asset.asset_key}
                for asset in assets
            ])
            needs_object_enrichment = any(
                asset.asset_type == "object"
                and len((asset.payload_json or {}).get("attributes") or []) < self.DEEP_OBJECT_MIN_ATTRIBUTE_COUNT
                for asset in assets
            )
            if not needs_regeneration and not needs_asset_expansion and not needs_object_enrichment:
                continue
            existing_keys = {asset.asset_key for asset in assets}
            industry_name, scenario = self._derive_pack_generation_context(pack)
            pack_changed = False
            if needs_object_enrichment:
                for asset in assets:
                    if asset.asset_type != "object":
                        continue
                    payload = dict(asset.payload_json or {})
                    enriched_payload = self._enrich_object_payload_attributes(
                        payload,
                        title=asset.title,
                        industry_name=industry_name,
                        scenario=scenario,
                    )
                    if enriched_payload != payload:
                        asset.payload_json = enriched_payload
                        changed = True
                        pack_changed = True
            generated_assets = self._draft_generation_assets(
                pack_key=pack.pack_key,
                industry_name=industry_name,
                scenario=scenario,
                source_policy=source_summary.get("source_policy") or {"use_model_knowledge": True},
            )
            for asset_data in generated_assets:
                asset_key = str(asset_data.get("asset_key") or "")
                if not asset_key or asset_key in existing_keys or asset_key in manually_deleted_asset_keys:
                    continue
                db.add(self._make_asset_from_import(pack.id, asset_data, fallback_source_ref=None))
                existing_keys.add(asset_key)
                changed = True
                pack_changed = True
            if pack_changed:
                pack.source_summary = {
                    **source_summary,
                    "auto_expanded_existing_ai_pack": True,
                    "deep_asset_minimum": self.DEEP_GENERATION_MIN_ASSET_COUNT,
                    "deep_generation_version": self.DEEP_GENERATION_VERSION,
                    "scenario": scenario,
                }
        if changed:
            await db.flush()
        return changed

    def _derive_pack_generation_context(self, pack: IndustryKnowledgePack) -> tuple[str, str]:
        source_summary = pack.source_summary or {}
        industry_name = (pack.tags or [None])[0] or pack.industry_id or "行业"
        scenario = str(source_summary.get("scenario") or "").strip()
        if not scenario:
            scenario = str(pack.name or "").strip()
            for suffix in (
                "基础知识素材包",
                "知识素材包",
                "AI 知识素材包",
                "AI辅助生成素材包",
                "基础包",
            ):
                scenario = scenario.replace(suffix, "")
            scenario = scenario.strip(" ·-")
        if not scenario:
            scenario = f"{industry_name}经营"
        return str(industry_name), scenario

    def _industry_context_label(self, *, industry_name: str, scenario: str) -> str:
        industry = str(industry_name or "").strip()
        scene = str(scenario or "").strip()
        if not industry:
            return scene or "行业场景"
        if not scene:
            return industry
        if industry in scene:
            return scene
        return f"{industry}{scene}"

    async def _refresh_builtin_asset(
        self,
        db: AsyncSession,
        pack: IndustryKnowledgePack,
        pack_data: dict[str, Any],
        asset_data: dict[str, Any],
    ) -> None:
        asset = await db.scalar(
            select(IndustryKnowledgeAsset).where(
                IndustryKnowledgeAsset.pack_id == pack.id,
                IndustryKnowledgeAsset.asset_key == asset_data["asset_key"],
            )
        )
        if not asset or asset.source_kind not in {None, "builtin_curated", "builtin_package", "external_ontology"}:
            return
        source_type = pack_data.get("source_summary", {}).get("source_type") or "builtin_curated"
        asset.asset_type = asset_data["asset_type"]
        asset.title = asset_data["title"]
        asset.canonical_name = asset_data.get("canonical_name") or asset_data["title"]
        asset.summary = asset_data.get("summary")
        asset.payload_json = asset_data.get("payload_json") or {}
        asset.evidence_refs_json = asset_data.get("evidence_refs") or [
            {
                "source_type": source_type,
                "pack_key": pack_data["pack_key"],
                "license_type": pack_data.get("license_type"),
            }
        ]
        asset.confidence = asset_data.get("confidence", 0.78)
        asset.source_kind = asset_data.get("source_kind") or source_type
        asset.source_ref = asset_data.get("source_ref") or pack_data["pack_key"]
        asset.license_ref = asset_data.get("license_ref") or pack_data.get("license_type")
        asset.tags = asset_data.get("tags") or pack_data.get("tags") or []
        asset.status = "active"

    def _refresh_builtin_pack_metadata(self, pack: IndustryKnowledgePack, pack_data: dict[str, Any]) -> None:
        source_type = (pack_data.get("source_summary") or {}).get("source_type") or "builtin_curated"
        current_source_type = (pack.source_summary or {}).get("source_type")
        if current_source_type not in {None, "builtin_curated", "builtin_package", "external_ontology"}:
            return
        pack.industry_id = pack_data.get("industry_id")
        pack.name = pack_data.get("name") or pack.name
        pack.description = pack_data.get("description")
        pack.license_type = pack_data.get("license_type")
        pack.license_summary = pack_data.get("license_summary")
        previous_source_summary = dict(pack.source_summary or {})
        next_source_summary = pack_data.get("source_summary") or {
            "source_type": source_type,
            "usage_note": "行业素材只作为候选参考，最终以项目资料和数据为准。",
        }
        for key in (
            "auto_expanded_existing_ai_pack",
            "deep_asset_minimum",
            "deep_generation_version",
            "scenario",
        ):
            if key in previous_source_summary:
                next_source_summary[key] = previous_source_summary[key]
        pack.source_summary = next_source_summary
        pack.tags = pack_data.get("tags") or []
        if pack.status != "disabled":
            pack.status = "published"
        if pack.status == "published" and not pack.published_at:
            pack.published_at = utc_now()

    def load_builtin_package_definitions(
        self,
        *,
        package_roots: list[str | Path] | None = None,
    ) -> list[dict[str, Any]]:
        roots = [Path(root) for root in (package_roots or [self.DEFAULT_PACKAGE_ROOT])]
        packages: list[dict[str, Any]] = []
        for root in roots:
            if not root.exists() or not root.is_dir():
                continue
            for package_dir in sorted(item for item in root.iterdir() if item.is_dir()):
                metadata_path = package_dir / "metadata.json"
                assets_path = package_dir / "assets.json"
                source_dir = package_dir / "source"
                if not metadata_path.exists() or (not assets_path.exists() and not source_dir.exists()):
                    continue
                if source_dir.exists():
                    source_pack = build_industry_pack_from_source_bundle(package_dir)
                    metadata = source_pack["pack"]
                    assets = source_pack["assets"]
                    license_text = ""
                    license_path = package_dir / "license.md"
                    if license_path.exists():
                        license_text = license_path.read_text(encoding="utf-8").strip()
                    packages.append(self._normalize_package_directory_payload(package_dir, metadata, assets, license_text))
                    continue
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                assets = json.loads(assets_path.read_text(encoding="utf-8"))
                if not isinstance(assets, list):
                    raise ValueError(f"行业知识素材包 assets.json 必须是数组: {package_dir}")
                license_text = ""
                license_path = package_dir / "license.md"
                if license_path.exists():
                    license_text = license_path.read_text(encoding="utf-8").strip()
                pack = self._normalize_package_directory_payload(package_dir, metadata, assets, license_text)
                packages.append(pack)
        return packages

    def _normalize_package_directory_payload(
        self,
        package_dir: Path,
        metadata: dict[str, Any],
        assets: list[dict[str, Any]],
        license_text: str,
    ) -> dict[str, Any]:
        pack_key = str(metadata.get("pack_key") or package_dir.name).strip()
        if not pack_key:
            raise ValueError(f"行业知识素材包缺少 pack_key: {package_dir}")
        version = str(metadata.get("version") or "1.0").strip()
        license_summary = metadata.get("license_summary")
        if license_text:
            license_summary = "\n\n".join(item for item in [license_summary, license_text] if item)
        source_summary = dict(metadata.get("source_summary") or {})
        source_summary.setdefault("source_type", "builtin_package")
        source_summary.setdefault("source_package", pack_key)
        source_summary["package_path"] = str(package_dir)
        source_summary.setdefault("usage_note", "行业素材只作为候选参考，最终以项目资料和数据为准。")
        return {
            "pack_key": pack_key,
            "industry_id": metadata.get("industry_id"),
            "name": metadata.get("name") or pack_key,
            "version": version,
            "description": metadata.get("description"),
            "license_type": metadata.get("license_type") or "builtin-package",
            "license_summary": license_summary,
            "source_summary": source_summary,
            "tags": metadata.get("tags") or [],
            "assets": [self._normalize_package_asset(pack_key, asset) for asset in assets],
        }

    def _normalize_package_asset(self, pack_key: str, asset: dict[str, Any]) -> dict[str, Any]:
        payload = asset.get("payload_json")
        if payload is None:
            payload = asset.get("payload")
        return {
            "asset_key": asset.get("asset_key"),
            "asset_type": asset.get("asset_type"),
            "title": asset.get("title"),
            "canonical_name": asset.get("canonical_name") or asset.get("title"),
            "summary": asset.get("summary"),
            "payload_json": payload or {},
            "confidence": asset.get("confidence", 0.78),
            "tags": asset.get("tags") or [],
            "evidence_refs": asset.get("evidence_refs") or asset.get("evidence_refs_json") or [],
            "source_kind": asset.get("source_kind"),
            "source_ref": asset.get("source_ref") or pack_key,
            "license_ref": asset.get("license_ref"),
        }

    async def list_packs(self, db: AsyncSession, *, include_assets: bool = False) -> list[dict[str, Any]]:
        await self.ensure_builtin_seed_packs(db)
        query = select(IndustryKnowledgePack).order_by(IndustryKnowledgePack.industry_id, IndustryKnowledgePack.name)
        if include_assets:
            query = query.options(selectinload(IndustryKnowledgePack.assets))
        packs = (await db.execute(query)).scalars().all()
        packs = [pack for pack in packs if not self._is_hidden_pack(pack)]
        if include_assets and await self._ensure_deep_generated_pack_assets(db, packs):
            packs = (
                await db.execute(
                    select(IndustryKnowledgePack)
                    .order_by(IndustryKnowledgePack.industry_id, IndustryKnowledgePack.name)
                    .options(selectinload(IndustryKnowledgePack.assets))
                )
            ).scalars().all()
            packs = [pack for pack in packs if not self._is_hidden_pack(pack)]
        if include_assets:
            return [self._pack_to_dict(pack, include_assets=True) for pack in packs]

        pack_ids = [pack.id for pack in packs if pack.id]
        asset_counts: dict[int, int] = {}
        if pack_ids:
            count_rows = (
                await db.execute(
                    select(IndustryKnowledgeAsset.pack_id, func.count(IndustryKnowledgeAsset.id))
                    .where(IndustryKnowledgeAsset.pack_id.in_(pack_ids))
                    .group_by(IndustryKnowledgeAsset.pack_id)
                )
            ).all()
            asset_counts = {int(pack_id): int(count or 0) for pack_id, count in count_rows}

        return [
            {
                **self._pack_to_dict(pack, include_assets=False),
                "asset_count": asset_counts.get(int(pack.id), 0),
            }
            for pack in packs
        ]

    async def get_pack(self, db: AsyncSession, pack_id: int) -> dict[str, Any] | None:
        await self.ensure_builtin_seed_packs(db)
        pack = await db.scalar(
            select(IndustryKnowledgePack)
            .where(IndustryKnowledgePack.id == pack_id)
            .options(selectinload(IndustryKnowledgePack.assets))
        )
        if pack and await self._ensure_deep_generated_pack_assets(db, [pack]):
            pack = await db.scalar(
                select(IndustryKnowledgePack)
                .where(IndustryKnowledgePack.id == pack_id)
                .options(selectinload(IndustryKnowledgePack.assets))
            )
        if self._is_hidden_pack(pack):
            return None
        return self._pack_to_dict(pack, include_assets=True) if pack else None

    async def update_pack(
        self,
        db: AsyncSession,
        pack_id: int,
        changes: dict[str, Any],
        *,
        user_id: int | None = None,
    ) -> dict[str, Any]:
        await self.ensure_builtin_seed_packs(db)
        pack = await db.scalar(
            select(IndustryKnowledgePack)
            .where(IndustryKnowledgePack.id == pack_id)
            .options(selectinload(IndustryKnowledgePack.assets))
        )
        if not pack:
            raise ValueError(f"行业知识素材包不存在: {pack_id}")
        for field, value in (changes or {}).items():
            if field not in self.PACK_MUTABLE_FIELDS:
                continue
            if field == "status":
                value = self._normalize_pack_status(value)
                if value == "published":
                    self._mark_ai_generated_pack_confirmed(pack, user_id=user_id)
            if field in {"source_summary"} and value is None:
                value = {}
            if field in {"tags"} and value is None:
                value = []
            setattr(pack, field, value)
        await db.flush()
        return self._pack_to_dict(pack, include_assets=True)

    async def delete_pack(self, db: AsyncSession, pack_id: int) -> dict[str, Any]:
        await self.ensure_builtin_seed_packs(db)
        pack = await db.scalar(
            select(IndustryKnowledgePack)
            .where(IndustryKnowledgePack.id == pack_id)
            .options(selectinload(IndustryKnowledgePack.assets))
        )
        if not pack or self._is_hidden_pack(pack):
            raise ValueError(f"行业知识素材包不存在: {pack_id}")
        asset_ids = select(IndustryKnowledgeAsset.id).where(IndustryKnowledgeAsset.pack_id == pack.id)
        await db.execute(
            delete(ProjectIndustryAssetAdoption).where(ProjectIndustryAssetAdoption.pack_asset_id.in_(asset_ids))
        )
        await db.execute(delete(ProjectIndustryPackBinding).where(ProjectIndustryPackBinding.pack_id == pack.id))
        source_summary = dict(pack.source_summary or {})
        source_summary.update({
            "manual_deleted": True,
            "manual_deleted_at": utc_now().isoformat(),
            "manual_deleted_reason": "管理员在资产中心手动删除。",
        })
        pack.source_summary = source_summary
        pack.status = "disabled"
        await db.flush()
        return {
            "deleted": True,
            "pack_id": pack.id,
            "pack_key": pack.pack_key,
        }

    async def create_pack_asset(
        self,
        db: AsyncSession,
        pack_id: int,
        asset_data: dict[str, Any],
    ) -> dict[str, Any]:
        await self.ensure_builtin_seed_packs(db)
        pack = await self._get_pack_for_asset_maintenance(db, pack_id)
        asset_key = str((asset_data or {}).get("asset_key") or "").strip()
        if not asset_key:
            raise ValueError("行业素材缺少 asset_key")
        existing = await db.scalar(
            select(IndustryKnowledgeAsset).where(
                IndustryKnowledgeAsset.pack_id == pack.id,
                IndustryKnowledgeAsset.asset_key == asset_key,
            )
        )
        if existing:
            raise ValueError(f"行业素材标识已存在: {asset_key}")
        normalized_data = dict(asset_data or {})
        normalized_data.setdefault("source_kind", "manual_maintenance")
        normalized_data.setdefault("source_ref", pack.pack_key)
        asset = self._make_asset_from_import(pack.id, normalized_data, fallback_source_ref=pack.pack_key)
        db.add(asset)
        self._remove_manual_deleted_asset_key(pack, asset.asset_key)
        await db.flush()
        return self._asset_to_dict(asset, include_pack=False)

    async def update_pack_asset(
        self,
        db: AsyncSession,
        pack_id: int,
        asset_id: int,
        changes: dict[str, Any],
    ) -> dict[str, Any]:
        await self.ensure_builtin_seed_packs(db)
        await self._get_pack_for_asset_maintenance(db, pack_id)
        asset = await db.scalar(
            select(IndustryKnowledgeAsset).where(
                IndustryKnowledgeAsset.id == asset_id,
                IndustryKnowledgeAsset.pack_id == pack_id,
            )
        )
        if not asset:
            raise ValueError(f"行业素材不存在: {asset_id}")
        await self._apply_asset_changes(db, asset, changes or {})
        await db.flush()
        return self._asset_to_dict(asset, include_pack=False)

    async def delete_pack_asset(self, db: AsyncSession, pack_id: int, asset_id: int) -> dict[str, Any]:
        await self.ensure_builtin_seed_packs(db)
        pack = await self._get_pack_for_asset_maintenance(db, pack_id)
        asset = await db.scalar(
            select(IndustryKnowledgeAsset).where(
                IndustryKnowledgeAsset.id == asset_id,
                IndustryKnowledgeAsset.pack_id == pack.id,
            )
        )
        if not asset:
            raise ValueError(f"行业素材不存在: {asset_id}")
        self._remember_manual_deleted_asset_key(pack, asset.asset_key)
        await db.execute(
            delete(ProjectIndustryAssetAdoption).where(ProjectIndustryAssetAdoption.pack_asset_id == asset.id)
        )
        await db.delete(asset)
        await db.flush()
        return {
            "deleted": True,
            "pack_id": pack.id,
            "asset_id": asset_id,
            "asset_key": asset.asset_key,
        }

    async def export_pack_package(self, db: AsyncSession, pack_id: int) -> dict[str, Any]:
        await self.ensure_builtin_seed_packs(db)
        pack = await db.scalar(
            select(IndustryKnowledgePack)
            .where(IndustryKnowledgePack.id == pack_id)
        )
        if not pack:
            raise ValueError(f"行业知识素材包不存在: {pack_id}")
        assets = (
            await db.execute(
                select(IndustryKnowledgeAsset)
                .where(IndustryKnowledgeAsset.pack_id == pack.id)
                .order_by(IndustryKnowledgeAsset.asset_key)
            )
        ).scalars().all()
        return {
            "format": "industry_knowledge_pack",
            "format_version": "1.0",
            "exported_at": utc_now().isoformat(),
            "pack": {
                "pack_key": pack.pack_key,
                "industry_id": pack.industry_id,
                "name": pack.name,
                "version": pack.version,
                "description": pack.description,
                "status": pack.status,
                "license_type": pack.license_type,
                "license_summary": pack.license_summary,
                "source_summary": pack.source_summary or {},
                "tags": pack.tags or [],
            },
            "assets": [self._asset_to_package_dict(asset) for asset in assets],
        }

    async def import_pack_package(
        self,
        db: AsyncSession,
        package_payload: dict[str, Any],
        *,
        user_id: int | None = None,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        await self.ensure_builtin_seed_packs(db)
        pack_data = dict((package_payload or {}).get("pack") or {})
        assets_data = list((package_payload or {}).get("assets") or [])
        self._validate_import_pack_data(pack_data)
        pack_key = pack_data["pack_key"].strip()
        version = str(pack_data.get("version") or "1.0").strip()
        pack = await db.scalar(
            select(IndustryKnowledgePack)
            .where(
                IndustryKnowledgePack.pack_key == pack_key,
                IndustryKnowledgePack.version == version,
            )
            .options(selectinload(IndustryKnowledgePack.assets))
        )
        mode = "created"
        if pack and not overwrite:
            raise ValueError(f"行业知识素材包已存在: {pack_key}@{version}")
        if not pack:
            pack = IndustryKnowledgePack(
                pack_key=pack_key,
                version=version,
                created_by=user_id,
            )
            db.add(pack)
        else:
            mode = "updated"
            await db.execute(delete(IndustryKnowledgeAsset).where(IndustryKnowledgeAsset.pack_id == pack.id))
            await db.flush()
        self._apply_pack_import_data(pack, pack_data)
        await db.flush()
        for asset_data in assets_data:
            db.add(self._make_asset_from_import(pack.id, asset_data, fallback_source_ref=pack.pack_key))
        await db.flush()
        imported_pack = await db.get(IndustryKnowledgePack, pack.id)
        asset_count = await db.scalar(
            select(func.count()).select_from(IndustryKnowledgeAsset).where(IndustryKnowledgeAsset.pack_id == pack.id)
        )
        return {
            "mode": mode,
            "pack": self._pack_to_dict(imported_pack or pack, include_assets=False),
            "asset_count": int(asset_count or 0),
        }

    async def create_ai_generation_job(
        self,
        db: AsyncSession,
        *,
        industry_id: str | None,
        industry_name: str,
        scenario: str | None = None,
        depth: str = "deep",
        source_policy: dict[str, Any] | None = None,
        pack_key: str | None = None,
        user_id: int | None = None,
        generated_assets: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Create a draft industry knowledge pack from the AI generation pipeline contract.

        The first phase is deterministic and auditable: it creates the job, a draft
        pack, and a compact candidate asset set. The actual LLM / web research
        pipeline is attached through Skill and Tool contracts, without changing
        this persistence boundary.
        """
        await self.ensure_builtin_seed_packs(db)
        normalized_industry_name = str(industry_name or "").strip()
        if not normalized_industry_name:
            raise ValueError("请填写行业名称")
        normalized_depth = "deep"
        policy = self._normalize_generation_source_policy(source_policy)
        generated_pack_key = self._generation_pack_key(pack_key, industry_id, normalized_industry_name, scenario)
        existing_pack = await db.scalar(
            select(IndustryKnowledgePack).where(
                IndustryKnowledgePack.pack_key == generated_pack_key,
                IndustryKnowledgePack.version == "1.0-draft",
            )
        )
        if existing_pack:
            raise ValueError(f"行业知识素材包草稿已存在: {generated_pack_key}")

        risk_flags = self._generation_risk_flags(policy)
        pipeline_steps = self._generation_pipeline_steps(policy)
        normalized_scenario = str(scenario or "").strip() or "通用经营"
        source_summary = {
            "source_type": "ai_generated_industry_pack",
            "generation_method": "skill_langgraph_pipeline",
            "source_package": generated_pack_key,
            "source_policy": policy,
            "scenario": normalized_scenario,
            "depth": normalized_depth,
            "risk_flags": risk_flags,
            "review_status": "pending_admin_review",
            "human_confirmed": False,
            "usage_note": "AI 生成行业素材只作为候选参考；启用前需管理员审阅，项目建模仍以项目资料、数据源和业务问题为准。",
            "pipeline": [step["key"] for step in pipeline_steps],
        }
        pack = IndustryKnowledgePack(
            pack_key=generated_pack_key,
            industry_id=str(industry_id or "").strip() or self._slug(normalized_industry_name),
            name=f"{normalized_industry_name}{('·' + scenario.strip()) if scenario and scenario.strip() else ''} AI 知识素材包",
            version="1.0-draft",
            description=f"由 AI 生成流水线创建的{normalized_industry_name}候选行业知识素材草稿。",
            status="draft",
            license_type=None,
            license_summary=None,
            source_summary=source_summary,
            tags=[item for item in [normalized_industry_name, scenario, "AI生成", normalized_depth] if item],
            created_by=user_id,
        )
        db.add(pack)
        await db.flush()

        assets = self._normalize_generated_assets(
            generated_assets,
            pack_key=generated_pack_key,
            industry_name=normalized_industry_name,
            scenario=normalized_scenario,
            source_policy=policy,
        )
        used_fallback_assets = not assets
        if used_fallback_assets:
            assets = self._draft_generation_assets(
                pack_key=generated_pack_key,
                industry_name=normalized_industry_name,
                scenario=normalized_scenario,
                source_policy=policy,
            )
            pack.source_summary = {**(pack.source_summary or {}), "used_fallback_assets": True}
        auto_expanded_deep_assets = self._needs_deep_generation_expansion(assets)
        if auto_expanded_deep_assets:
            assets = self._merge_deep_generation_assets(
                assets,
                pack_key=generated_pack_key,
                industry_name=normalized_industry_name,
                scenario=normalized_scenario,
                source_policy=policy,
            )
            pack.source_summary = {
                **(pack.source_summary or {}),
                "auto_expanded_deep_assets": True,
            }
        for asset_data in assets:
            db.add(self._make_asset_from_import(pack.id, asset_data, fallback_source_ref=None))

        job = IndustryKnowledgeGenerationJob(
            job_key=f"ikg_{uuid4().hex[:16]}",
            pack_id=pack.id,
            industry_id=pack.industry_id,
            industry_name=normalized_industry_name,
            scenario=str(scenario or "").strip() or None,
            depth=normalized_depth,
            source_policy=policy,
            status="completed",
            pipeline_steps=pipeline_steps,
            result_summary={
                "asset_count": len(assets),
                "pack_key": generated_pack_key,
                "used_fallback_assets": used_fallback_assets,
                "auto_expanded_deep_assets": auto_expanded_deep_assets,
                "review_status": "pending_admin_review",
            },
            risk_flags=risk_flags,
            created_by=user_id,
            completed_at=utc_now(),
        )
        db.add(job)
        await db.flush()
        return {
            "job": self._generation_job_to_dict(job),
            "pack": self._pack_to_dict(pack, include_assets=False),
            "asset_count": len(assets),
            "usage_boundary": "AI 生成素材包为候选草稿，启用前需管理员审阅；不得直接视为项目事实或最终本体。",
        }

    async def get_generation_job(self, db: AsyncSession, job_key: str) -> dict[str, Any] | None:
        job = await db.scalar(
            select(IndustryKnowledgeGenerationJob)
            .where(IndustryKnowledgeGenerationJob.job_key == job_key)
            .options(selectinload(IndustryKnowledgeGenerationJob.pack))
        )
        if not job:
            return None
        payload = self._generation_job_to_dict(job)
        if job.pack:
            payload["pack"] = self._pack_to_dict(job.pack, include_assets=False)
        return payload

    async def bind_pack_to_project(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        pack_id: int,
        user_id: int | None = None,
        reason: str | None = None,
        priority: int = 100,
    ) -> dict[str, Any]:
        await self.ensure_builtin_seed_packs(db)
        project = await db.get(Project, project_id)
        pack = await db.get(IndustryKnowledgePack, pack_id)
        if not project:
            raise ValueError(f"项目不存在: {project_id}")
        if not pack:
            raise ValueError(f"行业知识素材包不存在: {pack_id}")
        if pack.status == "disabled":
            raise ValueError(f"行业知识素材包已停用: {pack_id}")
        binding = await db.scalar(
            select(ProjectIndustryPackBinding).where(
                ProjectIndustryPackBinding.project_id == project_id,
                ProjectIndustryPackBinding.pack_id == pack_id,
            )
        )
        if binding:
            binding.enabled = True
            binding.priority = priority
            binding.binding_reason = reason or binding.binding_reason
            binding.pack_version = pack.version
        else:
            binding = ProjectIndustryPackBinding(
                project_id=project_id,
                pack_id=pack_id,
                pack_version=pack.version,
                enabled=True,
                priority=priority,
                binding_reason=reason,
                created_by=user_id,
            )
            db.add(binding)
        await db.flush()
        return self._binding_to_dict(binding, pack)

    async def unbind_pack_from_project(self, db: AsyncSession, *, project_id: int, pack_id: int) -> dict[str, Any]:
        binding = await db.scalar(
            select(ProjectIndustryPackBinding).where(
                ProjectIndustryPackBinding.project_id == project_id,
                ProjectIndustryPackBinding.pack_id == pack_id,
            )
        )
        if not binding:
            return {"project_id": project_id, "pack_id": pack_id, "enabled": False, "changed": False}
        binding.enabled = False
        await db.flush()
        return {"project_id": project_id, "pack_id": pack_id, "enabled": False, "changed": True}

    async def read_project_context(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        intent: str | None = None,
        asset_types: list[str] | None = None,
        limit: int = 30,
        pack_ids: list[int] | None = None,
        asset_ids: list[int] | None = None,
        asset_keys: list[str] | None = None,
        query: str | None = None,
        offset: int = 0,
        include_payload: bool = True,
    ) -> dict[str, Any]:
        """读项目**已绑定且启用**的行业素材上下文（候选参考，不是项目事实）。

        读取面只看用户的绑定决定：未绑定/已停用的包不进参考面；要读未绑定的包，
        先向用户推荐并由用户决定是否绑定（`list_packs_for_project` 只用于浏览与推荐）。

        - `intent` / `query`：本次意图（query 优先），用于加权匹配；
        - `asset_types`：按素材类型过滤；
        - `pack_ids`：只看其中某几个已绑定的包；
        - `asset_ids` / `asset_keys`：**精确点读**指定素材（仍然限定在已绑定且启用的包内）；
        - `offset` + `limit`：分页（此前只有 limit，命中多了模型看不到后面的）。
        """
        await self.ensure_builtin_seed_packs(db)
        binding_query = (
            select(ProjectIndustryPackBinding)
            .where(
                ProjectIndustryPackBinding.project_id == project_id,
                ProjectIndustryPackBinding.enabled.is_(True),
            )
            .options(selectinload(ProjectIndustryPackBinding.pack).selectinload(IndustryKnowledgePack.assets))
            .order_by(ProjectIndustryPackBinding.priority.asc(), ProjectIndustryPackBinding.id.asc())
        )
        wanted_pack_ids = {int(item) for item in (pack_ids or []) if str(item).strip()}
        if wanted_pack_ids:
            binding_query = binding_query.where(ProjectIndustryPackBinding.pack_id.in_(wanted_pack_ids))
        bindings = (await db.execute(binding_query)).scalars().all()

        wanted_types = {item.strip() for item in (asset_types or []) if item and item.strip()}
        effective_query = (query or intent or "").strip()
        keywords = self._intent_keywords(effective_query)
        wanted_asset_ids = {int(item) for item in (asset_ids or []) if str(item).strip()}
        wanted_asset_keys = {self._match_text(item) for item in (asset_keys or []) if str(item).strip()}
        exact_read = bool(wanted_asset_ids or wanted_asset_keys)
        by_id: dict[int, IndustryKnowledgeAsset] = {}
        for binding in bindings:
            for asset in binding.pack.assets:
                if asset.id:
                    by_id[int(asset.id)] = asset

        blocked: list[dict[str, Any]] = []
        missing: list[dict[str, Any]] = []
        if exact_read:
            # 精确点读：先看是否落在已绑定且启用的包里，未绑定的如实回报（不静默给数据）
            missing_ids = sorted(wanted_asset_ids - set(by_id))
            missing_keys = sorted(wanted_asset_keys)
            if missing_ids or missing_keys:
                stray = (
                    await db.execute(
                        select(IndustryKnowledgeAsset)
                        .where(
                            or_(
                                IndustryKnowledgeAsset.id.in_(missing_ids or [0]),
                                func.lower(IndustryKnowledgeAsset.asset_key).in_(missing_keys or [""]),
                            )
                        )
                        .options(selectinload(IndustryKnowledgeAsset.pack))
                    )
                ).scalars().all()
                for asset in stray:
                    blocked.append(
                        {
                            "asset_id": asset.id,
                            "asset_key": asset.asset_key,
                            "title": asset.title,
                            "pack_id": asset.pack_id,
                            "pack_name": asset.pack.name if asset.pack else None,
                            "reason": "unbound_pack",
                            "message": "该素材属于未绑定或已停用的行业包；读取前请先向用户推荐并征得同意后再绑定。",
                        }
                    )
                found_ids = {int(asset.id) for asset in stray if asset.id}
                found_keys = {self._match_text(asset.asset_key) for asset in stray}
                for asset_id in missing_ids:
                    if asset_id not in found_ids:
                        missing.append({"asset_id": asset_id, "reason": "asset_not_found"})
                for asset_key in sorted(missing_keys):
                    if asset_key not in found_keys:
                        missing.append({"asset_key": asset_key, "reason": "asset_not_found"})

        matched_assets: list[dict[str, Any]] = []
        for binding in bindings:
            for asset in binding.pack.assets:
                if asset.status != "active":
                    continue
                if wanted_types and asset.asset_type not in wanted_types:
                    continue
                detail = {"score": 0, "matched_terms": [], "match_reasons": []}
                if exact_read:
                    if int(asset.id) not in wanted_asset_ids and self._match_text(asset.asset_key) not in wanted_asset_keys:
                        continue
                    detail = {
                        "score": 0,
                        "matched_terms": [],
                        "match_reasons": ["按素材 ID/asset_key 精确读取"],
                    }
                else:
                    detail = self._asset_match_detail(asset, keywords)
                    if keywords and int(detail["score"]) <= 0:
                        continue
                item = self._asset_to_dict(asset, include_pack=False)
                if not include_payload:
                    item.pop("payload", None)
                item["pack_id"] = binding.pack.id
                item["pack_name"] = binding.pack.name
                item["pack_version"] = binding.pack.version
                item["match_score"] = int(detail["score"])
                item["matched_terms"] = list(detail["matched_terms"])
                item["match_reasons"] = list(detail["match_reasons"])
                matched_assets.append(item)

        matched_assets.sort(
            key=lambda item: (item.get("match_score", 0), item.get("confidence", 0)),
            reverse=True,
        )
        type_counts: dict[str, int] = defaultdict(int)
        for item in matched_assets:
            type_counts[item["asset_type"]] += 1
        page_size = max(1, min(int(limit or 30), 100))
        page_offset = max(0, int(offset or 0))
        page = matched_assets[page_offset:page_offset + page_size]
        return {
            "project_id": project_id,
            "intent": effective_query or None,
            "bound_packs": [self._binding_to_dict(binding, binding.pack) for binding in bindings],
            "matched_assets": page,
            "total_matched": len(matched_assets),
            "returned": len(page),
            "offset": page_offset,
            "limit": page_size,
            "truncated": page_offset + len(page) < len(matched_assets),
            "next_offset": (page_offset + len(page)) if page_offset + len(page) < len(matched_assets) else None,
            "type_counts": dict(type_counts),
            "blocked_unbound_assets": blocked,
            "missing_assets": missing,
            "usage_boundary": "行业知识素材只作为候选参考；正式建模仍以项目资料、业务问题、数据源和样本依据为准。",
            "user_choice_boundary": (
                "是否引用行业素材由用户决定：只有用户明确要求或同意后才绑定；"
                "未绑定/已停用的包不会进入读取面，需要时先向用户推荐再按其选择处理。"
            ),
        }

    async def list_packs_for_project(
        self,
        db: AsyncSession,
        *,
        project_id: int | None = None,
        keyword: str | None = None,
        industry_id: str | None = None,
        status: str = "published",
        include_asset_samples: int = 3,
        limit: int = 50,
    ) -> dict[str, Any]:
        """浏览/搜索行业素材包（只读，不需要绑定）：给"要不要向用户推荐引用"提供依据。

        此前只有 REST 与管理员页面能列包，模型在会话里拿不到 `pack_id`，绑定无从谈起。
        这里返回包的基本信息 + 素材类型分布 + 少量样例素材（可判断相关性）+ 本项目是否已绑定，
        匹配口径与读取上下文一致（规范名/别名/名称/标签/说明/素材内容加权）。
        """
        await self.ensure_builtin_seed_packs(db)
        packs = (
            await db.execute(
                select(IndustryKnowledgePack)
                .options(selectinload(IndustryKnowledgePack.assets))
                .order_by(IndustryKnowledgePack.industry_id.asc(), IndustryKnowledgePack.name.asc())
            )
        ).scalars().all()
        packs = [pack for pack in packs if not self._is_hidden_pack(pack)]
        normalized_status = str(status or "").strip().lower()
        if normalized_status and normalized_status != "all":
            packs = [pack for pack in packs if str(pack.status or "").lower() == normalized_status]
        normalized_industry = str(industry_id or "").strip()
        if normalized_industry:
            packs = [pack for pack in packs if str(pack.industry_id or "") == normalized_industry]

        bindings_by_pack_id: dict[int, ProjectIndustryPackBinding] = {}
        if project_id:
            bindings = (
                await db.execute(
                    select(ProjectIndustryPackBinding).where(
                        ProjectIndustryPackBinding.project_id == int(project_id)
                    )
                )
            ).scalars().all()
            bindings_by_pack_id = {int(item.pack_id): item for item in bindings}

        keywords = self._intent_keywords(keyword or "")
        sample_count = max(0, min(int(include_asset_samples or 0), 10))
        rows: list[dict[str, Any]] = []
        for pack in packs:
            assets = [asset for asset in pack.assets if asset.status == "active"]
            type_counts: dict[str, int] = defaultdict(int)
            for asset in assets:
                type_counts[asset.asset_type] += 1
            if keywords:
                # 包级相关度：包名/描述/标签 + 包内素材加权命中取最高与总和
                pack_text = self._match_text(
                    " ".join([pack.name or "", pack.description or "", " ".join(pack.tags or [])])
                )
                pack_hits = [item for item in keywords if self._match_text(item) and self._match_text(item) in pack_text]
                asset_details = [self._asset_match_detail(asset, keywords) for asset in assets]
                best_detail = max(asset_details, key=lambda item: int(item["score"]), default=None)
                best_asset = int(best_detail["score"]) if best_detail else 0
                hit_assets = sum(1 for item in asset_details if int(item["score"]) > 0)
                score = len(pack_hits) * 4 + best_asset + hit_assets
                if score <= 0:
                    continue
                reasons = [f"包名/描述命中：{item}" for item in pack_hits]
                if hit_assets:
                    reasons.append(f"包内 {hit_assets} 条素材命中关键词")
                # 把最佳素材的命中理由也带出来（规范名/别名/名称/标签…），供"该不该推荐给用户"复核
                if best_detail:
                    reasons.extend(str(item) for item in best_detail.get("match_reasons") or [])
            else:
                score = 0
                reasons = []
            sample_assets = [
                {
                    "asset_id": asset.id,
                    "asset_key": asset.asset_key,
                    "asset_type": asset.asset_type,
                    "title": asset.title,
                    "canonical_name": asset.canonical_name,
                    "summary": (asset.summary or "")[:160],
                    "confidence": asset.confidence,
                }
                for asset in sorted(assets, key=lambda item: float(item.confidence or 0), reverse=True)[:sample_count]
            ]
            binding = bindings_by_pack_id.get(int(pack.id))
            rows.append(
                {
                    **self._pack_to_dict(pack, include_assets=False),
                    "asset_count": len(assets),
                    "asset_type_counts": dict(type_counts),
                    "asset_samples": sample_assets,
                    "match_score": score,
                    "match_reasons": reasons,
                    "bound": binding is not None,
                    "enabled": bool(binding.enabled) if binding else False,
                    "priority": int(binding.priority) if binding else None,
                }
            )
        rows.sort(key=lambda item: (item.get("match_score", 0), item.get("asset_count", 0)), reverse=True)
        page_size = max(1, min(int(limit or 50), 200))
        page = rows[:page_size]
        industries = sorted({str(pack.industry_id) for pack in packs if pack.industry_id})
        return {
            "project_id": project_id,
            "keyword": (keyword or "").strip() or None,
            "industry_id": normalized_industry or None,
            "status": normalized_status or "published",
            "packs": page,
            "total": len(rows),
            "returned": len(page),
            "truncated": len(rows) > len(page),
            "industries": industries,
            "usage_boundary": "行业素材包是平台级候选语义资产，不是项目事实；浏览不需要绑定。",
            "user_choice_boundary": (
                "是否引用由用户决定：你只能向用户推荐（说明相关性与预期收益），"
                "由用户选择是否绑定；不要因为「看起来相关」就直接绑定或采纳。"
            ),
        }


    async def read_project_usage_summary(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        limit_per_pack: int = 5,
    ) -> dict[str, Any]:
        await self.ensure_builtin_seed_packs(db)
        bindings = (
            await db.execute(
                select(ProjectIndustryPackBinding)
                .where(
                    ProjectIndustryPackBinding.project_id == project_id,
                    ProjectIndustryPackBinding.enabled.is_(True),
                )
                .options(selectinload(ProjectIndustryPackBinding.pack))
                .order_by(ProjectIndustryPackBinding.priority.asc(), ProjectIndustryPackBinding.id.asc())
            )
        ).scalars().all()
        if not bindings:
            return {
                "project_id": project_id,
                "summary": {
                    "bound_pack_count": 0,
                    "adopted_asset_count": 0,
                    "used_asset_count": 0,
                    "reference_asset_count": 0,
                },
                "packs": [],
                "usage_boundary": "行业知识素材只作为项目建模候选依据；是否最终进入本体、关系和规则，以建模报告和产物追溯为准。",
            }

        pack_ids = [binding.pack_id for binding in bindings]
        asset_counts = dict(
            (
                await db.execute(
                    select(IndustryKnowledgeAsset.pack_id, func.count(IndustryKnowledgeAsset.id))
                    .where(
                        IndustryKnowledgeAsset.pack_id.in_(pack_ids),
                        IndustryKnowledgeAsset.status == "active",
                    )
                    .group_by(IndustryKnowledgeAsset.pack_id)
                )
            ).all()
        )
        adoption_rows = (
            await db.execute(
                select(ProjectIndustryAssetAdoption, IndustryKnowledgeAsset)
                .join(IndustryKnowledgeAsset, ProjectIndustryAssetAdoption.pack_asset_id == IndustryKnowledgeAsset.id)
                .where(
                    ProjectIndustryAssetAdoption.project_id == project_id,
                    IndustryKnowledgeAsset.pack_id.in_(pack_ids),
                )
                .order_by(ProjectIndustryAssetAdoption.created_at.asc(), ProjectIndustryAssetAdoption.id.asc())
            )
        ).all()
        adoptions_by_pack: dict[int, list[tuple[ProjectIndustryAssetAdoption, IndustryKnowledgeAsset]]] = defaultdict(list)
        adopted_asset_ids: set[int] = set()
        for adoption, asset in adoption_rows:
            adoptions_by_pack[asset.pack_id].append((adoption, asset))
            if adoption.adoption_status == "adopted":
                adopted_asset_ids.add(asset.id)

        remaining_limit_by_pack = {
            binding.pack_id: max(0, min(limit_per_pack, 20)) for binding in bindings
        }
        reference_assets_by_pack: dict[int, list[IndustryKnowledgeAsset]] = defaultdict(list)
        if any(limit > 0 for limit in remaining_limit_by_pack.values()):
            reference_assets = (
                await db.execute(
                    select(IndustryKnowledgeAsset)
                    .where(
                        IndustryKnowledgeAsset.pack_id.in_(pack_ids),
                        IndustryKnowledgeAsset.status == "active",
                    )
                    .order_by(IndustryKnowledgeAsset.pack_id.asc(), IndustryKnowledgeAsset.asset_type.asc(), IndustryKnowledgeAsset.asset_key.asc())
                )
            ).scalars().all()
            for asset in reference_assets:
                if asset.id in adopted_asset_ids:
                    continue
                if len(reference_assets_by_pack[asset.pack_id]) >= remaining_limit_by_pack.get(asset.pack_id, 0):
                    continue
                reference_assets_by_pack[asset.pack_id].append(asset)

        pack_items: list[dict[str, Any]] = []
        total_adopted = 0
        total_used = 0
        for binding in bindings:
            rows = adoptions_by_pack.get(binding.pack_id, [])
            adopted_rows = [row for row in rows if row[0].adoption_status == "adopted"]
            used_rows = [row for row in adopted_rows if row[0].project_knowledge_id]
            total_adopted += len(adopted_rows)
            total_used += len(used_rows)
            key_items = [
                self._project_usage_item_from_adoption(adoption, asset)
                for adoption, asset in adopted_rows[: max(0, min(limit_per_pack, 20))]
            ]
            if len(key_items) < limit_per_pack:
                key_items.extend(
                    self._project_usage_item_from_asset(asset)
                    for asset in reference_assets_by_pack.get(binding.pack_id, [])[: limit_per_pack - len(key_items)]
                )
            pack = binding.pack
            pack_items.append(
                {
                    "pack_id": binding.pack_id,
                    "pack_key": pack.pack_key if pack else None,
                    "pack_name": pack.name if pack else None,
                    "pack_version": binding.pack_version,
                    "enabled": binding.enabled,
                    "asset_count": int(asset_counts.get(binding.pack_id) or 0),
                    "adopted_count": len(adopted_rows),
                    "used_count": len(used_rows),
                    "reference_count": max(0, int(asset_counts.get(binding.pack_id) or 0) - len(adopted_rows)),
                    "key_items": key_items,
                }
            )
        total_assets = sum(int(asset_counts.get(binding.pack_id) or 0) for binding in bindings)
        return {
            "project_id": project_id,
            "summary": {
                "bound_pack_count": len(bindings),
                "adopted_asset_count": total_adopted,
                "used_asset_count": total_used,
                "reference_asset_count": max(0, total_assets - total_adopted),
            },
            "packs": pack_items,
            "usage_boundary": "行业知识素材只作为项目建模候选依据；是否最终进入本体、关系和规则，以建模报告和产物追溯为准。",
        }

    async def compare_project_with_pack(self, db: AsyncSession, *, project_id: int, pack_id: int) -> dict[str, Any]:
        await self.ensure_builtin_seed_packs(db)
        pack = await db.scalar(
            select(IndustryKnowledgePack)
            .where(IndustryKnowledgePack.id == pack_id)
            .options(selectinload(IndustryKnowledgePack.assets))
        )
        if not pack:
            raise ValueError(f"行业知识素材包不存在: {pack_id}")
        project_objects = {
            item.canonical_name
            for item in (await db.execute(select(KnowledgeObject).where(KnowledgeObject.project_id == project_id))).scalars().all()
        }
        project_terms = {
            item.term
            for item in (await db.execute(select(KnowledgeTerm).where(KnowledgeTerm.project_id == project_id))).scalars().all()
        }
        project_rules = {
            item.name
            for item in (await db.execute(select(KnowledgeRule).where(KnowledgeRule.project_id == project_id))).scalars().all()
        }
        project_flows = {
            item.name
            for item in (await db.execute(select(KnowledgeFlow).where(KnowledgeFlow.project_id == project_id))).scalars().all()
        }
        project_relations = {
            item.predicate
            for item in (await db.execute(select(KnowledgeRelation).where(KnowledgeRelation.project_id == project_id))).scalars().all()
        }
        adoptions = (
            await db.execute(
                select(ProjectIndustryAssetAdoption).where(
                    ProjectIndustryAssetAdoption.project_id == project_id,
                    ProjectIndustryAssetAdoption.pack_asset_id.in_([asset.id for asset in pack.assets] or [-1]),
                )
            )
        ).scalars().all()
        adoptions_by_asset_id = {item.pack_asset_id: item for item in adoptions}
        matched: list[dict[str, Any]] = []
        missing: list[dict[str, Any]] = []
        candidate: list[dict[str, Any]] = []
        adopted: list[dict[str, Any]] = []
        for asset in pack.assets:
            asset_name = asset.canonical_name or asset.title
            payload = asset.payload_json or {}
            exists = (
                asset.asset_type == "object" and asset_name in project_objects
            ) or (
                asset.asset_type in {"term", "attribute", "metric", "code_set", "quality_constraint"} and asset_name in project_terms
            ) or (
                asset.asset_type in {"rule", "scenario", "standard_source"} and asset.title in project_rules
            ) or (
                asset.asset_type == "flow" and asset.title in project_flows
            ) or (
                asset.asset_type == "relation" and (payload.get("predicate") or asset.title) in project_relations
            )
            adoption = adoptions_by_asset_id.get(asset.id)
            item = self._asset_to_dict(asset, include_pack=False)
            item["adoption_status"] = adoption.adoption_status if adoption else ("matched" if exists else "candidate")
            item["project_knowledge_type"] = adoption.project_knowledge_type if adoption else None
            item["project_knowledge_id"] = adoption.project_knowledge_id if adoption else None
            item["adoption_reason"] = adoption.reason if adoption else None
            if adoption and adoption.adoption_status == "adopted":
                adopted.append(item)
            if exists or adoption:
                matched.append(item)
            else:
                missing.append(item)
                candidate.append(item)
        return {
            "project_id": project_id,
            "pack": self._pack_to_dict(pack, include_assets=False),
            "matched_assets": matched,
            "missing_assets": missing,
            "candidate_assets": candidate,
            "adopted_assets": adopted,
            "conflict_assets": [],
            "summary": {
                "matched_count": len(matched),
                "missing_count": len(missing),
                "candidate_count": len(candidate),
                "adopted_count": len(adopted),
                "conflict_count": 0,
            },
        }

    async def adopt_assets_to_project(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        asset_ids: list[int],
        user_id: int | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        await self.ensure_builtin_seed_packs(db)
        assets = (
            await db.execute(
                select(IndustryKnowledgeAsset)
                .where(IndustryKnowledgeAsset.id.in_(asset_ids))
                .options(selectinload(IndustryKnowledgeAsset.pack))
            )
        ).scalars().all()
        created: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for asset in assets:
            existing_adoption = await db.scalar(
                select(ProjectIndustryAssetAdoption).where(
                    ProjectIndustryAssetAdoption.project_id == project_id,
                    ProjectIndustryAssetAdoption.pack_asset_id == asset.id,
                )
            )
            if existing_adoption and existing_adoption.project_knowledge_id:
                skipped.append({"asset_id": asset.id, "reason": "already_adopted"})
                continue
            if asset.asset_type == "object" and not self._normalize_project_object_attributes(asset.payload_json or {}):
                skipped.append({
                    "asset_id": asset.id,
                    "asset_type": asset.asset_type,
                    "title": asset.title,
                    "reason": "object_asset_missing_valid_attributes",
                    "message": "对象类行业素材必须包含至少一个有效属性，已跳过采纳。",
                })
                continue
            knowledge_type, knowledge_id = await self._create_project_knowledge_from_asset(
                db,
                project_id=project_id,
                asset=asset,
            )
            adoption = existing_adoption or ProjectIndustryAssetAdoption(
                project_id=project_id,
                pack_asset_id=asset.id,
                project_knowledge_type=knowledge_type,
                created_by=user_id,
            )
            adoption.project_knowledge_type = knowledge_type
            adoption.project_knowledge_id = knowledge_id
            adoption.adoption_status = "adopted"
            adoption.reason = reason or "从行业知识素材包采纳为项目知识素材。"
            adoption.metadata_json = {
                "pack_id": asset.pack_id,
                "pack_key": asset.pack.pack_key if asset.pack else None,
                "pack_version": asset.pack.version if asset.pack else None,
                "asset_key": asset.asset_key,
            }
            db.add(adoption)
            created.append({
                "asset_id": asset.id,
                "asset_type": asset.asset_type,
                "knowledge_type": knowledge_type,
                "knowledge_id": knowledge_id,
                "title": asset.title,
            })
        await db.flush()
        return {
            "project_id": project_id,
            "created_count": len(created),
            "skipped_count": len(skipped),
            "created": created,
            "skipped": skipped,
        }

    async def _create_project_knowledge_from_asset(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        asset: IndustryKnowledgeAsset,
    ) -> tuple[str, int]:
        payload = asset.payload_json or {}
        source_summary = self._project_source_summary(asset)
        if asset.asset_type == "object":
            attributes = self._normalize_project_object_attributes(payload)
            if not attributes:
                raise ValueError("对象类行业素材必须包含至少一个有效属性")
            existing = await db.scalar(
                select(KnowledgeObject).where(
                    KnowledgeObject.project_id == project_id,
                    KnowledgeObject.canonical_name == (asset.canonical_name or asset.title),
                )
            )
            if existing:
                return "object", existing.id
            obj = KnowledgeObject(
                project_id=project_id,
                canonical_name=asset.canonical_name or asset.title,
                display_name=asset.title,
                english_name=payload.get("english_name"),
                object_type=payload.get("object_type"),
                definition=asset.summary,
                source_summary=source_summary,
                confidence=asset.confidence,
                is_core=bool(payload.get("is_core")),
            )
            db.add(obj)
            await db.flush()
            for attr in attributes:
                db.add(
                    KnowledgeObjectAttribute(
                        object_id=obj.id,
                        name=attr["name"],
                        display_name=attr.get("display_name"),
                        data_type=attr.get("data_type") or attr.get("type"),
                        definition=attr.get("definition"),
                        is_identifier=bool(attr.get("is_identifier")),
                        is_required=bool(attr.get("is_required")),
                        source_field_hint={"industry_field_aliases": payload.get("field_aliases") or []},
                        confidence=asset.confidence,
                    )
                )
            return "object", obj.id
        if asset.asset_type in {"term", "attribute", "metric", "code_set", "quality_constraint"}:
            existing = await db.scalar(
                select(KnowledgeTerm).where(
                    KnowledgeTerm.project_id == project_id,
                    KnowledgeTerm.term == (asset.canonical_name or asset.title),
                )
            )
            if existing:
                return "term", existing.id
            term = KnowledgeTerm(
                project_id=project_id,
                term=asset.canonical_name or asset.title,
                aliases_json=payload.get("aliases") or payload.get("synonyms") or [],
                english_name=payload.get("english_name"),
                definition=asset.summary,
                domain=payload.get("domain") or self._term_domain_for_asset_type(asset.asset_type),
                field_mapping_hint=", ".join(payload.get("field_aliases") or []),
                confidence=asset.confidence,
                merge_decision=source_summary,
            )
            db.add(term)
            await db.flush()
            return "term", term.id
        if asset.asset_type in {"rule", "scenario", "standard_source"}:
            existing = await db.scalar(
                select(KnowledgeRule).where(
                    KnowledgeRule.project_id == project_id,
                    KnowledgeRule.name == asset.title,
                )
            )
            if existing:
                return "rule", existing.id
            rule = KnowledgeRule(
                project_id=project_id,
                name=asset.title,
                rule_kind=payload.get("rule_kind") or payload.get("scenario_kind") or payload.get("reference_kind"),
                description=asset.summary,
                condition_expression=payload.get("condition_expression"),
                severity=payload.get("severity"),
                confidence=asset.confidence,
                merge_decision=source_summary,
            )
            db.add(rule)
            await db.flush()
            return "rule", rule.id
        if asset.asset_type == "flow":
            existing = await db.scalar(
                select(KnowledgeFlow).where(
                    KnowledgeFlow.project_id == project_id,
                    KnowledgeFlow.name == asset.title,
                )
            )
            if existing:
                return "flow", existing.id
            flow = KnowledgeFlow(
                project_id=project_id,
                name=asset.title,
                flow_type=payload.get("flow_type"),
                description=asset.summary,
                participants_json=payload.get("participants") or [],
                nodes_json=payload.get("nodes") or [],
                edges_json=payload.get("edges") or [],
                confidence=asset.confidence,
                merge_decision=source_summary,
            )
            db.add(flow)
            await db.flush()
            return "flow", flow.id
        if asset.asset_type == "relation":
            subject = await self._ensure_project_object(db, project_id, payload.get("subject"))
            target = await self._ensure_project_object(db, project_id, payload.get("object"))
            existing = await db.scalar(
                select(KnowledgeRelation).where(
                    KnowledgeRelation.project_id == project_id,
                    KnowledgeRelation.subject_object_id == subject.id,
                    KnowledgeRelation.object_object_id == target.id,
                    KnowledgeRelation.predicate == (payload.get("predicate") or asset.title),
                )
            )
            if existing:
                return "relation", existing.id
            relation = KnowledgeRelation(
                project_id=project_id,
                subject_object_id=subject.id,
                predicate=payload.get("predicate") or asset.title,
                object_object_id=target.id,
                relation_type=payload.get("relation_type"),
                description=asset.summary,
                evidence_type="industry_knowledge_pack",
                confidence=asset.confidence,
                merge_decision=source_summary,
            )
            db.add(relation)
            await db.flush()
            return "relation", relation.id
        raise ValueError(f"暂不支持采纳的行业素材类型: {asset.asset_type}")

    def _validate_import_pack_data(self, pack_data: dict[str, Any]) -> None:
        if not str(pack_data.get("pack_key") or "").strip():
            raise ValueError("行业知识素材包缺少 pack_key")
        if not str(pack_data.get("name") or "").strip():
            raise ValueError("行业知识素材包缺少 name")
        self._normalize_pack_status(pack_data.get("status") or "published")

    def _apply_pack_import_data(self, pack: IndustryKnowledgePack, pack_data: dict[str, Any]) -> None:
        pack.industry_id = pack_data.get("industry_id")
        pack.name = str(pack_data["name"]).strip()
        pack.description = pack_data.get("description")
        pack.status = self._normalize_pack_status(pack_data.get("status") or "published")
        pack.license_type = pack_data.get("license_type")
        pack.license_summary = pack_data.get("license_summary")
        pack.source_summary = pack_data.get("source_summary") or {"source_type": "manual_import"}
        pack.tags = pack_data.get("tags") or []
        if pack.status == "published" and not pack.published_at:
            pack.published_at = utc_now()

    def _make_asset_from_import(
        self,
        pack_id: int,
        asset_data: dict[str, Any],
        *,
        fallback_source_ref: str | None,
    ) -> IndustryKnowledgeAsset:
        asset_key = str(asset_data.get("asset_key") or "").strip()
        asset_type = str(asset_data.get("asset_type") or "").strip()
        title = str(asset_data.get("title") or "").strip()
        if not asset_key or not asset_type or not title:
            raise ValueError("行业素材缺少 asset_key、asset_type 或 title")
        return IndustryKnowledgeAsset(
            pack_id=pack_id,
            asset_key=asset_key,
            asset_type=asset_type,
            title=title,
            canonical_name=asset_data.get("canonical_name") or title,
            summary=asset_data.get("summary"),
            payload_json=asset_data.get("payload") or asset_data.get("payload_json") or {},
            evidence_refs_json=asset_data.get("evidence_refs") or asset_data.get("evidence_refs_json") or [],
            confidence=float(asset_data.get("confidence", 0.75)),
            source_kind=asset_data.get("source_kind") or "manual_import",
            source_ref=asset_data.get("source_ref") or fallback_source_ref,
            license_ref=asset_data.get("license_ref"),
            tags=asset_data.get("tags") or [],
            status=self._normalize_asset_status(asset_data.get("status") or "active"),
        )

    async def _get_pack_for_asset_maintenance(self, db: AsyncSession, pack_id: int) -> IndustryKnowledgePack:
        pack = await db.scalar(select(IndustryKnowledgePack).where(IndustryKnowledgePack.id == pack_id))
        if not pack or self._is_hidden_pack(pack):
            raise ValueError(f"行业知识素材包不存在: {pack_id}")
        return pack

    async def _apply_asset_changes(
        self,
        db: AsyncSession,
        asset: IndustryKnowledgeAsset,
        changes: dict[str, Any],
    ) -> None:
        mutable_fields = {
            "asset_type",
            "title",
            "canonical_name",
            "summary",
            "payload",
            "payload_json",
            "evidence_refs",
            "evidence_refs_json",
            "confidence",
            "source_kind",
            "source_ref",
            "license_ref",
            "tags",
            "status",
        }
        if "asset_key" in changes:
            next_key = str(changes.get("asset_key") or "").strip()
            if not next_key:
                raise ValueError("行业素材缺少 asset_key")
            if next_key != asset.asset_key:
                existing = await db.scalar(
                    select(IndustryKnowledgeAsset).where(
                        IndustryKnowledgeAsset.pack_id == asset.pack_id,
                        IndustryKnowledgeAsset.asset_key == next_key,
                        IndustryKnowledgeAsset.id != asset.id,
                    )
                )
                if existing:
                    raise ValueError(f"行业素材标识已存在: {next_key}")
                asset.asset_key = next_key
        for field, value in changes.items():
            if field == "asset_key" or field not in mutable_fields:
                continue
            if field == "asset_type":
                value = str(value or "").strip()
                if not value:
                    raise ValueError("行业素材缺少 asset_type")
            elif field == "title":
                value = str(value or "").strip()
                if not value:
                    raise ValueError("行业素材缺少 title")
            elif field == "canonical_name":
                value = str(value or "").strip() or asset.title
            elif field in {"payload", "payload_json"}:
                asset.payload_json = value if isinstance(value, dict) else {}
                continue
            elif field in {"evidence_refs", "evidence_refs_json"}:
                asset.evidence_refs_json = value if isinstance(value, list) else []
                continue
            elif field == "confidence":
                value = float(value if value is not None else asset.confidence)
            elif field == "tags":
                value = value if isinstance(value, list) else []
            elif field == "status":
                value = self._normalize_asset_status(value)
            setattr(asset, field, value)
        if not asset.canonical_name:
            asset.canonical_name = asset.title

    def _remember_manual_deleted_asset_key(self, pack: IndustryKnowledgePack, asset_key: str | None) -> None:
        key = str(asset_key or "").strip()
        if not key:
            return
        source_summary = dict(pack.source_summary or {})
        keys = {
            str(item).strip()
            for item in source_summary.get("manual_deleted_asset_keys", [])
            if str(item).strip()
        }
        keys.add(key)
        source_summary["manual_deleted_asset_keys"] = sorted(keys)
        pack.source_summary = source_summary

    def _remove_manual_deleted_asset_key(self, pack: IndustryKnowledgePack, asset_key: str | None) -> None:
        key = str(asset_key or "").strip()
        if not key:
            return
        source_summary = dict(pack.source_summary or {})
        keys = [
            str(item).strip()
            for item in source_summary.get("manual_deleted_asset_keys", [])
            if str(item).strip() and str(item).strip() != key
        ]
        if keys:
            source_summary["manual_deleted_asset_keys"] = sorted(set(keys))
        else:
            source_summary.pop("manual_deleted_asset_keys", None)
        pack.source_summary = source_summary

    def _normalize_pack_status(self, status: Any) -> str:
        value = str(status or "published").strip()
        if value == "active":
            value = "published"
        if value not in self.ALLOWED_PACK_STATUSES:
            raise ValueError(f"不支持的行业知识素材包状态: {value}")
        return value

    def _normalize_asset_status(self, status: Any) -> str:
        value = str(status or "active").strip()
        if value not in self.ALLOWED_ASSET_STATUSES:
            raise ValueError(f"不支持的行业素材状态: {value}")
        return value

    async def _ensure_project_object(self, db: AsyncSession, project_id: int, name: str | None) -> KnowledgeObject:
        if not name:
            raise ValueError("关系类行业素材缺少两端的对象")
        existing = await db.scalar(
            select(KnowledgeObject).where(
                KnowledgeObject.project_id == project_id,
                KnowledgeObject.canonical_name == name,
            )
        )
        if existing:
            return existing
        obj = KnowledgeObject(
            project_id=project_id,
            canonical_name=name,
            display_name=name,
            object_type="candidate",
            definition=f"由行业关系素材采纳时自动补齐的两端的对象：{name}",
            source_summary={"source_type": "industry_relation_endpoint"},
            confidence=0.65,
            )
        db.add(obj)
        await db.flush()
        return obj

    def _normalize_project_object_attributes(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        normalized: list[dict[str, Any]] = []
        seen_names: set[str] = set()
        for raw_attr in payload.get("attributes") or []:
            if isinstance(raw_attr, str):
                attr = {"name": raw_attr.strip(), "display_name": raw_attr.strip()}
            elif isinstance(raw_attr, dict):
                attr = dict(raw_attr)
            else:
                continue
            name = self._first_non_empty_text(
                attr.get("name"),
                attr.get("display_name"),
                attr.get("name_zh"),
                attr.get("name_en"),
                attr.get("field_name"),
            )
            if not name:
                continue
            key = name.lower()
            if key in seen_names:
                continue
            seen_names.add(key)
            attr["name"] = name
            if not self._first_non_empty_text(attr.get("display_name"), attr.get("name_zh")):
                attr["display_name"] = name
            normalized.append(attr)
        return normalized

    @staticmethod
    def _first_non_empty_text(*values: Any) -> str | None:
        for value in values:
            text = str(value or "").strip()
            if text:
                return text
        return None

    def _project_source_summary(self, asset: IndustryKnowledgeAsset) -> dict[str, Any]:
        pack = asset.pack
        return {
            "source_type": "industry_knowledge_pack",
            "pack_id": asset.pack_id,
            "pack_key": pack.pack_key if pack else None,
            "pack_name": pack.name if pack else None,
            "pack_version": pack.version if pack else None,
            "asset_id": asset.id,
            "asset_key": asset.asset_key,
            "usage_boundary": "行业素材为候选参考，需结合项目资料、数据源和业务问题确认。",
        }

    def _intent_keywords(self, intent: str) -> set[str]:
        normalized = intent.lower()
        tokens = {token for token in normalized.replace("，", " ").replace("。", " ").split() if token}
        for marker in ["客户", "订单", "商品", "售后", "账户", "交易", "规则", "流程", "对话", "文本"]:
            if marker in intent:
                tokens.add(marker)
        return tokens

    # 匹配面与权重：规范名/别名最硬，说明与素材正文最软。命中一律回 match_reason 供复核。
    _MATCH_SURFACES: tuple[tuple[str, int, str], ...] = (
        ("canonical_name", 6, "规范名命中"),
        ("aliases", 5, "别名命中"),
        ("title", 4, "名称命中"),
        ("tags", 3, "标签命中"),
        ("summary", 2, "说明命中"),
        ("payload", 1, "素材内容命中"),
    )

    @staticmethod
    def _match_text(value: Any) -> str:
        """匹配用归一：小写、去空白与常见标点（全/半角），便于别名与规范名对齐。"""
        text = str(value or "").casefold()
        for mark in " \t\r\n，。、；：（）()【】[]《》<>\"'`~!！?？,.;:-_/\\|+*#":
            text = text.replace(mark, "")
        return text

    def _asset_match_surfaces(self, asset: IndustryKnowledgeAsset) -> dict[str, str]:
        payload = asset.payload_json if isinstance(asset.payload_json, dict) else {}
        aliases: list[str] = []
        for key in ("aliases", "synonyms", "alias", "aka", "同义词", "别名"):
            value = payload.get(key)
            if isinstance(value, str):
                aliases.append(value)
            elif isinstance(value, (list, tuple, set)):
                aliases.extend(str(item) for item in value if item)
        return {
            "canonical_name": self._match_text(asset.canonical_name),
            "aliases": " ".join(self._match_text(item) for item in aliases),
            "title": self._match_text(asset.title),
            "tags": " ".join(self._match_text(item) for item in (asset.tags or [])),
            "summary": self._match_text(asset.summary),
            "payload": self._match_text(json.dumps(payload, ensure_ascii=False, default=str)),
        }

    def _asset_match_detail(self, asset: IndustryKnowledgeAsset, keywords: set[str]) -> dict[str, Any]:
        """按「规范名 / 别名 / 名称 / 标签 / 说明 / 素材内容」加权匹配，并说明凭什么命中。

        此前只有"关键词在拼接文本里出现几次"，既不看别名，也说不清命中来源，
        模型无法复核"为什么给我这几条"，也没法据此判断该不该向用户推荐这个包。
        """
        normalized_keywords = [self._match_text(item) for item in keywords if self._match_text(item)]
        if not normalized_keywords:
            return {"score": 1, "matched_terms": [], "match_reasons": []}
        surfaces = self._asset_match_surfaces(asset)
        score = 0
        matched_terms: list[str] = []
        match_reasons: list[str] = []
        for keyword in normalized_keywords:
            best: tuple[int, str] | None = None
            exact = False
            for surface, weight, label in self._MATCH_SURFACES:
                text = surfaces.get(surface) or ""
                if not text or keyword not in text:
                    continue
                is_exact = text == keyword
                candidate = (weight + (4 if is_exact else 0), label)
                if best is None or candidate[0] > best[0]:
                    best = candidate
                    exact = is_exact
            if best is None:
                continue
            score += best[0]
            matched_terms.append(keyword)
            match_reasons.append(f"{best[1]}：{keyword}" + ("（完全相等）" if exact else ""))
        return {"score": score, "matched_terms": matched_terms, "match_reasons": match_reasons}

    def _asset_match_score(self, asset: IndustryKnowledgeAsset, keywords: set[str]) -> int:
        return int(self._asset_match_detail(asset, keywords)["score"] or 0)

    def _term_domain_for_asset_type(self, asset_type: str) -> str | None:
        return {
            "attribute": "候选属性",
            "metric": "业务指标",
            "code_set": "码表口径",
            "quality_constraint": "质量约束",
        }.get(asset_type)

    def _normalize_generation_source_policy(self, policy: dict[str, Any] | None) -> dict[str, bool]:
        raw = policy or {}
        return {
            "use_model_knowledge": bool(raw.get("use_model_knowledge", True)),
            "use_existing_packs": bool(raw.get("use_existing_packs", True)),
            "use_uploaded_materials": bool(raw.get("use_uploaded_materials", False)),
        }

    def _generation_pack_key(
        self,
        pack_key: str | None,
        industry_id: str | None,
        industry_name: str,
        scenario: str | None,
    ) -> str:
        if pack_key and str(pack_key).strip():
            return self._slug(str(pack_key).strip())
        seed = "_".join(item for item in [industry_id, industry_name, scenario, "ai_pack"] if item)
        return self._slug(seed)

    def _generation_risk_flags(self, policy: dict[str, bool]) -> list[str]:
        _ = policy
        return ["ai_generated_requires_human_review"]

    def _generation_pipeline_steps(self, policy: dict[str, bool]) -> list[dict[str, Any]]:
        labels = [
            ("scope_planning", "明确行业与场景"),
            ("object_expansion", "扩展候选对象"),
            ("relation_attribute_expansion", "补充属性与关系"),
            ("rule_flow_metric_reasoning", "推导规则流程指标"),
            ("deep_quality_review", "自检并形成草稿"),
        ]
        return [
            {
                "key": key,
                "label": label,
                "status": "completed",
                "method": "deterministic_contract",
            }
            for key, label in labels
        ]

    def _mark_ai_generated_pack_confirmed(self, pack: IndustryKnowledgePack, *, user_id: int | None = None) -> None:
        summary = dict(pack.source_summary or {})
        if summary.get("source_type") != "ai_generated_industry_pack":
            return
        now = utc_now().isoformat()
        summary.update({
            "review_status": "admin_confirmed",
            "human_confirmed": True,
            "confirmed_by": user_id,
            "confirmed_at": now,
        })
        pack.source_summary = summary
        if not pack.published_at:
            pack.published_at = utc_now()

    def _draft_generation_assets(
        self,
        *,
        pack_key: str,
        industry_name: str,
        scenario: str,
        source_policy: dict[str, bool],
    ) -> list[dict[str, Any]]:
        _ = (pack_key, source_policy)
        base_payload = {
            "generation_method": "skill_langgraph_pipeline",
            "review_required": True,
            "industry_name": industry_name,
            "scenario": scenario,
        }
        assets = [
            {
                "asset_key": "object_service_subject",
                "asset_type": "object",
                "title": f"{scenario}主体",
                "canonical_name": f"{scenario}主体",
                "summary": f"{industry_name}{scenario}中需要持续识别和管理的核心业务主体。",
                "payload": {
                    **base_payload,
                    "english_name": "ServiceSubject",
                    "object_type": "ai_candidate",
                    "attributes": [
                        {"name": "subjectId", "display_name": "主体ID", "data_type": "string", "is_identifier": True},
                        {"name": "subjectType", "display_name": "主体类型", "data_type": "string"},
                    ],
                },
                "evidence_refs": [],
                "confidence": 0.68,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "候选对象"],
                "status": "active",
            },
            {
                "asset_key": "object_service_event",
                "asset_type": "object",
                "title": f"{scenario}事件",
                "canonical_name": f"{scenario}事件",
                "summary": f"记录{industry_name}{scenario}过程中的触发、处理和结果。",
                "payload": {
                    **base_payload,
                    "english_name": "ServiceEvent",
                    "object_type": "ai_candidate",
                    "attributes": [
                        {"name": "eventId", "display_name": "事件ID", "data_type": "string", "is_identifier": True},
                        {"name": "eventTime", "display_name": "发生时间", "data_type": "datetime"},
                        {"name": "eventStatus", "display_name": "事件状态", "data_type": "string"},
                    ],
                },
                "evidence_refs": [],
                "confidence": 0.68,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "候选对象"],
                "status": "active",
            },
            {
                "asset_key": "object_service_resource",
                "asset_type": "object",
                "title": f"{scenario}资源",
                "canonical_name": f"{scenario}资源",
                "summary": f"{industry_name}{scenario}中被使用、消耗、调度或交付的关键业务资源。",
                "payload": {
                    **base_payload,
                    "english_name": "ServiceResource",
                    "object_type": "ai_candidate",
                    "attributes": [
                        {"name": "resourceId", "display_name": "资源ID", "data_type": "string", "is_identifier": True},
                        {"name": "resourceType", "display_name": "资源类型", "data_type": "string"},
                        {"name": "resourceStatus", "display_name": "资源状态", "data_type": "string"},
                    ],
                },
                "evidence_refs": [],
                "confidence": 0.66,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "候选对象"],
                "status": "active",
            },
            {
                "asset_key": "object_service_org",
                "asset_type": "object",
                "title": f"{scenario}组织",
                "canonical_name": f"{scenario}组织",
                "summary": f"承担{industry_name}{scenario}职责、管理边界或服务交付的组织单元。",
                "payload": {
                    **base_payload,
                    "english_name": "ServiceOrganization",
                    "object_type": "ai_candidate",
                    "attributes": [
                        {"name": "orgId", "display_name": "组织ID", "data_type": "string", "is_identifier": True},
                        {"name": "orgName", "display_name": "组织名称", "data_type": "string"},
                        {"name": "orgLevel", "display_name": "组织层级", "data_type": "string"},
                    ],
                },
                "evidence_refs": [],
                "confidence": 0.66,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "候选对象"],
                "status": "active",
            },
            {
                "asset_key": "attribute_service_subject_profile",
                "asset_type": "attribute",
                "title": f"{scenario}主体画像属性",
                "canonical_name": f"{scenario}主体画像属性",
                "summary": "候选补充主体类型、等级、渠道、生命周期阶段等建模属性。",
                "payload": {
                    **base_payload,
                    "target_object": f"{scenario}主体",
                    "attributes": ["主体类型", "主体等级", "所属渠道", "生命周期阶段", "风险等级"],
                },
                "evidence_refs": [],
                "confidence": 0.65,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "候选属性"],
                "status": "active",
            },
            {
                "asset_key": "attribute_service_event_lifecycle",
                "asset_type": "attribute",
                "title": f"{scenario}事件生命周期属性",
                "canonical_name": f"{scenario}事件生命周期属性",
                "summary": "候选补充事件时间、状态、优先级、处理结果、责任方等建模属性。",
                "payload": {
                    **base_payload,
                    "target_object": f"{scenario}事件",
                    "attributes": ["发生时间", "受理时间", "完成时间", "事件状态", "优先级", "处理结果", "责任方"],
                },
                "evidence_refs": [],
                "confidence": 0.65,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "候选属性"],
                "status": "active",
            },
            {
                "asset_key": "relation_subject_triggers_event",
                "asset_type": "relation",
                "title": f"{scenario}主体触发事件",
                "canonical_name": f"{scenario}主体触发事件",
                "summary": "用于描述核心业务主体与业务事件之间的触发关系。",
                "payload": {
                    **base_payload,
                    "subject": f"{scenario}主体",
                    "object": f"{scenario}事件",
                    "predicate": "触发",
                    "relation_type": "event_trigger",
                },
                "evidence_refs": [],
                "confidence": 0.66,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "候选关系"],
                "status": "active",
            },
            {
                "asset_key": "relation_org_handles_event",
                "asset_type": "relation",
                "title": f"{scenario}组织处理事件",
                "canonical_name": f"{scenario}组织处理事件",
                "summary": "用于描述组织单元对业务事件的受理、处理或负责关系。",
                "payload": {
                    **base_payload,
                    "subject": f"{scenario}组织",
                    "object": f"{scenario}事件",
                    "predicate": "处理",
                    "relation_type": "responsibility",
                },
                "evidence_refs": [],
                "confidence": 0.65,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "候选关系"],
                "status": "active",
            },
            {
                "asset_key": "relation_event_uses_resource",
                "asset_type": "relation",
                "title": f"{scenario}事件使用资源",
                "canonical_name": f"{scenario}事件使用资源",
                "summary": "用于描述业务事件与被使用、交付或影响的资源之间的关系。",
                "payload": {
                    **base_payload,
                    "subject": f"{scenario}事件",
                    "object": f"{scenario}资源",
                    "predicate": "使用",
                    "relation_type": "resource_usage",
                },
                "evidence_refs": [],
                "confidence": 0.65,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "候选关系"],
                "status": "active",
            },
            {
                "asset_key": "rule_text_structuring_candidate",
                "asset_type": "rule",
                "title": f"{scenario}文本结构化候选规则",
                "canonical_name": f"{scenario}文本结构化候选规则",
                "summary": "当业务记录包含长文本描述时，可候选抽取诉求、风险、状态、处理结果等结构化字段。",
                "payload": {
                    **base_payload,
                    "rule_kind": "llm_structuring_candidate",
                    "severity": "medium",
                    "suggested_outputs": ["诉求类型", "风险类型", "处理状态", "结果摘要"],
                },
                "evidence_refs": [],
                "confidence": 0.64,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "候选规则"],
                "status": "active",
            },
            {
                "asset_key": "rule_status_transition_candidate",
                "asset_type": "rule",
                "title": f"{scenario}状态流转候选规则",
                "canonical_name": f"{scenario}状态流转候选规则",
                "summary": "候选约束业务事件从创建、受理、处理中到完成、取消或异常的状态流转。",
                "payload": {
                    **base_payload,
                    "rule_kind": "status_transition_candidate",
                    "states": ["创建", "受理", "处理中", "完成", "取消", "异常"],
                    "severity": "medium",
                },
                "evidence_refs": [],
                "confidence": 0.65,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "候选规则"],
                "status": "active",
            },
            {
                "asset_key": "term_business_status",
                "asset_type": "term",
                "title": f"{scenario}状态",
                "canonical_name": f"{scenario}状态",
                "summary": "用于统一描述业务过程当前所处阶段或处理结果的术语。",
                "payload": {
                    **base_payload,
                    "synonyms": ["处理状态", "业务状态", "流程状态"],
                    "domain": "业务术语",
                },
                "evidence_refs": [],
                "confidence": 0.65,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "业务术语"],
                "status": "active",
            },
            {
                "asset_key": "flow_service_lifecycle",
                "asset_type": "flow",
                "title": f"{scenario}业务闭环流程",
                "canonical_name": f"{scenario}业务闭环流程",
                "summary": "候选描述从触发、受理、处理、反馈到沉淀复盘的业务闭环。",
                "payload": {
                    **base_payload,
                    "steps": ["触发", "受理", "分派", "处理", "反馈", "复盘"],
                    "flow_kind": "business_lifecycle",
                },
                "evidence_refs": [],
                "confidence": 0.66,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "业务流程"],
                "status": "active",
            },
            {
                "asset_key": "metric_service_efficiency",
                "asset_type": "metric",
                "title": f"{scenario}效率指标",
                "canonical_name": f"{scenario}效率指标",
                "summary": "候选衡量受理、处理、完成和闭环效率的指标集合。",
                "payload": {
                    **base_payload,
                    "metrics": ["平均受理时长", "平均处理时长", "按时完成率", "一次解决率"],
                },
                "evidence_refs": [],
                "confidence": 0.64,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "业务指标"],
                "status": "active",
            },
            {
                "asset_key": "code_set_service_status",
                "asset_type": "code_set",
                "title": f"{scenario}状态码表",
                "canonical_name": f"{scenario}状态码表",
                "summary": "候选统一业务事件状态、优先级和结果类别。",
                "payload": {
                    **base_payload,
                    "code_sets": {
                        "事件状态": ["待受理", "处理中", "已完成", "已取消", "异常"],
                        "优先级": ["高", "中", "低"],
                    },
                },
                "evidence_refs": [],
                "confidence": 0.64,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "码表口径"],
                "status": "active",
            },
            {
                "asset_key": "quality_business_id_completeness",
                "asset_type": "quality_constraint",
                "title": f"{scenario}业务ID完整性",
                "canonical_name": f"{scenario}业务ID完整性",
                "summary": "候选要求核心对象和事件具备稳定业务ID，以支撑映射、同步和追溯。",
                "payload": {
                    **base_payload,
                    "check_points": ["核心对象ID非空", "事件ID非空", "跨表引用字段可解释"],
                    "severity": "high",
                },
                "evidence_refs": [],
                "confidence": 0.67,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "质量约束"],
                "status": "active",
            },
            {
                "asset_key": "scenario_service_question_answering",
                "asset_type": "scenario",
                "title": f"{scenario}问答与同步应用场景",
                "canonical_name": f"{scenario}问答与同步应用场景",
                "summary": "候选用于问数、业务监控、同步发布和质量治理的典型应用场景。",
                "payload": {
                    **base_payload,
                    "applications": ["业务问答", "流程监控", "指标分析", "对象关系同步", "质量风险识别"],
                },
                "evidence_refs": [],
                "confidence": 0.64,
                "source_kind": "ai_generated_industry_pack",
                "source_ref": None,
                "license_ref": None,
                "tags": [industry_name, scenario, "适用场景"],
                "status": "active",
            },
        ]
        return self._expand_draft_generation_assets(
            assets,
            base_payload=base_payload,
            pack_key=pack_key,
            industry_name=industry_name,
            scenario=scenario,
        )

    def _expand_draft_generation_assets(
        self,
        assets: list[dict[str, Any]],
        *,
        base_payload: dict[str, Any],
        pack_key: str,
        industry_name: str,
        scenario: str,
    ) -> list[dict[str, Any]]:
        expanded = list(assets)
        common = {
            "evidence_refs": [],
            "source_kind": "ai_generated_industry_pack",
            "source_ref": None,
            "license_ref": None,
            "status": "active",
        }

        def add(
            asset_key: str,
            asset_type: str,
            title: str,
            summary: str,
            payload: dict[str, Any],
            tag: str,
            confidence: float = 0.64,
        ) -> None:
            expanded.append(
                {
                    "asset_key": asset_key,
                    "asset_type": asset_type,
                    "title": title,
                    "canonical_name": title,
                    "summary": summary,
                    "payload": {
                        **base_payload,
                        **payload,
                        "deep_generation_dimension": tag,
                    },
                    "confidence": confidence,
                    "tags": [industry_name, scenario, tag],
                    **common,
                }
            )

        object_specs = [
            ("object_customer_or_service_recipient", f"{scenario}客户或服务对象", "承载需求、权益、风险和生命周期的核心服务接受方。", "CustomerOrRecipient"),
            ("object_business_order_or_case", f"{scenario}订单或业务单据", "记录业务承诺、履约边界、金额数量和当前状态的过程对象。", "BusinessOrderOrCase"),
            ("object_work_ticket_or_task", f"{scenario}工单或任务", "承载分派、处理、协作、反馈和闭环结果的执行对象。", "WorkTicketOrTask"),
            ("object_location_or_site", f"{scenario}地点或站点", "描述业务发生、资源部署、服务交付和责任归属的空间对象。", "LocationOrSite"),
        ]
        for key, title, summary, english_name in object_specs:
            add(
                key,
                "object",
                title,
                summary,
                {
                    "english_name": english_name,
                    "object_type": "ai_candidate",
                    "attributes": [
                        {"name": "id", "display_name": "业务ID", "data_type": "string", "is_identifier": True},
                        {"name": "name", "display_name": "名称", "data_type": "string"},
                        {"name": "status", "display_name": "状态", "data_type": "string"},
                    ],
                },
                "候选对象",
                0.66,
            )

        attribute_specs = [
            ("attribute_identity_keys", "身份识别属性", ["主键ID", "业务编码", "外部系统ID", "统一社会信用代码", "手机号或账号"]),
            ("attribute_status_lifecycle", "状态与生命周期属性", ["当前状态", "生命周期阶段", "启用状态", "关闭原因", "异常标记"]),
            ("attribute_time_tracking", "时间追踪属性", ["创建时间", "受理时间", "计划完成时间", "实际完成时间", "更新时间"]),
            ("attribute_value_quantity", "金额与数量属性", ["金额", "数量", "单价", "成本", "折扣", "费用"]),
            ("attribute_priority_risk", "优先级与风险属性", ["优先级", "风险等级", "影响范围", "紧急程度", "告警级别"]),
            ("attribute_responsibility_channel", "责任与渠道属性", ["责任部门", "责任人", "服务渠道", "来源系统", "处理团队"]),
            ("attribute_traceability_evidence", "追溯与依据属性", ["依据ID", "依据类型", "引用来源", "可信等级", "采集时间"]),
            ("attribute_sync_governance", "同步治理属性", ["同步状态", "同步批次", "目标系统", "发布版本", "失败原因"]),
            ("attribute_quality_gate", "质量门禁属性", ["完整率", "一致率", "准确率", "异常标记", "校验结果"]),
            ("attribute_security_scope", "安全权限属性", ["访问角色", "数据范围", "脱敏级别", "授权状态", "审计标记"]),
            ("attribute_application_context", "应用场景属性", ["应用场景", "业务目标", "使用频率", "关键问题", "输出产物"]),
        ]
        for key, title_suffix, attributes in attribute_specs:
            add(
                key,
                "attribute",
                f"{scenario}{title_suffix}",
                f"候选补充{title_suffix}，帮助本体具备识别、追踪、筛选和治理能力。",
                {"target_object": f"{scenario}核心对象", "attributes": attributes},
                "候选属性",
            )

        relation_specs = [
            ("relation_customer_places_order", f"{scenario}客户发起业务单据", f"{scenario}客户或服务对象", f"{scenario}订单或业务单据", "发起", "subject_order"),
            ("relation_order_creates_task", f"{scenario}业务单据生成任务", f"{scenario}订单或业务单据", f"{scenario}工单或任务", "生成", "order_task"),
            ("relation_task_assigned_to_org", f"{scenario}任务分派给组织", f"{scenario}工单或任务", f"{scenario}组织", "分派给", "task_org"),
            ("relation_resource_located_at_site", f"{scenario}资源位于地点", f"{scenario}资源", f"{scenario}地点或站点", "位于", "resource_site"),
            ("relation_event_affects_subject", f"{scenario}事件影响主体", f"{scenario}事件", f"{scenario}主体", "影响", "event_subject"),
        ]
        for key, title, subject, obj, predicate, relation_type in relation_specs:
            add(
                key,
                "relation",
                title,
                f"候选描述{subject}与{obj}之间的{predicate}关系，用于支撑路径查询和同步建模。",
                {"subject": subject, "object": obj, "predicate": predicate, "relation_type": relation_type},
                "候选关系",
                0.65,
            )

        rule_specs = [
            ("rule_identifier_resolution_candidate", f"{scenario}多ID归一候选规则", "统一主数据ID、业务单据ID、外部系统ID之间的优先级和匹配方式。", {"rule_kind": "identifier_resolution_candidate", "priority_order": ["主数据ID", "业务ID", "外部系统ID"]}),
            ("rule_enum_mapping_candidate", f"{scenario}枚举归一候选规则", "将来源系统的状态、类型、等级等枚举值归一为业务可理解口径。", {"rule_kind": "enum_mapping_candidate", "target_fields": ["状态", "类型", "等级"]}),
        ]
        for key, title, summary, payload in rule_specs:
            add(key, "rule", title, summary, payload, "候选规则", 0.65)

        term_specs = [
            ("term_business_subject", f"{scenario}业务主体", ["服务对象", "客户主体", "管理对象"]),
            ("term_service_case", f"{scenario}业务事件", ["工单", "任务", "案件", "服务记录"]),
            ("term_closure_result", f"{scenario}闭环结果", ["处理结果", "完成结果", "反馈结果"]),
        ]
        for key, title, synonyms in term_specs:
            add(
                key,
                "term",
                title,
                "用于统一业务沟通、问数表达和本体命名的候选术语。",
                {"synonyms": synonyms, "domain": industry_name},
                "业务术语",
            )

        add(
            "flow_exception_handling",
            "flow",
            f"{scenario}异常处理流程",
            "候选描述异常发现、升级、处置、复核和关闭的处理链路。",
            {"steps": ["发现异常", "识别原因", "升级分派", "处置修复", "复核关闭"], "flow_kind": "exception_handling"},
            "业务流程",
            0.65,
        )

        metric_specs = [
            ("metric_quality_rate", f"{scenario}质量达标指标", ["完整率", "准确率", "一致率", "异常率"]),
            ("metric_service_result", f"{scenario}服务结果指标", ["完成率", "满意率", "投诉率", "复发率"]),
        ]
        for key, title, metrics in metric_specs:
            add(key, "metric", title, "候选衡量业务质量、服务结果和运营表现的指标集合。", {"metrics": metrics, "metric_kind": "operation_metric"}, "业务指标")

        add(
            "code_set_priority_and_risk",
            "code_set",
            f"{scenario}优先级与风险码表",
            "候选统一优先级、风险等级和紧急程度的码表口径。",
            {"normalized_values": {"优先级": ["高", "中", "低"], "风险等级": ["重大", "较高", "一般", "低"]}},
            "码表口径",
        )
        add(
            "quality_relation_consistency",
            "quality_constraint",
            f"{scenario}关系一致性约束",
            "候选检查对象关系是否具备可解释的业务键、时间边界和方向。",
            {"check_points": ["关系两端对象存在", "业务键可追溯", "关系方向清晰", "时间边界可解释"], "severity": "medium"},
            "质量约束",
        )
        rich_objects = [
            ("customer", "客户或用户", "提出需求、产生交互、拥有权益和生命周期的核心主体。", ["客户ID", "客户名称", "客户类型", "客户等级", "联系电话", "实名状态", "风险等级", "生命周期阶段"]),
            ("account", "账户", "承载登录、身份、权益、账单或服务开通状态的账号对象。", ["账户ID", "账号名称", "账户状态", "认证方式", "开通时间", "关闭时间", "归属客户ID", "来源渠道"]),
            ("service_order", "服务订单", "承载服务请求、履约承诺、费用和当前处理状态的业务单据。", ["订单ID", "订单类型", "订单状态", "创建时间", "预约时间", "完成时间", "服务金额", "客户ID"]),
            ("work_ticket", "工单", "承载分派、处理、协作、升级和闭环结果的执行记录。", ["工单ID", "工单类型", "工单状态", "优先级", "受理时间", "处理人", "处理结果", "关闭原因"]),
            ("event", "业务事件", "记录投诉、故障、咨询、变更、告警等关键事件事实。", ["事件ID", "事件类型", "事件级别", "发生时间", "发现渠道", "影响范围", "处置状态", "关联工单ID"]),
            ("agent", "服务人员", "承担受理、处理、回访、审核等动作的个人或角色。", ["人员ID", "姓名", "岗位", "技能组", "所属团队", "在线状态", "绩效等级", "服务区域"]),
            ("team", "服务团队", "承接业务责任、服务能力和协作边界的组织单元。", ["团队ID", "团队名称", "团队类型", "负责人", "服务范围", "上级组织", "工作时段", "启用状态"]),
            ("channel", "触达渠道", "描述客户进入、消息流转、服务反馈和营销触达的渠道。", ["渠道ID", "渠道名称", "渠道类型", "入口编码", "服务时段", "来源系统", "触达成本", "启用状态"]),
            ("product", "产品或服务", "客户购买、开通、使用或反馈的产品、套餐、服务能力。", ["产品ID", "产品名称", "产品类型", "服务等级", "计费方式", "生效时间", "失效时间", "负责人"]),
            ("resource", "业务资源", "被调度、占用、交付或影响的设备、库存、线路、物料等资源。", ["资源ID", "资源名称", "资源类型", "资源状态", "所在地点", "容量", "可用量", "维护责任人"]),
            ("site", "网点或站点", "承载服务交付、资源部署、区域覆盖和责任归属的空间节点。", ["站点ID", "站点名称", "站点类型", "地址", "经度", "纬度", "所属区域", "运营状态"]),
            ("region", "区域", "用于组织地域、责任边界、服务覆盖和统计口径的区域对象。", ["区域ID", "区域名称", "区域级别", "上级区域", "行政编码", "服务半径", "负责人", "启用状态"]),
            ("contract", "合同或协议", "约束服务范围、权责、费用、SLA 和合规要求的协议对象。", ["合同ID", "合同名称", "合同类型", "签署主体", "生效日期", "到期日期", "SLA等级", "合同状态"]),
            ("transaction", "交易或费用", "描述支付、退款、结算、计费和财务核对的交易事实。", ["交易ID", "交易类型", "交易金额", "币种", "支付方式", "交易时间", "交易状态", "关联订单ID"]),
            ("feedback", "反馈或评价", "记录满意度、投诉、建议、回访结果和客户情绪。", ["反馈ID", "反馈类型", "评分", "情绪倾向", "反馈时间", "反馈渠道", "处理状态", "关联客户ID"]),
            ("knowledge_item", "知识条目", "沉淀服务话术、处理方案、标准答案和规则说明。", ["知识ID", "标题", "适用场景", "版本", "生效状态", "维护人", "更新时间", "命中次数"]),
            ("sla", "服务承诺", "定义响应、处理、恢复、回访等时间和质量承诺。", ["SLA ID", "承诺名称", "响应时限", "处理时限", "恢复时限", "适用等级", "违约规则", "启用状态"]),
            ("risk", "风险或异常", "识别影响体验、履约、质量、安全或合规的风险对象。", ["风险ID", "风险类型", "风险等级", "发现时间", "影响对象", "处置建议", "责任方", "关闭状态"]),
        ]
        for index, (key, name, summary, attributes) in enumerate(rich_objects, start=1):
            object_title = f"{scenario}{name}"
            add(
                f"rich_object_{index:02d}_{key}",
                "object",
                object_title,
                summary,
                {
                    "english_name": "".join(part.title() for part in key.split("_")),
                    "object_type": "deep_research_candidate",
                    "attributes": [
                        {
                            "name": self._slug(attr),
                            "display_name": attr,
                            "data_type": "datetime" if "时间" in attr or "日期" in attr else "decimal" if any(token in attr for token in ["金额", "成本", "容量", "数量", "评分", "经度", "纬度"]) else "string",
                            "is_identifier": attr.endswith("ID"),
                        }
                        for attr in attributes
                    ],
                },
                "候选对象",
                0.68,
            )
            for group_index, group in enumerate(("身份主数据", "状态生命周期", "业务分析"), start=1):
                add(
                    f"rich_attribute_{index:02d}_{group_index}_{key}",
                    "attribute",
                    f"{object_title}{group}属性",
                    f"围绕{object_title}补充{group}字段，便于识别、追踪、治理和问答。",
                    {
                        "target_object": object_title,
                        "attribute_group": group,
                        "attributes": attributes[(group_index - 1) * 3: group_index * 3] or attributes[:3],
                    },
                    "候选属性",
                    0.66,
                )

        for index, (key, name, summary) in enumerate(
            self._industry_domain_object_specs(pack_key=pack_key, industry_name=industry_name, scenario=scenario),
            start=1,
        ):
            object_title = name if name.startswith(scenario) else f"{scenario}{name}"
            attributes = [item["display_name"] for item in self._object_attribute_candidates(name, industry_name=industry_name)[:20]]
            add(
                f"domain_object_{index:02d}_{key}",
                "object",
                object_title,
                summary,
                {
                    "english_name": "".join(part.title() for part in key.split("_")),
                    "object_type": "industry_domain_deep_candidate",
                    "attributes": [
                        {
                            "name": self._slug(attr),
                            "display_name": attr,
                            "data_type": self._infer_attribute_data_type(attr),
                            "is_identifier": attr.endswith("ID") or attr.endswith("编码"),
                        }
                        for attr in attributes
                    ],
                },
                "行业对象",
                0.7,
            )
            add(
                f"domain_attribute_{index:02d}_{key}",
                "attribute",
                f"{object_title}核心属性组",
                f"围绕{object_title}沉淀可用于 Schema 对齐、映射规则生成和问答验证的候选字段。",
                {"target_object": object_title, "attribute_group": "行业核心属性", "attributes": attributes[:12]},
                "行业属性",
                0.68,
            )

        relation_pairs = [
            ("客户或用户", "账户", "拥有"), ("客户或用户", "服务订单", "发起"), ("客户或用户", "反馈或评价", "提交"),
            ("账户", "产品或服务", "开通"), ("服务订单", "工单", "生成"), ("服务订单", "交易或费用", "产生"),
            ("服务订单", "服务承诺", "适用"), ("工单", "服务人员", "分派给"), ("工单", "服务团队", "归属"),
            ("工单", "业务事件", "处理"), ("业务事件", "风险或异常", "触发"), ("业务事件", "业务资源", "影响"),
            ("服务人员", "服务团队", "隶属"), ("服务团队", "网点或站点", "驻守"), ("网点或站点", "区域", "位于"),
            ("业务资源", "网点或站点", "部署于"), ("产品或服务", "知识条目", "适用"), ("知识条目", "工单", "指导"),
            ("合同或协议", "服务承诺", "定义"), ("合同或协议", "客户或用户", "约束"), ("触达渠道", "客户或用户", "触达"),
            ("触达渠道", "反馈或评价", "收集"), ("反馈或评价", "工单", "转派"), ("风险或异常", "服务团队", "升级给"),
            ("交易或费用", "账户", "归集到"), ("区域", "服务团队", "管理"), ("产品或服务", "业务资源", "依赖"),
            ("服务承诺", "工单", "约束"), ("服务人员", "知识条目", "使用"), ("客户或用户", "风险或异常", "关联"),
        ]
        for index, (subject, obj, predicate) in enumerate(relation_pairs, start=1):
            add(
                f"rich_relation_{index:02d}_{self._slug(subject)}_{self._slug(obj)}",
                "relation",
                f"{scenario}{subject}{predicate}{obj}",
                f"候选描述{scenario}{subject}与{scenario}{obj}之间的稳定业务关系。",
                {
                    "subject": f"{scenario}{subject}",
                    "object": f"{scenario}{obj}",
                    "predicate": predicate,
                    "relation_type": "deep_research_relation",
                    "cardinality": "many_to_many" if predicate in {"关联", "影响", "使用"} else "one_to_many",
                },
                "候选关系",
                0.66,
            )

        rule_specs_rich = [
            ("客户身份归一", "identifier_resolution_candidate", ["客户ID", "账号ID", "手机号", "证件号"]),
            ("工单状态流转", "status_transition_candidate", ["新建", "已受理", "处理中", "待客户反馈", "已完成", "已关闭"]),
            ("订单状态归一", "enum_mapping_candidate", ["待支付", "已支付", "履约中", "已完成", "已取消"]),
            ("SLA 超时判断", "sla_breach_candidate", ["响应时限", "处理时限", "恢复时限"]),
            ("长文本诉求抽取", "llm_structuring_candidate", ["诉求类型", "问题对象", "紧急程度", "情绪倾向"]),
            ("日志异常抽取", "llm_structuring_candidate", ["异常类型", "影响资源", "发生时间", "恢复动作"]),
            ("客户风险分层", "risk_scoring_candidate", ["投诉次数", "逾期次数", "高风险事件", "满意度"]),
            ("重复工单识别", "deduplication_candidate", ["客户ID", "问题类型", "发生地点", "时间窗口"]),
            ("渠道来源归一", "enum_mapping_candidate", ["APP", "热线", "网页", "门店", "第三方平台"]),
            ("区域口径归属", "hierarchy_mapping_candidate", ["省", "市", "区县", "网格"]),
            ("费用异常识别", "quality_rule_candidate", ["负金额", "重复扣费", "退款未闭环"]),
            ("产品服务等级归一", "enum_mapping_candidate", ["标准", "高级", "专属", "试用"]),
            ("责任团队判定", "routing_rule_candidate", ["区域", "产品类型", "问题类型", "优先级"]),
            ("回访闭环判断", "closure_rule_candidate", ["回访结果", "满意度", "再次投诉"]),
            ("知识命中规则", "recommendation_rule_candidate", ["问题类型", "产品", "渠道", "处理阶段"]),
            ("资源可用性判断", "availability_rule_candidate", ["资源状态", "容量", "占用量", "维护窗口"]),
            ("合同有效性判断", "validity_rule_candidate", ["生效日期", "到期日期", "合同状态"]),
            ("跨系统ID优先级", "identifier_priority_candidate", ["主数据ID", "业务系统ID", "外部平台ID"]),
        ]
        for index, (name, kind, fields) in enumerate(rule_specs_rich, start=1):
            add(
                f"rich_rule_{index:02d}_{self._slug(name)}",
                "rule",
                f"{scenario}{name}规则",
                f"候选用于{scenario}中的{name}，支撑映射、问答、质量检查或同步前转换。",
                {"rule_kind": kind, "fields": fields, "suggested_outputs": fields if kind == "llm_structuring_candidate" else []},
                "候选规则",
                0.65,
            )

        term_names = ["客户", "账户", "订单", "工单", "事件", "坐席", "渠道", "产品", "资源", "站点", "区域", "合同", "交易", "反馈", "知识条目", "服务承诺", "风险", "闭环"]
        for index, name in enumerate(term_names, start=1):
            add(
                f"rich_term_{index:02d}_{self._slug(name)}",
                "term",
                f"{scenario}{name}",
                f"统一{name}在{industry_name}{scenario}中的业务含义和同义表达。",
                {"synonyms": [name, f"{name}信息", f"{name}记录"], "domain": industry_name},
                "业务术语",
                0.64,
            )

        flow_specs = [
            ("客户请求闭环", ["客户发起", "渠道受理", "生成工单", "分派处理", "反馈客户", "关闭评价"]),
            ("故障处置闭环", ["发现故障", "影响评估", "派单处理", "恢复验证", "复盘归档"]),
            ("投诉升级闭环", ["接收投诉", "识别等级", "升级负责人", "处理补偿", "回访关闭"]),
            ("订单履约闭环", ["创建订单", "确认资源", "执行服务", "费用结算", "完成归档"]),
            ("风险治理闭环", ["发现风险", "判定等级", "制定措施", "跟踪整改", "关闭风险"]),
            ("知识运营闭环", ["沉淀知识", "审核发布", "服务命中", "效果评估", "持续优化"]),
            ("SLA 监控闭环", ["设定承诺", "过程计时", "预警升级", "处置恢复", "违约分析"]),
            ("客户回访闭环", ["筛选对象", "触达回访", "记录反馈", "生成问题", "改进跟踪"]),
        ]
        for index, (name, steps) in enumerate(flow_specs, start=1):
            add(f"rich_flow_{index:02d}_{self._slug(name)}", "flow", f"{scenario}{name}流程", f"候选描述{scenario}{name}的主要阶段。", {"steps": steps, "flow_kind": "deep_research_flow"}, "业务流程", 0.65)

        metric_names = ["请求量", "一次解决率", "平均响应时长", "平均处理时长", "超时率", "投诉率", "满意度", "订单完成率", "资源可用率", "知识命中率", "风险关闭率", "费用异常率"]
        for index, name in enumerate(metric_names, start=1):
            add(f"rich_metric_{index:02d}_{self._slug(name)}", "metric", f"{scenario}{name}", f"候选衡量{scenario}{name}的运营指标。", {"metric_name": name, "aggregation": "按时间、区域、渠道、产品分组统计"}, "业务指标", 0.64)

        code_sets = {
            "客户类型": ["个人", "企业", "合作伙伴", "内部用户"],
            "订单状态": ["待确认", "执行中", "已完成", "已取消", "异常"],
            "工单优先级": ["紧急", "高", "中", "低"],
            "事件级别": ["重大", "较大", "一般", "轻微"],
            "渠道类型": ["线上", "热线", "门店", "第三方"],
            "资源状态": ["可用", "占用", "维护中", "停用"],
            "风险等级": ["红", "橙", "黄", "蓝"],
            "回访结果": ["满意", "一般", "不满意", "未接通"],
        }
        for index, (name, values) in enumerate(code_sets.items(), start=1):
            add(f"rich_code_set_{index:02d}_{self._slug(name)}", "code_set", f"{scenario}{name}码表", f"候选统一{scenario}{name}的枚举口径。", {"code_set_name": name, "values": values}, "码表口径", 0.64)

        quality_checks = ["核心ID完整性", "状态枚举一致性", "关系两端存在性", "时间顺序合理性", "金额非负约束", "SLA 时限可计算性", "渠道来源可追溯性", "长文本抽取可验证性"]
        for index, name in enumerate(quality_checks, start=1):
            add(f"rich_quality_{index:02d}_{self._slug(name)}", "quality_constraint", f"{scenario}{name}", f"候选检查{scenario}{name}，避免建模和同步时产生不可解释数据。", {"check_name": name, "severity": "high" if index <= 3 else "medium"}, "质量约束", 0.65)

        scenario_specs = ["问数分析", "对象关系同步", "质量风险治理", "运营指标看板"]
        for index, name in enumerate(scenario_specs, start=1):
            add(f"rich_scenario_{index:02d}_{self._slug(name)}", "scenario", f"{scenario}{name}场景", f"候选用于{industry_name}{scenario}的{name}。", {"applications": [name, "本体建模", "映射规则生成"]}, "适用场景", 0.64)

        strategic_objects = [
            ("asset", "资产", "沉淀可盘点、可归属、可维护和可同步的业务资产。"),
            ("case", "业务案件", "承载跨部门协同、依据链和闭环处理过程。"),
            ("plan", "计划", "表达排程、资源、责任和目标的计划性对象。"),
            ("batch", "批次", "归集同一处理窗口、生产周期或同步范围内的业务集合。"),
            ("inspection", "检查记录", "记录巡检、核查、质检、复核等依据。"),
            ("operation", "操作记录", "记录关键动作、操作者、时间和结果。"),
            ("approval", "审批记录", "承载申请、审核、驳回、通过和授权边界。"),
            ("notification", "通知消息", "记录触达对象、渠道、内容、发送和读取状态。"),
            ("document", "业务文档", "沉淀合同、说明、附件、证明和制度依据。"),
            ("evidence", "依据材料", "支撑对象、关系、规则和质量判断的依据载体。"),
            ("policy", "策略", "表达分派、定价、优先级、风控和质量治理策略。"),
            ("quota", "额度或配额", "记录容量、限额、预算、库存和使用情况。"),
            ("settlement", "结算记录", "描述费用确认、核算、对账和结算状态。"),
            ("supplier", "供应商或合作方", "承载外部组织、服务能力和合作边界。"),
            ("material", "物料或资源项", "描述库存、消耗、领用、归还和质量状态。"),
            ("schedule", "排班或排程", "表达人、设备、地点和服务窗口的安排。"),
            ("alarm", "告警", "记录异常触发、级别、影响范围和处置状态。"),
            ("audit", "审计记录", "沉淀操作、变更、审批和合规追踪信息。"),
        ]
        for index, (key, name, summary) in enumerate(strategic_objects, start=1):
            object_title = f"{scenario}{name}"
            add(
                f"strategic_object_{index:02d}_{key}",
                "object",
                object_title,
                summary,
                {
                    "english_name": "".join(part.title() for part in key.split("_")),
                    "object_type": "deep_research_candidate",
                    "attributes": self._object_attribute_candidates(name, industry_name=industry_name)[:20],
                },
                "候选对象",
                0.67,
            )
            for group_index, group_attrs in enumerate((
                ["业务ID", "业务编码", "名称", "类型", "状态"],
                ["创建时间", "更新时间", "生效时间", "失效时间", "生命周期阶段"],
                ["责任部门", "责任人", "来源系统", "所属区域", "风险等级"],
            ), start=1):
                add(
                    f"strategic_attribute_{index:02d}_{group_index}_{key}",
                    "attribute",
                    f"{object_title}属性组{group_index}",
                    f"围绕{object_title}补充第 {group_index} 组候选字段，便于后续和项目 Schema 对齐。",
                    {"target_object": object_title, "attribute_group": f"属性组{group_index}", "attributes": group_attrs},
                    "候选属性",
                    0.65,
                )

        extra_relation_pairs = [
            ("资产", "检查记录", "产生"), ("资产", "告警", "触发"), ("告警", "工单", "生成"), ("业务案件", "依据材料", "引用"),
            ("业务案件", "审批记录", "需要"), ("计划", "排班或排程", "拆分为"), ("计划", "物料或资源项", "预占"),
            ("批次", "业务单据", "归集"), ("批次", "结算记录", "生成"), ("检查记录", "风险或异常", "发现"),
            ("操作记录", "审计记录", "沉淀为"), ("审批记录", "业务文档", "依据"), ("通知消息", "客户或用户", "触达"),
            ("业务文档", "合同或协议", "补充"), ("依据材料", "质量约束", "支撑"), ("策略", "工单", "驱动"),
            ("策略", "风险或异常", "识别"), ("额度或配额", "账户", "约束"), ("额度或配额", "资源", "限制"),
            ("结算记录", "交易或费用", "核对"), ("供应商或合作方", "合同或协议", "签订"), ("供应商或合作方", "物料或资源项", "提供"),
            ("物料或资源项", "工单", "消耗"), ("排班或排程", "服务人员", "安排"), ("排班或排程", "网点或站点", "覆盖"),
            ("告警", "服务承诺", "影响"), ("审计记录", "审批记录", "追踪"), ("客户或用户", "通知消息", "接收"),
            ("服务团队", "计划", "执行"), ("区域", "排班或排程", "约束"), ("产品或服务", "策略", "适用"),
            ("知识条目", "策略", "解释"), ("业务事件", "操作记录", "包含"), ("业务资源", "资产", "形成"),
            ("站点", "资产", "管理"), ("交易或费用", "结算记录", "进入"), ("反馈或评价", "业务案件", "形成"),
            ("服务订单", "业务文档", "关联"), ("风险或异常", "通知消息", "触发"), ("服务承诺", "通知消息", "预警"),
        ]
        for index, (subject, obj, predicate) in enumerate(extra_relation_pairs, start=1):
            add(
                f"extra_relation_{index:02d}_{self._slug(subject)}_{self._slug(obj)}",
                "relation",
                f"{scenario}{subject}{predicate}{obj}",
                f"候选描述{scenario}{subject}与{scenario}{obj}之间的{predicate}关系。",
                {"subject": f"{scenario}{subject}", "object": f"{scenario}{obj}", "predicate": predicate, "relation_type": "industry_deep_relation"},
                "候选关系",
                0.65,
            )

        extra_rules = [
            ("审批链路完整性", "approval_completeness_candidate", ["申请人", "审批人", "审批时间", "审批结果"]),
            ("依据引用一致性", "evidence_consistency_candidate", ["依据ID", "来源对象", "引用关系"]),
            ("资产状态归一", "enum_mapping_candidate", ["在用", "闲置", "维修", "报废"]),
            ("告警等级判定", "risk_scoring_candidate", ["告警类型", "影响范围", "持续时长"]),
            ("批次归集规则", "grouping_rule_candidate", ["批次号", "业务日期", "来源系统"]),
            ("结算差异识别", "quality_rule_candidate", ["应收金额", "实收金额", "差异原因"]),
            ("资源容量校验", "capacity_rule_candidate", ["容量", "占用量", "可用量"]),
            ("排班冲突识别", "conflict_detection_candidate", ["人员ID", "时间窗口", "站点"]),
            ("通知触达判定", "delivery_rule_candidate", ["发送状态", "读取状态", "失败原因"]),
            ("文档有效性判断", "validity_rule_candidate", ["生效日期", "失效日期", "版本状态"]),
            ("供应商准入校验", "qualification_rule_candidate", ["资质状态", "有效期", "风险等级"]),
            ("物料库存预警", "threshold_rule_candidate", ["当前库存", "安全库存", "消耗速度"]),
            ("审计异常识别", "audit_rule_candidate", ["操作人", "操作时间", "敏感动作"]),
            ("策略命中解释", "explainable_rule_candidate", ["策略ID", "命中条件", "输出结果"]),
            ("跨表主键选择", "identifier_priority_candidate", ["主表ID", "业务ID", "外部ID"]),
            ("长文本根因抽取", "llm_structuring_candidate", ["根因类型", "影响对象", "处置建议"]),
            ("对话情绪抽取", "llm_structuring_candidate", ["情绪倾向", "风险信号", "升级建议"]),
            ("地址标准化", "normalization_candidate", ["省", "市", "区县", "详细地址"]),
            ("时间窗口归因", "time_window_rule_candidate", ["发生时间", "班次", "统计周期"]),
            ("重复客户识别", "deduplication_candidate", ["客户ID", "手机号", "证件号"]),
            ("异常闭环判定", "closure_rule_candidate", ["整改状态", "复核结果", "关闭时间"]),
            ("质量红线判定", "quality_gate_candidate", ["完整率", "一致率", "异常率"]),
            ("同步准备校验", "sync_readiness_candidate", ["对象ID", "关系两端", "必填属性"]),
            ("指标口径校验", "metric_definition_candidate", ["分子", "分母", "统计周期"]),
            ("码表缺失补齐", "code_set_completion_candidate", ["来源枚举", "目标枚举", "未知值处理"]),
            ("权限范围判定", "access_scope_candidate", ["组织", "区域", "角色"]),
            ("服务等级匹配", "sla_match_candidate", ["客户等级", "合同等级", "服务类型"]),
            ("费用分摊规则", "allocation_rule_candidate", ["成本中心", "服务对象", "资源用量"]),
            ("风险升级规则", "escalation_rule_candidate", ["风险等级", "超时时长", "影响客户数"]),
            ("知识推荐规则", "recommendation_rule_candidate", ["问题类型", "对象类型", "处理阶段"]),
        ]
        for index, (name, kind, fields) in enumerate(extra_rules, start=1):
            add(
                f"extra_rule_{index:02d}_{self._slug(name)}",
                "rule",
                f"{scenario}{name}规则",
                f"候选用于{name}，让行业包可以指导抽取、映射、质量检查和同步准备。",
                {"rule_kind": kind, "fields": fields, "suggested_outputs": fields if "llm_structuring" in kind else []},
                "候选规则",
                0.65,
            )

        extra_terms = [
            "资产", "案件", "计划", "批次", "巡检", "操作", "审批", "通知", "文档", "依据", "策略", "额度", "结算", "供应商",
            "物料", "排班", "告警", "审计", "主数据", "业务键", "来源系统", "生命周期", "服务等级", "风险等级", "优先级",
            "责任部门", "处理结果", "关闭原因", "复核", "归档", "同步产物", "映射规则", "结构化抽取", "码表", "指标口径",
            "质量红线", "异常闭环", "统计周期",
        ]
        for index, name in enumerate(extra_terms, start=1):
            add(
                f"extra_term_{index:02d}_{self._slug(name)}",
                "term",
                f"{scenario}{name}",
                f"统一{name}在{industry_name}{scenario}中的含义、别名和字段表达。",
                {"synonyms": [name, f"{name}信息", f"{name}口径"], "domain": industry_name},
                "业务术语",
                0.64,
            )

        extra_flows = [
            ("审批流", ["提交申请", "资料校验", "主管审批", "结果通知", "归档"]),
            ("依据采集流", ["识别对象", "收集材料", "校验依据", "关联对象", "形成结论"]),
            ("资产盘点流", ["生成盘点计划", "现场核查", "差异确认", "整改处理", "盘点归档"]),
            ("告警升级流", ["告警触发", "等级判断", "通知责任人", "升级处理", "关闭复盘"]),
            ("结算对账流", ["生成账单", "核对明细", "识别差异", "确认调整", "完成结算"]),
            ("供应商协同流", ["发起需求", "供应商响应", "履约跟踪", "验收评价", "结算归档"]),
            ("物料领用流", ["提交领用", "库存校验", "审批出库", "使用登记", "余量回写"]),
            ("排班调度流", ["生成排班", "能力匹配", "冲突检查", "发布班次", "执行回填"]),
            ("风险整改流", ["发现风险", "制定计划", "责任分派", "跟踪整改", "复核关闭"]),
            ("数据同步流", ["检查映射", "生成产物", "预览校验", "发布同步", "回写状态"]),
            ("指标治理流", ["定义口径", "绑定字段", "校验样本", "发布指标", "监控变化"]),
            ("码表治理流", ["收集枚举", "归一映射", "未知值处理", "发布码表", "持续维护"]),
            ("文本抽取流", ["抽样长文本", "定义抽取字段", "执行抽取", "人工复核", "沉淀规则"]),
            ("质量评估流", ["采集样本", "执行校验", "定位问题", "生成建议", "跟踪修复"]),
            ("知识采纳流", ["查看行业包", "对照项目事实", "选择采纳", "生成项目知识", "进入建模"]),
            ("问答验证流", ["沉淀问题", "匹配本体路径", "执行验证", "定位缺口", "补齐模型"]),
        ]
        for index, (name, steps) in enumerate(extra_flows, start=1):
            add(
                f"extra_flow_{index:02d}_{self._slug(name)}",
                "flow",
                f"{scenario}{name}",
                f"候选描述{industry_name}{scenario}中的{name}。",
                {"steps": steps, "flow_kind": "industry_deep_flow"},
                "业务流程",
                0.64,
            )

        extra_metrics = [
            "资产完好率", "计划完成率", "审批通过率", "审批平均时长", "依据完整率", "告警响应率", "告警关闭率", "风险复发率",
            "批次处理量", "批次异常率", "结算准确率", "对账差异率", "供应商准时率", "供应商质量评分", "物料周转率",
            "库存预警次数", "排班覆盖率", "排班冲突率", "通知送达率", "通知阅读率", "文档有效率", "审计异常次数",
            "策略命中率", "码表覆盖率", "映射覆盖率", "同步成功率", "同步失败率", "结构化抽取准确率", "质量问题关闭率", "问答覆盖率",
        ]
        for index, name in enumerate(extra_metrics, start=1):
            add(
                f"extra_metric_{index:02d}_{self._slug(name)}",
                "metric",
                f"{scenario}{name}",
                f"候选衡量{industry_name}{scenario}中的{name}。",
                {"metric_name": name, "aggregation": "按时间、区域、组织、对象类型和状态分组统计", "metric_kind": "industry_deep_metric"},
                "业务指标",
                0.64,
            )

        extra_code_sets = {
            "审批状态": ["待提交", "审批中", "已通过", "已驳回", "已撤回"],
            "资产状态": ["在用", "闲置", "维修", "停用", "报废"],
            "告警状态": ["新告警", "已确认", "处理中", "已恢复", "已关闭"],
            "风险处置状态": ["待整改", "整改中", "待复核", "已关闭", "延期"],
            "依据类型": ["系统记录", "文档材料", "人工确认", "现场照片", "接口回传"],
            "通知状态": ["待发送", "已发送", "已读", "发送失败", "已取消"],
            "结算状态": ["待核对", "核对中", "有差异", "已确认", "已结算"],
            "供应商等级": ["核心", "优选", "普通", "观察", "禁用"],
            "物料状态": ["可用", "预占", "出库", "归还", "报损"],
            "排班状态": ["草稿", "已发布", "执行中", "已完成", "已调整"],
            "同步状态": ["待同步", "同步中", "成功", "失败", "部分成功"],
            "数据质量等级": ["优秀", "良好", "一般", "较差", "不可用"],
            "文本抽取状态": ["待抽取", "抽取中", "待复核", "已确认", "需重抽"],
            "问答验证结果": ["可回答", "部分可答", "不可回答", "需补充依据"],
            "优先处理级别": ["P0", "P1", "P2", "P3", "观察"],
            "处理结果": ["已解决", "未解决", "转派", "取消", "重复"],
            "来源系统类型": ["业务系统", "数据源", "文档", "人工录入", "外部平台"],
            "对象可信等级": ["高", "中", "低", "待确认"],
        }
        for index, (name, values) in enumerate(extra_code_sets.items(), start=1):
            add(
                f"extra_code_set_{index:02d}_{self._slug(name)}",
                "code_set",
                f"{scenario}{name}码表",
                f"候选统一{scenario}{name}的取值范围。",
                {"code_set_name": name, "values": values},
                "码表口径",
                0.64,
            )

        extra_quality_checks = [
            "对象主键唯一性", "对象名称非空", "对象状态合法", "必填属性完整", "关系两端存在", "关系方向一致", "关系基数合理",
            "跨表ID可追溯", "时间字段格式正确", "开始结束时间顺序", "金额数量非负", "码表取值合法", "长文本抽取字段可复核",
            "规则输出字段完整", "同步必填字段齐全", "指标口径分母非零", "审批链路不中断", "依据引用可追踪", "风险等级不能为空",
            "SLA 计算字段齐全", "重复对象可识别", "来源系统可追溯",
        ]
        for index, name in enumerate(extra_quality_checks, start=1):
            add(
                f"extra_quality_{index:02d}_{self._slug(name)}",
                "quality_constraint",
                f"{scenario}{name}",
                f"候选检查{scenario}{name}，用于建模质量门禁和同步前校验。",
                {"check_name": name, "severity": "high" if index <= 10 else "medium"},
                "质量约束",
                0.65,
            )

        extra_scenarios = [
            "本体建模", "字段映射", "关系生成", "规则画布", "LLM 文本结构化", "问数语义", "质量门禁", "同步发布",
            "业务术语治理", "知识采纳", "业务问题验证", "指标看板", "风险预警", "流程监控", "审计追踪", "主数据对齐",
        ]
        for index, name in enumerate(extra_scenarios, start=1):
            add(
                f"extra_scenario_{index:02d}_{self._slug(name)}",
                "scenario",
                f"{scenario}{name}应用场景",
                f"候选用于{industry_name}{scenario}的{name}。",
                {"applications": [name, "项目建模", "依据分析", "同步治理"]},
                "适用场景",
                0.64,
            )
        return self._enrich_generated_object_assets(
            expanded,
            industry_name=industry_name,
            scenario=scenario,
        )

    def _industry_domain_object_specs(
        self,
        *,
        pack_key: str,
        industry_name: str,
        scenario: str,
    ) -> list[tuple[str, str, str]]:
        key = f"{pack_key} {industry_name} {scenario}".lower()
        context_label = self._industry_context_label(industry_name=industry_name, scenario=scenario)
        catalogs: list[tuple[set[str], list[str]]] = [
            ({"airport", "机场", "航班"}, ["航班", "航班计划", "航班动态", "航班保障任务", "机位", "登机口", "值机柜台", "旅客", "行李", "安检记录", "登机记录", "廊桥", "摆渡车", "机务放行记录", "除冰任务", "配载记录", "延误事件", "备降事件", "地服人员", "运行控制席位", "航司", "机场区域", "停机坪资源", "保障车辆", "不正常航班处置单", "旅客服务请求", "行李异常单", "航班节点时间"]),
            ({"automotive", "汽车", "车辆"}, ["车辆", "车主", "客户车辆关系", "维保工单", "维修项目", "保养套餐", "故障码", "检测报告", "零部件", "配件库存", "服务顾问", "技师", "门店", "预约单", "试驾记录", "质保记录", "召回任务", "保险记录", "事故记录", "电池健康记录", "车联网告警", "充电记录", "车辆配置", "交付单", "二手车评估", "客户回访", "道路救援单", "服务评价"]),
            ({"bank", "finance", "金融", "银行", "账户", "credit"}, ["客户", "账户", "银行卡", "存款产品", "贷款合同", "授信额度", "交易流水", "还款计划", "逾期记录", "担保关系", "抵押物", "客户经理", "网点", "渠道", "风险评级", "反欺诈事件", "征信记录", "开户申请", "KYC资料", "理财产品", "支付指令", "对账单", "费用记录", "利率方案", "审批任务", "贷后检查", "催收记录", "黑名单记录"]),
            ({"insurance", "保险", "保单", "claim"}, ["投保人", "被保险人", "保单", "险种", "保险产品", "保费账单", "缴费记录", "保全申请", "理赔案件", "报案记录", "查勘任务", "定损记录", "赔付记录", "受益人", "代理人", "渠道机构", "核保任务", "核赔任务", "续保机会", "退保申请", "批单", "风险标的", "保障责任", "免赔条款", "影像材料", "理赔时效", "客户回访", "反欺诈线索"]),
            ({"retail", "ecommerce", "零售", "电商", "商品"}, ["会员", "店铺", "商品", "SKU", "SPU", "类目", "品牌", "订单", "订单明细", "购物车", "优惠券", "营销活动", "支付单", "退款单", "退货单", "换货单", "售后单", "客服会话", "评价", "物流包裹", "仓库", "库存", "供应商", "采购单", "价格策略", "推荐位", "直播场次", "促销规则"]),
            ({"manufacturing", "制造", "生产", "device"}, ["工厂", "产线", "工位", "设备", "模具", "物料", "BOM", "工艺路线", "生产订单", "工单", "工序", "批次", "班组", "人员", "设备点检", "设备保养", "停机事件", "质量检验", "不良品", "返工单", "入库单", "出库单", "供应商", "采购批次", "能耗记录", "OEE记录", "安灯事件", "追溯码"]),
            ({"healthcare", "医疗", "患者", "encounter"}, ["患者", "就诊记录", "门诊挂号", "住院记录", "科室", "医生", "护士", "诊断", "医嘱", "处方", "药品", "检验申请", "检验结果", "检查申请", "影像报告", "手术记录", "护理记录", "病历文书", "费用明细", "医保结算", "床位", "随访记录", "过敏记录", "生命体征", "转诊记录", "质控问题", "用药事件", "患者主索引"]),
            ({"logistics", "物流", "shipment"}, ["客户", "运单", "包裹", "订单", "线路", "车辆", "司机", "网点", "仓库", "库位", "装车任务", "揽收记录", "分拣记录", "运输计划", "轨迹节点", "签收记录", "异常件", "理赔单", "费用单", "承运商", "箱规", "托盘", "干线班次", "配送任务", "逆向退货单", "温控记录", "时效承诺", "路由规则"]),
            ({"government", "政务", "service"}, ["办事人", "法人主体", "政务事项", "申请单", "受理单", "材料清单", "电子证照", "审批环节", "审批意见", "办理部门", "窗口", "承诺时限", "办结结果", "投诉件", "热线工单", "网格事件", "行政区划", "政策文件", "权责清单", "监管对象", "检查任务", "处罚记录", "信用记录", "协同部门", "回访记录", "材料补正单", "事项版本", "服务评价"]),
            ({"energy", "能源", "电力", "alarm"}, ["电站", "机组", "设备", "测点", "告警", "工单", "巡检任务", "检修计划", "缺陷记录", "备品备件", "运行班组", "值班记录", "能耗记录", "发电量记录", "负荷曲线", "电网节点", "变压器", "线路", "保护动作", "停送电计划", "安全措施票", "操作票", "工作票", "风险点", "隐患整改", "供应商", "资产台账", "环境监测记录"]),
            ({"water", "水务", "供排水"}, ["用户", "水表", "表计读数", "管网资产", "泵站", "阀门", "水厂", "水质检测", "报修工单", "抢修任务", "漏损事件", "抄表任务", "缴费记录", "账单", "供水区域", "DMA分区", "压力测点", "流量测点", "巡检记录", "设备检修", "施工计划", "停水通知", "投诉记录", "热线会话", "管线", "井盖", "应急事件", "客服回访"]),
            ({"telecom", "通信", "网络"}, ["客户", "号码", "套餐", "账单", "缴费记录", "基站", "小区", "网元", "线路", "光猫", "终端", "装维工单", "故障工单", "投诉工单", "网络告警", "覆盖区域", "流量记录", "通话记录", "资费规则", "渠道", "营业厅", "客户经理", "宽带账号", "开通单", "销户单", "派单记录", "质差小区", "网络优化任务"]),
            ({"education", "教育", "student"}, ["学生", "班级", "教师", "课程", "课节", "选课记录", "成绩", "作业", "考试", "题目", "知识点", "学习行为", "考勤记录", "学籍", "家长", "教室", "校区", "培养方案", "教学计划", "教材", "答题记录", "错题", "辅导记录", "评价", "证书", "实习记录", "奖惩记录", "毕业去向"]),
            ({"construction", "建筑", "工程", "project"}, ["项目", "标段", "合同", "施工单位", "监理单位", "人员", "机械设备", "材料", "进度计划", "施工任务", "质量检查", "安全隐患", "整改通知", "验收记录", "设计变更", "签证单", "付款申请", "计量记录", "图纸", "资料文档", "BIM构件", "现场照片", "风险事件", "分包商", "采购订单", "仓储记录", "施工日志", "里程碑"]),
            ({"chemical", "化工", "安全"}, ["装置", "反应釜", "储罐", "管线", "物料", "批次", "生产指令", "工艺参数", "DCS测点", "报警记录", "联锁事件", "巡检任务", "检维修工单", "动火作业票", "受限空间作业票", "隐患", "事故事件", "人员", "班组", "安全培训", "环保排放", "危化品台账", "应急预案", "承包商", "PPE记录", "质量检验", "能源介质", "变更管理单"]),
            ({"pharma", "医药", "药品"}, ["药品", "批号", "生产批次", "供应商", "采购订单", "入库单", "出库单", "库存", "冷链记录", "温湿度记录", "销售订单", "客户", "处方", "追溯码", "召回任务", "不良反应", "资质证照", "GSP检查", "质量检验", "效期预警", "配送任务", "承运商", "验收记录", "复核记录", "退货单", "盘点单", "监管上报", "合规风险"]),
            ({"rail", "轨道", "transit"}, ["线路", "车站", "列车", "车厢", "司机", "运行图", "班次", "客流记录", "闸机", "票卡", "设备", "故障工单", "检修计划", "巡检记录", "施工计划", "调度命令", "晚点事件", "乘客服务请求", "安检记录", "应急事件", "信号设备", "供电设备", "站务人员", "票务交易", "换乘关系", "运营指标", "风险隐患", "设备资产"]),
            ({"port", "港口"}, ["船舶", "航次", "泊位", "码头", "堆场", "箱区", "集装箱", "提单", "装卸任务", "闸口记录", "拖车", "司机", "理货记录", "船代", "货主", "报关单", "堆存费", "设备", "桥吊", "场桥", "作业计划", "靠离泊计划", "危险品箱", "冷藏箱", "异常箱", "港区", "调度指令", "作业班组"]),
            ({"mining", "矿山"}, ["矿区", "采区", "工作面", "设备", "人员", "班组", "生产计划", "产量记录", "运输车辆", "皮带机", "通风系统", "瓦斯测点", "安全监测", "隐患", "整改任务", "检修工单", "爆破作业", "物资", "仓库", "矿石品位", "选矿批次", "尾矿库", "环境监测", "应急预案", "承包商", "培训记录", "事故事件", "调度记录"]),
            ({"steel", "钢铁"}, ["高炉", "转炉", "连铸机", "轧线", "炉次", "钢卷", "生产计划", "工艺参数", "原燃料", "合金料", "质检记录", "缺陷记录", "设备点检", "检修工单", "能源介质", "环保排放", "仓库", "出入库单", "客户订单", "发运单", "班组", "人员", "安全隐患", "成本记录", "板坯", "成品材", "追溯码", "计量记录"]),
            ({"real_estate", "物业", "地产"}, ["项目", "楼栋", "房屋", "业主", "租户", "合同", "账单", "缴费记录", "报修工单", "投诉工单", "巡检任务", "设备", "车位", "门禁记录", "访客记录", "保洁任务", "安防事件", "能耗记录", "商户", "招商线索", "销售机会", "看房记录", "交付记录", "装修申请", "物业人员", "社区活动", "服务评价", "风险隐患"]),
        ]
        selected: list[str] | None = None
        for markers, names in catalogs:
            if any(marker.lower() in key for marker in markers):
                selected = names
                break
        if not selected:
            selected = ["客户", "账户", "订单", "工单", "事件", "人员", "组织", "渠道", "产品", "资源", "站点", "区域", "合同", "交易", "反馈", "知识条目", "服务承诺", "风险", "资产", "案件", "计划", "批次", "检查记录", "操作记录", "审批记录", "通知消息", "业务文档", "依据材料"]
        specs: list[tuple[str, str, str]] = []
        for name in selected:
            specs.append((
                self._slug(name) or f"domain_{len(specs) + 1}",
                name,
                f"{name}是{context_label}中可复用的行业候选对象，用于建模前盘点、字段映射、关系生成和质量门禁。",
            ))
        return specs

    def _needs_deep_generation_expansion(self, assets: list[dict[str, Any]]) -> bool:
        if len(assets) < self.DEEP_GENERATION_MIN_ASSET_COUNT:
            return True
        type_counts: dict[str, int] = defaultdict(int)
        for asset in assets:
            type_counts[str(asset.get("asset_type") or "")] += 1
        return any(
            type_counts.get(asset_type, 0) < count
            for asset_type, count in self.DEEP_GENERATION_TYPE_MINIMUMS.items()
        )

    def _enrich_generated_object_assets(
        self,
        assets: list[dict[str, Any]],
        *,
        industry_name: str,
        scenario: str,
    ) -> list[dict[str, Any]]:
        for asset in assets:
            if asset.get("asset_type") != "object":
                continue
            asset["payload"] = self._enrich_object_payload_attributes(
                asset.get("payload") or {},
                title=str(asset.get("title") or ""),
                industry_name=industry_name,
                scenario=scenario,
            )
        return assets

    def _enrich_object_payload_attributes(
        self,
        payload: dict[str, Any],
        *,
        title: str,
        industry_name: str,
        scenario: str,
    ) -> dict[str, Any]:
        existing = list(payload.get("attributes") or [])
        normalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        for attr in existing:
            item = self._normalize_attribute_payload(attr)
            key = str(item.get("display_name") or item.get("name") or "").lower()
            if not key or key in seen:
                continue
            seen.add(key)
            normalized.append(item)

        title_hint = title.replace(scenario, "").strip() or title or "对象"
        for attr in self._object_attribute_candidates(title_hint, industry_name=industry_name):
            item = self._normalize_attribute_payload(attr)
            key = str(item.get("display_name") or item.get("name") or "").lower()
            if not key or key in seen:
                continue
            seen.add(key)
            normalized.append(item)
            if len(normalized) >= self.DEEP_OBJECT_MIN_ATTRIBUTE_COUNT:
                break

        enriched = dict(payload)
        enriched["attributes"] = normalized
        enriched["attribute_generation_policy"] = "deep_object_attribute_enrichment"
        return enriched

    def _normalize_attribute_payload(self, attr: Any) -> dict[str, Any]:
        if isinstance(attr, dict):
            display_name = str(attr.get("display_name") or attr.get("name") or "属性").strip()
            name = str(attr.get("name") or self._slug(display_name) or "attribute").strip()
            return {
                **attr,
                "name": name,
                "display_name": display_name,
                "data_type": attr.get("data_type") or attr.get("type") or self._infer_attribute_data_type(display_name),
                "is_identifier": bool(attr.get("is_identifier")) or display_name.endswith("ID") or display_name.endswith("编码"),
            }
        display_name = str(attr or "属性").strip()
        return {
            "name": self._slug(display_name) or "attribute",
            "display_name": display_name,
            "data_type": self._infer_attribute_data_type(display_name),
            "is_identifier": display_name.endswith("ID") or display_name.endswith("编码"),
        }

    def _infer_attribute_data_type(self, display_name: str) -> str:
        if any(token in display_name for token in ["时间", "日期"]):
            return "datetime"
        if any(token in display_name for token in ["金额", "费用", "成本", "数量", "容量", "可用量", "评分", "经度", "纬度", "时长", "次数"]):
            return "decimal"
        if any(token in display_name for token in ["是否", "标记"]):
            return "boolean"
        return "string"

    def _object_attribute_candidates(self, title_hint: str, *, industry_name: str) -> list[dict[str, Any]]:
        base_name = title_hint or "对象"
        candidates = [
            f"{base_name}ID",
            f"{base_name}名称",
            f"{base_name}类型",
            f"{base_name}状态",
            "业务编码",
            "来源系统",
            "创建时间",
            "更新时间",
            "责任部门",
            "责任人",
            "所属区域",
            "生命周期阶段",
            "风险等级",
            "优先级",
            "备注说明",
            "启用状态",
            "版本号",
            "数据来源",
            "可信等级",
            "生效时间",
            "失效时间",
            "创建人",
            "更新人",
            "所属组织",
            "所属项目",
            "外部系统ID",
            "主数据ID",
            "是否删除",
            "扩展标签",
            "排序号",
        ]
        if any(token in base_name for token in ["事件", "工单", "任务", "订单", "单据", "反馈"]):
            candidates.extend(["发生时间", "受理时间", "完成时间", "处理结果", "关闭原因", "关联客户ID"])
        if any(token in base_name for token in ["客户", "用户", "主体", "对象"]):
            candidates.extend(["客户等级", "联系方式", "实名状态", "服务渠道", "归属账号ID"])
        if any(token in base_name for token in ["资源", "设备", "产品", "服务"]):
            candidates.extend(["资源编码", "规格型号", "可用状态", "所在地点", "维护责任人"])
        if any(token in base_name for token in ["组织", "团队", "部门"]):
            candidates.extend(["组织层级", "上级组织", "负责人", "工作时段", "服务范围"])
        return [
            {
                "name": self._slug(item),
                "display_name": item,
                "data_type": self._infer_attribute_data_type(item),
                "is_identifier": item.endswith("ID") or item.endswith("编码"),
                "definition": f"{industry_name}{base_name}的候选属性：{item}。",
            }
            for item in candidates
        ]

    def _merge_deep_generation_assets(
        self,
        assets: list[dict[str, Any]],
        *,
        pack_key: str,
        industry_name: str,
        scenario: str,
        source_policy: dict[str, bool],
    ) -> list[dict[str, Any]]:
        merged = list(assets)
        seen_keys = {str(asset.get("asset_key") or "") for asset in merged}
        for asset in self._draft_generation_assets(
            pack_key=pack_key,
            industry_name=industry_name,
            scenario=scenario,
            source_policy=source_policy,
        ):
            asset_key = str(asset.get("asset_key") or "")
            if asset_key in seen_keys:
                continue
            enriched = {
                **asset,
                "payload": {
                    **(asset.get("payload") or {}),
                    "auto_expanded_for_deep_pack": True,
                },
            }
            merged.append(enriched)
            seen_keys.add(asset_key)
            if not self._needs_deep_generation_expansion(merged):
                break
        return merged

    def _normalize_generated_assets(
        self,
        assets: list[dict[str, Any]] | None,
        *,
        pack_key: str,
        industry_name: str,
        scenario: str,
        source_policy: dict[str, bool],
    ) -> list[dict[str, Any]]:
        if not isinstance(assets, list):
            return []
        _ = (pack_key, source_policy)
        normalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        allowed_types = {
            "object",
            "attribute",
            "relation",
            "term",
            "rule",
            "flow",
            "scenario",
            "metric",
            "code_set",
            "quality_constraint",
        }
        for index, raw in enumerate(assets[:240]):
            if not isinstance(raw, dict):
                continue
            asset_type = str(raw.get("asset_type") or "").strip()
            title = str(raw.get("title") or raw.get("canonical_name") or "").strip()
            if asset_type not in allowed_types or not title:
                continue
            asset_key = self._slug(str(raw.get("asset_key") or f"{asset_type}_{title}_{index}"))
            if asset_key in seen:
                continue
            seen.add(asset_key)
            normalized.append(
                {
                    "asset_key": asset_key,
                    "asset_type": asset_type,
                    "title": title,
                    "canonical_name": raw.get("canonical_name") or title,
                    "summary": raw.get("summary") or "AI 生成的候选行业知识素材。",
                    "payload": raw.get("payload") or raw.get("payload_json") or {},
                    "evidence_refs": [],
                    "confidence": float(raw.get("confidence") or 0.66),
                    "source_kind": "ai_generated_industry_pack",
                    "source_ref": None,
                    "license_ref": None,
                    "tags": raw.get("tags") or [industry_name, scenario],
                    "status": "active",
                }
            )
        return self._enrich_generated_object_assets(
            normalized,
            industry_name=industry_name,
            scenario=scenario,
        )

    def _generation_job_to_dict(self, job: IndustryKnowledgeGenerationJob) -> dict[str, Any]:
        return {
            "id": job.id,
            "job_key": job.job_key,
            "pack_id": job.pack_id,
            "industry_id": job.industry_id,
            "industry_name": job.industry_name,
            "scenario": job.scenario,
            "depth": job.depth,
            "source_policy": job.source_policy or {},
            "status": job.status,
            "pipeline_steps": job.pipeline_steps or [],
            "result_summary": job.result_summary or {},
            "risk_flags": job.risk_flags or [],
            "error_message": job.error_message,
            "created_at": job.created_at.isoformat() if job.created_at else None,
            "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        }

    def _slug(self, value: str) -> str:
        text = str(value or "").strip().lower()
        text = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", text).strip("_")
        return text or f"industry_pack_{uuid4().hex[:8]}"

    def _pack_to_dict(self, pack: IndustryKnowledgePack, *, include_assets: bool = False) -> dict[str, Any]:
        payload = {
            "id": pack.id,
            "pack_key": pack.pack_key,
            "industry_id": pack.industry_id,
            "name": pack.name,
            "version": pack.version,
            "description": pack.description,
            "status": pack.status,
            "license_type": pack.license_type,
            "license_summary": pack.license_summary,
            "source_summary": pack.source_summary or {},
            "tags": pack.tags or [],
            "published_at": pack.published_at.isoformat() if pack.published_at else None,
            "created_at": pack.created_at.isoformat() if pack.created_at else None,
            "updated_at": pack.updated_at.isoformat() if pack.updated_at else None,
        }
        if include_assets:
            payload["assets"] = [self._asset_to_dict(asset, include_pack=False) for asset in pack.assets]
            payload["asset_count"] = len(pack.assets)
        return payload

    def _asset_to_dict(self, asset: IndustryKnowledgeAsset, *, include_pack: bool = True) -> dict[str, Any]:
        payload = {
            "id": asset.id,
            "asset_key": asset.asset_key,
            "asset_type": asset.asset_type,
            "title": asset.title,
            "canonical_name": asset.canonical_name,
            "summary": asset.summary,
            "payload": asset.payload_json or {},
            "evidence_refs": asset.evidence_refs_json or [],
            "confidence": asset.confidence,
            "source_kind": asset.source_kind,
            "source_ref": asset.source_ref,
            "license_ref": asset.license_ref,
            "tags": asset.tags or [],
            "status": asset.status,
        }
        if include_pack and asset.pack:
            payload["pack"] = self._pack_to_dict(asset.pack, include_assets=False)
        return payload

    def _asset_to_package_dict(self, asset: IndustryKnowledgeAsset) -> dict[str, Any]:
        return {
            "asset_key": asset.asset_key,
            "asset_type": asset.asset_type,
            "title": asset.title,
            "canonical_name": asset.canonical_name,
            "summary": asset.summary,
            "payload": asset.payload_json or {},
            "evidence_refs": asset.evidence_refs_json or [],
            "confidence": asset.confidence,
            "source_kind": asset.source_kind,
            "source_ref": asset.source_ref,
            "license_ref": asset.license_ref,
            "tags": asset.tags or [],
            "status": asset.status,
        }

    def _project_usage_item_from_adoption(
        self,
        adoption: ProjectIndustryAssetAdoption,
        asset: IndustryKnowledgeAsset,
    ) -> dict[str, Any]:
        usage_status = "used" if adoption.project_knowledge_id else "adopted"
        usage_label = "已进入项目知识" if usage_status == "used" else "已采纳"
        knowledge_label = self._project_knowledge_type_label(adoption.project_knowledge_type or asset.asset_type)
        if usage_status == "used":
            usage_text = f"已采纳为项目{knowledge_label}，后续建模会优先作为候选依据。"
        else:
            usage_text = "已采纳，等待进入项目知识素材后参与建模。"
        return {
            "asset_id": asset.id,
            "asset_key": asset.asset_key,
            "asset_type": asset.asset_type,
            "title": asset.title,
            "canonical_name": asset.canonical_name,
            "project_knowledge_type": adoption.project_knowledge_type,
            "project_knowledge_id": adoption.project_knowledge_id,
            "usage_status": usage_status,
            "usage_label": usage_label,
            "usage_text": usage_text,
            "reason": adoption.reason,
        }

    def _project_usage_item_from_asset(self, asset: IndustryKnowledgeAsset) -> dict[str, Any]:
        return {
            "asset_id": asset.id,
            "asset_key": asset.asset_key,
            "asset_type": asset.asset_type,
            "title": asset.title,
            "canonical_name": asset.canonical_name,
            "project_knowledge_type": None,
            "project_knowledge_id": None,
            "usage_status": "reference_only",
            "usage_label": "仅参考",
            "usage_text": "已随行业包启用，可作为建模候选参考；尚未被采纳为项目知识素材。",
            "reason": None,
        }

    def _project_knowledge_type_label(self, knowledge_type: str | None) -> str:
        labels = {
            "object": "对象",
            "relation": "关系",
            "rule": "规则",
            "term": "术语",
            "flow": "流程",
            "metric": "指标",
            "code_set": "码表口径",
            "quality_constraint": "质量约束",
            "scenario": "适用场景",
            "attribute": "属性",
        }
        return labels.get(knowledge_type or "", "知识素材")

    def _binding_to_dict(self, binding: ProjectIndustryPackBinding, pack: IndustryKnowledgePack) -> dict[str, Any]:
        return {
            "id": binding.id,
            "project_id": binding.project_id,
            "pack_id": binding.pack_id,
            "pack_version": binding.pack_version,
            "enabled": binding.enabled,
            "priority": binding.priority,
            "binding_reason": binding.binding_reason,
            "pack": self._pack_to_dict(pack, include_assets=False),
        }


industry_knowledge_pack_service = IndustryKnowledgePackService()

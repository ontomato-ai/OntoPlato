"""Immutable Prompt and Skill snapshots pinned for one Harness run."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable, Mapping

from services.ai_runtime.prompt_assets import (
    PromptAssetSnapshot,
)
from services.ai_runtime.asset_index import default_prompt_snapshot_manager
from services.ai_runtime.skill_packages import SkillPackage, SkillPackageResolver


PromptSnapshotFactory = Callable[[int | None], PromptAssetSnapshot]


@dataclass(frozen=True)
class AssetRegistrySnapshot:
    """A logical, path-independent AI asset view for one project and run."""

    project_id: int | None
    prompt_snapshot: PromptAssetSnapshot
    catalog_revision: str
    prompt_revision: str
    skill_revision: str
    revision: str
    _skill_packages: tuple[SkillPackage, ...]
    _skill_index: Mapping[str, SkillPackage]

    @classmethod
    def build(
        cls,
        *,
        project_id: int | None,
        prompt_snapshot: PromptAssetSnapshot,
        skill_packages: list[SkillPackage],
    ) -> "AssetRegistrySnapshot":
        packages = tuple(
            package.model_copy(deep=True)
            for package in sorted(
                skill_packages,
                key=lambda item: (
                    item.source_scope,
                    item.provider_id,
                    item.skill_key,
                ),
            )
        )
        skill_refs = [_skill_ref(package) for package in packages]
        skill_index: dict[str, SkillPackage] = {}
        for package in packages:
            skill_index[package.skill_key] = package
            skill_index[package.standard_name] = package
        skill_revision = _canonical_digest({"skills": skill_refs})
        revision = _canonical_digest(
            {
                "prompt_revision": prompt_snapshot.revision,
                "skill_revision": skill_revision,
            }
        )
        return cls(
            project_id=project_id,
            prompt_snapshot=prompt_snapshot,
            catalog_revision=prompt_snapshot.revision,
            prompt_revision=prompt_snapshot.revision,
            skill_revision=skill_revision,
            revision=revision,
            _skill_packages=packages,
            _skill_index=MappingProxyType(skill_index),
        )

    def resolve_skill(self, skill_key: str) -> SkillPackage:
        requested = str(skill_key or "").strip()
        portable_name = requested.lower().replace("_", "-")
        package = self._skill_index.get(requested) or self._skill_index.get(
            portable_name
        )
        if package is not None:
            return package.model_copy(deep=True)
        raise KeyError(
            f"Skill 不存在于固定资产快照 {self.revision}：skill_key={requested}"
        )

    def skill_resolver(self) -> SkillPackageResolver:
        return SkillPackageResolver(
            project_id=self.project_id,
            packages={
                package.skill_key: package.model_copy(deep=True)
                for package in self._skill_packages
            },
        )

    def audit_record(self) -> dict[str, object]:
        prompt_index = self.prompt_snapshot.index_document()
        return {
            "revision": self.revision,
            "project_id": self.project_id,
            "prompt_revision": self.prompt_revision,
            "catalog_revision": self.catalog_revision,
            "skill_revision": self.skill_revision,
            "prompt_providers": list(prompt_index.get("providers") or []),
            "skill_refs": [_skill_ref(package) for package in self._skill_packages],
        }


class AssetRegistry:
    """Build project-scoped immutable snapshots without adding an AI path."""

    def __init__(
        self,
        *,
        prompt_snapshot: PromptAssetSnapshot | None = None,
        prompt_snapshot_factory: PromptSnapshotFactory | None = None,
        skill_resolver: SkillPackageResolver | None = None,
    ) -> None:
        if prompt_snapshot is not None and prompt_snapshot_factory is not None:
            raise ValueError(
                "prompt_snapshot 与 prompt_snapshot_factory 不能同时提供"
            )
        if prompt_snapshot is None and prompt_snapshot_factory is None:
            prompt_snapshot_factory = (
                default_prompt_snapshot_manager().snapshot_for_run
            )
        self._prompt_snapshot = prompt_snapshot
        self._prompt_snapshot_factory = prompt_snapshot_factory
        self._skill_resolver = skill_resolver or SkillPackageResolver()

    def snapshot_for_run(self, project_id: int | None = None) -> AssetRegistrySnapshot:
        prompt_snapshot = (
            self._prompt_snapshot_factory(project_id)
            if self._prompt_snapshot_factory is not None
            else self._prompt_snapshot
        )
        if prompt_snapshot is None:
            raise RuntimeError("Prompt asset snapshot factory 未返回快照")
        resolver = self._skill_resolver.for_project(project_id)
        return AssetRegistrySnapshot.build(
            project_id=project_id,
            prompt_snapshot=prompt_snapshot,
            skill_packages=resolver.list_packages(),
        )


def _skill_ref(package: SkillPackage) -> dict[str, object]:
    return {
        "skill_key": package.skill_key,
        "standard_name": package.standard_name,
        "provider_id": package.provider_id,
        "source_scope": package.source_scope,
        "revision": package.revision,
        "project_id": package.project_id,
    }


def _canonical_digest(value: object) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(payload).hexdigest()}"

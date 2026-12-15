"""Register Skill prompt assets as governed PromptConfig metadata."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PromptConfig


class SkillPromptRegistryService:
    """Expose Skill prompt files to PromptResolver without copying bodies into DB."""

    def __init__(self, db: AsyncSession, *, backend_root: Path | None = None, storage_root: Path | None = None) -> None:
        self.db = db
        self.backend_root = Path(backend_root) if backend_root else Path(__file__).resolve().parents[2]
        self.builtin_skills_root = (self.backend_root / "skills").resolve()
        self.storage_root = Path(storage_root or "storage").resolve()

    async def register_skill_dir(
        self,
        skill_dir: Path,
        *,
        created_by: int | None = None,
    ) -> list[PromptConfig]:
        skill_dir = Path(skill_dir).resolve()
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.exists():
            raise FileNotFoundError(f"Skill 缺少 SKILL.md：{skill_dir}")

        meta, _body = _split_frontmatter(skill_md.read_text(encoding="utf-8-sig"))
        skill_key = str(meta.get("skill_key") or meta.get("name") or skill_dir.name).strip()
        module = str(meta.get("module") or skill_key).strip()
        # Migration compatibility is intentionally explicit: arbitrary files
        # under a Skill package never become governed Prompt assets merely by
        # being placed in ``prompts/`` or ``references/prompts/``.
        refs = [
            ref
            for ref in _unique(_as_list(meta.get("prompt_refs")))
            if _is_prompt_asset_ref(ref)
        ]
        registered: list[PromptConfig] = []
        for ref in refs:
            prompt_path = _safe_join(skill_dir, ref)
            if prompt_path is None or not prompt_path.exists() or not prompt_path.is_file():
                continue
            source_path = self._source_path(skill_dir=skill_dir, prompt_path=prompt_path)
            if not source_path:
                continue
            prompt_meta, _prompt_body = _split_frontmatter(prompt_path.read_text(encoding="utf-8-sig"))
            prompt_key = str(prompt_meta.get("prompt_key") or "").strip()
            if not prompt_key:
                prompt_key = f"{module}.{_prompt_slug(ref)}"
            config = await self._upsert_prompt_config(
                prompt_key=prompt_key,
                name=str(prompt_meta.get("name") or _display_name(skill_key, ref)),
                module=module,
                scene=str(prompt_meta.get("scene") or "skill_prompt"),
                node_name=str(prompt_meta.get("node_name") or Path(ref).stem),
                stage=str(prompt_meta.get("stage") or "").strip() or None,
                description=str(prompt_meta.get("description") or meta.get("description") or ""),
                metadata_json={
                    **dict(prompt_meta.get("metadata") or {}),
                    "source_type": "skill_asset",
                    "source_path": source_path,
                    "skill_key": skill_key,
                    "skill_prompt_ref": ref,
                },
                created_by=created_by,
            )
            registered.append(config)
        return registered

    async def _upsert_prompt_config(
        self,
        *,
        prompt_key: str,
        name: str,
        module: str,
        scene: str,
        node_name: str | None,
        stage: str | None,
        description: str,
        metadata_json: dict[str, Any],
        created_by: int | None,
    ) -> PromptConfig:
        result = await self.db.execute(select(PromptConfig).where(PromptConfig.prompt_key == prompt_key))
        config = result.scalar_one_or_none()
        if config is None:
            config = PromptConfig(
                prompt_key=prompt_key,
                name=name,
                module=module,
                scene=scene,
                node_name=node_name,
                stage=stage,
                scope_type="system",
                owner_type="skill",
                status="active",
                description=description,
                metadata_json=metadata_json,
                created_by=created_by,
                updated_by=created_by,
            )
            self.db.add(config)
            await self.db.flush()
            return config

        existing_metadata = _drop_stale_skill_asset_metadata(config.metadata_json)
        config.name = name
        config.module = module
        config.scene = scene
        config.node_name = node_name
        config.stage = stage
        config.owner_type = config.owner_type or "skill"
        config.status = "active"
        config.description = description or config.description
        config.metadata_json = {**existing_metadata, **metadata_json}
        config.updated_by = created_by
        await self.db.flush()
        return config

    def _discover_prompt_refs(self, skill_dir: Path) -> list[str]:
        refs: list[str] = []
        for prompt_root in (skill_dir / "prompts", skill_dir / "references" / "prompts"):
            if not prompt_root.exists():
                continue
            for item in sorted(prompt_root.rglob("*.md")):
                refs.append(str(item.relative_to(skill_dir)).replace("\\", "/"))
        return refs

    def _source_path(self, *, skill_dir: Path, prompt_path: Path) -> str | None:
        for root in (self.builtin_skills_root, self.storage_root):
            try:
                return str(prompt_path.relative_to(root)).replace("\\", "/")
            except ValueError:
                continue
        try:
            return str(prompt_path.relative_to(skill_dir.parent)).replace("\\", "/")
        except ValueError:
            return None


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    normalized = text.lstrip("\ufeff")
    if not normalized.startswith("---"):
        return {}, normalized
    parts = normalized.split("---", 2)
    if len(parts) < 3:
        return {}, normalized
    try:
        meta = yaml.safe_load(parts[1].strip()) or {}
    except yaml.YAMLError:
        meta = {}
    return (meta if isinstance(meta, dict) else {}), parts[2].strip()


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()] if str(value).strip() else []


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        item = str(value).strip()
        if not item or item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def _safe_join(base: Path, relative_path: str) -> Path | None:
    normalized = str(relative_path or "").replace("\\", "/").lstrip("/")
    if not normalized or ".." in normalized.split("/"):
        return None
    target = (base / normalized).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    return target


def _is_prompt_asset_ref(ref: str) -> bool:
    normalized = str(ref or "").replace("\\", "/").lstrip("/")
    return normalized.startswith("prompts/") or normalized.startswith("references/prompts/")


def _drop_stale_skill_asset_metadata(metadata: Any) -> dict[str, Any]:
    """Keep user-defined metadata while removing legacy prompt seed traces."""
    cleaned = dict(metadata or {})
    for key in ("seed_source",):
        cleaned.pop(key, None)
    return cleaned


def _prompt_slug(ref: str) -> str:
    text = str(Path(ref).with_suffix("")).replace("\\", "/")
    text = re.sub(r"^(references/prompts|prompts)/", "", text)
    text = re.sub(r"[^a-zA-Z0-9_\-/]+", "_", text)
    text = text.replace("/", ".").replace("-", "_")
    return re.sub(r"_+", "_", text).strip("._") or "prompt"


def _display_name(skill_key: str, ref: str) -> str:
    return f"{skill_key} · {Path(ref).stem}"

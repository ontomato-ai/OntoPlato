"""Refresh PromptConfig metadata for Skill prompt assets.

Usage:
    python -m scripts.refresh_skill_prompt_registry
    python -m scripts.refresh_skill_prompt_registry --skill-key ontology_modeling
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.database import AsyncSessionLocal  # noqa: E402
from app.models import PromptConfig  # noqa: E402
from services.ai_runtime.skill_prompt_registry import SkillPromptRegistryService  # noqa: E402


async def refresh_skill_prompt_registry(
    db: AsyncSession,
    *,
    skills_root: str | Path | None = None,
    skill_keys: list[str] | None = None,
    created_by: int | None = None,
) -> dict[str, Any]:
    """Register current Skill prompt asset metadata into PromptConfig."""
    root = Path(skills_root) if skills_root is not None else BACKEND_ROOT / "skills"
    root = root.resolve()
    skill_dirs = _resolve_skill_dirs(root, skill_keys)
    service = SkillPromptRegistryService(db, backend_root=root.parent)

    skills: list[dict[str, Any]] = []
    prompt_count = 0
    for skill_dir in skill_dirs:
        registered = await service.register_skill_dir(skill_dir, created_by=created_by)
        count = len(registered)
        prompt_count += count
        skills.append(
            {
                "skill_key": skill_dir.name,
                "path": str(skill_dir),
                "prompt_count": count,
                "prompt_keys": [item.prompt_key for item in registered],
            }
        )
    deactivated_non_prompt_count = await _deactivate_non_prompt_asset_configs(
        db,
        skill_keys=[path.name for path in skill_dirs],
        updated_by=created_by,
    )

    return {
        "skills_root": str(root),
        "skill_count": len(skill_dirs),
        "prompt_count": prompt_count,
        "deactivated_non_prompt_count": deactivated_non_prompt_count,
        "skills": skills,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="刷新 Skill prompt 资产的 PromptConfig 元数据")
    parser.add_argument(
        "--skills-root",
        default=str(BACKEND_ROOT / "skills"),
        help="Skill 根目录，默认 backend/skills",
    )
    parser.add_argument(
        "--skill-key",
        action="append",
        default=[],
        help="只刷新指定 Skill，可重复传入，也可用逗号分隔",
    )
    parser.add_argument(
        "--created-by",
        type=int,
        default=None,
        help="写入 PromptConfig.updated_by/created_by 的用户 ID",
    )
    return parser.parse_args(argv)


async def run(args: argparse.Namespace) -> dict[str, Any]:
    async with AsyncSessionLocal() as db:
        try:
            summary = await refresh_skill_prompt_registry(
                db,
                skills_root=args.skills_root,
                skill_keys=_normalize_skill_keys(args.skill_key),
                created_by=args.created_by,
            )
            await db.commit()
            return summary
        except Exception:
            await db.rollback()
            raise


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    summary = asyncio.run(run(args))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _normalize_skill_keys(raw_values: list[str] | None) -> list[str] | None:
    keys: list[str] = []
    for value in raw_values or []:
        for item in str(value or "").split(","):
            key = item.strip()
            if key and key not in keys:
                keys.append(key)
    return keys or None


def _resolve_skill_dirs(root: Path, skill_keys: list[str] | None) -> list[Path]:
    if skill_keys:
        return [_resolve_single_skill_dir(root, key) for key in skill_keys]
    if not root.exists():
        raise FileNotFoundError(f"Skill 根目录不存在：{root}")
    return sorted(path for path in root.iterdir() if path.is_dir() and (path / "SKILL.md").exists())


def _resolve_single_skill_dir(root: Path, skill_key: str) -> Path:
    key = str(skill_key or "").strip()
    if not key or "/" in key or "\\" in key or ".." in key:
        raise ValueError(f"Skill key 不合法：{skill_key}")
    skill_dir = (root / key).resolve()
    try:
        skill_dir.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Skill key 不合法：{skill_key}") from exc
    if not (skill_dir / "SKILL.md").exists():
        raise FileNotFoundError(f"Skill 不存在或缺少 SKILL.md：{skill_dir}")
    return skill_dir


async def _deactivate_non_prompt_asset_configs(
    db: AsyncSession,
    *,
    skill_keys: list[str],
    updated_by: int | None,
) -> int:
    target_keys = {str(key or "").strip() for key in skill_keys if str(key or "").strip()}
    if not target_keys:
        return 0
    result = await db.execute(
        select(PromptConfig).where(
            PromptConfig.status == "active",
            PromptConfig.owner_type == "skill",
        )
    )
    count = 0
    for config in result.scalars().all():
        metadata = dict(config.metadata_json or {})
        if str(metadata.get("source_type") or "") != "skill_asset":
            continue
        skill_key = str(metadata.get("skill_key") or "").strip()
        if skill_key not in target_keys:
            continue
        prompt_ref = str(metadata.get("skill_prompt_ref") or "").strip()
        if _is_prompt_asset_ref(prompt_ref):
            continue
        config.status = "inactive"
        if updated_by is not None:
            config.updated_by = updated_by
        count += 1
    if count:
        await db.flush()
    return count


def _is_prompt_asset_ref(ref: str) -> bool:
    normalized = str(ref or "").replace("\\", "/").lstrip("/")
    return normalized.startswith("prompts/") or normalized.startswith("references/prompts/")


if __name__ == "__main__":
    raise SystemExit(main())

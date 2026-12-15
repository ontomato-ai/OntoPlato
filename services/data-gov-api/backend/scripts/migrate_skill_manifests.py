"""Migrate platform Skill metadata into standard ``.data-gov/manifest.yaml`` files."""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
from pathlib import Path
from typing import Any

import yaml

from services.ai_runtime.asset_manifest import build_portable_card


BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
MIGRATION_ID = "20260718-skill-manifest-v1"


def migrate_skill_manifests(
    *,
    skills_root: Path = BACKEND_ROOT / "skills",
    dry_run: bool = False,
) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    for skill_md in sorted(Path(skills_root).glob("*/SKILL.md")):
        record = _migrate_one(skill_md, dry_run=dry_run)
        records.append(record)
    return {"skill_count": len(records), "skills": records, "migration": MIGRATION_ID}


def _migrate_one(skill_md: Path, *, dry_run: bool) -> dict[str, Any]:
    text = skill_md.read_text(encoding="utf-8-sig")
    metadata, body = _split_frontmatter(text)
    skill_name = skill_md.parent.name
    manifest_path = skill_md.parent / ".data-gov" / "manifest.yaml"
    existing_manifest = _read_existing_manifest(manifest_path)
    skill_key = str(
        (existing_manifest or {}).get("skill_key")
        or metadata.get("skill_key")
        or _metadata_skill_key(metadata)
        or skill_name
    ).strip()
    if not skill_key:
        raise ValueError(f"Skill 缺少 legacy skill_key：{skill_md}")
    description = str(metadata.get("description") or "").strip()
    if not description:
        raise ValueError(f"Skill 缺少 description：{skill_md}")

    display_name = str(
        (existing_manifest or {}).get("display_name")
        or _legacy_display_name(skill_key, skill_name, metadata)
    ).strip()
    extension = dict(existing_manifest or metadata)
    extension.pop("description", None)
    extension.pop("metadata", None)
    extension.pop("schema_version", None)
    extension.pop("provider_id", None)
    extension.pop("source_scope", None)
    extension.update(
        {
            "schema_version": "1",
            "skill_key": skill_key,
            "name": skill_name,
            "provider_id": "builtin",
            "source_scope": "builtin",
            "compatibility": "data-gov-harness",
            "display_name": display_name,
            "provenance": _provenance(
                existing_manifest,
                text=text,
                body=body,
                display_name=display_name,
            ),
        }
    )

    standard_frontmatter = build_portable_card(
        name=skill_name,
        description=description,
        skill_key=skill_key,
        when_to_use=metadata.get("when_to_use"),
        not_when_to_use=metadata.get("not_when_to_use"),
        version=str(metadata.get("version") or (existing_manifest or {}).get("version") or "1.0.0"),
        status=str(metadata.get("status") or (existing_manifest or {}).get("status") or "active"),
    )
    standard_text = _render_skill(standard_frontmatter, body)
    if not dry_run:
        _atomic_write_yaml(manifest_path, extension)
        skill_md.write_text(standard_text, encoding="utf-8", newline="")

    return {
        "skill_key": skill_key,
        "name": skill_name,
        "manifest": str(manifest_path.relative_to(REPO_ROOT)).replace("\\", "/"),
        "body_sha256": _text_digest(body),
        "display_name": display_name,
    }


def _legacy_display_name(skill_key: str, skill_name: str, metadata: dict[str, Any]) -> str:
    current = str(metadata.get("display_name") or "").strip()
    if current:
        return current
    legacy_path = REPO_ROOT / "backend" / "skills" / skill_key / "SKILL.md"
    if legacy_path.as_posix().startswith((REPO_ROOT / "backend" / "skills").as_posix()):
        try:
            result = subprocess.run(
                ["git", "show", f"HEAD:backend/skills/{skill_key}/SKILL.md"],
                cwd=REPO_ROOT,
                check=False,
                capture_output=True,
            )
            if result.returncode == 0:
                legacy_text = result.stdout.decode("utf-8-sig")
                legacy_meta, _ = _split_frontmatter(legacy_text)
                legacy_name = str(legacy_meta.get("name") or "").strip()
                if legacy_name:
                    return legacy_name
        except OSError:
            pass
    return str(metadata.get("name") or skill_name).strip()


def _read_existing_manifest(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    loaded = yaml.safe_load(path.read_text(encoding="utf-8-sig")) or {}
    if not isinstance(loaded, dict):
        raise ValueError(f"Skill manifest 必须是对象：{path}")
    return loaded


def _metadata_skill_key(metadata: dict[str, Any]) -> str:
    namespaced = metadata.get("metadata")
    if isinstance(namespaced, dict):
        return str(namespaced.get("data-gov/skill-key") or "").strip()
    return ""


def _provenance(
    existing_manifest: dict[str, Any] | None,
    *,
    text: str,
    body: str,
    display_name: str,
) -> dict[str, Any]:
    existing = dict((existing_manifest or {}).get("provenance") or {})
    existing.update(
        {
            "migration": existing.get("migration") or MIGRATION_ID,
            "legacy_frontmatter_sha256": existing.get(
                "legacy_frontmatter_sha256"
            )
            or _text_digest(text),
            "legacy_display_name": existing.get("legacy_display_name") or display_name,
            "body_sha256": _text_digest(body),
        }
    )
    return existing


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    normalized = text.lstrip("\ufeff")
    if not normalized.startswith("---"):
        raise ValueError("SKILL.md 缺少 frontmatter")
    parts = normalized.split("---", 2)
    if len(parts) < 3:
        raise ValueError("SKILL.md frontmatter 缺少结束分隔符")
    metadata = yaml.safe_load(parts[1].strip()) or {}
    if not isinstance(metadata, dict):
        raise ValueError("SKILL.md frontmatter 必须是对象")
    return metadata, parts[2]


def _render_skill(metadata: dict[str, Any], body: str) -> str:
    frontmatter = yaml.safe_dump(
        metadata,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).strip()
    return f"---\n{frontmatter}\n---{body}"


def _atomic_write_yaml(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(
        yaml.safe_dump(
            document,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        ),
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary, path)


def _text_digest(value: str) -> str:
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    return f"sha256:{hashlib.sha256(normalized.encode('utf-8')).hexdigest()}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skills-root", type=Path, default=BACKEND_ROOT / "skills")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    result = migrate_skill_manifests(skills_root=args.skills_root, dry_run=args.dry_run)
    print(yaml.safe_dump(result, allow_unicode=True, sort_keys=False).strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

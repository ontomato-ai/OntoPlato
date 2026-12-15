"""Build the deterministic builtin Skill governance catalog."""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Any

import yaml


BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from services.ai_runtime.asset_contracts import AssetManifestError
from services.ai_runtime.asset_manifest import load_skill_manifest
from services.ai_runtime.skill_packages import skill_package_revision


def build_catalog(skills_root: Path) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    seen_names: set[str] = set()

    for skill_md in sorted(skills_root.glob("*/SKILL.md")):
        text = skill_md.read_text(encoding="utf-8-sig")
        metadata, _body = _split_frontmatter(text)
        if not metadata:
            raise ValueError(f"Skill frontmatter is missing: {skill_md}")

        extension_path = skill_md.parent / ".data-gov" / "manifest.yaml"
        extension = _load_extension_manifest(extension_path)
        skill_key = str(
            extension.get("skill_key")
            or metadata.get("skill_key")
            or _namespaced_skill_key(metadata)
            or metadata.get("name")
            or skill_md.parent.name
        ).strip()
        if not skill_key:
            raise ValueError(f"Skill key is missing: {skill_md}")
        declared_name = str(metadata.get("name") or "").strip()
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", declared_name):
            raise ValueError(
                f"Skill name must use kebab-case: {skill_md} name={declared_name!r}"
            )
        if declared_name != skill_md.parent.name:
            raise ValueError(
                f"Skill directory/name mismatch: {skill_md} "
                f"directory={skill_md.parent.name!r} name={declared_name!r}"
            )
        standard_name = declared_name
        if skill_key in seen_keys or standard_name in seen_names:
            raise ValueError(f"Duplicate Skill identity: {skill_key}/{standard_name}")
        seen_keys.add(skill_key)
        seen_names.add(standard_name)

        # Keep the complete metadata snapshot in the catalog.  SKILL.md stays
        # portable, while platform governance can evolve independently and
        # still retain every existing policy, contract, and tool declaration.
        record = dict(metadata)
        record.pop("metadata", None)
        record.update(extension)
        record.pop("prompt_refs", None)
        record.update(
            {
                "skill_key": skill_key,
                "standard_name": standard_name,
                "provider_id": "builtin",
                "source_scope": "builtin",
                "compatibility": str(
                    extension.get("compatibility")
                    or metadata.get("compatibility")
                    or "data-gov-harness"
                ),
                "revision": _revision(skill_md, extension_path),
                "display_name": str(
                    extension.get("display_name")
                    or metadata.get("display_name")
                    or skill_key
                ),
                "legacy_name": skill_key,
                "retired": False,
                "enabled_for_harness": extension.get(
                    "enabled_for_harness", metadata.get("enabled_for_harness", True)
                ),
            }
        )
        records.append(record)

    return {
        "schema_version": "1",
        "provider_id": "builtin",
        "source_scope": "builtin",
        "compatibility": "data-gov-harness",
        "skills": records,
    }


def write_catalog(skills_root: Path, output_path: Path) -> None:
    _write_document(build_catalog(skills_root), output_path)


def _write_document(document: dict[str, Any], output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = output_path.with_name(f".{output_path.name}.tmp")
    temporary_path.write_text(
        yaml.safe_dump(document, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
        newline="\n",
    )
    os.replace(temporary_path, output_path)


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    normalized = text.lstrip("\ufeff")
    if not normalized.startswith("---"):
        return {}, normalized
    parts = normalized.split("---", 2)
    if len(parts) < 3:
        return {}, normalized
    try:
        metadata = yaml.safe_load(parts[1].strip()) or {}
    except yaml.YAMLError as exc:
        raise ValueError("Invalid Skill YAML frontmatter") from exc
    return (metadata if isinstance(metadata, dict) else {}), parts[2]


def _namespaced_skill_key(metadata: dict[str, Any]) -> str:
    namespaced = metadata.get("metadata")
    if not isinstance(namespaced, dict):
        return ""
    return str(namespaced.get("data-gov/skill-key") or "").strip()


def _load_extension_manifest(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        return load_skill_manifest(path)
    except AssetManifestError as exc:
        raise ValueError(f"Skill extension manifest is invalid: {path}: {exc}") from exc


def _revision(skill_md: Path, extension_path: Path | None = None) -> str:
    del extension_path
    return skill_package_revision(skill_md)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--skills-root",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "skills",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "skill_catalog.yaml",
    )
    args = parser.parse_args()
    document = build_catalog(args.skills_root)
    _write_document(document, args.output)
    print(f"built {len(document['skills'])} skills -> {args.output}")


if __name__ == "__main__":
    main()

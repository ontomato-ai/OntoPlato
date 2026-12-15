"""Export portable Agent Skills for OpenCode or another standard consumer."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Iterable

from services.ai_runtime.asset_contracts import AssetManifestError
from services.ai_runtime.asset_manifest import validate_agent_skill_frontmatter


BACKEND_ROOT = Path(__file__).resolve().parents[1]
SKILL_NAME_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


def export_agent_skills(
    *,
    source_root: Path = BACKEND_ROOT / "skills",
    output_root: Path,
    skill_names: Iterable[str] | None = None,
) -> dict[str, object]:
    """Atomically export standard packages while excluding platform metadata."""

    source_root = Path(source_root).resolve()
    output_root = Path(output_root).resolve()
    if not source_root.is_dir():
        raise FileNotFoundError(f"Skill 源目录不存在：{source_root}")
    if output_root.exists():
        raise FileExistsError(f"Skill 导出目标已存在：{output_root}")
    if _is_relative_to(output_root, source_root) or _is_relative_to(
        source_root, output_root
    ):
        raise ValueError("Skill 导出目标不能与源目录互相包含")

    selected = {str(name).strip() for name in (skill_names or []) if str(name).strip()}
    packages = [
        path
        for path in sorted(source_root.iterdir(), key=lambda item: item.name)
        if path.is_dir() and (path / "SKILL.md").is_file()
    ]
    if selected:
        available = {path.name for path in packages}
        missing = sorted(selected - available)
        if missing:
            raise FileNotFoundError(f"Skill 不存在：{missing}")
        packages = [path for path in packages if path.name in selected]

    output_root.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(
        tempfile.mkdtemp(
            prefix=f".{output_root.name}.export-",
            dir=output_root.parent,
        )
    )
    try:
        for package in packages:
            _validate_portable_identity(package)
            _copy_portable_package(package, staging / package.name)
        os.replace(staging, output_root)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    names = [path.name for path in packages]
    return {
        "format": "agent-skills",
        "output": str(output_root),
        "skill_count": len(names),
        "skill_names": names,
    }


def _validate_portable_identity(package: Path) -> None:
    if not SKILL_NAME_PATTERN.fullmatch(package.name):
        raise ValueError(f"Skill 目录名不是 kebab-case：{package.name}")
    content = (package / "SKILL.md").read_bytes()
    try:
        validate_agent_skill_frontmatter(content, directory_name=package.name)
    except AssetManifestError as exc:
        raise ValueError(str(exc)) from exc


def _copy_portable_package(source: Path, target: Path) -> None:
    target.mkdir(parents=True)
    for item in sorted(source.rglob("*"), key=lambda path: path.as_posix()):
        relative = item.relative_to(source)
        if relative.parts[0] == ".data-gov":
            continue
        if item.is_symlink():
            raise ValueError(f"Skill 包不允许符号链接：{item}")
        destination = target / relative
        if item.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        elif item.is_file():
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, destination)


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source-root",
        type=Path,
        default=BACKEND_ROOT / "skills",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--skill", action="append", default=[])
    args = parser.parse_args(argv)
    report = export_agent_skills(
        source_root=args.source_root,
        output_root=args.output,
        skill_names=args.skill,
    )
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

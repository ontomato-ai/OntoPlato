"""Move legacy Skill Prompt files into governed Prompt packages without rewriting bytes."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from services.ai_runtime.asset_manifest import canonical_text_digest


DEFAULT_INVENTORY = BACKEND_ROOT / "tests" / "fixtures" / "ai_assets" / "legacy_inventory.json"
MIGRATION_FILE = "20260718-skill-prompt-assets.json"
_SECTION_MARKERS = ("## 系统提示词", "## 用户消息模板")


@dataclass(frozen=True)
class PromptMove:
    prompt: dict[str, Any]
    source: Path
    target: Path
    package: str
    manifest_path: Path
    manifest_relative_path: str
    renderer: str


def migrate_prompt_assets(
    *,
    backend_root: Path = BACKEND_ROOT,
    inventory_path: Path = DEFAULT_INVENTORY,
    dry_run: bool = False,
) -> dict[str, Any]:
    backend_root = Path(backend_root).resolve()
    inventory = json.loads(Path(inventory_path).read_text(encoding="utf-8"))
    moves = _build_moves(backend_root, inventory)
    _validate_sources(moves)
    npc = _build_npc_move(backend_root, inventory)
    _validate_npc_source(npc, inventory)

    if not dry_run:
        for move in [*moves, npc]:
            move.target.parent.mkdir(parents=True, exist_ok=True)
            if move.source.exists():
                _git_mv(move.source, move.target, repo_root=backend_root.parent)
            elif not move.target.exists():
                raise FileNotFoundError(
                    f"Prompt 迁移源和目标均不存在：source={move.source} target={move.target}"
                )

        _remove_empty_prompt_directories(backend_root)

    records = _build_migration_records(moves, npc, backend_root)
    if not dry_run:
        for move in [*moves, npc]:
            expected = move.prompt.get("raw_sha256") if move is not npc else inventory["direct_prompt_assets"][0]["raw_sha256"]
            actual = _raw_digest(move.target.read_bytes())
            if actual != expected:
                raise RuntimeError(
                    f"迁移后字节校验失败：{move.target} expected={expected} actual={actual}"
                )
        _write_manifests(moves, npc, backend_root)
        migration_path = backend_root / "prompt_assets" / "migrations" / MIGRATION_FILE
        migration_path.parent.mkdir(parents=True, exist_ok=True)
        migration_path.write_text(
            json.dumps(records, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return records


def _build_moves(backend_root: Path, inventory: dict[str, Any]) -> list[PromptMove]:
    moves: list[PromptMove] = []
    seen_targets: set[Path] = set()
    for prompt in inventory.get("prompts", []):
        source = backend_root.parent / str(prompt["path"])
        package = _package_name(str(prompt.get("module") or prompt["source_skill_key"]))
        ref = str(prompt["prompt_ref"]).replace("\\", "/")
        relative = re.sub(r"^(?:prompts|references/prompts)/", "", ref)
        target = backend_root / "prompt_assets" / package / relative
        manifest_path = target.parent
        while manifest_path != backend_root / "prompt_assets" and manifest_path.name != package:
            manifest_path = manifest_path.parent
        manifest_path = backend_root / "prompt_assets" / package / "manifest.yaml"
        if target in seen_targets:
            raise ValueError(f"Prompt 目标路径冲突：{target}")
        seen_targets.add(target)
        source_for_metadata = source if source.exists() else target
        text = source_for_metadata.read_text(encoding="utf-8-sig")
        renderer = "sectioned-markdown/v1" if any(marker in text for marker in _SECTION_MARKERS) else "plain-system/v1"
        moves.append(
            PromptMove(
                prompt=prompt,
                source=source,
                target=target,
                package=package,
                manifest_path=manifest_path,
                manifest_relative_path=relative,
                renderer=renderer,
            )
        )
    return moves


def _build_npc_move(backend_root: Path, inventory: dict[str, Any]) -> PromptMove:
    item = inventory["direct_prompt_assets"][0]
    source = backend_root.parent / str(item["path"])
    target = backend_root.parent / str(item["planned_path"])
    return PromptMove(
        prompt={
            "prompt_key": item["planned_prompt_key"],
            "module": "platform_navigation",
            "scene": "welcome_suggestions",
            "node_name": "welcome_suggestions",
            "stage": None,
            "source_skill_key": "platform_welcome_npc",
            "raw_sha256": item["raw_sha256"],
            "canonical_digest": item["canonical_digest"],
            "template_variables": [],
            "frontmatter": {"metadata": {}},
            "path": item["path"],
            "prompt_ref": "SKILL.md",
        },
        source=source,
        target=target,
        package="platform-navigation",
        manifest_path=backend_root / "prompt_assets" / "platform_navigation" / "manifest.yaml",
        manifest_relative_path="welcome_suggestions.md",
        renderer="plain-system/v1",
    )


def _validate_sources(moves: list[PromptMove]) -> None:
    for move in moves:
        source_for_check = move.source if move.source.is_file() else move.target
        if not source_for_check.is_file():
            raise FileNotFoundError(f"Prompt 源文件不存在：{move.source}")
        actual = _raw_digest(source_for_check.read_bytes())
        expected = str(move.prompt["raw_sha256"])
        if actual != expected:
            raise RuntimeError(
                f"迁移前源 hash 与 inventory 不一致：{move.source} expected={expected} actual={actual}"
            )


def _validate_npc_source(move: PromptMove, inventory: dict[str, Any]) -> None:
    source_for_check = move.source if move.source.is_file() else move.target
    if not source_for_check.is_file():
        raise FileNotFoundError(f"NPC Prompt 源文件不存在：{move.source}")
    expected = str(inventory["direct_prompt_assets"][0]["raw_sha256"])
    actual = _raw_digest(source_for_check.read_bytes())
    if actual != expected:
        raise RuntimeError(
            f"NPC Prompt 源 hash 与 inventory 不一致：{move.source} expected={expected} actual={actual}"
        )


def _build_migration_records(
    moves: list[PromptMove], npc: PromptMove, backend_root: Path
) -> dict[str, Any]:
    prompt_records = []
    for move in moves:
        source_bytes = move.source.read_bytes() if move.source.exists() else move.target.read_bytes()
        target_bytes = move.target.read_bytes() if move.target.exists() else source_bytes
        prompt = move.prompt
        prompt_records.append(
            {
                "source_path": str(prompt["path"]).replace("\\", "/"),
                "target_path": _repo_relative(move.target, backend_root.parent),
                "prompt_key": prompt["prompt_key"],
                "package": move.package,
                "legacy_source_path": prompt.get("legacy_source_path"),
                "prompt_ref": prompt.get("prompt_ref"),
                "source_skill_key": prompt.get("source_skill_key"),
                "source_sha256": _raw_digest(source_bytes),
                "target_sha256": _raw_digest(target_bytes),
                "source_canonical_digest": canonical_text_digest(source_bytes),
                "target_canonical_digest": canonical_text_digest(target_bytes),
                "required_variables": list(prompt.get("template_variables") or []),
                "optional_variables": [],
                "legacy_selection": _legacy_selection(prompt),
                "frontmatter_selection": _frontmatter_selection(prompt),
                "renderer": move.renderer,
                "consumers": prompt.get("consumers") or [],
            }
        )
    prompt_records.sort(key=lambda item: item["prompt_key"])
    npc_source = npc.source.read_bytes() if npc.source.exists() else npc.target.read_bytes()
    npc_target = npc.target.read_bytes() if npc.target.exists() else npc_source
    return {
        "schema_version": "1",
        "migration": MIGRATION_FILE,
        "source": "legacy_skill_prompt_registry",
        "prompt_count": len(prompt_records),
        "prompts": prompt_records,
        "retired_skill_containers": _retired_skill_container_records(backend_root),
        "direct_prompt_assets": [
            {
                "source_path": "backend/skills/platform_welcome_npc/SKILL.md",
                "target_path": _repo_relative(npc.target, backend_root.parent),
                "prompt_key": npc.prompt["prompt_key"],
                "source_sha256": _raw_digest(npc_source),
                "target_sha256": _raw_digest(npc_target),
                "source_canonical_digest": canonical_text_digest(npc_source),
                "target_canonical_digest": canonical_text_digest(npc_target),
                "required_variables": [],
                "optional_variables": [],
                "renderer": npc.renderer,
                "consumers": inventory_direct_consumers(backend_root, npc),
            }
        ],
    }


def _retired_skill_container_records(backend_root: Path) -> list[dict[str, Any]]:
    target = backend_root / "prompt_assets" / "ai-workbench-runtime" / "legacy_skill_card.md"
    if not target.is_file():
        return []
    content = target.read_bytes()
    return [
        {
            "source_path": "backend/skills/ai_workbench_runtime/SKILL.md",
            "target_path": _repo_relative(target, backend_root.parent),
            "container": "ai_workbench_runtime",
            "source_sha256": _raw_digest(content),
            "target_sha256": _raw_digest(content),
            "source_canonical_digest": canonical_text_digest(content),
            "target_canonical_digest": canonical_text_digest(content),
            "reason": "runtime_prompt_container_retired",
        }
    ]


def _write_manifests(moves: list[PromptMove], npc: PromptMove, backend_root: Path) -> None:
    grouped: dict[str, list[PromptMove]] = defaultdict(list)
    for move in [*moves, npc]:
        grouped[move.package].append(move)
    for package, package_moves in sorted(grouped.items()):
        package_root = package_moves[0].manifest_path.parent
        package_root.mkdir(parents=True, exist_ok=True)
        prompts = []
        for move in sorted(package_moves, key=lambda item: item.prompt["prompt_key"]):
            prompt = move.prompt
            metadata = dict((prompt.get("frontmatter") or {}).get("metadata") or {})
            entry: dict[str, Any] = {
                "prompt_key": prompt["prompt_key"],
                "domain": str(
                    metadata.get("module")
                    or prompt.get("module")
                    or package.replace("-", "_")
                ),
                "path": move.manifest_relative_path,
                "renderer": move.renderer,
                "content_digest": prompt.get("canonical_digest") or canonical_text_digest(move.target.read_bytes()),
                "variables": {
                    "required": list(prompt.get("template_variables") or []),
                    "optional": [],
                },
                "legacy_selection": _frontmatter_selection(prompt),
                "name": str(metadata.get("name") or prompt["prompt_key"]),
            }
            for field in ("description", "scene", "node_name", "stage"):
                value = metadata.get(field)
                if value is not None and str(value).strip():
                    entry[field] = str(value)
            prompts.append(entry)
        manifest = {
            "schema_version": "1",
            "provider_id": "builtin",
            "source_scope": "builtin",
            "package": package,
            "provenance": {
                "migration": MIGRATION_FILE,
                "source": "legacy_skill_prompt_registry",
            },
            "prompts": prompts,
        }
        (package_root / "manifest.yaml").write_text(
            yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )


def _legacy_selection(prompt: dict[str, Any]) -> dict[str, Any]:
    selection: dict[str, Any] = {}
    for field in ("module", "scene", "node_name", "stage"):
        value = prompt.get(field)
        if value is not None and str(value).strip():
            selection[field] = str(value)
    return selection


def _frontmatter_selection(prompt: dict[str, Any]) -> dict[str, Any]:
    selection = _legacy_selection(prompt)
    metadata = dict((prompt.get("frontmatter") or {}).get("metadata") or {})
    for field in ("module", "scene", "node_name", "stage"):
        value = metadata.get(field)
        if value is not None and str(value).strip():
            selection[field] = str(value)
    return selection


def inventory_direct_consumers(backend_root: Path, npc: PromptMove) -> list[dict[str, Any]]:
    inventory_path = backend_root / "tests" / "fixtures" / "ai_assets" / "legacy_inventory.json"
    try:
        inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
        return list(inventory.get("direct_prompt_assets", [{}])[0].get("consumers") or [])
    except (OSError, ValueError, IndexError, AttributeError):
        return []


def _remove_empty_prompt_directories(backend_root: Path) -> None:
    for path in sorted((backend_root / "skills").rglob("*"), key=lambda item: len(item.parts), reverse=True):
        if path.is_dir() and path.name in {"prompts", "system_parts"}:
            try:
                path.rmdir()
            except OSError:
                pass


def _git_mv(source: Path, target: Path, *, repo_root: Path) -> None:
    result = subprocess.run(
        ["git", "mv", "--", str(source), str(target)],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "git mv failed")


def _package_name(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", str(value).strip().lower())
    return re.sub(r"-+", "-", normalized).strip("-") or "prompt-assets"


def _repo_relative(path: Path, repo_root: Path) -> str:
    return str(path.resolve().relative_to(repo_root.resolve())).replace("\\", "/")


def _raw_digest(content: bytes) -> str:
    return f"sha256:{hashlib.sha256(content).hexdigest()}"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="无损迁移 Skill Prompt 到 governed Prompt packages")
    parser.add_argument("--inventory", default=str(DEFAULT_INVENTORY))
    parser.add_argument("--backend-root", default=str(BACKEND_ROOT))
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    result = migrate_prompt_assets(
        backend_root=Path(args.backend_root),
        inventory_path=Path(args.inventory),
        dry_run=args.dry_run,
    )
    print(json.dumps({"prompt_count": result["prompt_count"], "migration": result["migration"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

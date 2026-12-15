"""Filesystem-backed platform tool assets.

Tool runtime code executes through ToolGateway, but model-facing instructions
belong in portable files next to the tool key. This mirrors the Skill asset
model and keeps long prompts out of registry JSON and Python code.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ToolAsset:
    tool_key: str
    root: Path
    model_prompt: str
    metadata: dict[str, Any] = field(default_factory=dict)
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] = field(default_factory=dict)


class ToolAssetResolver:
    """Resolve portable tool assets from ``backend/tools/<tool_key>/``."""

    def __init__(self, tools_root: Path | None = None) -> None:
        if tools_root is None:
            tools_root = Path(__file__).resolve().parents[2] / "tools"
        self.tools_root = Path(tools_root)

    def resolve(self, tool_key: str) -> ToolAsset | None:
        key = str(tool_key or "").strip()
        if not key:
            return None
        return _resolve_tool_asset(str(self.tools_root), key)

    def list_tool_keys(self) -> list[str]:
        if not self.tools_root.exists():
            return []
        return sorted(
            path.name
            for path in self.tools_root.iterdir()
            if path.is_dir() and not path.name.startswith("_") and (path / "TOOL.md").exists()
        )


def clear_tool_asset_cache() -> None:
    """Clear filesystem asset cache after tool assets are edited or imported."""
    _resolve_tool_asset.cache_clear()


@lru_cache(maxsize=512)
def _resolve_tool_asset(tools_root: str, tool_key: str) -> ToolAsset | None:
    root = Path(tools_root) / tool_key
    prompt_path = root / "TOOL.md"
    if not prompt_path.exists():
        return None
    metadata = _read_json_object(root / "metadata.json")
    input_schema = _read_json_object(root / "schema.json")
    output_schema = _read_json_object(root / "output_schema.json")
    return ToolAsset(
        tool_key=tool_key,
        root=root,
        model_prompt=prompt_path.read_text(encoding="utf-8").strip(),
        metadata=metadata,
        input_schema=input_schema,
        output_schema=output_schema,
    )


def _read_json_object(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding="utf-8"))
    return value if isinstance(value, dict) else {}

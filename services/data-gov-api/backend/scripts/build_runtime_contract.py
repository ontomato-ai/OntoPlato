"""Build the frontend runtime event contract from the Python catalog.

runtime_event_catalog.py is the single fact source for the Harness event
vocabulary.  This script projects it into a plain ES module the frontend
normalizer imports, so the two sides can never drift: the generated file is
rebuilt by this script and a backend contract test fails when it is stale.

Run:  python scripts/build_runtime_contract.py
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from services.ai_runtime.runtime_event_catalog import (
    BUILTIN_RUNTIME_TOOL_KEYS,
    DISPLAY_RUNTIME_EVENTS,
    EVENT_TYPE_PAYLOAD_HINTS,
    MEMORY_RUNTIME_TOOL_KEYS,
    PROJECTION_VERSION,
    RAW_RUNTIME_EVENT_TYPES,
    SSE_CANONICAL_EVENT_TYPES,
    TERMINAL_RUNTIME_EVENT_TYPES,
    VISIBLE_RUNTIME_EVENTS,
)


GENERATED_HEADER = (
    "// 本文件由 backend/scripts/build_runtime_contract.py 生成，勿手改。\n"
    "// Regenerate: cd backend && python scripts/build_runtime_contract.py\n"
    "// Single fact source: backend/services/ai_runtime/runtime_event_catalog.py\n"
)


def _js_array(name: str, values: Any) -> str:
    items = sorted(str(value) for value in values)
    body = ",\n".join(f"  '{item}'" for item in items)
    return f"export const {name} = Object.freeze([\n{body}\n])\n"


def build_contract_source() -> str:
    """Project the Python catalog into the deterministic ES module source."""
    sections = [GENERATED_HEADER]
    # P1-3: the display-projection version the client must match before
    # trusting its locally cached projection.
    sections.append(
        f"export const PROJECTION_VERSION = {json.dumps(PROJECTION_VERSION)}\n"
    )
    sections.append(_js_array("RAW_RUNTIME_EVENT_TYPES", RAW_RUNTIME_EVENT_TYPES))
    sections.append(_js_array("VISIBLE_RUNTIME_EVENTS", VISIBLE_RUNTIME_EVENTS))
    sections.append(_js_array("DISPLAY_RUNTIME_EVENTS", DISPLAY_RUNTIME_EVENTS))
    sections.append(_js_array("CANONICAL_EVENT_TYPES", SSE_CANONICAL_EVENT_TYPES))
    sections.append(_js_array("TERMINAL_RUNTIME_EVENT_TYPES", TERMINAL_RUNTIME_EVENT_TYPES))
    sections.append(_js_array("BUILTIN_RUNTIME_TOOL_KEYS", BUILTIN_RUNTIME_TOOL_KEYS))
    sections.append(_js_array("MEMORY_RUNTIME_TOOL_KEYS", MEMORY_RUNTIME_TOOL_KEYS))
    hints = json.dumps(
        EVENT_TYPE_PAYLOAD_HINTS,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
    )
    sections.append(f"export const EVENT_TYPE_PAYLOAD_HINTS = Object.freeze({hints})\n")
    return "\n".join(sections)


def _write_contract_source(source: str, output_path: Path) -> None:
    """Atomically replace the generated module (temp file + os.replace)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="\n",
            dir=str(output_path.parent),
            prefix=".runtime-event-catalog-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            handle.write(source)
        os.replace(temporary_path, output_path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            try:
                temporary_path.unlink()
            except OSError:
                pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=(
            Path(__file__).resolve().parents[2]
            / "frontend"
            / "src"
            / "api"
            / "runtimeEventCatalog.js"
        ),
    )
    args = parser.parse_args()
    source = build_contract_source()
    _write_contract_source(source, args.output)
    print(f"built runtime event contract -> {args.output}")


if __name__ == "__main__":
    main()

"""Build an atomically published, deterministic Prompt asset index."""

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

from services.ai_runtime.prompt_assets import (
    BuiltinPromptProvider,
    PromptAssetSnapshot,
)  # noqa: E402
from services.ai_runtime.asset_index import PromptAssetIndexStore  # noqa: E402


def build_ai_asset_index(*, root: str | Path, output: str | Path) -> dict[str, Any]:
    """Validate Prompt packages and atomically publish their logical index."""

    provider = BuiltinPromptProvider.from_root(root)
    snapshot = PromptAssetSnapshot.build([provider])
    document = snapshot.index_document(include_contents=True)
    _atomic_write_json(Path(output), document)
    return document


def publish_ai_asset_index(
    *, root: str | Path, output_root: str | Path
) -> dict[str, Any]:
    """Build and publish a content-addressed index revision plus current pointer."""

    provider = BuiltinPromptProvider.from_root(root)
    snapshot = PromptAssetSnapshot.build([provider])
    return PromptAssetIndexStore(output_root).publish(snapshot)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="构建受治理 Prompt 资产编译索引")
    parser.add_argument("--root", default="prompt_assets", help="Prompt package 根目录")
    parser.add_argument(
        "--output",
        default="storage/.runtime/ai_assets/index.json",
        help="只读编译索引输出路径",
    )
    parser.add_argument(
        "--publish-root",
        default=None,
        help="按 index-{revision}.json + current.json 原子发布到目录",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    document = (
        publish_ai_asset_index(root=args.root, output_root=args.publish_root)
        if args.publish_root
        else build_ai_asset_index(root=args.root, output=args.output)
    )
    print(
        json.dumps(
            {
                "catalog_revision": document["catalog_revision"],
                "asset_count": len(document["assets"]),
                "providers": document["providers"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


def _atomic_write_json(output: Path, document: dict[str, Any]) -> None:
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = (
        json.dumps(
            document,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        + b"\n"
    )
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=output.parent,
            prefix=f".{output.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, output)
        _fsync_directory(output.parent)
    finally:
        if temp_path is not None and temp_path.exists():
            temp_path.unlink(missing_ok=True)


def _fsync_directory(directory: Path) -> None:
    """Persist the replace metadata where the host filesystem permits it."""

    try:
        descriptor = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


if __name__ == "__main__":
    raise SystemExit(main())

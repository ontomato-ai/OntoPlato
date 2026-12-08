"""把所有 Prompt 资产的 content_digest 前向合并为当前文件内容的摘要。

多会话协作场景：内容文件被其他会话更新后 manifest 摘要过期会阻塞整个资产
索引发布。本脚本只改 manifest 摘要字段，绝不动内容文件本身。

既可作为 CLI 运行（``python scripts/sync_prompt_asset_digests.py [root] [--dry-run]``），
也可被 ``bootstrap_deployment`` 等发布链路 import 复用同一事实源。
"""
import hashlib
import re
import sys
from pathlib import Path

DEFAULT_ROOT = Path("/app/prompt_assets")


def canonical_text_digest(content: bytes) -> str:
    """与 services.ai_runtime.asset_manifest.canonical_text_digest 同口径：
    UTF-8（去 BOM）+ 换行归一化后 sha256。"""
    text = content.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sync_prompt_asset_digests(root: Path, *, dry_run: bool = False) -> int:
    """向前合并 root 下所有 manifest.yaml 的过期 content_digest，返回更新条数。"""
    root = Path(root)
    updated = 0
    for manifest_path in sorted(root.rglob("manifest.yaml")):
        text = manifest_path.read_text(encoding="utf-8")
        changed = False
        for match in re.finditer(r"(?ms)^(-\s+prompt_key:.*?)(?=^-\s+prompt_key:|\Z)", text):
            block = match.group(1)
            path_match = re.search(r"^\s+path:\s*(.+)$", block, re.M)
            digest_match = re.search(r"^\s+content_digest:\s*sha256:([a-f0-9]+)\s*$", block, re.M)
            if not path_match or not digest_match:
                continue
            relative = path_match.group(1).strip().strip("'\"")
            content_file = manifest_path.parent / relative
            if not content_file.exists():
                print(f"[skip] {manifest_path.relative_to(root)}: {relative} missing")
                continue
            actual = canonical_text_digest(content_file.read_bytes())
            if actual == digest_match.group(1):
                continue
            block_new = block.replace(
                f"sha256:{digest_match.group(1)}",
                f"sha256:{actual}",
                1,
            )
            text = text.replace(block, block_new, 1)
            changed = True
            updated += 1
            print(
                f"[digest] {manifest_path.relative_to(root)}: {relative} "
                f"{digest_match.group(1)[:12]} -> {actual[:12]}"
            )
        if changed and not dry_run:
            manifest_path.write_text(text, encoding="utf-8")
    print(f"[done] updated digests: {updated}" + (" (dry-run)" if dry_run else ""))
    return updated


def main() -> None:
    dry_run = "--dry-run" in sys.argv
    positional = [arg for arg in sys.argv[1:] if arg != "--dry-run"]
    root = Path(positional[0]) if positional else DEFAULT_ROOT
    sync_prompt_asset_digests(root, dry_run=dry_run)


if __name__ == "__main__":
    main()

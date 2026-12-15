#!/usr/bin/env python3
"""生成一次发布的清单：镜像 tag/digest、界面产物校验和、迁移脚本、提交号。

现场交付最容易出问题的不是功能，而是"这个包里到底是哪一版"：镜像 tag 被覆盖、
界面产物没有校验和、迁移脚本漏跑。这份清单把这些固定下来，随发布包一起交付。

用法：
  python3 scripts/fusion/release_manifest.py \
    --image ontoplato/data-gov-api:repo-20261209e \
    --image ontoplato/fusion-sync-engine:repo-20261208 \
    --ui-dist /data/ontoplato-fusion-test/ui-r118/ui/dist \
    --migrations services/data-gov-api/backend/migrations \
    --out release-manifest.json

输出 JSON，同时在标准输出打印一份人读摘要。docker 不可用时降级为只记录 tag。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def run(cmd: list[str]) -> str:
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout if result.returncode == 0 else ""


def image_digest(image: str) -> dict:
    out = run(["docker", "image", "inspect", image, "--format", "{{json .RepoDigests}}"])
    digests = []
    try:
        digests = json.loads(out) or []
    except json.JSONDecodeError:
        pass
    image_id = run(["docker", "image", "inspect", image, "--format", "{{.Id}}"]).strip()
    return {"image": image, "id": image_id or None, "digests": digests or None}


def dir_fingerprint(path: Path) -> dict | None:
    if not path.exists():
        return None
    digest = hashlib.sha256()
    files = 0
    for item in sorted(path.rglob("*")):
        if item.is_file():
            files += 1
            digest.update(str(item.relative_to(path)).encode())
            digest.update(item.read_bytes())
    return {"path": str(path), "files": files, "sha256": digest.hexdigest()}


def migrations(paths: list[Path], suffixes=(".sql", ".py")) -> list[dict]:
    found = []
    for root in paths:
        if not root.exists():
            continue
        for item in sorted(p for suffix in suffixes for p in root.rglob(f"*{suffix}")):
            found.append({
                "file": str(item.relative_to(Path.cwd())) if item.is_relative_to(Path.cwd()) else str(item),
                "sha256": hashlib.sha256(item.read_bytes()).hexdigest()[:16],
            })
    return found


def git(repo: Path, *args: str) -> str:
    return run(["git", "-C", str(repo), *args]).strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", action="append", default=[], help="参与发布的镜像（可重复）")
    parser.add_argument("--ui-dist", help="界面构建产物目录")
    parser.add_argument("--migrations", action="append", default=[], help="迁移目录（可重复）")
    parser.add_argument("--out", default="release-manifest.json")
    parser.add_argument("--version", help="发布版本号；默认取 git describe")
    parser.add_argument("--repo", default=".", help="仓库根目录（取版本与提交号）")
    args = parser.parse_args()

    repo = Path(args.repo).resolve()
    version = args.version or git(repo, "describe", "--tags", "--always", "--dirty") or "unknown"
    manifest = {
        "version": version,
        "commit": git(repo, "rev-parse", "HEAD") or None,
        "branch": git(repo, "rev-parse", "--abbrev-ref", "HEAD") or None,
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "images": [image_digest(image) for image in args.image],
        "ui": dir_fingerprint(Path(args.ui_dist)) if args.ui_dist else None,
        "migrations": migrations([Path(path) for path in args.migrations]),
    }
    Path(args.out).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"发布版本：{version}")
    print(f"提交：{manifest['commit'] or '未知'}（{manifest['branch'] or '未知分支'}）")
    print("镜像：")
    for item in manifest["images"]:
        digest = (item["digests"] or ["<无 digest，本地镜像>"] )[0]
        print(f"  - {item['image']}\n    {digest}")
    if manifest["ui"]:
        print(f"界面产物：{manifest['ui']['files']} 个文件，sha256={manifest['ui']['sha256'][:16]}…")
    print(f"迁移脚本：{len(manifest['migrations'])} 个")
    print(f"清单已写入：{args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

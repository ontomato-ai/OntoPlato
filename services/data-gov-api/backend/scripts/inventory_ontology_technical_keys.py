"""只读盘点存量本体技术键违反 L0 身份契约的情况。

用法（backend 目录下运行）:

    python scripts/inventory_ontology_technical_keys.py
    python scripts/inventory_ontology_technical_keys.py --project-id 244
    python scripts/inventory_ontology_technical_keys.py --ontology-id 211

输出 JSON 报告（数量 + 每类最多 100 条样本），不修改任何数据。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.database import AsyncSessionLocal  # noqa: E402
from services.ontology_technical_identity import (  # noqa: E402
    list_technical_key_violations,
)


async def run(project_id: int | None, ontology_id: int | None) -> int:
    async with AsyncSessionLocal() as session:
        report = await list_technical_key_violations(
            session,
            project_id=project_id,
            ontology_id=ontology_id,
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    total = sum(report["counts"].values())
    return 1 if total else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="盘点本体技术键违反 L0 契约的存量行")
    parser.add_argument("--project-id", type=int, default=None, help="限定项目")
    parser.add_argument("--ontology-id", type=int, default=None, help="限定本体模型")
    args = parser.parse_args(argv)
    try:
        return asyncio.run(run(args.project_id, args.ontology_id))
    except Exception as exc:
        print(f"inventory failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

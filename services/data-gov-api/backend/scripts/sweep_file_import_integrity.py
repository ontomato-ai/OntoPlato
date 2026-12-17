"""历史缺陷源「导入完整性」体检（**默认干跑，不写任何数据**）。

背景：2026-10-15 修复的"文件源把空值判成必填违规 → 问题行自动排除"缺陷，只对新导入生效；
修复前导入的源仍然可能**少行**（真机 ds 494：20 万行只落 66,666 行），而平台对外显示"成功"。
本脚本把每个文件型数据源的"来源行数 ↔ 归一化行数 ↔ 活跃落库行数"三方对账打出来，
交给用户点单决定修哪些——**不自动批量改历史数据**（修复要靠"用同一份归一化文件
`mode=replace` 重新导入"，那是写操作，必须逐源确认）。

用法（推荐先进后端容器，也可在宿主机带 DB 环境跑）：
    docker cp backend/scripts/sweep_file_import_integrity.py datagov-v313-local-backend-1:/tmp/sweep_fih.py
    docker exec datagov-v313-local-backend-1 python /tmp/sweep_fih.py                     # 全库干跑
    docker exec datagov-v313-local-backend-1 python /tmp/sweep_fih.py --only-problems     # 只看有问题的
    docker exec datagov-v313-local-backend-1 python /tmp/sweep_fih.py --project-id 466 --json-out /tmp/fih.json

参数：`--project-id` / `--datasource-id` 限定范围；`--only-problems` 只列不一致/缺依据/有 issue 的；
`--limit` 限制数据源条数（默认 200）；`--json-out PATH` 输出完整 JSON 供跟进。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import DataSource
from services.datasource_types import FILE_SOURCE_TYPES
from services.file_import_health import build_project_import_health


def _verdict(health: dict) -> str:
    """判定口径（2026-10-15 真机反馈后重写）。

    以前把 `persisted >= source` 也判「丢行」并用 `abs(delta)` 汇总，头条数字比真实少行**大 431 倍**
    （334112 vs 775：其中 ds 494 的 +133334 是补齐前的旧准入排除计数、ds 497 的 +200000 只是缺依据）。
    现在按 `row_consistency_status` 分级，**只有 `shortfall` 才算丢行**。
    """
    status = str(health.get("row_consistency_status") or "")
    if status == "shortfall":
        return "❌ 丢行"
    if status == "stale_exclusion_record":
        return "🟡 记录过期"
    if status == "surplus":
        return "🟡 多出"
    if status == "unknown":
        return "⚠️ 缺依据"
    if health.get("issues"):
        return "🟡 一致但有缺口"
    return "✅ 一致"


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-id", type=int, default=0)
    parser.add_argument("--datasource-id", type=int, default=0)
    parser.add_argument("--only-problems", action="store_true")
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument("--json-out", default="")
    args = parser.parse_args()

    async with AsyncSessionLocal() as db:
        statement = select(DataSource).order_by(DataSource.id)
        if args.datasource_id:
            statement = statement.where(DataSource.id == int(args.datasource_id))
        elif args.project_id:
            statement = statement.where(DataSource.project_id == int(args.project_id))
        sources = [
            item
            for item in (await db.execute(statement)).scalars().all()
            if str(item.type or "").lower() in FILE_SOURCE_TYPES
        ][: max(1, int(args.limit))]
        by_project: dict[int, list[int]] = {}
        for source in sources:
            by_project.setdefault(int(source.project_id), []).append(int(source.id))

        health_by_id: dict[int, dict] = {}
        for project_id, ids in by_project.items():
            health_by_id.update(
                await build_project_import_health(
                    db, project_id=project_id, datasource_ids=ids
                )
            )

    rows: list[dict] = []
    for source in sources:
        health = health_by_id.get(int(source.id))
        if not health:
            continue
        health["project_id"] = int(source.project_id)
        health["verdict"] = _verdict(health)
        rows.append(health)

    problems = [row for row in rows if row["verdict"] != "✅ 一致"]
    shown = problems if args.only_problems else rows

    print(f"[导入完整性体检] 文件型源 {len(rows)} 个；有问题 {len(problems)} 个"
          f"（❌丢行 {sum(1 for r in rows if r['verdict'] == '❌ 丢行')} / "
          f"🟡记录过期 {sum(1 for r in rows if r['verdict'] == '🟡 记录过期')} / "
          f"🟡多出 {sum(1 for r in rows if r['verdict'] == '🟡 多出')} / "
          f"⚠️缺依据 {sum(1 for r in rows if r['verdict'] == '⚠️ 缺依据')} / "
          f"🟡一致但有缺口 {sum(1 for r in rows if r['verdict'] == '🟡 一致但有缺口')}）")
    print()
    header = f"{'ds':>6} {'项目':>6} {'判定':<16} {'来源':>8} {'归一化':>8} {'落库':>8} {'排除':>8} {'差值':>8} {'无中文名表':>6} {'无键表':>5}  名称"
    print(header)
    for row in sorted(shown, key=lambda item: (item["verdict"] != "❌ 丢行", item["datasource_id"])):
        print(
            f"{row['datasource_id']:>6} {row['project_id']:>6} {row['verdict']:<16} "
            f"{(row['source_rows'] if row['source_rows'] is not None else '-'):>8} "
            f"{(row['normalized_rows'] if row['normalized_rows'] is not None else '-'):>8} "
            f"{row['persisted_rows']:>8} {row['excluded_rows']:>8} "
            f"{(row['row_delta'] if row['row_delta'] is not None else '-'):>8} "
            f"{row['tables_without_chinese_name_count']:>6} {row['tables_without_identity_count']:>5}  "
            f"{row['datasource_name'][:28]}"
        )
        for issue in row["issues"][:3]:
            print(f"{'':>6}   └ {issue['message'][:150]}")

    missing = sum(int(row.get("rows_missing") or 0) for row in rows)
    surplus = sum(
        int(row["row_delta"] or 0)
        for row in rows
        if row["verdict"] == "🟡 多出"
    )
    stale = sum(1 for row in rows if row["verdict"] == "🟡 记录过期")
    print()
    print(f"[汇总] **真实少行 {missing} 行**（跨 {sum(1 for r in rows if r['verdict'] == '❌ 丢行')} 个数据源）"
          f"；另有 🟡多出合计 +{surplus} 行（不算丢行）、🟡记录过期 {stale} 个、"
          f"⚠️缺依据 {sum(1 for r in rows if r['verdict'] == '⚠️ 缺依据')} 个")
    print("[提示] 修复分两种：① 真实少行/多出 → 用同一份归一化文件对目标源 `mode=replace` 重导（写操作，逐源确认）；"
          "② 记录过期 → 同样重导一次把记录刷新成事实。不要直接改库、不要重跑物化（它会因'声明行数=落库行数'短路）。")

    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps({"total": len(rows), "problems": len(problems), "rows": rows},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"[体检] 完整结果已写 {args.json_out}")


asyncio.run(main())

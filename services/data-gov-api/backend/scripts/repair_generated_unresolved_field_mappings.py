"""清理旧批量编译器生成的“假 unresolved”字段映射（可回滚）。

背景（2026-10-20，项目 590）：
旧 `batch_compile_field_mappings` 把 `semantic_review`（源字段没有匹配属性）也写成
`unresolved`，导致一次批量编译把几千个“还没建模”的字段标成“依据不足”。
这些行不是 AI 的真实处置，继续留在库里会让批量编译器把它们当 `already_handled` 跳过，
覆盖率也显示 100% 处置率，掩盖真实建模缺口。

本脚本只清理**可精确识别的生成型行**：
- status=unresolved
- mapping_type=field_unresolved
- attribute_id 为空
- target.attribute_name 为空
- audit.updated_by=harness_agent
- reasoning 为旧编译器的“缺少已确认的字段类型依据或样本为空，无法判定去向。”
并且先把命中的整行备份到 `ontology_field_mappings_unresolved_backup_20261020`。

用法（backend 目录下，或容器内 cwd=/app）：

    python scripts/repair_generated_unresolved_field_mappings.py --project-id 590
    python scripts/repair_generated_unresolved_field_mappings.py --project-id 590 --apply
    python scripts/repair_generated_unresolved_field_mappings.py --apply   # 全部项目

默认 dry-run，只打印数量；`--apply` 才删除。删除后字段回到 unhandled，
完成校验会重新暴露真实覆盖缺口，AI 再按业务判断建模/忽略。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.database import AsyncSessionLocal  # noqa: E402

BACKUP_TABLE = "ontology_field_mappings_unresolved_backup_20261020"

MATCH_SQL = """
status = 'unresolved'
AND mapping_type = 'field_unresolved'
AND attribute_id IS NULL
AND COALESCE(raw_payload->'target'->>'attribute_name', '') = ''
AND COALESCE(raw_payload->'audit'->>'updated_by', '') = 'harness_agent'
AND COALESCE(raw_payload->'semantic_mapping'->>'reasoning_summary', '')
    LIKE '%缺少已确认的字段类型依据或样本为空%'
"""


async def main() -> int:
    parser = argparse.ArgumentParser(description="清理旧批量编译器生成的假 unresolved")
    parser.add_argument("--project-id", type=int, default=0, help="只处理指定项目；0 表示全部项目")
    parser.add_argument("--apply", action="store_true", help="实际删除；缺省只 dry-run")
    args = parser.parse_args()

    project_filter = "AND project_id = :project_id" if args.project_id else ""
    params = {"project_id": args.project_id} if args.project_id else {}

    async with AsyncSessionLocal() as db:
        async with db.begin():
            await db.execute(text(
                f"CREATE TABLE IF NOT EXISTS {BACKUP_TABLE} "
                "AS SELECT * FROM ontology_field_mappings WHERE false"
            ))
            await db.execute(
                text(
                    "CREATE TEMP TABLE _repair_generated_unresolved_ids ON COMMIT DROP AS "
                    f"SELECT id FROM ontology_field_mappings WHERE {MATCH_SQL} {project_filter}"
                ),
                params,
            )
            total = int(
                await db.scalar(text("SELECT count(*) FROM _repair_generated_unresolved_ids"))
                or 0
            )
            by_project = (
                await db.execute(text(
                    "SELECT m.project_id, count(*) AS count "
                    "FROM _repair_generated_unresolved_ids i "
                    "JOIN ontology_field_mappings m ON m.id = i.id "
                    "GROUP BY m.project_id ORDER BY count DESC"
                ))
            ).all()
            summary = {
                "project_id": args.project_id or "all",
                "matched": total,
                "by_project": [
                    {"project_id": int(row[0]), "count": int(row[1])}
                    for row in by_project
                ],
                "backup_table": BACKUP_TABLE,
                "applied": bool(args.apply),
            }
            if not args.apply:
                summary["message"] = "dry-run：未删除；加 --apply 执行"
                print(json.dumps(summary, ensure_ascii=False, indent=2))
                return 0
            if total:
                await db.execute(text(
                    f"INSERT INTO {BACKUP_TABLE} "
                    "SELECT * FROM ontology_field_mappings "
                    "WHERE id IN (SELECT id FROM _repair_generated_unresolved_ids)"
                ))
                await db.execute(text(
                    "DELETE FROM ontology_field_mappings "
                    "WHERE id IN (SELECT id FROM _repair_generated_unresolved_ids)"
                ))
            summary["deleted"] = total
            summary["message"] = "已备份并删除生成型 unresolved；字段回到 unhandled"
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

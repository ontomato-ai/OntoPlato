"""逐源修复「文件源导入少行」（默认**干跑**，必须显式 --apply 才写数据）。

配套 `sweep_file_import_integrity.py`：那个负责体检分级，这个负责**按源修复并复核**。

修复口径（2026-10-15 拍板，唯一正确姿势）：
- 用**同一份来源文件**对该源 `mode=replace` 重导（导入归一化工作簿 → 托管路径）；
- **不要**直接改库补行；**不要**重跑行物化（它按"声明行数=落库行数"短路，实测补不回来）。

用法（在后端容器内跑最省事，路径即容器内路径）：
    docker cp backend/scripts/repair_file_import_shortfall.py datagov-v313-local-backend-1:/tmp/repair.py
    docker exec datagov-v313-local-backend-1 python /tmp/repair.py --datasource-id 442          # 干跑
    docker exec datagov-v313-local-backend-1 python /tmp/repair.py --datasource-id 442 --apply  # 真修
    docker exec datagov-v313-local-backend-1 python /tmp/repair.py --all-shortfall             # 全库真实少行源，干跑

参数：`--datasource-id` / `--all-shortfall`（互斥，二选一）；`--apply`（默认 False = 干跑）；
`--source-file PATH`（显式指定来源文件，覆盖自动定位）；`--declaration JSON`（显式表头声明，
不传则用数据源 config 里的 `template_layout`）；`--json-out PATH`。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.config import settings
from app.database import AsyncSessionLocal
from app.models import DataSource, DatasourceRow, TableSchema
from services.file_import_health import build_project_import_health


def _storage_root() -> Path:
    return Path(str(settings.FILE_STORAGE_PATH or "./storage")).resolve()


def _candidate_paths(datasource: DataSource) -> list[Path]:
    """按"最可信 → 最宽松"的顺序给出候选来源文件路径。"""
    config = dict(datasource.config or {})
    root = _storage_root()
    project_id = int(datasource.project_id or 0)
    candidates: list[Path] = []

    def add(value: Any) -> None:
        text = str(value or "").strip()
        if not text:
            return
        path = Path(text)
        if path.is_absolute():
            candidates.append(path)
        else:
            candidates.append(root / text)
            candidates.append(root / str(project_id) / text)

    for key in ("file_path", "object_key", "file", "original_filename", "file_name"):
        add(config.get(key))
    # 兜底：项目存储树里按文件名找（懒惰迭代，命中即停）
    for key in ("original_filename", "file_name"):
        name = str(config.get(key) or "").strip()
        if not name:
            continue
        base = root / str(project_id)
        if not base.is_dir():
            continue
        try:
            for found in base.rglob(Path(name).name):
                if found.is_file():
                    candidates.append(found)
                    break
        except OSError:
            continue
    seen: set[str] = set()
    unique: list[Path] = []
    for path in candidates:
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def _resolve_source_file(datasource: DataSource, explicit: str) -> tuple[Path | None, list[str]]:
    if explicit:
        path = Path(explicit)
        return (path if path.is_file() else None), [str(path)]
    tried: list[str] = []
    for candidate in _candidate_paths(datasource):
        tried.append(str(candidate))
        if candidate.is_file():
            return candidate, tried
    return None, tried


async def _health_for(db, datasource: DataSource) -> dict[str, Any]:
    health_map = await build_project_import_health(
        db, project_id=int(datasource.project_id), datasource_ids=[int(datasource.id)]
    )
    return health_map.get(int(datasource.id)) or {}


async def _purge_orphan_rows(db, datasource: DataSource) -> int:
    """把 `table_name` 不在该源 `table_schemas` 里的活动行软删（清"表名漂移"事故留下的孤儿行）。

    ⚠️ 必须在**导入之前**调用：托管导入收尾会跑 `reconcile_persisted_file_row_state`，
    而它把"落库行里出现了 schema 里没有的表名"判为 `unexpected_tables` → `complete=False`
    → **报告与处理态整块不写**（真机 ds 485：孤儿行在后清，结果 report 仍为 NULL、health=unknown）。
    """
    from app.time_utils import utc_now

    valid_names = {
        str(name)
        for name in (
            await db.execute(
                select(TableSchema.table_name).where(
                    TableSchema.data_source_id == int(datasource.id)
                )
            )
        ).scalars().all()
        if name
    }
    conditions = [
        DatasourceRow.datasource_id == int(datasource.id),
        DatasourceRow.row_state != "deleted",
    ]
    if valid_names:
        conditions.append(DatasourceRow.table_name.notin_(valid_names))
    orphan_rows = (await db.execute(select(DatasourceRow).where(*conditions))).scalars().all()
    now = utc_now()
    for row in orphan_rows:
        row.row_state = "deleted"
        row.deleted_at = now
        row.row_version = int(row.row_version or 1) + 1
    await db.flush()
    return len(orphan_rows)


async def _repair_one(
    db,
    datasource: DataSource,
    *,
    apply: bool,
    explicit_file: str,
    declaration_raw: str,
    explicit_table: str,
    purge_orphans: bool = False,
) -> dict[str, Any]:
    before = await _health_for(db, datasource)
    report: dict[str, Any] = {
        "datasource_id": int(datasource.id),
        "project_id": int(datasource.project_id),
        "name": str(datasource.name or ""),
        "before": {
            "row_consistency_status": before.get("row_consistency_status"),
            "source_rows": before.get("source_rows"),
            "persisted_rows": before.get("persisted_rows"),
            "rows_missing": before.get("rows_missing"),
        },
    }
    source_file, tried = _resolve_source_file(datasource, explicit_file)
    report["source_file_tried"] = tried[:6]
    if source_file is None:
        report["action"] = "skipped"
        report["reason"] = "来源文件不可得：请用 --source-file 显式指定，或让用户重新提供源文件（不要编造数据）"
        return report
    report["source_file"] = str(source_file)

    declaration = None
    if declaration_raw:
        declaration = json.loads(declaration_raw)
    else:
        layout = dict(datasource.config or {}).get("template_layout")
        declaration = dict(layout) if isinstance(layout, dict) else None
    report["declaration"] = declaration
    if explicit_table:
        report["table_name"] = explicit_table
    # 默认把"已有表的表名"作为显式表名传下去，避免 CSV 重导改表名、把旧行留成孤儿
    existing_tables = list((await db.execute(
        select(TableSchema.table_name).where(TableSchema.data_source_id == int(datasource.id))
    )).scalars().all())
    if not explicit_table and len(existing_tables) == 1:
        explicit_table = str(existing_tables[0])
        report["table_name"] = explicit_table
    if not apply:
        report["action"] = "dry_run"
        report["note"] = "干跑：加 --apply 才会真正重导（mode=replace 会软删现有活动行再写入）"
        return report

    from services.file_import_admission_service import FileImportAdmissionService
    from services.managed_workbook_import import import_template_workbook_into_managed_source

    # 先作废上一轮的导入决策与处理态（与 `import_normalized_workbook` / 托管导入同口径）：
    # 否则上一轮的 `row_import_interrupted` 会让 `reconcile_persisted_file_row_state` 判
    # `recovery_blocked=True`，收尾的"重写 file_import_report"整块被跳过。
    await FileImportAdmissionService(db).prepare_reimport(datasource)

    # 孤儿行必须**先清**（见 `_purge_orphan_rows` 注释：否则 reconcile 判 unexpected_tables，
    # 报告与处理态都不会回写）。
    orphan_cleaned = 0
    if purge_orphans:
        orphan_cleaned = await _purge_orphan_rows(db, datasource)
        await db.commit()

    summary = await import_template_workbook_into_managed_source(
        db,
        project_id=int(datasource.project_id),
        datasource=datasource,
        file_path=str(source_file),
        declaration=declaration,
        mode="replace",
        # 保留既有表身份：CSV 连接器会按 `config["name"]`/文件名重新取表名，
        # 不显式指定就会改成新名字、把旧表行留成孤儿（2026-10-15 真机 ds 442 的教训）。
        table_name=(explicit_table or None),
    )
    await db.commit()
    # 导入后再扫一次（导入本身若又产生了孤儿，这里兜底清掉）
    if purge_orphans:
        orphan_cleaned += await _purge_orphan_rows(db, datasource)
        await db.commit()
    after = await _health_for(db, datasource)
    report["action"] = "applied"
    if purge_orphans:
        report["orphan_rows_soft_deleted"] = orphan_cleaned
    report["summary"] = {
        "tables_created": summary.get("tables_created"),
        "tables_updated": summary.get("tables_updated"),
        "rows_written": summary.get("rows_written"),
    }
    report["after"] = {
        "row_consistency_status": after.get("row_consistency_status"),
        "source_rows": after.get("source_rows"),
        "persisted_rows": after.get("persisted_rows"),
        "rows_missing": after.get("rows_missing"),
        "excluded_rows": after.get("excluded_rows"),
    }
    report["verified"] = after.get("row_consistency_status") == "consistent" and not after.get("rows_missing")
    return report


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--datasource-id", type=int, default=0)
    parser.add_argument("--all-shortfall", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--source-file", default="")
    parser.add_argument("--declaration", default="")
    parser.add_argument("--table-name", default="", help="显式指定目标表名（默认沿用该源已有表名，避免 CSV 重导改表名留孤儿行）")
    parser.add_argument("--purge-orphan-rows", action="store_true", help="导入后把 table_name 不在 table_schemas 里的活动行软删（清表名漂移事故留下的孤儿行）")
    parser.add_argument("--json-out", default="")
    args = parser.parse_args()

    async with AsyncSessionLocal() as db:
        if args.datasource_id:
            sources = list(
                (await db.execute(select(DataSource).where(DataSource.id == int(args.datasource_id)))).scalars().all()
            )
        elif args.all_shortfall:
            sources = list((await db.execute(select(DataSource).order_by(DataSource.id))).scalars().all())
            keep = []
            for source in sources:
                health = await _health_for(db, source)
                if health.get("row_consistency_status") == "shortfall":
                    keep.append(source)
            sources = keep
        else:
            parser.error("需要 --datasource-id 或 --all-shortfall")
            return

        if not sources:
            print("[repair] 没有匹配的文件源（--all-shortfall 只挑判定为 shortfall 的源）")
            return

        results = []
        for source in sources:
            if str(source.type or "").lower() not in {"excel", "csv", "json", "parquet", "tsv", "sql"}:
                continue
            result = await _repair_one(
                db,
                source,
                apply=bool(args.apply),
                explicit_file=args.source_file,
                declaration_raw=args.declaration,
                explicit_table=str(args.table_name or ""),
                purge_orphans=bool(args.purge_orphan_rows),
            )
            results.append(result)
            print(json.dumps(result, ensure_ascii=False, default=str))

        fixed = [item for item in results if item.get("verified")]
        print(
            f"\n[repair] 处理 {len(results)} 个源；判定修复成功 {len(fixed)} 个"
            f"（{'已写入' if args.apply else '干跑未写入'}）"
        )
        if args.json_out:
            Path(args.json_out).write_text(
                json.dumps({"apply": bool(args.apply), "results": results}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            print(f"[repair] 结果已写 {args.json_out}")


asyncio.run(main())

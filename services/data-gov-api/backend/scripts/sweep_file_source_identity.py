"""存量文件源的「身份定稿巡检」：给还没有业务键的表按全量唯一性 + 身份命名门槛定稿候选。

为什么需要它
------------
身份定稿目前只在**导入收尾**跑（`datasource_row_materialization` / `managed_workbook_import`），
所以 2026-10-15 之前导入的源从没跑过——真机上一个 10 表 / 9.4 万行的源 `primary_key` 全空
（含 18,448 行的「纳税人」表）。本脚本把同一套判据补跑一遍，不引入第二套逻辑。

判据（与运行期完全一致，见 `services/source_identity_readiness.py`）
-----------------------------------------------------------------
- 只对"全量非空 + 全量唯一"的候选生效；
- 候选列名必须"像身份"：技术名命中 `IDENTITY_NAME_PATTERN`/裸词，**或**中文名/说明含
  「代码/编号/识别号/唯一标识/主键」这类关键词（拼音技术名 `nsrsbh` 也能认出来）；
- 已被字段映射引用（已进入建模）的表**只报告不自动改**；
- 平台内部列（`__datagov*`）永不作为身份。

用法（后端容器内；**默认干跑，不加 --apply 不写库**）
--------------------------------------------------
    docker cp backend/scripts/sweep_file_source_identity.py \
        datagov-v313-local-backend-1:/tmp/sweep_identity.py
    docker exec datagov-v313-local-backend-1 python /tmp/sweep_identity.py --project-id 117
    docker exec datagov-v313-local-backend-1 python /tmp/sweep_identity.py --datasource-id 177 --apply

参数
----
- `--project-id` / `--datasource-id`：限定范围（都不给=全部文件源）；
- `--limit N`：最多处理 N 个数据源（默认 20，避免一次扫全库）；
- `--max-table-rows N`：跳过行数超过 N 的表（默认 200000；`--include-large` 取消限制）；
- `--apply`：真正写入（会写 `AuditLog(action=identity_adjudication)`）。
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import DataSource, TableSchema
from services.source_identity_readiness import (
    auto_confirm_identity_candidates,
    build_identity_readiness,
)

FILE_TYPES = {"excel", "csv", "json", "parquet", "tsv", "sql"}


async def _sweep_one(db, datasource: DataSource, *, apply: bool, max_table_rows: int) -> dict:
    tables = (
        await db.execute(
            select(TableSchema)
            .where(TableSchema.data_source_id == datasource.id)
            .order_by(TableSchema.id)
        )
    ).scalars().all()
    pending = [table for table in tables if not list(table.primary_key or [])]
    result = {
        "datasource_id": datasource.id,
        "name": datasource.name,
        "type": datasource.type,
        "tables_total": len(tables),
        "tables_without_key": len(pending),
        "skipped_large": [],
        "confirmed": [],
        "needs_review": [],
        "no_candidate": [],
        "errors": [],
    }
    scoped = []
    for table in pending:
        row_count = int(table.row_count or 0)
        if max_table_rows and row_count > max_table_rows:
            result["skipped_large"].append((table.table_name, row_count))
            continue
        scoped.append(table)
    if not scoped:
        return result

    readiness = await build_identity_readiness(
        db, project_id=int(datasource.project_id), datasource_id=int(datasource.id), scan=True
    )
    for table in scoped:
        try:
            outcome = await auto_confirm_identity_candidates(
                db, datasource=datasource, schema=table, readiness=readiness
            )
        except Exception as exc:  # noqa: BLE001 —— 单表失败不影响整轮巡检
            result["errors"].append((table.table_name, str(exc)[:120]))
            continue
        status = str(outcome.get("status") or "")
        if status == "confirmed":
            result["confirmed"].append((table.table_name, list(outcome.get("primary_key") or [])))
            await db.flush()
        elif status == "needs_review":
            result["needs_review"].append((table.table_name, str(outcome.get("reason") or "")))
        elif status == "no_candidate":
            result["no_candidate"].append((table.table_name, str(outcome.get("conclusion") or "")))
        else:
            result["needs_review"].append((table.table_name, status or "unknown"))
    if apply:
        await db.commit()
    return result


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-id", type=int, default=0)
    parser.add_argument("--datasource-id", type=int, default=0)
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--max-table-rows", type=int, default=200000)
    parser.add_argument("--include-large", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--json-out", default="", help="把完整巡检结果写成 JSON（供跟进用）")
    args = parser.parse_args()

    async with AsyncSessionLocal() as db:
        statement = select(DataSource).order_by(DataSource.id)
        if args.datasource_id:
            statement = statement.where(DataSource.id == int(args.datasource_id))
        elif args.project_id:
            statement = statement.where(DataSource.project_id == int(args.project_id))
        candidates = [
            (item.id, item.name, str(item.type or ""))
            for item in (await db.execute(statement)).scalars().all()
            if str(item.type or "").lower() in FILE_TYPES
        ][: max(1, int(args.limit))]

    print(f"[sweep] 文件源 {len(candidates)} 个；模式={'APPLY' if args.apply else 'DRY-RUN'}"
          f"；单表行数上限={0 if args.include_large else args.max_table_rows}")
    totals = {"confirmed": 0, "needs_review": 0, "no_candidate": 0}
    report: list[dict] = []
    for datasource_id, name, datasource_type in candidates:
        # 每个数据源单独开会话：干跑时"不提交即等于回滚"，不会把上一个源的过期对象带到下一个
        async with AsyncSessionLocal() as db:
            datasource = await db.get(DataSource, int(datasource_id))
            if datasource is None:
                continue
            result = await _sweep_one(
                db,
                datasource,
                apply=bool(args.apply),
                max_table_rows=0 if args.include_large else int(args.max_table_rows),
            )
        result["name"] = result.get("name") or name
        result["type"] = result.get("type") or datasource_type
        report.append(result)
        totals["confirmed"] += len(result["confirmed"])
        totals["needs_review"] += len(result["needs_review"])
        totals["no_candidate"] += len(result["no_candidate"])
        print(
            f"\nds {result['datasource_id']} {result['name']} ({result['type']})"
            f" 表 {result['tables_total']} / 无键 {result['tables_without_key']}"
        )
        if result["confirmed"]:
            print(f"  ✅ 定稿 {len(result['confirmed'])}: {result['confirmed']}")
        if result["needs_review"]:
            print(f"  ⚠️ 需人工/模型确认 {len(result['needs_review'])}: {result['needs_review'][:6]}"
                  f"{' …' if len(result['needs_review']) > 6 else ''}")
        if result["no_candidate"]:
            print(f"  ⚪ 无候选 {len(result['no_candidate'])}: {result['no_candidate'][:6]}"
                  f"{' …' if len(result['no_candidate']) > 6 else ''}")
        if result["skipped_large"]:
            print(f"  ⏭ 跳过超大表 {len(result['skipped_large'])}: {result['skipped_large'][:4]}")
        if result["errors"]:
            print(f"  ❌ 失败 {len(result['errors'])}: {result['errors'][:3]}")
    print(f"\n[sweep] 合计：定稿 {totals['confirmed']} / 待确认 {totals['needs_review']}"
          f" / 无候选 {totals['no_candidate']}"
          f"{'（已写库）' if args.apply else '（干跑，未写库；加 --apply 生效）'}")
    if args.json_out:
        import json

        Path(args.json_out).write_text(
            json.dumps(
                {"mode": "apply" if args.apply else "dry_run", "totals": totals, "datasources": report},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"[sweep] 结果已写 {args.json_out}")


asyncio.run(main())

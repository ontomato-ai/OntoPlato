"""把用户已确认的业务键补齐到「表级主键 + 列级 business_key 标记」。

为什么需要
----------
业务键历史上存在三处：`data_sources.config.quality_identity_keys`（用户确认）、
`table_schemas.primary_key`（表级）、`columns[].primary_key`（列级 DDL 事实）。
2026-11-01 统一口径后，确认动作会同时写表级 `primary_key` 与列级 `business_key`，
但**之前已经确认过的表**只有 config（部分补过表级），列级标记是空的，
于是本体建模生成 `identity_rule`、质量评估判断"有无主键"仍然看不到业务键
（conv_6115f5f237e6 的 8 张表就是这样：表级有、列级全 0、identity_rule 全空）。

本脚本把 config 里已确认的业务键，按统一口径补写表级 + 列级。幂等、可 dry-run。

用法（backend 目录）::

    python scripts/backfill_business_key_columns.py            # dry-run，只报告
    python scripts/backfill_business_key_columns.py --apply
    python scripts/backfill_business_key_columns.py --apply --datasource-id 736

口径
----
- 只处理 config 里有 `quality_identity_keys` 的表；不推断、不猜新键；
- 字段已不存在（列被删/改名）时**不写入**，在报告里列 `dropped_fields`；
- 不改 `columns[].primary_key`（DDL 事实），只追加 `business_key` 标记。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))


async def _run(args: argparse.Namespace) -> int:
    from sqlalchemy import select

    from app.database import AsyncSessionLocal
    from app.models import DataSource, TableSchema
    from services.table_identity import (
        apply_table_identity,
        confirmed_identity_keys,
        resolve_table_identity,
    )

    report: list[dict] = []
    async with AsyncSessionLocal() as db:
        ds_stmt = select(DataSource)
        wanted = [int(item) for item in (args.datasource_id or []) if int(item or 0) > 0]
        if wanted:
            ds_stmt = ds_stmt.where(DataSource.id.in_(wanted))
        datasources = (await db.execute(ds_stmt.order_by(DataSource.id))).scalars().all()

        for datasource in datasources:
            confirmed = confirmed_identity_keys(
                datasource.config if isinstance(datasource.config, dict) else {}
            )
            if not confirmed:
                continue
            schemas = (
                await db.execute(
                    select(TableSchema).where(
                        TableSchema.data_source_id == int(datasource.id)
                    )
                )
            ).scalars().all()
            by_name = {str(getattr(schema, "table_name", "") or ""): schema for schema in schemas}
            for table_name, entry in confirmed.items():
                schema = by_name.get(table_name)
                base = {
                    "datasource_id": int(datasource.id),
                    "table_name": table_name,
                    "configured_fields": list(entry.get("fields") or []),
                }
                if schema is None:
                    report.append({**base, "status": "table_missing"})
                    continue
                before = resolve_table_identity(
                    schema,
                    config=datasource.config if isinstance(datasource.config, dict) else {},
                )
                if before["source"] == "user_confirmed" and not before["dropped_fields"]:
                    # 已经一致（含列级标记已写）时跳过，保持幂等
                    columns = {
                        str(column.get("name") or ""): column
                        for column in (schema.columns or [])
                        if isinstance(column, dict)
                    }
                    if all(
                        (columns.get(field) or {}).get("business_key") is True
                        for field in before["fields"]
                    ):
                        report.append({**base, "status": "already_synced"})
                        continue
                if not args.apply:
                    report.append(
                        {
                            **base,
                            "status": "would_apply",
                            "fields": before["fields"],
                            "dropped_fields": before["dropped_fields"],
                        }
                    )
                    continue
                applied = apply_table_identity(schema, entry.get("fields") or [])
                report.append(
                    {
                        **base,
                        "status": "applied" if applied["applied"] else "rejected",
                        "fields": applied["fields"],
                        "dropped_fields": applied["dropped_fields"],
                    }
                )
        if args.apply:
            await db.commit()

    summary: dict[str, int] = {}
    for item in report:
        summary[item["status"]] = summary.get(item["status"], 0) + 1
    print(
        json.dumps(
            {"mode": "apply" if args.apply else "dry_run", "summary": summary, "items": report},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="真正写入（默认只 dry-run）")
    parser.add_argument(
        "--datasource-id", type=int, action="append", default=[], help="只处理指定数据源，可重复"
    )
    return asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())

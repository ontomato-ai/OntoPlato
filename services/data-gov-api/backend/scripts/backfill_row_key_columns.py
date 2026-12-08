"""给已接入的文件/托管源补登「平台行键」合成列（P0-2，2026-10-10）。

为什么需要
----------
`datasource_rows.row_key` 是文件/托管源唯一稳定、可复现的行身份（有业务键时
`key:<sha256>`，否则 `physical:<表>:row:<文件物理行号>`）。平台把它登记成
`table_schemas.columns` 里的合成列（`__datagov_row_key`）后，无主键表的对象身份
才能写成 `{表.__datagov_row_key}`、才能通过样本唯一率校验、才能同步。

`services/data_access_schema_cache.persist_connector_table_schemas` 会在
**下一次结构刷新**时自动补列；但库里已有一批文件源是补列之前接入的（实测约 1200+
张无主键表），不补它们就永远写不出身份规则。本脚本做这件事，幂等、可 dry-run。

用法（backend 目录）::

    python scripts/backfill_row_key_columns.py --dry-run
    python scripts/backfill_row_key_columns.py

口径
----
- 只动 `LOCAL_STRUCTURED_SOURCE_TYPES`（文件 + staging）：在线关系型没有持久行身份，
  补了会诱导用户拿一个读不到的列去写身份规则。
- 只**追加**列，不改既有列、不动 `row_data`（真实行身份始终是 `DatasourceRow.row_key`，
  这里登记的是"可以引用它"的事实，不是复制数据）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.orm import selectinload  # noqa: E402

from app.database import AsyncSessionLocal  # noqa: E402
from app.models import DataSource, TableSchema  # noqa: E402
from services.datasource_types import LOCAL_STRUCTURED_SOURCE_TYPES  # noqa: E402
from services.synthetic_row_identity import (  # noqa: E402
    SYNTHETIC_ROW_KEY_FIELD,
    synthetic_field_name,
    with_row_key_column,
)


def _declares_row_key(columns) -> bool:
    if isinstance(columns, dict):
        columns = columns.get("columns") or columns.get("fields") or []
    for column in columns or []:
        if synthetic_field_name(column).strip() == SYNTHETIC_ROW_KEY_FIELD:
            return True
    return False


async def backfill(*, dry_run: bool) -> dict[str, int]:
    local_types = {str(item).strip().lower() for item in LOCAL_STRUCTURED_SOURCE_TYPES}
    stats = {"scanned": 0, "updated": 0, "skipped_declared": 0, "skipped_other_type": 0}
    async with AsyncSessionLocal() as db:
        result = await db.execute(
            select(TableSchema)
            .options(selectinload(TableSchema.data_source))
            .join(DataSource, DataSource.id == TableSchema.data_source_id)
        )
        for schema in result.scalars().all():
            stats["scanned"] += 1
            datasource = schema.data_source
            source_type = str(getattr(datasource, "type", "") or "").strip().lower()
            if source_type not in local_types:
                stats["skipped_other_type"] += 1
                continue
            if _declares_row_key(schema.columns):
                stats["skipped_declared"] += 1
                continue
            schema.columns = with_row_key_column(schema.columns)
            stats["updated"] += 1
        if dry_run:
            await db.rollback()
        else:
            await db.commit()
    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description="补登平台行键合成列")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写库")
    args = parser.parse_args()
    stats = asyncio.run(backfill(dry_run=bool(args.dry_run)))
    mode = "DRY-RUN" if args.dry_run else "APPLIED"
    print(
        f"[{mode}] 扫描表 {stats['scanned']}；补列 {stats['updated']}；"
        f"已声明跳过 {stats['skipped_declared']}；非本地源跳过 {stats['skipped_other_type']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

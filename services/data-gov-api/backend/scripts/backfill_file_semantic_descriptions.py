"""One-off backfill: 文件源字段 semantic_description 确定性兜底。

已合入 data_access_schema_refresh._fill_file_field_semantic_description_fallback，
未来导入自动补。此脚本处理历史数据中 semantic_status=pending 的文件源。

注意：必须用 deepcopy 重建列/配置对象，否则 SQLAlchemy 对 JSON 列的原位修改
不会触发脏标记，commit 时静默丢失。
"""

import asyncio
import sys
import copy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy import select
from app.database import AsyncSessionLocal
from app.models import DataSource, TableSchema

TARGET_TYPES = {"excel", "csv", "json", "parquet"}

def _text(value):
    return str(value or "").strip()


async def backfill():
    async with AsyncSessionLocal() as db:
        datasources = (await db.execute(select(DataSource))).scalars().all()
        target_ids = {
            int(ds.id)
            for ds in datasources
            if str(ds.type or "").strip().lower() in TARGET_TYPES
        }
        if not target_ids:
            print("没有找到文件型数据源。")
            return

        schemas = list(
            (await db.execute(
                select(TableSchema).where(TableSchema.data_source_id.in_(sorted(target_ids)))
            )).scalars().all()
        )

        backfilled_ds = 0
        for ds in datasources:
            if int(ds.id) not in target_ids:
                continue
            ds_schemas = [s for s in schemas if int(s.data_source_id) == int(ds.id)]
            ds_filled = 0
            per_schema_cols: list[list[dict]] = []
            for schema in ds_schemas:
                new_columns = copy.deepcopy(list(schema.columns or []))
                for col in new_columns:
                    if not isinstance(col, dict):
                        continue
                    if _text(col.get("semantic_description")):
                        continue
                    fallback = _text(
                        col.get("display_name")
                        or col.get("semantic_name")
                        or col.get("name")
                        or ""
                    )
                    if fallback:
                        col["semantic_description"] = fallback
                        ds_filled += 1
                schema.columns = new_columns
                per_schema_cols.append(new_columns)

            if ds_filled <= 0:
                continue

            all_cols: list[dict] = [
                c
                for cols in per_schema_cols
                for c in cols
                if isinstance(c, dict)
            ]
            fields_total = sum(1 for c in all_cols if c.get("synthetic") is not True)
            complete = sum(
                1 for c in all_cols
                if c.get("synthetic") is not True
                and _text(c.get("display_name"))
                and _text(c.get("semantic_description"))
            )
            complete = min(fields_total, max(0, complete))
            missing = fields_total - complete
            semantic_status = "complete" if not missing else ("partial" if complete else "pending")

            config = copy.deepcopy(dict(ds.config or {}))
            state = config.get("schema_recognition_state")
            if not isinstance(state, dict):
                state = {}
            state.update({
                "semantic_status": semantic_status,
                "semantic_fields_complete": complete,
                "semantic_fields_missing": missing,
            })
            config["schema_recognition_state"] = state
            ds.config = config
            backfilled_ds += 1
            print(
                f"  ds{ds.id} ({ds.name}): 补 {ds_filled} 字段 → "
                f"semantic_status={semantic_status} ({complete}/{fields_total})"
            )

        await db.commit()
        print(f"\n完成：{backfilled_ds} 个文件源已补 semantic_description 并 commit。")


if __name__ == "__main__":
    asyncio.run(backfill())
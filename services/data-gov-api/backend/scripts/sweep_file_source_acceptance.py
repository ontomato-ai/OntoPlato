"""One-off sweep: verify project-23 repair state and find other affected file sources."""
import asyncio

from sqlalchemy import func, select, text

from app.database import AsyncSessionLocal
from app.models import DataSource, DatasourceRow, HumanReviewTask


async def main() -> None:
    async with AsyncSessionLocal() as db:
        tasks = (
            await db.execute(
                select(HumanReviewTask).where(HumanReviewTask.id.in_([42, 43]))
            )
        ).scalars().all()
        for t in tasks:
            print("task", t.id, "ds", t.data_source_id, "status:", t.status)

        print("--- sweep: file sources with persisted rows ---")
        ds_rows = (
            await db.execute(
                select(DatasourceRow.datasource_id, func.count(DatasourceRow.id)).group_by(
                    DatasourceRow.datasource_id
                )
            )
        ).all()
        row_counts = {r[0]: r[1] for r in ds_rows}
        for dsid, n in sorted(row_counts.items()):
            ds = await db.get(DataSource, dsid)
            if ds is None or str(ds.type or "").lower() not in {"excel", "csv", "json", "parquet", "tsv"}:
                continue
            syn = (
                await db.execute(
                    text(
                        "SELECT count(*) FROM table_schemas "
                        "WHERE data_source_id = :d AND columns::text LIKE '%synthetic%'"
                    ),
                    {"d": dsid},
                )
            ).scalar() or 0
            c = ds.config or {}
            print(
                "ds", dsid, "| rows:", n, "| synthetic tables:", syn,
                "| acceptance:", c.get("schema_recognition_acceptance_passed"),
                "| ingestion:", c.get("ingestion_status"),
            )


asyncio.run(main())

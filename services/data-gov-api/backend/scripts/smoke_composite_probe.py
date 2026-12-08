"""只读冒烟：对指定数据源执行组合键候选探测，验证真实表/行数据上的效果。"""
import asyncio
import sys

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import TableSchema
from services.file_onboarding import _probe_composite_candidates


async def main(datasource_id: int) -> None:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                select(TableSchema).where(TableSchema.data_source_id == datasource_id)
            )
        ).scalars().all()
        print("tables:", [t.table_name for t in rows])
        tables_with_fields = {}
        for t in rows:
            name = str(t.table_name or "").strip()
            columns = [
                c for c in (t.columns or [])
                if isinstance(c, dict)
                and str(c.get("name") or c.get("field_name") or "").strip()
            ]
            if name and columns:
                tables_with_fields[name] = columns
        candidates, gap = await _probe_composite_candidates(
            db,
            datasource_id=datasource_id,
            tables_with_fields=tables_with_fields,
            skip_pairs=set(),
        )
        print("evidence_gap:", gap)
        print("candidate_count:", len(candidates))
        for c in candidates:
            print(
                c["source"]["table_name"], c["source"]["fields"],
                "->", c["target"]["table_name"], c["target"]["fields"],
                "evidence:", c["composite_evidence"],
            )


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1])))

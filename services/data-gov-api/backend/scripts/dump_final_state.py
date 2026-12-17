import asyncio

from sqlalchemy import text

from app.database import AsyncSessionLocal


async def main() -> None:
    async with AsyncSessionLocal() as db:
        count = await db.execute(
            text("SELECT count(*) FROM source_relationship_facts WHERE project_id = 23")
        )
        print("facts:", count.scalar())
        mirrors = (
            await db.execute(
                text(
                    "SELECT table_name, foreign_keys FROM table_schemas WHERE data_source_id = 33 "
                    "AND table_name IN ('af_reason', 'af_evidence')"
                )
            )
        ).all()
        for row in mirrors:
            print("mirror:", dict(row._mapping))


asyncio.run(main())

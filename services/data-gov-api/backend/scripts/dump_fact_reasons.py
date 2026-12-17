import asyncio

from sqlalchemy import text

from app.database import AsyncSessionLocal


async def main() -> None:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT id, source_table_name, source_field_name, target_table_name, "
                    "target_field_name, semantic_reason FROM source_relationship_facts "
                    "WHERE project_id = 23 ORDER BY id LIMIT 5"
                )
            )
        ).all()
        for row in rows:
            print(dict(row._mapping))


asyncio.run(main())

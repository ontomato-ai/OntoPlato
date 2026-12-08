import asyncio

from sqlalchemy import text

from app.database import AsyncSessionLocal


async def main() -> None:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT id, source_table_name, source_field_name, target_table_name, "
                    "target_field_name, origin_metadata, created_at "
                    "FROM source_relationship_facts WHERE project_id = 23 "
                    "AND origin_metadata::text LIKE '%manual%' ORDER BY id DESC LIMIT 8"
                )
            )
        ).all()
        for row in rows:
            print(dict(row._mapping))


asyncio.run(main())

import asyncio

from sqlalchemy import text

from app.database import AsyncSessionLocal


async def main() -> None:
    async with AsyncSessionLocal() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT id, source_table_name, source_field_name, target_table_name, "
                    "target_field_name, semantic_reason, created_at "
                    "FROM source_relationship_facts WHERE project_id = 23 ORDER BY id DESC LIMIT 14"
                )
            )
        ).all()
        print('--- facts ---')
        for row in rows:
            print(dict(row._mapping))
        reviews = (
            await db.execute(
                text(
                    "SELECT id, source_table_name, source_field_name, target_table_name, "
                    "target_field_name, status, candidate_source, reason, created_at "
                    "FROM relationship_candidate_reviews WHERE project_id = 23 "
                    "ORDER BY id DESC LIMIT 8"
                )
            )
        ).all()
        print('--- reviews ---')
        for row in reviews:
            print(dict(row._mapping))


asyncio.run(main())

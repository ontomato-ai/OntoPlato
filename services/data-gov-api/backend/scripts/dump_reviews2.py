import asyncio

from sqlalchemy import text

from app.database import AsyncSessionLocal


async def main() -> None:
    async with AsyncSessionLocal() as db:
        count = await db.execute(
            text("SELECT count(*) FROM source_relationship_facts WHERE project_id = 23")
        )
        print('total facts:', count.scalar())
        reviews = (
            await db.execute(
                text(
                    "SELECT id, source_table_name, source_field_name, target_table_name, "
                    "target_field_name, status, candidate_source FROM relationship_candidate_reviews "
                    "WHERE project_id = 23 ORDER BY id DESC LIMIT 4"
                )
            )
        ).all()
        for row in reviews:
            print('review:', dict(row._mapping))


asyncio.run(main())

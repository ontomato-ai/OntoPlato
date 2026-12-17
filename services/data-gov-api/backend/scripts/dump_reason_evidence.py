import asyncio

from sqlalchemy import text

from app.database import AsyncSessionLocal


async def main() -> None:
    async with AsyncSessionLocal() as db:
        facts = (
            await db.execute(
                text(
                    "SELECT id, source_table_name, source_field_name, target_table_name, "
                    "target_field_name FROM source_relationship_facts WHERE project_id = 23 "
                    "AND (source_table_name = 'af_reason' OR target_table_name = 'af_reason' "
                    "OR source_table_name = 'af_evidence' OR target_table_name = 'af_evidence')"
                )
            )
        ).all()
        print('--- facts touching af_reason/af_evidence ---')
        for row in facts:
            print(dict(row._mapping))
        mirrors = (
            await db.execute(
                text(
                    "SELECT id, table_name, foreign_keys FROM table_schemas "
                    "WHERE data_source_id = 33 AND table_name IN ('af_reason', 'af_evidence')"
                )
            )
        ).all()
        print('--- foreign_keys mirrors ---')
        for row in mirrors:
            print(dict(row._mapping))


asyncio.run(main())

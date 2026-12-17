import asyncio

from sqlalchemy import text

from app.database import AsyncSessionLocal
from services.relationship_recognition import confirm_project_relationships


async def main() -> None:
    async with AsyncSessionLocal() as db:
        result = await confirm_project_relationships(
            db,
            project_id=23,
            candidates=[{
                "source": {"datasource_id": 33, "table_name": "af_reason", "field_name": "id"},
                "target": {"datasource_id": 33, "table_name": "af_evidence", "field_name": "service_order_id"},
                "reason": "用户在画布中手动添加的关系",
                "composite": False,
            }],
            user_id=1,
        )
        await db.commit()
        print("confirm result:", result)
        facts = (
            await db.execute(
                text(
                    "SELECT id, source_table_name, source_field_name, target_table_name, "
                    "target_field_name FROM source_relationship_facts WHERE project_id = 23 "
                    "AND source_table_name = 'af_reason'"
                )
            )
        ).all()
        for row in facts:
            print("fact:", dict(row._mapping))


asyncio.run(main())

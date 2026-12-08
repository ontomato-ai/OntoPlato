"""只读冒烟：验证组合键连接合成字段两侧取值一致 + 行合成身份字段存在。"""
import asyncio
import sys

sys.path.insert(0, "/app")


async def main() -> None:
    from sqlalchemy import text

    from app.database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        rows = await db.scalar(
            text(
                """
                SELECT COUNT(*) FROM (
                  SELECT e.row_data->>'__datagov_join_3846569327d1' AS k
                  FROM datasource_rows e
                  WHERE e.datasource_id = 15 AND e.table_name = 'af_exchange_order'
                ) src
                JOIN (
                  SELECT s.row_data->>'__datagov_join_3846569327d1' AS k
                  FROM datasource_rows s
                  WHERE s.datasource_id = 15 AND s.table_name = 'af_service_item'
                ) tgt ON src.k = tgt.k
                """
            )
        )
        total = await db.scalar(
            text(
                "SELECT COUNT(*) FROM datasource_rows "
                "WHERE datasource_id=15 AND table_name='af_exchange_order'"
            )
        )
        print("matched join values:", int(rows or 0), "/", int(total or 0))
        sample = (
            await db.execute(
                text(
                    "SELECT row_data->>'__datagov_row_key' FROM datasource_rows "
                    "WHERE datasource_id=15 AND table_name='af_order_snapshot' LIMIT 2"
                )
            )
        ).scalars().all()
        print("row keys sample:", sample)


asyncio.run(main())

"""Live non-destructive e2e: file table curation on ds33 (edit + revert)."""
import asyncio

from app.database import AsyncSessionLocal
from services.file_table_curation import (
    find_file_table_schema,
    list_excluded_source_names,
    load_curatable_datasource,
    update_file_table_column,
    update_file_table_comment,
)


async def main() -> None:
    async with AsyncSessionLocal() as db:
        datasource = await load_curatable_datasource(db, project_id=23, datasource_id=33)
        schema = await find_file_table_schema(db, datasource=datasource, table_name="af_reason")
        assert schema is not None, "af_reason not found"
        original_comment = schema.table_comment

        await update_file_table_comment(db, datasource=datasource, schema=schema, table_comment="__e2e临时注释__")
        await db.commit()
        fresh = await find_file_table_schema(db, datasource=datasource, table_name="af_reason")
        print("comment updated to:", fresh.table_comment, "| user_edited:", (fresh.semantic_metadata or {}).get("user_edited"))

        await update_file_table_comment(db, datasource=datasource, schema=fresh, table_comment=original_comment)
        await db.commit()
        reverted = await find_file_table_schema(db, datasource=datasource, table_name="af_reason")
        print("comment reverted to:", reverted.table_comment)

        column = next(c for c in schema.columns if isinstance(c, dict) and c.get("name") == "id")
        original_display = column.get("display_name")
        await update_file_table_column(db, datasource=datasource, schema=reverted, column_name="id", display_name="__e2e临时字段名__")
        await db.commit()
        after = await find_file_table_schema(db, datasource=datasource, table_name="af_reason")
        col_after = next(c for c in after.columns if isinstance(c, dict) and c.get("name") == "id")
        print("column display_name updated to:", col_after.get("display_name"), "| user_edited:", col_after.get("user_edited"))
        await update_file_table_column(db, datasource=datasource, schema=after, column_name="id", display_name=original_display)
        await db.commit()
        final = await find_file_table_schema(db, datasource=datasource, table_name="af_reason")
        col_final = next(c for c in final.columns if isinstance(c, dict) and c.get("name") == "id")
        print("column display_name reverted to:", col_final.get("display_name"))

        print("excluded_source_names:", list_excluded_source_names(datasource))


asyncio.run(main())

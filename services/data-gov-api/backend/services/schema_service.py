"""Read DDL metadata from schemas persisted by governed structure analysis."""
from typing import Dict, List, Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from app.models import TableSchema

logger = get_logger(__name__)

async def get_table_ddl_metadata(datasource_id: int, db: AsyncSession) -> Dict[str, Dict[str, Any]]:
    """从已持久化的 TableSchema 读取 DDL 元数据。

    返回格式：
    {
        "table_name": {
            "primary_keys": ["col1"],
            "foreign_keys": [{"column": ..., "referenced_table": ..., "referenced_column": ...}],
            "columns": [{"name": ..., "type": ..., "primary_key": bool, "comment": ..., "nullable": bool}],
            "table_comment": "...",
            "row_count": int,
        }
    }
    """
    result = await db.execute(
        select(TableSchema).where(TableSchema.data_source_id == datasource_id)
    )
    schemas = result.scalars().all()

    metadata: Dict[str, Dict[str, Any]] = {}
    for s in schemas:
        columns = s.columns or []
        primary_keys = [
            c.get("name") or c.get("column_name", "")
            for c in columns
            if c.get("primary_key")
        ]
        metadata[s.table_name] = {
            "primary_keys": primary_keys,
            "foreign_keys": s.foreign_keys or [],
            "columns": columns,
            "table_comment": s.table_comment or "",
            "row_count": s.row_count,
        }
    return metadata

"""来源字段归属反查：写入引用的字段不在当前建模范围时，说清它实际属于哪。

为什么需要（2026-10-29 真机 `conv_96c5b51e33ac`）：用户给了 12 个新字段，Agent 却在
另一个数据源的表上建模，平台只回「字段在建模范围中找不到」，模型只能反复重试同一次
写入。字段归属是数据库里已有的确定性事实（`table_schemas.columns`），应当直接回给
调用方，而不是让模型猜。

这里的实现对数据源类型完全中立：数据库、API、文件托管、文档数据源都用同一份
`table_schemas` 行；不包含任何 provider 特判。
"""
from __future__ import annotations

from typing import Any, Optional, Sequence

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession


def _column_name(column: Any) -> str:
    if not isinstance(column, dict):
        return ""
    return str(column.get("name") or column.get("field_name") or "").strip()


async def find_field_owners(
    db: AsyncSession | None,
    *,
    project_id: int,
    table_name: Optional[str] = None,
    field_name: Optional[str] = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """在项目内所有数据源中反查 ``(table_name, field_name)`` 的实际归属。

    返回项包含 ``datasource_id`` / ``datasource_name`` / ``datasource_type`` /
    ``table_name`` / ``table_ref`` / ``field_name``，按数据源与表排序去重。
    只读，不修改任何状态；``db`` 缺失或字段名为空时返回空列表（门禁仍按原逻辑报错）。
    """
    field = str(field_name or "").strip()
    if db is None or not field:
        return []
    from app.models import DataSource, TableSchema

    table = str(table_name or "").strip()

    async def _lookup(*, table_filter: str | None) -> list[dict[str, Any]]:
        stmt = (
            select(TableSchema, DataSource)
            .join(DataSource, DataSource.id == TableSchema.data_source_id)
            .where(DataSource.project_id == int(project_id))
        )
        if table_filter:
            stmt = stmt.where(
                or_(
                    TableSchema.table_name == table_filter,
                    TableSchema.table_ref == table_filter,
                    TableSchema.table_comment == table_filter,
                )
            )
        # 只在报错路径调用；限定读取上限，避免超大项目拖垮一次失败的写入。
        rows = (await db.execute(stmt.limit(2000))).all()
        owners: list[dict[str, Any]] = []
        seen: set[tuple[int, str]] = set()
        for schema, datasource in rows:
            columns = schema.columns if isinstance(schema.columns, list) else []
            if field not in {_column_name(column) for column in columns}:
                continue
            key = (int(datasource.id), str(schema.table_name or ""))
            if key in seen:
                continue
            seen.add(key)
            owners.append(
                {
                    "datasource_id": int(datasource.id),
                    "datasource_name": str(datasource.name or ""),
                    "datasource_type": str(datasource.type or ""),
                    "table_name": str(schema.table_name or ""),
                    "table_ref": str(schema.table_ref or schema.table_name or ""),
                    "table_comment": str(schema.table_comment or ""),
                    "field_name": field,
                }
            )
            if len(owners) >= max(1, int(limit or 5)):
                break
        return owners

    # 先按「引用的表」精确查（同数据源换表的常见情形），查不到再按字段名在项目内找
    # （字段可能属于另一个数据源的另一张表，表名自然对不上）。
    owners = await _lookup(table_filter=table or None)
    if not owners and table:
        owners = await _lookup(table_filter=None)
    return owners


def describe_field_owners(
    owners: Sequence[dict[str, Any]],
    *,
    referenced_datasource_id: Optional[int] = None,
) -> str:
    """把归属反查结果压成一句可执行的中文提示（不含 provider 名称）。"""
    if not owners:
        return ""
    first = owners[0]
    same_datasource = (
        referenced_datasource_id is not None
        and int(first.get("datasource_id") or 0) == int(referenced_datasource_id)
    )
    table_label = first.get("table_comment") or first.get("table_name") or "未知表"
    if same_datasource:
        text = f"该字段在同一数据源的另一个表「{table_label}」中"
    else:
        text = (
            f"该字段实际属于数据源「{first.get('datasource_name') or first.get('datasource_id')}」"
            f"（id={first.get('datasource_id')}）的表「{table_label}」"
        )
    if len(owners) > 1:
        text += f"，另有 {len(owners) - 1} 个数据源也包含该字段"
    return text

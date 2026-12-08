"""状态类字段的流程依据材料（确定性收集，不推断流程本身）。

结构化数据源往往没有描述流程步骤的文档，但状态/阶段类字段（中文名、注释、
样本去重值）是业务流程候选的事实基础。本模块只收集这些事实，
供知识提取（Harness 技能或流水线）生成「对象.状态」节点与流转候选时引用；
表间外键链本身不是流程，本模块不输出任何推断结果。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import TableSchema

logger = logging.getLogger(__name__)

# 在线连接器类型（受控采样实时读取，不物化行）
DATABASE_SOURCE_TYPES = {"mysql", "postgresql", "polardb", "oracle", "sqlserver", "dm"}
API_SOURCE_TYPES = {"http_api", "api_source"}

STATUS_FIELD_PATTERN = re.compile(
    r"状态|阶段|环节|进度|state|status|stage|phase|step", re.IGNORECASE
)
ACTIVITY_FIELD_PATTERN = re.compile(
    r"类型|方式|渠道|来源|动作|type|kind|method|channel|action", re.IGNORECASE
)


def _is_synthetic(column: Dict[str, Any]) -> bool:
    return bool(column.get("synthetic") or column.get("join"))


async def _distinct_sample_values(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    datasource_type: str,
    table_name: str,
    field: str,
    limit: int = 12,
) -> List[str]:
    # 1) 已物化行（文件型数据源）优先
    sql = text(
        "SELECT DISTINCT row_data->>:field AS value "
        "FROM datasource_rows "
        "WHERE datasource_id = :datasource_id AND table_name = :table_name "
        "AND row_data->>:field IS NOT NULL "
        "ORDER BY value LIMIT :limit"
    )
    result = await db.execute(
        sql,
        {
            "datasource_id": int(datasource_id),
            "table_name": table_name,
            "field": field,
            "limit": int(limit),
        },
    )
    values = [
        str(row[0]).strip()
        for row in result.all()
        if row[0] is not None and str(row[0]).strip()
    ]
    if values or str(datasource_type or "").lower() not in DATABASE_SOURCE_TYPES | API_SOURCE_TYPES:
        return values[:limit]
    # 2) 在线连接器：受控采样实时读取（不物化行，仅取该字段去重值）
    from services.source_data_reader import SourceDataReader

    reader = SourceDataReader(db)
    sampled = await reader.read_table_sample(
        project_id=int(project_id),
        datasource_id=int(datasource_id),
        table_name=table_name,
        limit=100,
        purpose="preview",
    )
    seen: List[str] = []
    seen_set = set()
    for row in getattr(sampled, "rows", None) or []:
        if not isinstance(row, dict):
            continue
        value = str(row.get(field) or "").strip()
        if not value or value in seen_set:
            continue
        seen_set.add(value)
        seen.append(value)
        if len(seen) >= limit:
            break
    return seen


async def collect_flow_evidence(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: List[int],
    max_fields_per_table: int = 6,
) -> List[Dict[str, Any]]:
    """收集数据源的状态/活动类字段依据材料（事实，不推断流程）。"""
    if not datasource_ids:
        return []
    from app.models import DataSource

    datasource_types = {
        int(item.id): str(item.type or "").lower()
        for item in (
            await db.execute(
                select(DataSource).where(
                    DataSource.id.in_([int(value) for value in datasource_ids])
                )
            )
        ).scalars().all()
    }
    schemas = (
        await db.execute(
            select(TableSchema)
            .where(TableSchema.data_source_id.in_([int(item) for item in datasource_ids]))
            .order_by(TableSchema.data_source_id.asc(), TableSchema.id.asc())
        )
    ).scalars().all()
    evidence: List[Dict[str, Any]] = []
    for table in schemas:
        status_fields: List[Dict[str, Any]] = []
        activity_fields: List[Dict[str, Any]] = []
        for column in list(table.columns or []):
            if not isinstance(column, dict) or _is_synthetic(column):
                continue
            name = str(column.get("name") or column.get("field_name") or "").strip()
            if not name:
                continue
            display_name = str(column.get("display_name") or "").strip()
            description = str(
                column.get("semantic_description") or column.get("comment") or ""
            ).strip()
            combined = f"{name} {display_name} {description}"
            if STATUS_FIELD_PATTERN.search(combined):
                status_fields.append(
                    {"field": name, "display_name": display_name, "description": description}
                )
            elif ACTIVITY_FIELD_PATTERN.search(combined):
                activity_fields.append(
                    {"field": name, "display_name": display_name, "description": description}
                )
        if not status_fields and not activity_fields:
            continue
        for group in (status_fields, activity_fields):
            for item in group[:max_fields_per_table]:
                try:
                    item["sample_values"] = await _distinct_sample_values(
                        db,
                        project_id=int(project_id),
                        datasource_id=int(table.data_source_id),
                        datasource_type=datasource_types.get(int(table.data_source_id), ""),
                        table_name=str(table.table_name or ""),
                        field=item["field"],
                    )
                except Exception as exc:  # 样本读取失败只记缺口，不阻断依据收集
                    logger.warning(
                        "flow evidence sample read failed datasource=%s table=%s field=%s: %s",
                        table.data_source_id,
                        table.table_name,
                        item["field"],
                        exc,
                    )
                    item["sample_values"] = []
        evidence.append({
            "datasource_id": int(table.data_source_id),
            "table_name": str(table.table_name or ""),
            "table_comment": str(getattr(table, "table_comment", None) or "").strip(),
            "status_fields": status_fields[:max_fields_per_table],
            "activity_fields": activity_fields[:max_fields_per_table],
        })
    return evidence

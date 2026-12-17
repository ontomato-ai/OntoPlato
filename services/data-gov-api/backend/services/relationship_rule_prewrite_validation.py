"""关系「数据生成规则」的写入前校验（零样本、不要求关系已落库）。

手动建模弹框里的关系在「确认并写入」之前只存在于提案态，没有 relationship_key，
无法走 `/relations/{rel_id}/validate` 这种已落库关系的物化校验。但「数据生成规则」
（连接条件 + 来源引用 + 谓词）本身可以在写入前按数据源 Schema 校验，判断规则是否
可执行，不涉及受控样本 / 端点身份规则 / 关联度这些只有写入后才有的东西。

本模块只做这一件确定性的事：把提案态的关系生成规则对照当前数据源 Schema 校验，
返回可读的 issue 列表；物化校验仍留给写入后的 `/relations/{rel_id}/validate`。
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import TableSchema
from services.ontology_relationship_naming import (
    RelationshipNamingContractError,
    normalize_relationship_predicate,
)
from services.ontology_relationship_validation import (
    _join_conditions,
    _schema_fields,
    _table_key,
)


def _issue(code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"code": code, "severity": "error", "message": message, "details": details}


async def validate_relationship_rule_payload(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    relationship: dict[str, Any],
) -> dict[str, Any]:
    """写入前校验一条关系生成规则，返回 {passed, issues}。"""
    issues: list[dict[str, Any]] = []

    # 1) 谓词契约（中文名 / 英文名成对、非泛化兜底、不拼接端点名词）
    endpoint_names = (
        str(relationship.get("source_entity_key") or "").strip(),
        str(relationship.get("target_entity_key") or "").strip(),
    )
    try:
        normalize_relationship_predicate(
            {
                "predicate_zh": relationship.get("predicate_zh") or relationship.get("edge_name") or "",
                "predicate_en": relationship.get("predicate_en") or relationship.get("edge_alias") or "",
                "description": relationship.get("description") or "",
            },
            endpoint_names=endpoint_names,
        )
    except RelationshipNamingContractError as exc:
        issues.append(_issue("invalid_relationship_predicate", str(exc), reason=str(exc)))

    # 2) 连接条件引用的表/字段必须存在于当前数据源 Schema
    rule = relationship.get("relationship_rule")
    rule = rule if isinstance(rule, dict) else {}
    joins = _join_conditions(rule)
    schemas = (
        await db.execute(
            select(TableSchema).where(TableSchema.data_source_id == int(datasource_id))
        )
    ).scalars().all()
    schema_by_table: dict[str, Any] = {}
    for schema in schemas:
        for alias in (_table_key(schema.table_name), _table_key(schema.table_ref)):
            if alias:
                schema_by_table.setdefault(alias.casefold(), schema)

    for join in joins:
        for side, table, field in (
            ("left", join.get("left_table"), join.get("left_field")),
            ("right", join.get("right_table"), join.get("right_field")),
        ):
            if not table or not field:
                issues.append(_issue(
                    "relationship_join_incomplete",
                    "关系连接条件缺少表或字段。",
                    side=side,
                ))
                continue
            schema = schema_by_table.get(_table_key(table).casefold())
            if schema is None:
                issues.append(_issue(
                    "relationship_source_table_not_found",
                    f"关系连接条件引用的表不在当前数据源 Schema 中：{table}",
                    table_name=table,
                    side=side,
                ))
                continue
            available = _schema_fields(schema)
            if str(field).strip().casefold() not in available:
                issues.append(_issue(
                    "relationship_source_field_not_found",
                    f"关系连接条件引用的字段不在当前来源 Schema 中：{table}.{field}",
                    table_name=table,
                    field_name=field,
                    side=side,
                ))

    if not joins:
        issues.append(_issue(
            "relationship_join_missing",
            "关系生成规则缺少连接条件（join_condition / join_rows）。",
        ))

    # 3) 来源引用是否绑定到真实表/字段（有数据源上下文时）
    source_refs = relationship.get("source_field_refs")
    source_refs = source_refs if isinstance(source_refs, list) else []
    for ref in source_refs:
        if not isinstance(ref, dict):
            continue
        table = str(ref.get("table_name") or ref.get("table") or "").strip()
        field = str(ref.get("field_name") or ref.get("field") or "").strip()
        if not table:
            continue
        schema = schema_by_table.get(_table_key(table).casefold())
        if schema is None:
            issues.append(_issue(
                "relationship_source_table_not_found",
                f"关系来源引用表不在当前数据源 Schema 中：{table}",
                table_name=table,
            ))
            continue
        if field and str(field).strip().casefold() not in _schema_fields(schema):
            issues.append(_issue(
                "relationship_source_field_not_found",
                f"关系来源引用字段不在当前来源 Schema 中：{table}.{field}",
                table_name=table,
                field_name=field,
            ))

    return {"passed": not issues, "issues": issues}

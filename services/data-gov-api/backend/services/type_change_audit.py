"""类型改动的**审计可见清单 + 一键回滚**（系统自愈/自动裁决改了什么都可查、可退）。

用户口径（2026-10-11）：类型由系统自动裁决/自愈，但必须**可审计、可回滚**：
- 每次自动改动都在 `audit_logs` 留 `old_value/new_value`（列改动 `type_adjudication`、
  属性对齐 `type_contract_self_heal` / `type_adjudication_cascade`、身份定稿 `identity_adjudication`）；
- 这里把它们读成"谁、何时、把什么从 A 改成 B、为什么"的清单，并支持按一条记录回滚。
回滚本身也写审计（`action=*_rollback`），保证"回滚"这件事同样有痕迹。
"""

from __future__ import annotations

import logging
from typing import Any, Iterable, Mapping

from sqlalchemy import select

from app.models import AuditLog, OntologyAttribute, TableSchema
from app.time_utils import local_now

logger = logging.getLogger(__name__)

# 可回滚的类型改动动作（与 `source_type_adjudication.TYPE_CHANGE_AUDIT_ACTIONS` 一致，另含身份）
ROLLBACKABLE_ACTIONS = (
    "type_adjudication",
    "type_contract_self_heal",
    "type_adjudication_cascade",
    "identity_adjudication",
)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _entry(row: Any) -> dict[str, Any]:
    new_value = row.new_value if isinstance(row.new_value, Mapping) else {}
    old_value = row.old_value if isinstance(row.old_value, Mapping) else {}
    datasource_id = int(new_value.get("datasource_id") or getattr(row, "resource_id", 0) or 0)
    return {
        "audit_id": int(getattr(row, "id", 0) or 0),
        "action": _text(getattr(row, "action", "")),
        "at": row.created_at.isoformat() if getattr(row, "created_at", None) else "",
        "datasource_id": datasource_id,
        "table_name": _text(new_value.get("table_name")),
        "field_name": _text(new_value.get("field_name")),
        "resource_type": _text(getattr(row, "resource_type", "")),
        "resource_id": int(getattr(row, "resource_id", 0) or 0),
        "from": _text(old_value.get("data_type") or (old_value.get("primary_key") and "、".join(
            str(item) for item in old_value.get("primary_key") or []
        ))),
        "to": _text(new_value.get("data_type") or (new_value.get("primary_key") and "、".join(
            str(item) for item in new_value.get("primary_key") or []
        ))),
        "reason": _text(new_value.get("reason")),
        "rollbackable": _text(getattr(row, "action", "")) in ROLLBACKABLE_ACTIONS,
    }


async def list_type_changes(
    db: Any,
    *,
    project_id: int,
    datasource_id: int | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """类型/身份自动改动清单（按时间倒序）。"""

    rows = (
        await db.execute(
            select(AuditLog)
            .where(
                AuditLog.action.in_(ROLLBACKABLE_ACTIONS),
                AuditLog.module.in_(("data_access", "ontology")),
            )
            .order_by(AuditLog.id.desc())
            .limit(max(1, min(int(limit or 50), 500)))
        )
    ).scalars().all()
    items = [_entry(row) for row in rows]
    if datasource_id:
        items = [item for item in items if item["datasource_id"] == int(datasource_id)]
    return {"items": items, "count": len(items)}


async def rollback_type_change(db: Any, *, project_id: int, audit_id: int) -> dict[str, Any]:
    """把一条类型/身份改动**回滚**到 old_value（并写一条回滚审计）。"""

    row = await db.get(AuditLog, int(audit_id))
    if row is None or _text(getattr(row, "action", "")) not in ROLLBACKABLE_ACTIONS:
        return {"status": "not_found", "audit_id": int(audit_id)}
    new_value = row.new_value if isinstance(row.new_value, Mapping) else {}
    old_value = row.old_value if isinstance(row.old_value, Mapping) else {}
    resource_type = _text(getattr(row, "resource_type", ""))
    now = local_now()

    if resource_type == "table_schema":
        previous = [str(item) for item in (old_value.get("primary_key") or [])]
        datasource_id = int(new_value.get("datasource_id") or getattr(row, "resource_id", 0) or 0)
        table_name = _text(new_value.get("table_name"))
        schema = (
            await db.execute(
                select(TableSchema).where(
                    TableSchema.data_source_id == datasource_id,
                    TableSchema.table_name == table_name,
                )
            )
        ).scalars().first()
        if schema is None:
            return {"status": "not_found", "reason": "table_schema_missing"}
        current = list(getattr(schema, "primary_key", None) or [])
        schema.primary_key = previous
        db.add(AuditLog(
            user_id=None,
            action="identity_adjudication_rollback",
            module="data_access",
            resource_type="table_schema",
            resource_id=int(getattr(schema, "id", 0) or 0) or None,
            old_value={"primary_key": current},
            new_value={
                "primary_key": previous,
                "datasource_id": datasource_id,
                "table_name": table_name,
                "reason": f"回滚身份定稿（审计 {int(audit_id)}）",
            },
            created_at=now,
        ))
        await db.flush()
        return {"status": "rolled_back", "resource_type": resource_type, "primary_key": previous}

    if resource_type == "ontology_attribute":
        attribute = await db.get(OntologyAttribute, int(getattr(row, "resource_id", 0) or 0))
        if attribute is None:
            return {"status": "not_found", "reason": "attribute_missing"}
        previous_type = _text(old_value.get("data_type"))
        if not previous_type:
            return {"status": "not_rollbackable", "reason": "missing_old_value"}
        current_type = _text(getattr(attribute, "data_type", ""))
        attribute.data_type = previous_type
        db.add(AuditLog(
            user_id=None,
            action="type_contract_self_heal_rollback",
            module="ontology",
            resource_type="ontology_attribute",
            resource_id=int(getattr(attribute, "id", 0) or 0) or None,
            old_value={"data_type": current_type},
            new_value={
                "data_type": previous_type,
                "reason": f"回滚类型自动对齐（审计 {int(audit_id)}）",
                "datasource_id": int(new_value.get("datasource_id") or 0),
                "table_name": _text(new_value.get("table_name")),
                "field_name": _text(new_value.get("field_name")),
            },
            created_at=now,
        ))
        await db.flush()
        return {"status": "rolled_back", "resource_type": resource_type, "data_type": previous_type}

    # 列级改动：改回 old_value.data_type 并级联回本体属性
    from services.file_table_curation import _cascade_column_type_to_ontology

    datasource_id = int(new_value.get("datasource_id") or getattr(row, "resource_id", 0) or 0)
    table_name = _text(new_value.get("table_name"))
    field_name = _text(new_value.get("field_name"))
    previous_type = _text(old_value.get("data_type"))
    if not (datasource_id and table_name and field_name and previous_type):
        return {"status": "not_rollbackable", "reason": "missing_scope_or_old_value"}
    schema = (
        await db.execute(
            select(TableSchema).where(
                TableSchema.data_source_id == datasource_id,
                TableSchema.table_name == table_name,
            )
        )
    ).scalars().first()
    if schema is None:
        return {"status": "not_found", "reason": "table_schema_missing"}
    columns = [dict(item) for item in (schema.columns or []) if isinstance(item, dict)]
    target_index = next(
        (
            index
            for index, column in enumerate(columns)
            if _text(column.get("name") or column.get("field_name") or column.get("column_name")).casefold()
            == field_name.casefold()
        ),
        None,
    )
    if target_index is None:
        return {"status": "not_found", "reason": "column_missing"}
    current_type = _text(columns[target_index].get("data_type") or columns[target_index].get("type"))
    columns[target_index]["data_type"] = previous_type
    columns[target_index]["type"] = previous_type
    schema.columns = columns
    cascade = await _cascade_column_type_to_ontology(
        db,
        project_id=int(project_id),
        datasource_id=datasource_id,
        table_name=table_name,
        field_name=field_name,
        new_data_type=previous_type,
    )
    db.add(AuditLog(
        user_id=None,
        action="type_adjudication_rollback",
        module="data_access",
        resource_type="table_column",
        resource_id=datasource_id,
        old_value={"data_type": current_type},
        new_value={
            "data_type": previous_type,
            "reason": f"回滚类型自动改动（审计 {int(audit_id)}）",
            "datasource_id": datasource_id,
            "table_name": table_name,
            "field_name": field_name,
        },
        created_at=now,
    ))
    await db.flush()
    return {
        "status": "rolled_back",
        "resource_type": resource_type,
        "data_type": previous_type,
        "cascade": cascade,
    }

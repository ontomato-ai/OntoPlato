"""本体敏感标签 → 查询脱敏用的列清单。

口径（2026-11-01）：敏感是**字段级标签**，不是"必须独立建对象"的结构判断。
本体属性上的 ``sensitivity_label`` 是唯一事实源；通用查询引擎只接收
"哪些物理列要脱敏"，不自己猜列名。

用法：查询/预览链路在构造执行器前调用 :func:`collect_sensitive_columns`，
把结果传给 ``QueryEngine(sensitive_columns=...)``。
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OntologyAttribute, OntologyEntity

#: 会被当作"需要脱敏"的标签集合（与工具 schema 的 enum 一致）。
SENSITIVE_LABELS = frozenset({"pii", "sensitive", "confidential"})


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple)):
        return list(value)
    if isinstance(value, Mapping):
        return [value]
    return []


def field_names_from_refs(refs: Any) -> list[str]:
    """从 ``source_field_refs`` 里取物理字段名（兼容 dict / list 两种历史形状）。"""

    names: list[str] = []
    for item in _as_list(refs):
        if not isinstance(item, Mapping):
            continue
        for key in ("field_name", "column", "field", "source_field"):
            value = str(item.get(key) or "").strip()
            if value:
                names.append(value.lower())
                break
        for nested in _as_list(item.get("fields")):
            if isinstance(nested, Mapping):
                value = str(nested.get("field_name") or nested.get("name") or "").strip()
                if value:
                    names.append(value.lower())
    return names


async def collect_sensitive_columns(
    db: AsyncSession,
    *,
    project_id: int,
    ontology_id: int | None = None,
    include_attribute_keys: bool = False,
) -> dict[str, str]:
    """聚合本体属性上的敏感标签，返回 ``{物理列名(小写): 标签}``。

    ``ontology_id`` 为空时按项目范围聚合（跨本体取并集；同名列取第一个标签）。
    """

    stmt = (
        select(OntologyAttribute)
        .join(OntologyEntity, OntologyEntity.id == OntologyAttribute.entity_id)
        .where(OntologyEntity.project_id == int(project_id))
    )
    if ontology_id:
        stmt = stmt.where(OntologyAttribute.ontology_id == int(ontology_id))
    rows = (await db.execute(stmt)).scalars().all()

    columns: dict[str, str] = {}
    for row in rows:
        label = str(getattr(row, "sensitivity_label", "") or "").strip().lower()
        if label not in SENSITIVE_LABELS:
            continue
        if include_attribute_keys and row.attr_key:
            columns.setdefault(row.attr_key.lower(), label)
        for name in field_names_from_refs(getattr(row, "source_field_refs", None)):
            columns.setdefault(name, label)
    return columns


__all__ = [
    "SENSITIVE_LABELS",
    "collect_sensitive_columns",
    "field_names_from_refs",
]

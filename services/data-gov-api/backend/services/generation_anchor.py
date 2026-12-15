"""造数锚点（2026-10-15 用户拍板口径：「造数的时候需要有锚点，造的数据才能和本体匹配上」）。

用户原话：**不是**"导入后与本体自动绑定"，而是**造数时就要有锚点**，否则容易对不上。

事实：平台的造数本来就是**按本体修订生成**的（`generate_sample_data` 的 `ontology_id` /
`ontology_revision_id`；`generate_preview` 的表名 = 对象键、列名 = 属性键），锚点在生成那一刻就确定了。
缺的是两件事：
1. **锚点没有随产物/交付说明落下来**（模型只说"造了 N 张表 M 行"，没人说得清锚在哪个修订、覆盖哪些对象属性）；
2. **没有一致性自检**：生成结果与本体修订的对象/属性**逐个对上**才算对上，对不上要当场说清，
   而不是等导入后由发布检查报「引用了不存在的源字段 / 未落库字段映射」。

本模块只做这两件事（纯函数，不写库、不调模型）：
- `build_generation_anchor(snapshot, tables)` → 锚点清单（修订、对象、属性、身份字段）；
- `check_generation_anchor(anchor, tables)` → 逐个对象/属性的覆盖核对（缺哪些属性列、多了哪些列、身份字段在不在）。
"""
from __future__ import annotations

from typing import Any, Mapping

__all__ = ["build_generation_anchor", "check_generation_anchor"]


def _text(value: Any) -> str:
    return str(value or "").strip()


def _classes(snapshot: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    payload = snapshot if isinstance(snapshot, Mapping) else {}
    classes = payload.get("classes") or payload.get("entities") or []
    return [item for item in classes if isinstance(item, Mapping)]


def _entity_key(entity: Mapping[str, Any]) -> str:
    return _text(
        entity.get("entity_key")
        or entity.get("class_name")
        or entity.get("name_en")
        or entity.get("name")
    )


def _entity_label(entity: Mapping[str, Any]) -> str:
    return _text(
        entity.get("name_zh")
        or entity.get("class_alias")
        or entity.get("label")
        or entity.get("display_name")
    ) or _entity_key(entity)


def _attributes(entity: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw = entity.get("attributes") or entity.get("attrs") or []
    return [item for item in raw if isinstance(item, Mapping)]


def _attribute_key(attribute: Mapping[str, Any]) -> str:
    return _text(
        attribute.get("name_en")
        or attribute.get("attribute_key")
        or attribute.get("name")
    )


def _attribute_label(attribute: Mapping[str, Any]) -> str:
    return _text(
        attribute.get("name_zh")
        or attribute.get("display_name")
        or attribute.get("alias")
    ) or _attribute_key(attribute)


def _is_identity(attribute: Mapping[str, Any]) -> bool:
    return bool(
        attribute.get("is_identity")
        or attribute.get("is_primary_key")
        or attribute.get("primary_key")
    )


def _identity_keys_of(entity: Mapping[str, Any]) -> list[str]:
    """身份字段：**以实体 `identity_rule` 为准**（实测本体属性上没有 `is_identity` 标记，
    真机 2026-10-15 在项目 504 上核对过：`identity_rule.source_key_fields` 才有值）。
    属性级 `is_identity` 只作为兼容兜底。
    """
    rule = entity.get("identity_rule") if isinstance(entity.get("identity_rule"), Mapping) else {}
    keys = [
        _text(item)
        for item in (rule.get("source_key_fields") or [])
        if _text(item)
    ]
    if keys:
        return list(dict.fromkeys(keys))
    return [
        item
        for attribute in _attributes(entity)
        if _is_identity(attribute)
        for item in [_attribute_key(attribute)]
        if item
    ]


def build_generation_anchor(
    snapshot: Mapping[str, Any] | None,
    tables: list[Mapping[str, Any]] | None,
) -> dict[str, Any]:
    """把"这份数据锚在哪个本体修订、哪些对象/属性上"整理成结构化事实。"""

    generated_table_names = {
        _text(table.get("table_name"))
        for table in (tables or [])
        if isinstance(table, Mapping) and _text(table.get("table_name"))
    }
    entities: list[dict[str, Any]] = []
    for entity in _classes(snapshot):
        key = _entity_key(entity)
        if not key:
            continue
        entities.append({
            "entity_key": key,
            "entity_name": _entity_label(entity),
            "generated": key in generated_table_names,
            "attribute_keys": [item for item in (_attribute_key(attr) for attr in _attributes(entity)) if item],
            "identity_keys": _identity_keys_of(entity),
        })
    payload = snapshot if isinstance(snapshot, Mapping) else {}
    rule_keys = [
        _text(item)
        for entity in _classes(snapshot)
        for item in ((entity.get("identity_rule") or {}).get("source_key_fields") or [])
        if _text(item)
    ]
    return {
        "ontology_revision_hash": _text(payload.get("semantic_hash") or payload.get("revision_hash")),
        "namespace": _text(payload.get("namespace")),
        "entities": entities,
        "generated_table_count": len(generated_table_names),
        "identity_key_count": len(rule_keys),
    }


def check_generation_anchor(
    anchor: Mapping[str, Any] | None,
    tables: list[Mapping[str, Any]] | None,
) -> dict[str, Any]:
    """核对生成结果与本体锚点是否一一对上（缺列/多列/身份字段缺失都如实报）。

    返回 `{ok, missing_attributes, extra_columns, entities_without_table, identity_column_missing, issues}`。
    `issues` 是给模型/用户看的**人话**，不是异常：对不上时要说清，而不是静默交付一份对不上的数据。
    """

    anchor = anchor if isinstance(anchor, Mapping) else {}
    by_table: dict[str, set[str]] = {}
    for table in tables or []:
        if not isinstance(table, Mapping):
            continue
        name = _text(table.get("table_name"))
        if not name:
            continue
        by_table[name] = {
            _text(column.get("name"))
            for column in (table.get("columns") or [])
            if isinstance(column, Mapping) and _text(column.get("name"))
        }

    missing_attributes: list[dict[str, Any]] = []
    extra_columns: list[dict[str, Any]] = []
    entities_without_table: list[str] = []
    identity_column_missing: list[dict[str, Any]] = []
    issues: list[str] = []

    for entity in anchor.get("entities") or []:
        if not isinstance(entity, Mapping):
            continue
        key = _text(entity.get("entity_key"))
        if not key:
            continue
        if not entity.get("generated"):
            entities_without_table.append(key)
            issues.append(f"对象「{_text(entity.get('entity_name')) or key}」没有生成对应的数据表")
            continue
        columns = by_table.get(key, set())
        for attribute_key in entity.get("attribute_keys") or []:
            if attribute_key not in columns:
                missing_attributes.append({"entity_key": key, "attribute_key": attribute_key})
        for column in sorted(columns - set(entity.get("attribute_keys") or [])):
            extra_columns.append({"entity_key": key, "column": column})
        for identity_key in entity.get("identity_keys") or []:
            if identity_key not in columns:
                identity_column_missing.append({"entity_key": key, "attribute_key": identity_key})
                issues.append(
                    f"对象「{_text(entity.get('entity_name')) or key}」的身份字段 {identity_key} 没有出现在生成结果里"
                )
    if missing_attributes:
        issues.append(f"有 {len(missing_attributes)} 个本体属性没有生成对应的列（按锚点补齐后再交付）")
    if extra_columns:
        issues.append(f"生成结果里有 {len(extra_columns)} 列在本体锚点里找不到对应属性")
    if entities_without_table:
        issues.append(f"有 {len(entities_without_table)} 个对象没有生成数据表")

    return {
        "ok": not (missing_attributes or extra_columns or entities_without_table or identity_column_missing),
        "missing_attributes": missing_attributes,
        "extra_columns": extra_columns,
        "entities_without_table": entities_without_table,
        "identity_column_missing": identity_column_missing,
        "issues": issues,
    }

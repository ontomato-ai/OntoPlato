"""SmartQA JSONRule（ontomap 图谱口径）compiled from the publication ontology.

问数把这份语义层定义叫 **ontomap**（`GET/POST /api/data-query/admin/getSchema|setSchema`），
规范见 `docs/ontomato-enterprise-skills-1013/ontomato-ontomap-builder/SKILL.md`：

- 类：`name/showName/desc/inStarChart/attrs`；
- 属性：`name/showName/desc/type/bizzKey/enable/primaryKey`，
  且**每个类恰好一个** `primaryKey=true`（4.0 用它做对象插入与按对象查找的 id 列）；
- 关系：key 是关系类型名，`fromClass/toClass/desc`（图谱口径不需要 `fromField/toField`）。
"""

from __future__ import annotations

from typing import Any, Iterable

from ..m3.schema import (
    class_alias,
    class_properties,
    m3_class_name,
    m3_field_name,
    m3_identifier,
    m3_type,
    property_alias,
    property_description,
    property_name,
    require_m3_type,
    relation_definition_base_edge_name,
    relation_definition_relationship_key,
    resolve_relation_edge_names,
    sanitize_public_description,
)


def build_jsonrule_from_snapshot(
    ontology_snapshot: dict[str, Any],
    namespace: str,
    *,
    waived_relationship_keys: Iterable[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    ns = m3_identifier(namespace or "default", fallback="default")
    classes = list(
        ontology_snapshot.get("classes")
        or ontology_snapshot.get("ontology_classes")
        or []
    )
    relationships = list(
        ontology_snapshot.get("relationships")
        or ontology_snapshot.get("relations")
        or []
    )

    class_list: list[str] = []
    class_defs: list[dict[str, Any]] = []
    class_path_by_key: dict[str, str] = {}
    for cls in classes:
        if not isinstance(cls, dict):
            continue
        class_name = m3_class_name(cls)
        if not class_name:
            continue
        class_path = f"/{ns}/{class_name}"
        class_list.append(class_path)
        for key in (
            cls.get("class_name"),
            cls.get("className"),
            cls.get("entity_key"),
            cls.get("name"),
            class_name,
        ):
            if str(key or "").strip():
                class_path_by_key[str(key).strip().lower()] = class_path
        attrs: list[dict[str, Any]] = []
        for prop in class_properties(cls):
            name = m3_field_name(property_name(prop))
            if not name:
                continue
            attrs.append(
                {
                    "name": name,
                    "showName": property_alias(prop, name),
                    "desc": property_description(prop, name),
                    # L1 契约：canonical_type 是唯一类型事实源，其余键仅为旧计划兼容。
                    # 2026-10-11 P0：未知类型不再兜底 varchar，显式报错（防静默降级）。
                    "type": require_m3_type(
                        prop.get("canonical_type")
                        or prop.get("type")
                        or prop.get("data_type")
                        or prop.get("dataType"),
                        field_name=name,
                    ),
                    "bizzKey": bool(
                        prop.get("is_primary")
                        or prop.get("isPrimaryKey")
                        or name == "id"
                    ),
                    "enable": prop.get("enable", True),
                    "indicators": [],
                }
            )
        # 图谱查询使用 M3 对象 RID，和业务主键不同；所有 M3 类均有 varchar id。
        # 不把业务 text/数值字段改成 varchar，也不拿它替代真实对象身份。
        if not any(attr["name"] == "id" for attr in attrs):
            attrs.append(
                {
                    "name": "id",
                    "showName": "ID",
                    "desc": "对象ID",
                    "type": "varchar",
                    "bizzKey": True,
                    "enable": True,
                    "indicators": [],
                }
            )
        for attr in attrs:
            attr["primaryKey"] = attr["name"] == "id"
            if attr["primaryKey"]:
                attr["type"] = "varchar"
                attr["enable"] = True
        class_defs.append(
            {
                "name": class_path,
                "showName": class_alias(cls, class_name),
                "desc": sanitize_public_description(
                    cls.get("description") or cls.get("desc") or "",
                    class_alias(cls, class_name),
                ),
                "classToCard": True,
                "instanceToCard": True,
                "inStarChart": True,
                "attrs": attrs,
            }
        )

    relationship_defs: dict[str, dict[str, Any]] = {}
    relationship_items: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for rel in relationships:
        if not isinstance(rel, dict):
            continue
        relationship_key = str(rel.get("relationship_key") or "").strip()
        edge_name = str(rel.get("edge_name") or "").strip()
        if not relationship_key and not edge_name:
            continue
        from_raw = str(
            rel.get("from_class")
            or rel.get("fromClass")
            or rel.get("source_class")
            or rel.get("from")
            or ""
        ).strip()
        to_raw = str(
            rel.get("to_class")
            or rel.get("toClass")
            or rel.get("target_class")
            or rel.get("to")
            or ""
        ).strip()
        from_path = class_path_by_key.get(from_raw.lower())
        to_path = class_path_by_key.get(to_raw.lower())
        if not from_path or not to_path:
            continue
        normalized = dict(rel)
        normalized["relationship_key"] = relationship_key or edge_name
        normalized["edge_name"] = edge_name or relationship_key
        relationship_items.append((rel, normalized))

    resolved_edge_names = resolve_relation_edge_names(
        [normalized for _, normalized in relationship_items]
    )
    for (rel, normalized), edge_name in zip(relationship_items, resolved_edge_names):
        relationship_key = str(rel.get("relationship_key") or rel.get("edge_name") or "").strip()
        semantic_name = relation_definition_base_edge_name(normalized)
        from_raw = str(
            rel.get("from_class")
            or rel.get("fromClass")
            or rel.get("source_class")
            or rel.get("from")
            or ""
        ).strip()
        to_raw = str(
            rel.get("to_class")
            or rel.get("toClass")
            or rel.get("target_class")
            or rel.get("to")
            or ""
        ).strip()
        if not edge_name or not from_raw or not to_raw:
            continue
        relationship_defs[edge_name] = {
            "fromClass": class_path_by_key[from_raw.lower()],
            "toClass": class_path_by_key[to_raw.lower()],
            "relationType": edge_name,
            "desc": sanitize_public_description(
                rel.get("edge_alias")
                or rel.get("relation_alias")
                or rel.get("chinese_desc")
                or rel.get("description")
                or rel.get("desc")
                or semantic_name
                or edge_name,
                semantic_name or edge_name,
            ),
            "relationshipKey": relationship_key,
            "predicate": semantic_name,
        }

    jsonrule = {
        "datasetDesc": sanitize_public_description(
            ontology_snapshot.get("description") or ontology_snapshot.get("desc") or "",
            f"{ns} 数据集",
        ),
        "classList": class_list,
        "classDefs": class_defs,
        "relationshipDefs": relationship_defs,
    }
    summary = {
        "class_count": len(class_list),
        "attribute_count": sum(len(item.get("attrs") or []) for item in class_defs),
        "relationship_count": len(relationship_defs),
    }
    summary["attr_count"] = summary["attribute_count"]
    summary["relation_count"] = summary["relationship_count"]
    # 目标 ontomap 未声明基数字段；治理元数据留在摘要，避免扩展远端 schema。
    summary["relationship_cardinalities"] = {
        str(rel.get("relationship_key") or rel.get("edge_name") or "").strip(): str(rel.get("cardinality") or "").strip()
        for rel, _normalized in relationship_items
        if str(rel.get("relationship_key") or rel.get("edge_name") or "").strip()
        and str(rel.get("cardinality") or "").strip()
    }
    return jsonrule, summary


__all__ = [
    "build_jsonrule_from_snapshot",
]

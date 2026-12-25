"""关系数据库直连 JSONRule（ontomap 直连口径）生成器。

直接读取已发布本体快照中的对象和关系，不经过物理表模型推导：

- classList / classDefs[].name 使用物理表名，attrs[].name 使用物理列名，
  一律不加 ``/namespace/`` 前缀；
- 所有属性固定 ``bizzKey=false``、``enable=true``；
- **主键**：按问数 ontomap 规范，每个本体类恰好一个 ``object_id`` 主键；
- **关系**：普通关系使用实际 RID 外键；多对多经过技术查询 VIEW 的两段标准 join；
- 技术 VIEW 仅属于查询 schema，summary 区分业务对象与查询表，不回流本体对象；
- 类型映射：date→date、datetime/timestamp→timestamp，其余按
  int/double/boolean/varchar；
- 系统元数据表（``_datagov_*``）不进入 JSONRule。

与 M3 namespace 模式 JSONRule（``targets/smartqa/jsonrule.py``）的区别是：
那份描述 M3 图谱（``/namespace/class``），这份使用不含命名空间的物理表名。
"""
from __future__ import annotations

from typing import Any

from ..property_descriptions import property_enum_suffix, strip_legacy_enum_suffix
from .identifiers import safe_identifier
from .model import compile_sql_target_model, relation_query_view_name, SQL_RELATION_PROJECTION_CONTRACT
from copy import deepcopy


def _jsonrule_type(data_type: Any) -> str:
    """把 SQL 模型列类型映射为直连 JSONRule 支持的类型。"""
    value = str(data_type or "").strip().lower()
    if value in {"date"}:
        return "date"
    if value in {"datetime", "timestamp", "timestamptz"}:
        return "timestamp"
    if value in {"bool", "boolean"}:
        return "boolean"
    if value in {
        "int", "integer", "long", "bigint", "smallint", "tinyint", "mediumint",
    }:
        return "int"
    if value in {
        "float", "double", "number", "decimal", "numeric", "real",
    }:
        return "double"
    return "varchar"


def _relation_is_materialized(relationship: dict[str, Any]) -> bool:
    """关系是否会产生实例数据（外键值）；语义/延迟关系只有结构声明。"""
    mode = str(relationship.get("materialization_mode") or "").strip().lower()
    if mode in {"semantic_only", "deferred"}:
        return False
    definition = relationship.get("relationship_definition")
    if isinstance(definition, dict):
        realization = str(definition.get("realization") or "").strip().lower()
        if realization in {"deferred", "semantic_only"}:
            return False
    return True


def _relation_desc(comment: str) -> str:
    """从关系注释中取关系中文名称，而不是完整语义描述。

    兼容「中文语义 / 技术键 / 完整描述」格式，JSONRule 只保留第一段中文语义名。
    """
    parts = [part.strip() for part in str(comment or "").split(" / ")]
    parts = [part for part in parts if part]
    if not parts:
        return "关联"
    return parts[0]


def build_relational_jsonrule(ontology_dict: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """由发布本体（含 classes/relationships）生成数据库直连 JSONRule。

    Args:
        ontology_dict: 发布本体结构，须含 ``classes`` 与 ``relationships``，
            字段契约使用 entity_key/class_name、attributes[].field_name/attr_key/
            canonical_type、relationships 的 from_class/to_class 等本体字段。

    Returns:
        (jsonrule, summary)。jsonrule 含 datasetDesc/classList/classDefs/
        relationshipDefs；summary 含 class_count/attribute_count/
        relationship_count（及 attr_count/relation_count 兼容别名）。
    """
    classes = [item for item in (ontology_dict.get("classes") or []) if isinstance(item, dict)]
    relationships = [item for item in (ontology_dict.get("relationships") or []) if isinstance(item, dict)]

    class_list: list[str] = []
    class_defs: list[dict[str, Any]] = []
    class_name_by_key: dict[str, str] = {}
    for cls in classes:
        class_key = str(cls.get("entity_key") or cls.get("class_name") or "").strip()
        if not class_key:
            continue
        table_name = safe_identifier(class_key)
        class_name_by_key[class_key.lower()] = table_name
        class_name_by_key[table_name.lower()] = table_name
        attrs: list[dict[str, Any]] = [{
            "name": "object_id",
            "showName": "对象ID",
            "desc": "稳定对象 ID",
            "type": "varchar",
            "bizzKey": False,
            "enable": True,
            "primaryKey": True,
        }]
        for attr in cls.get("attributes") or []:
            if not isinstance(attr, dict):
                continue
            field_name = safe_identifier(
                str(attr.get("field_name") or attr.get("attr_key") or "").strip()
            )
            if not field_name or field_name == "object_id":
                continue
            desc = str(attr.get("description") or attr.get("comment") or "")
            suffix = property_enum_suffix(attr)
            if suffix:
                desc = strip_legacy_enum_suffix(desc) + suffix
            attrs.append({
                "name": field_name,
                "showName": str(
                    attr.get("alias") or attr.get("name_zh") or attr.get("label") or field_name
                ),
                "desc": desc,
                "type": _jsonrule_type(attr.get("canonical_type") or attr.get("data_type")),
                "bizzKey": False,
                "enable": True,
                "primaryKey": False,
            })
        class_list.append(table_name)
        class_defs.append({
            "name": table_name,
            "showName": str(
                cls.get("class_alias") or cls.get("name_zh") or cls.get("label") or class_key
            ),
            "desc": str(cls.get("description") or cls.get("comment") or ""),
            "classToCard": False,
            "instanceToCard": False,
            "inStarChart": True,
            "attrs": attrs,
        })

    # 仅编译物理形状：语义预览无源时也可展示查询契约，不伪造实例就绪证明。
    shape = deepcopy(ontology_dict)
    shape["sql_relation_projection_contract"] = SQL_RELATION_PROJECTION_CONTRACT
    shape_relationships: list[dict[str, Any]] = []
    for index, rel in enumerate(relationships):
        key = str(rel.get("relationship_key") or rel.get("edge_name") or f"relation_{index + 1}").strip()
        if _relation_is_materialized(rel):
            shape_relationships.append({
                **rel,
                "relationship_key": key,
                "relationship_definition": {"version": "object-relationship/v1", "realization": "deferred"},
            })
        else:
            shape_relationships.append({
                **rel,
                "relationship_key": key,
                "relationship_definition": {},
                "materialization_mode": "semantic_only",
            })
    shape["relationships"] = shape_relationships
    model = compile_sql_target_model({"ontology": shape})
    business_class_count = len(class_list)
    business_attribute_count = sum(len(item.get("attrs") or []) for item in class_defs)
    query_tables: dict[str, dict[str, Any]] = {}
    relationship_defs: dict[str, dict[str, Any]] = {}
    semantic_relationship_keys: list[str] = []
    for index, rel in enumerate(relationships):
        from_raw = str(rel.get("from_class") or rel.get("source_entity_key") or "").strip()
        to_raw = str(rel.get("to_class") or rel.get("target_entity_key") or "").strip()
        from_class = class_name_by_key.get(from_raw.lower())
        to_class = class_name_by_key.get(to_raw.lower())
        if not from_class or not to_class:
            continue
        key = str(
            rel.get("relationship_key")
            or rel.get("edge_name")
            or f"relation_{index + 1}"
        ).strip()
        desc = _relation_desc(str(rel.get("relation_alias") or rel.get("edge_alias") or rel.get("description") or ""))
        projection = model.relations.get(key)
        if projection is None:
            if not _relation_is_materialized(rel):
                # Semantic/deferred relations have no physical FK or link view,
                # but their fieldless semantic ontomap edge must remain visible.
                if key in relationship_defs:
                    raise ValueError(f"sql_query_relationship_key_collision: {key}")
                relationship_defs[key] = {
                    "fromClass": from_class,
                    "toClass": to_class,
                    "desc": desc,
                }
                semantic_relationship_keys.append(key)
            continue
        if projection.kind == "link":
            view = relation_query_view_name(key)
            if view in class_list:
                raise ValueError(f"sql_relation_query_view_collision: {view}")
            class_list.append(view)
            class_defs.append({
                "name": view, "showName": f"{desc}联接", "desc": f"技术联接视图：{desc}；不是本体业务对象。多对多关系。",
                "classToCard": False, "instanceToCard": False, "inStarChart": True,
                "attrs": [{"name": field, "showName": label, "desc": label, "type": "varchar",
                           "bizzKey": False, "enable": True, "primaryKey": field == "object_id"}
                          for field, label in [("object_id", "联接ID"), ("from_object_id", "起点对象ID"), ("to_object_id", "终点对象ID")]],
            })
            if any(candidate in model.relations or candidate in relationship_defs for candidate in (key + "__from", key + "__to")):
                raise ValueError(f"sql_query_relationship_key_collision: {key}")
            relationship_defs[key + "__from"] = {"fromClass": from_class, "toClass": view,
                "fromField": "object_id", "toField": "from_object_id", "desc": desc + "（起点联接）"}
            relationship_defs[key + "__to"] = {"fromClass": view, "toClass": to_class,
                "fromField": "to_object_id", "toField": "object_id", "desc": desc + "（终点联接）"}
            query_tables[view] = {"role": "relationship_query_view", "relationship_key": key,
                                 "backing_table": projection.table, "cardinality": rel.get("cardinality"),
                                 "relationship_keys": [key + "__from", key + "__to"]}
        else:
            forward = projection.owner_side == "from"
            relationship_defs[key] = {
                "fromClass": from_class, "toClass": to_class,
                "fromField": projection.column if forward else "object_id",
                "toField": "object_id" if forward else projection.column, "desc": desc,
            }
            owner = from_class if forward else to_class
            owner_def = next(item for item in class_defs if item["name"] == owner)
            owner_def["attrs"].append({
                "name": projection.column,
                "showName": f"{desc}关联",
                "desc": f"{desc}关系外键列（技术列，非业务属性）",
                "type": "varchar",
                "bizzKey": False,
                "enable": True,
                "primaryKey": False,
                "technical": True,
            })

    summary = {
        "class_count": business_class_count,
        "business_class_count": business_class_count,
        "query_table_count": len(class_list),
        "technical_query_tables": query_tables,
        "attribute_count": business_attribute_count,
        "query_attribute_count": sum(len(item.get("attrs") or []) for item in class_defs),
        "relationship_count": len(model.relations),
        "semantic_relationship_count": len(semantic_relationship_keys),
        "query_relationship_count": len(relationship_defs),
        # 基数保留为治理摘要，不擅自扩展问数直连关系字段。
        "relationship_cardinalities": {
            str(rel.get("relationship_key") or rel.get("edge_name") or "").strip(): str(rel.get("cardinality") or "").strip()
            for rel in relationships
            if str(rel.get("relationship_key") or rel.get("edge_name") or "").strip() in model.relations
            and str(rel.get("cardinality") or "").strip()
        },
    }
    summary["attr_count"] = summary["attribute_count"]
    summary["relation_count"] = summary["relationship_count"]

    jsonrule = {
        "datasetDesc": str(
            ontology_dict.get("description") or ontology_dict.get("dataset_desc") or ""
        ) or f"包含 {business_class_count} 个本体对象、{len(query_tables)} 个技术联接视图的直连数据集",
        "classList": class_list,
        "classDefs": class_defs,
        "relationshipDefs": relationship_defs,
    }
    return jsonrule, summary


__all__ = ["build_relational_jsonrule"]

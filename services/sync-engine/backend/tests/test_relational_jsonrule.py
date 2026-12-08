"""关系数据库直连 JSONRule 生成契约测试。

锁定「数据同步写入 PostgreSQL/MySQL 后的物理表结构 → 直连 JSONRule」的契约：
- 类名/字段名用物理表名/物理列名，不加 /namespace/ 前缀；
- 所有属性 bizzKey 固定 false、enable 固定 true；
- date→date、datetime/timestamp→timestamp，其余按 int/double/boolean/varchar；
- 关系两端物理表 + 连接字段（外键列 → object_id）；
- 类只取本体对象，不把自动生成的 link 表塞进 classList；
- 系统元数据表（_datagov_*）不进入 classList。
"""
import pytest

from app.targets.sql.relational_jsonrule import build_relational_jsonrule


def _ontology():
    return {
        "classes": [
            {
                "entity_key": "customer",
                "class_name": "customer",
                "class_alias": "客户",
                "description": "客户档案",
                "attributes": [
                    {"field_name": "customer_no", "attr_key": "customer_no", "alias": "客户编号", "canonical_type": "string"},
                    {"field_name": "birthday", "attr_key": "birthday", "alias": "生日", "canonical_type": "date"},
                    {"field_name": "created_at", "attr_key": "created_at", "alias": "创建时间", "canonical_type": "datetime"},
                    {"field_name": "score", "attr_key": "score", "alias": "积分", "canonical_type": "int"},
                    {"field_name": "balance", "attr_key": "balance", "alias": "余额", "canonical_type": "double"},
                    {"field_name": "active", "attr_key": "active", "alias": "是否活跃", "canonical_type": "boolean"},
                ],
            },
            {
                "entity_key": "organization",
                "class_name": "organization",
                "class_alias": "组织",
                "attributes": [
                    {"field_name": "name", "attr_key": "name", "alias": "组织名", "canonical_type": "string"},
                ],
            },
        ],
        "relationships": [
            {
                "relationship_key": "customer_belongs_to_organization",
                "from_class": "customer",
                "to_class": "organization",
                "cardinality": "many_to_one",
                "relation_alias": "归属",
                "description": "客户所属的组织机构，用于按组织维度统计客户",
                "materialization_mode": "source_backed",
                "materialization_status": "validated",
            },
        ],
    }


def test_builds_physical_table_and_column_names_without_namespace():
    jsonrule, summary = build_relational_jsonrule(_ontology())

    assert jsonrule["classList"] == ["customer", "organization"]
    names = [item["name"] for item in jsonrule["classDefs"]]
    assert names == ["customer", "organization"]
    # 类名不带 /namespace/ 前缀
    assert all(not name.startswith("/") for name in jsonrule["classList"])
    assert summary["class_count"] == 2


def test_attributes_are_physical_columns_with_fixed_flags():
    jsonrule, _summary = build_relational_jsonrule(_ontology())

    customer = jsonrule["classDefs"][0]
    attrs = {item["name"]: item for item in customer["attrs"]}

    # object_id 主键列 + 所有属性列都在
    assert "object_id" in attrs
    assert "customer_no" in attrs

    for attr in attrs.values():
        assert attr["bizzKey"] is False
        assert attr["enable"] is True


def test_type_mapping_date_and_datetime_are_separated():
    jsonrule, _summary = build_relational_jsonrule(_ontology())

    customer = jsonrule["classDefs"][0]
    attrs = {item["name"]: item for item in customer["attrs"]}

    assert attrs["object_id"]["type"] == "varchar"
    assert attrs["customer_no"]["type"] == "varchar"
    assert attrs["birthday"]["type"] == "date"
    assert attrs["created_at"]["type"] == "timestamp"
    assert attrs["score"]["type"] == "int"
    assert attrs["balance"]["type"] == "double"
    assert attrs["active"]["type"] == "boolean"


def test_relationship_uses_physical_tables_and_join_columns():
    jsonrule, summary = build_relational_jsonrule(_ontology())

    rels = jsonrule["relationshipDefs"]
    # many_to_one：owner=source(customer)，外键列 organization_id 引用 organization.object_id
    relation = next(iter(rels.values()))
    assert relation["fromClass"] == "customer"
    assert relation["toClass"] == "organization"
    from app.targets.sql.model import relation_rid_column
    assert relation["fromField"] == relation_rid_column("customer_belongs_to_organization")
    assert relation["toField"] == "object_id"
    assert "relationType" not in relation
    # JSONRule 的关系 desc 取中文关系名，不能塞完整描述。
    assert relation["desc"] == "归属"
    assert summary["relationship_count"] == 1


def test_many_to_many_does_not_add_link_table_as_class():
    ontology = _ontology()
    ontology["classes"].append({
        "entity_key": "tag",
        "class_name": "tag",
        "class_alias": "标签",
        "attributes": [{"field_name": "name", "attr_key": "name", "canonical_type": "string"}],
    })
    ontology["relationships"].append({
        "relationship_key": "customer_has_tag",
        "from_class": "customer",
        "to_class": "tag",
        "cardinality": "many_to_many",
        "relation_alias": "拥有标签",
        "materialization_mode": "source_backed",
        "materialization_status": "validated",
    })

    jsonrule, summary = build_relational_jsonrule(ontology)

    assert jsonrule["classList"][:3] == ["customer", "organization", "tag"]
    assert all(not name.endswith("_link") for name in jsonrule["classList"])
    assert summary["business_class_count"] == 3 and summary["query_table_count"] == 4
    assert len(jsonrule["relationshipDefs"]) == 3
    assert summary["relationship_cardinalities"] == {
        "customer_belongs_to_organization": "many_to_one",
        "customer_has_tag": "many_to_many",
    }
    assert all("cardinality" not in definition for definition in jsonrule["relationshipDefs"].values())


def test_relationship_desc_ignores_full_description():
    ontology = _ontology()
    ontology["relationships"][0]["description"] = ""

    jsonrule, _summary = build_relational_jsonrule(ontology)

    relation = next(iter(jsonrule["relationshipDefs"].values()))
    assert relation["desc"] == "归属"


def test_excludes_internal_metadata_tables():
    jsonrule, _summary = build_relational_jsonrule(_ontology())

    assert all(not name.startswith("_datagov_") for name in jsonrule["classList"])


def test_each_class_has_exactly_one_primary_key():
    """直连形态要表达主键/外键：每类恰好一个 primaryKey=true（ontomap 规范）。"""

    jsonrule, _summary = build_relational_jsonrule(_ontology())

    for class_def in jsonrule["classDefs"]:
        keys = [attr["name"] for attr in class_def["attrs"] if attr.get("primaryKey")]
        assert keys == ["object_id"], class_def["name"]


def test_link_table_is_not_a_physical_ontomap_class():
    """关系由本体关系定义表达，不再额外生成 link 类型。"""

    ontology = _ontology()
    ontology["classes"].append({
        "entity_key": "tag",
        "class_name": "tag",
        "class_alias": "标签",
        "attributes": [{"field_name": "name", "attr_key": "name", "canonical_type": "string"}],
    })
    ontology["relationships"].append({
        "relationship_key": "customer_has_tag",
        "from_class": "customer",
        "to_class": "tag",
        "cardinality": "many_to_many",
        "relation_alias": "拥有标签",
        "materialization_mode": "source_backed",
        "materialization_status": "validated",
    })

    jsonrule, _summary = build_relational_jsonrule(ontology)

    assert all(item["name"] != "customer_tag_link" for item in jsonrule["classDefs"])


def test_relationship_uses_ontology_endpoints_without_namespace():
    """直连关系只使用本体两端，类名不带 /namespace 前缀。"""

    jsonrule, _summary = build_relational_jsonrule(_ontology())

    for relation in jsonrule["relationshipDefs"].values():
        assert relation["fromClass"] in jsonrule["classList"]
        assert relation["toClass"] in jsonrule["classList"]
        assert not relation["fromClass"].startswith("/")
        assert not relation["toClass"].startswith("/")
        # 直连口径不放 M3 图谱的多余键
        assert "relationType" not in relation and "predicate" not in relation
    assert all(not item["name"].startswith("_datagov_") for item in jsonrule["classDefs"])

"""系统生成身份属性名撞保留列 object_id：放行，但只放行自证的那一种。

来源：154 线上项目 52（内蒙BOC演示）2026-11-26 报
`sql_attribute_column_collision: alarm_knowledge_match.object_id -> object_id`。
计划是 legacy 发布绑定、且不带 ontology 级 identity_attribute_contract，
但属性自身声明了 system_generated + identity-attribute-rid/v1。
"""

import pytest

from app.targets.sql.model import compile_sql_target_model

RID = "identity-attribute-rid/v1"


def _legacy_plan(attribute):
    return {
        "project_id": 52,
        "ontology": {
            "publish_namespace": "project_52_ontology",
            "published_release_binding": {
                "contract": "published-release-binding/v1",
                "execution_contract": "legacy-published/v1",
                "candidate_id": 7,
                "project_id": 52,
                "snapshot_id": 9,
                "content_hash": "x",
            },
            "release_candidate_id": 7,
            "release_candidate_status": "published",
            "validation_snapshot_id": 9,
            "release_content_hash": "x",
            "classes": [{
                "class_name": "alarm_knowledge_match",
                "attributes": [attribute, {"field_name": "match_id", "canonical_type": "string"}],
            }],
            "relationships": [],
        },
        "mapping": {"rules": []},
        "sources": [],
    }


LEGACY_RID_ATTRIBUTE = {
    "attr_key": "object_id",
    "field_name": "object_id",
    "canonical_type": "string",
    "required": True,
    "generation_spec": {"system_generated": True, "identity_attribute_contract": RID},
}

PLAIN_BUSINESS_ATTRIBUTE = {
    "attr_key": "object_id",
    "field_name": "object_id",
    "canonical_type": "string",
}


def test_legacy_plan_accepts_self_declared_rid_identity_attribute():
    model = compile_sql_target_model(_legacy_plan(LEGACY_RID_ATTRIBUTE))
    table = model.tables["alarm_knowledge_match"]
    assert "object_id" in table.identity_attributes
    assert table.attribute_columns["object_id"] == "object_id"


def test_business_attribute_named_object_id_still_rejected():
    """没有身份契约声明的普通业务属性不能白占主键列。"""

    with pytest.raises(ValueError, match="sql_attribute_column_collision: alarm_knowledge_match.object_id"):
        compile_sql_target_model(_legacy_plan(PLAIN_BUSINESS_ATTRIBUTE))

"""Validation writes accept the documented minimal item contract."""

from app.schemas.business_question import OntologyQuestionValidateRequest


def test_validation_item_defaults_coverage_and_normalizes_minimal_evidence():
    request = OntologyQuestionValidateRequest.model_validate({
        "project_id": 1,
        "ontology_version_id": 7,
        "target_question_ids": ["bq_1"],
        "validation_items": [{
            "question_id": "bq_1",
            "validation_status": "partially_answerable",
            "answerability_score": 0.58,
            "ambiguity_notes": ["净实收口径未定义", "自然周口径未定义"],
            "evidence_path": [{
                "entity_key": "retail_order",
                "attribute_key": "sold_at",
                "attribute_alias": "销售单创建时间",
                "mapping_id": "map_1",
            }],
        }],
    })

    item = request.validation_items[0]
    assert item.coverage_score == 0.58
    assert item.ambiguity_notes == "净实收口径未定义\n自然周口径未定义"
    assert item.evidence_path == [
        {
            "type": "object",
            "entity": "retail_order",
            "title": "retail_order",
            "status": "supported",
        },
        {
            "entity_key": "retail_order",
            "attribute_key": "sold_at",
            "attribute_alias": "销售单创建时间",
            "mapping_id": "map_1",
            "entity": "retail_order",
            "attribute": "sold_at",
            "type": "attribute",
            "title": "销售单创建时间",
            "status": "supported",
        },
    ]

"""V2.0 governance metadata carrier: model/schema acceptance and API response exposure."""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.models import OntologyAttribute, OntologyEntity, OntologyRelationship
from app.schemas_base import (
    OntologyAttributeCreate,
    OntologyAttributeUpdate,
    OntologyClassCreate,
    OntologyClassUpdate,
    OntologyRelationCreate,
    OntologyRelationUpdate,
)


GOVERNANCE = {
    "synonyms": ["客户主体", "合同相对方"],
    "owner": "销售运营部",
    "model_tier": "core",
    "core_locked": True,
    "capability_tags": ["可审批"],
    "lifecycle": {"state_attributes": ["处理状态"], "history_source": "approval_history"},
}


def test_governance_spec_columns_exist_on_all_three_ontology_models():
    for model in (OntologyEntity, OntologyAttribute, OntologyRelationship):
        assert model.__table__.c.governance_spec.nullable is True


def test_class_attribute_relation_create_and_update_accept_governance_spec():
    cls = OntologyClassCreate(
        ontology_id=1, class_name="Customer", class_alias="客户", governance_spec=GOVERNANCE,
    )
    assert cls.governance_spec["owner"] == "销售运营部"
    assert OntologyClassUpdate(governance_spec={"core_locked": True}).governance_spec

    attr = OntologyAttributeCreate(
        class_id=1, name="status", alias="处理状态", governance_spec={"owner": "运营部"},
    )
    assert attr.governance_spec["owner"] == "运营部"
    assert OntologyAttributeUpdate(governance_spec={"owner": "运营部"}).governance_spec

    rel = OntologyRelationCreate(
        ontology_id=1, edge_name="owns", edge_alias="持有", from_class="Person", to_class="Certificate",
        governance_spec={"synonyms": ["拥有"]},
    )
    assert rel.governance_spec["synonyms"] == ["拥有"]
    assert OntologyRelationUpdate(governance_spec={"synonyms": ["拥有"]}).governance_spec


def test_class_and_attribute_response_builders_carry_governance_spec():
    from app.api.ontology.crud import _attribute_response, _class_response

    now = datetime.now(timezone.utc)
    cls = _class_response(
        ontology_id=1,
        entity={
            "id": 1, "name_en": "Customer", "name_zh": "客户", "entity_type": "business_entity",
            "description": "客户", "created_at": now, "updated_at": now, "governance_spec": GOVERNANCE,
        },
        attributes=[],
    )
    assert cls.governance_spec == GOVERNANCE

    attr = _attribute_response(
        class_id=1,
        attr={
            "id": 2, "name_en": "status", "name_zh": "处理状态", "data_type": "string",
            "description": "处理状态", "created_at": now, "updated_at": now,
            "governance_spec": {"owner": "运营部", "synonyms": ["工单状态"]},
        },
    )
    assert attr.governance_spec["owner"] == "运营部"


def test_governance_spec_normalizes_synonyms_and_rejects_invalid_contracts():
    cls = OntologyClassCreate(
        ontology_id=1, class_name="Customer", class_alias="客户",
        governance_spec={"synonyms": "客户主体，合同相对方; 甲方", "capability_tags": "可审批, 可归档", "model_tier": "core"},
    )
    assert cls.governance_spec["synonyms"] == ["客户主体", "合同相对方", "甲方"]
    assert cls.governance_spec["capability_tags"] == ["可审批", "可归档"]
    with pytest.raises(ValidationError):
        OntologyClassCreate(
            ontology_id=1, class_name="Customer", class_alias="客户",
            governance_spec={"model_tier": "super-core"},
        )
    with pytest.raises(ValidationError):
        OntologyAttributeUpdate(governance_spec={"core_locked": "yes"})
    assert OntologyClassUpdate(governance_spec=None).governance_spec is None

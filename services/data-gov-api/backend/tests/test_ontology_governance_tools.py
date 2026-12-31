"""The data-gov write_ontology AI tool must not drop V2 governance metadata."""

import inspect
from types import SimpleNamespace

from services.tools.adapters.ontology import (
    _core_lock_entity_issues,
    _core_lock_relationship_issues,
    _normalize_attribute_write_inputs,
    _normalize_entity_write_inputs,
    _normalize_governance_specs,
    _normalize_relationship_write_inputs,
    adapter_batch_write_ontology,
)


GOVERNANCE = {"owner": "业务部", "synonyms": ["客户", "客户主体"], "model_tier": "core"}


def test_single_write_tool_input_normalizers_preserve_governance_spec():
    entity = _normalize_entity_write_inputs([{"entity_key": "Customer", "governance_spec": GOVERNANCE}], set())[0][0]
    attribute = _normalize_attribute_write_inputs([{"attr_key": "status", "governance_spec": GOVERNANCE}], set())[0][0]
    relationship = _normalize_relationship_write_inputs(
        [{"relationship_key": "owns", "governance_spec": GOVERNANCE}]
    )[0][0]
    assert entity["governance_spec"] == GOVERNANCE
    assert attribute["governance_spec"] == GOVERNANCE
    assert relationship["governance_spec"] == GOVERNANCE


def test_batch_write_allowlists_keep_governance_spec():
    source = inspect.getsource(adapter_batch_write_ontology)
    assert '**({"governance_spec": item["governance_spec"]} if "governance_spec" in item else {})' in source
    assert '**({"governance_spec": attr["governance_spec"]} if "governance_spec" in attr else {})' in source
def test_native_governance_spec_normalization_and_invalid_contracts():
    items, issues = _normalize_governance_specs([
        {"entity_key": "Customer", "governance_spec": {
            "synonyms": "客户主体，合同相对方; 甲方", "capability_tags": "可审批, 可归档",
            "model_tier": "core", "core_locked": True, "owner": "业务部",
        }},
    ], "entity")
    assert issues == []
    assert items[0]["governance_spec"]["synonyms"] == ["客户主体", "合同相对方", "甲方"]
    assert items[0]["governance_spec"]["capability_tags"] == ["可审批", "可归档"]
    for bad in (
        {"model_tier": "super-core"},
        {"core_locked": "yes"},
        {"lifecycle": {"state_attributes": ["处理状态", 3]}},
        {"lifecycle": {"history_source": 12}},
    ):
        _items, problems = _normalize_governance_specs([
            {"entity_key": "Customer", "governance_spec": bad},
        ], "entity")
        assert problems, bad


def test_core_locked_entity_and_relationship_constraints_block_structural_changes():
    existing = {
        "Customer": SimpleNamespace(
            entity_key="Customer", entity_type="business_entity", name_en="Customer", name_zh="客户",
            source_refs=[], governance_spec={"owner": "业务部", "model_tier": "core", "core_locked": True},
        ),
    }
    assert _core_lock_entity_issues(existing, [{"entity_key": "Customer", "description": "补充说明"}]) == []
    assert _core_lock_entity_issues(existing, [{"entity_key": "Customer", "entity_type": "other"}])
    assert _core_lock_entity_issues(existing, [{"entity_key": "Customer", "name_zh": "客户改名"}])
    assert _core_lock_entity_issues(existing, [{"entity_key": "Customer", "governance_spec": {"owner": "新负责人"}}])
    assert _core_lock_entity_issues(existing, [{"entity_key": "Customer", "governance_spec": {"core_locked": False}}])

    entity_by_key = {
        "Customer": SimpleNamespace(id=1, entity_key="Customer", governance_spec={"core_locked": True}),
        "Order": SimpleNamespace(id=2, entity_key="Order", governance_spec={}),
    }
    existing_rel = SimpleNamespace(relationship_key="owns", source_entity_id=1, target_entity_id=2,
                                    predicate_zh="拥有", predicate_en="owns", relationship_definition={})
    assert _core_lock_relationship_issues(entity_by_key, [existing_rel], [{
        "relationship_key": "owns", "source_entity_key": "Customer", "target_entity_key": "Order",
        "predicate_zh": "拥有", "predicate_en": "owns", "description": "补充关系说明",
    }]) == []
    assert _core_lock_relationship_issues(entity_by_key, [existing_rel], [{
        "relationship_key": "owns", "source_entity_key": "Customer", "target_entity_key": "Order",
        "predicate_zh": "持有", "predicate_en": "holds",
    }])
    assert _core_lock_relationship_issues(entity_by_key, [], [{
        "relationship_key": "customer_orders", "source_entity_key": "Customer", "target_entity_key": "Order",
        "predicate_zh": "下单", "predicate_en": "places",
    }])
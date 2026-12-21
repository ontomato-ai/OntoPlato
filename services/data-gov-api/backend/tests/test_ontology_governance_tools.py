"""The data-gov write_ontology AI tool must not drop V2 governance metadata."""

import inspect

from services.tools.adapters.ontology import (
    _normalize_attribute_write_inputs,
    _normalize_entity_write_inputs,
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

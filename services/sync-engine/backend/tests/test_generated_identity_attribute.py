"""Generated identity properties are the complete authoritative object RID."""
from copy import deepcopy
import hashlib
from pathlib import Path

import pytest

from app.pipeline.identity_attribute_contract import (
    IDENTITY_ATTRIBUTE_CONTRACT_VERSION,
    generated_identity_plan_issues,
    identity_attribute_contract_issues,
    identity_step_params,
    is_generated_identity_attribute,
)
from app.pipeline.mapping_ir import MappingIRContractError, MappingIRExecutor, _apply_step


def _plan():
    identity = {"primary_source_table": "ORDERS", "source_key_fields": ["TENANT", "LEGACY", "VERSION"],
                "id_expression": "{namespace}_Order:hash_v1(ORDERS.TENANT,ORDERS.LEGACY,ORDERS.VERSION)"}
    def mapping(field, target, steps=None):
        return {"mapping_definition_id": target, "status": "ready", "mapping_ir": {
            "target_ref": {"entity_key": "Order", "field_name": target, "canonical_type": "string"},
            "source_refs": [{"datasource_id": 1, "table_name": "ORDERS", "field_name": field}],
            "execution_plan": steps or [], "error_policy": {"on_failure": "quarantine"}}}
    return {"ontology": {"publish_namespace": "owned", "identity_value_contract": "typed-numeric/v2",
                          "identity_attribute_contract": IDENTITY_ATTRIBUTE_CONTRACT_VERSION,
                          "classes": [{"class_name": "Order", "identity_rule": identity,
                                       "source_refs": [{"datasource_id": 1, "table_name": "ORDERS"}],
                                       "attributes": [{"attr_key": "system_id", "generation_rule_ref": "identity_rule"},
                                                      {"attr_key": "id"}]}], "relationships": []},
            "mapping": {"contract": "mapping-ir-bundle/v1", "rules": [
                mapping("TENANT", "system_id", [{"type": "identity", "params": identity_step_params(
                    identity_rule=identity, entity_key="Order", namespace="owned")}]),
                mapping("BUSINESS_ID", "id"), mapping("VERSION", "version")]},
            "sources": [{"scan_id": "orders", "datasource_id": 1, "table_name": "ORDERS"}]}


def test_full_identity_property_equals_object_rid_with_one_render(monkeypatch):
    import app.pipeline.mapping_ir as runtime
    render = runtime._render_expression
    rendered = []
    def spy(*args, **kwargs):
        rendered.append(args[0])
        return render(*args, **kwargs)
    monkeypatch.setattr(runtime, "_render_expression", spy)
    output = MappingIRExecutor(_plan()).transform_row(scan_id="orders", row={"TENANT": 1, "LEGACY": "A", "VERSION": 2, "BUSINESS_ID": "manual-007"}, row_index=0)
    assert not output.failures
    record = output.objects[0]
    # Independent public codec, not a second execution of the mapping engine.
    payload = b'{"algorithm":"sha256-128-v1","values":[1,"A",2]}'
    expected = "owned_Order:" + hashlib.sha256(payload).hexdigest()[:32]
    assert record.object_id == record.values["system_id"] == expected
    assert record.values["id"] == "manual-007"
    assert record.values["version"] == "2"
    assert len(rendered) == 1


def test_generated_identity_opcode_is_full_identity_but_plain_identity_is_scalar():
    params = _plan()["mapping"]["rules"][0]["mapping_ir"]["execution_plan"][0]["params"]
    value = _apply_step(2, {"type": "identity", "params": params}, {"TENANT": 1, "LEGACY": "A", "VERSION": 2})
    assert value.startswith("owned_Order:") and value != "2"
    assert _apply_step("manual", {"type": "identity"}, {}) == "manual"


@pytest.mark.parametrize("failure", ["missing_contract", "multiple_writers", "old_scalar", "changed_rule", "missing_component"])
def test_old_or_incomplete_generated_plan_rejected_before_rows(failure):
    plan = _plan()
    rule = plan["mapping"]["rules"][0]
    if failure == "missing_contract":
        plan["ontology"].pop("identity_attribute_contract")
    elif failure == "multiple_writers":
        plan["mapping"]["rules"].append(deepcopy(rule))
    elif failure == "old_scalar":
        rule["mapping_ir"]["execution_plan"] = [{"type": "type_cast", "params": {"target_type": "string"}}]
    elif failure == "changed_rule":
        rule["mapping_ir"]["execution_plan"][0]["params"]["identity_rule"]["id_expression"] = "{ORDERS.VERSION}"
    else:
        rule["mapping_ir"]["execution_plan"][0]["params"]["fields"].pop()
    with pytest.raises(MappingIRContractError, match="generated_identity_attribute_upgrade_required"):
        MappingIRExecutor(plan)


def test_authoring_bundle_does_not_require_runtime_stamp_and_source_field_aliases_are_equivalent():
    plan = _plan()
    plan["ontology"].pop("identity_attribute_contract")
    params = plan["mapping"]["rules"][0]["mapping_ir"]["execution_plan"][0]["params"]
    params["identity_rule"]["source_columns"] = params["identity_rule"].pop("source_key_fields")
    assert identity_attribute_contract_issues(plan["ontology"], plan["mapping"]) == []
    assert generated_identity_plan_issues(plan)[0]["reason"] == "plan_contract_missing"


def test_manual_primary_named_id_is_not_a_generation_marker():
    assert not is_generated_identity_attribute({"attr_key": "id", "is_primary_key": True})
    assert not is_generated_identity_attribute({"attr_key": "id", "generation_spec": {"system_generated": True}})
    assert is_generated_identity_attribute({"attr_key": "other", "generation_spec": {
        "system_generated": True, "identity_attribute_contract": IDENTITY_ATTRIBUTE_CONTRACT_VERSION}})


def test_contract_mirror_is_byte_identical():
    root = Path(__file__).resolve().parents[3]
    assert (root / "backend/services/generated_identity_attribute_contract.py").read_bytes() == (
        root / "data-sync-service/backend/app/pipeline/identity_attribute_contract.py").read_bytes()

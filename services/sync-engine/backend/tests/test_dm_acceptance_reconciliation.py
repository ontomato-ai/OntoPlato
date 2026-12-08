"""Independent acceptance oracle keeps composite tuples and exact values."""
from collections import Counter
from decimal import Decimal
import hashlib
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("dm_reconciliation", Path(__file__).resolve().parents[3] / "scripts/e2e/standard_sync_dm_reconciliation.py")
oracle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oracle)


def test_decimal_oracle_never_uses_context_limited_normalize_or_float():
    exact = "12345678901234567890.123456789012345678"
    assert oracle.value_token({"$decimal": exact}) == exact
    assert oracle.value_token({"$decimal": "1.0000"}) == "1"
    assert oracle.value_token(9223372036854775800) == "9223372036854775800"


def test_public_hash_codec_keeps_all_three_arguments_and_typed_values():
    expression = "{namespace}_vendor:hash_v1(SUPPLIER.TENANT_ID,SUPPLIER.SUPPLIER_CODE,SUPPLIER.VERSION)"
    encoded = b'{"algorithm":"sha256-128-v1","values":[1,"A",2]}'
    expected = "owned_vendor:" + hashlib.sha256(encoded).hexdigest()[:32]
    kwargs = {"namespace": "owned", "class_key": "vendor", "table": "SUPPLIER"}
    row = {"TENANT_ID": 1, "SUPPLIER_CODE": "A", "VERSION": 2}
    assert oracle.declared_rid(expression, row=row, **kwargs) == expected
    assert oracle.declared_rid(expression, row={**row, "VERSION": 3}, **kwargs) != expected
    assert oracle.declared_rid(expression, row={**row, "TENANT_ID": "1"}, **kwargs) != expected
    assert oracle.declared_rid(expression, row={**row, "TENANT_ID": {"$decimal": "1.000"}}, **kwargs) == expected


def test_endpoint_multiset_oracle_detects_wrong_tenant_despite_equal_counts():
    expected = Counter([("1", "42", "1", "1", "S1"), ("2", "42", "1", "2", "S1")])
    wrong = Counter([("1", "42", "1", "2", "S1"), ("2", "42", "1", "2", "S1")])
    assert sum(expected.values()) == sum(wrong.values())
    assert oracle.digest_counter(expected) != oracle.digest_counter(wrong)
    assert oracle.digest_counter(Counter({("1",): 2})) != oracle.digest_counter(Counter({("1",): 1}))


def test_roles_match_explicit_join_fields_rather_than_names_or_class_pair():
    classes = {"x": {"source_table": "PROCUREMENT_ORDER"}, "y": {"source_table": "STAFF"}}
    aliases = {"x": "x", "y": "y"}
    facts = [{"role": role, "from_table": "PROCUREMENT_ORDER", "to_table": "STAFF", "joins": [[field, "STAFF_NO"]]}
             for role, field in (("requester", "REQUESTER_NO"), ("approver", "APPROVER_NO"))]
    relations = [{"relationship_key": key, "from_class": "x", "to_class": "y", "relationship_rule": {"join_condition": f"PROCUREMENT_ORDER.{field} = STAFF.STAFF_NO"}}
                 for key, field in (("unrelated_label_1", "REQUESTER_NO"), ("unrelated_label_2", "APPROVER_NO"))]
    assert oracle.match_role(facts[0], relations, classes, aliases)["relation"]["relationship_key"] == "unrelated_label_1"
    assert oracle.match_role(facts[1], relations, classes, aliases)["relation"]["relationship_key"] == "unrelated_label_2"


def test_composite_role_requires_every_declared_and_clause():
    classes = {"x": {"source_table": "PROCUREMENT_ORDER"}, "y": {"source_table": "SUPPLIER"}}
    fact = {"role": "supplier", "from_table": "PROCUREMENT_ORDER", "to_table": "SUPPLIER", "joins": [["TENANT_ID", "TENANT_ID"], ["SUPPLIER_CODE", "SUPPLIER_CODE"]]}
    relation = {"relationship_key": "r", "from_class": "x", "to_class": "y", "relationship_rule": {"join_condition": "PROCUREMENT_ORDER.SUPPLIER_CODE=SUPPLIER.SUPPLIER_CODE"}}
    with pytest.raises(AssertionError):
        oracle.match_role(fact, [relation], classes, {"x": "x", "y": "y"})
    relation["relationship_rule"]["join_condition"] += " AND PROCUREMENT_ORDER.TENANT_ID=SUPPLIER.TENANT_ID"
    assert oracle.match_role(fact, [relation], classes, {"x": "x", "y": "y"})["relation"] is relation


def test_model_keys_come_from_persisted_bindings_not_source_table_name():
    plan = {"ontology": {"classes": [{"entity_key": "DifferentTechnicalKey", "identity_rule": {"datasource_id": 1008, "primary_source_table": "SUPPLIER"}, "source_refs": []}]},
            "mapping": {"rules": [{"mapping_ir": {"mapping_type": "direct", "source_refs": [{"datasource_id": 1008, "table_name": "SUPPLIER", "field_name": "SUPPLIER_CODE"}],
                "target_ref": {"entity_key": "DifferentTechnicalKey", "field_name": "BusinessCode"}}}]}}
    manifest = {"main_tables": [{"table": "SUPPLIER"}], "view": {"table": "ORDER_OPEN_V"}}
    classes, tables, _ = oracle.build_bindings(plan, 1008, manifest)
    assert tables == {"SUPPLIER": ["DifferentTechnicalKey"]}
    assert classes["DifferentTechnicalKey"]["fields"]["SUPPLIER_CODE"]["column"] == "business_code"
    plan["ontology"]["classes"][0]["identity_rule"]["datasource_id"] = 9999
    with pytest.raises(AssertionError, match="another source"):
        oracle.build_bindings(plan, 1008, manifest)


def test_zero_bridge_still_requires_every_independent_join_clause():
    fact = {"role": "zero", "from_table": "ORDERS", "to_table": "ITEM", "driver_table": "BRIDGE",
            "tuple_sql": 'SELECT L."TENANT",R."CODE" FROM "S"."BRIDGE" B JOIN "S"."ORDERS" L ON B."TENANT"=L."TENANT" AND B."ORDER_NO"=L."ORDER_NO" JOIN "S"."ITEM" R ON B."TENANT"=R."TENANT" AND B."ITEM_CODE"=R."CODE"'}
    classes = {"o": {"source_table": "ORDERS"}, "i": {"source_table": "ITEM"}}
    relation = {"relationship_key": "r", "from_class": "o", "to_class": "i", "relationship_rule": {
        "materialization_driver": {"table": "BRIDGE"},
        "join_condition": "BRIDGE.ORDER_NO=ORDERS.ORDER_NO AND BRIDGE.ITEM_CODE=ITEM.CODE"}}
    with pytest.raises(AssertionError):
        oracle.match_role(fact, [relation], classes, {"o": "o", "i": "i"})
    relation["relationship_rule"]["join_condition"] += " AND BRIDGE.TENANT=ORDERS.TENANT AND BRIDGE.TENANT=ITEM.TENANT"
    assert oracle.match_role(fact, [relation], classes, {"o": "o", "i": "i"})["relation"] is relation


def test_extra_modeled_bridge_roles_are_reconciled_from_independent_fixture_legs():
    fact = {"role": "direct_bridge", "from_table": "ORDERS", "to_table": "ITEM", "driver_table": "BRIDGE",
            "tuple_sql": 'SELECT L."TENANT",R."CODE" FROM "S"."BRIDGE" B JOIN "S"."ORDERS" L ON B."TENANT"=L."TENANT" AND B."ORDER_NO"=L."ORDER_NO" JOIN "S"."ITEM" R ON B."TENANT"=R."TENANT" AND B."ITEM_CODE"=R."CODE"'}
    classes = {key: {"source_table": table} for key, table in [("o", "ORDERS"), ("i", "ITEM"), ("b", "BRIDGE")]}
    def relation(key, source, target, joins):
        return {"relationship_key": key, "from_class": source, "to_class": target, "relationship_rule": {
            "materialization_driver": {"table": "BRIDGE"}, "join_condition": joins}}
    order_leg = "BRIDGE.TENANT=ORDERS.TENANT AND BRIDGE.ORDER_NO=ORDERS.ORDER_NO"
    item_leg = "BRIDGE.TENANT=ITEM.TENANT AND BRIDGE.ITEM_CODE=ITEM.CODE"
    relations = [relation("required", "o", "i", order_leg + " AND " + item_leg),
                 relation("extra_order", "b", "o", order_leg), relation("extra_item", "b", "i", item_leg)]
    manifest = {"relationship_facts": [fact], "users": {"source": {"schema": "S"}},
                "main_identity": {"ORDERS": ["TENANT", "ORDER_NO"], "ITEM": ["TENANT", "CODE"], "BRIDGE": ["TENANT", "ORDER_NO", "ITEM_CODE"]}}
    extra = oracle.supplemental_bridge_facts(manifest, relations, classes, {key: key for key in classes})
    assert len(extra) == 2 and {value["to_table"] for value in extra} == {"ORDERS", "ITEM"}
    order = next(value for value in extra if value["to_table"] == "ORDERS")
    assert 'L."TENANT"=R."TENANT"' in order["tuple_sql"] and 'L."ORDER_NO"=R."ORDER_NO"' in order["tuple_sql"]
    relations[1]["relationship_rule"]["join_condition"] = "BRIDGE.ORDER_NO=ORDERS.ORDER_NO"
    with pytest.raises(AssertionError):
        oracle.supplemental_bridge_facts(manifest, relations, classes, {key: key for key in classes})


def test_unmodeled_empty_table_cannot_be_hidden_in_summary():
    manifest = {"main_tables": [{"table": "FACT"}, {"table": "EMPTY"}, {"table": "BRIDGE"}],
                "relationship_facts": [{"driver_table": "BRIDGE"}], "view": {"table": "V"}}
    disposition = {"V": {"decision": "covered_by_base_object", "source_table": "FACT", "reason": "same rows", "evidence_ref": "actual-ui-message"}}
    with pytest.raises(AssertionError, match="including empty tables"):
        oracle.validate_source_coverage(manifest, {"FACT": ["fact"]}, disposition)
    with pytest.raises(AssertionError, match="actual AI disposition"):
        oracle.validate_source_coverage(manifest, {"FACT": ["fact"], "EMPTY": ["empty"]}, {})
    assert oracle.validate_source_coverage(manifest, {"FACT": ["fact"], "EMPTY": ["empty"]}, disposition)["pure_relationship_sources"] == ["BRIDGE"]


def test_generated_id_property_and_original_key_property_are_both_checked():
    identity = {"datasource_id": 1008, "primary_source_table": "SUPPLIER", "source_key_fields": ["TENANT_ID"], "id_expression": "supplier:{SUPPLIER.TENANT_ID}"}
    plan = {"ontology": {"classes": [{"entity_key": "supplier", "identity_rule": identity,
        "attributes": [{"attr_key": "id", "generation_rule_ref": "identity_rule"}, {"attr_key": "tenant_id"}]}]},
        "mapping": {"rules": [{"mapping_ir": {"mapping_type": kind, "source_refs": [{"datasource_id": 1008, "table_name": "SUPPLIER", "field_name": "TENANT_ID"}],
            "target_ref": {"entity_key": "supplier", "field_name": column}}} for column, kind in [("id", "identity"), ("tenant_id", "direct")]]}}
    plan["mapping"]["rules"][0]["mapping_ir"]["execution_plan"] = [{"type": "identity", "params": {
        "identity_attribute_contract": "identity-attribute-rid/v1", "generation_rule_ref": "identity_rule", "identity_rule": identity, "fields": ["TENANT_ID"]}}]
    classes, _, _ = oracle.build_bindings(plan, 1008, {"main_tables": [{"table": "SUPPLIER"}], "view": {"table": "V"}})
    assert classes["supplier"]["fields"]["TENANT_ID"]["column"] == "tenant_id"
    assert classes["supplier"]["generated_identity_fields"][0]["column"] == "id"
    assert classes["supplier"]["additional_fields"] == []
    binding = classes["supplier"]
    assert oracle.assert_generated_identity_values(binding, [[7]], [["supplier:7", 7, "supplier:7"]], [("TENANT_ID", {})], ["TENANT_ID"], "owned")["rows"] == 1
    with pytest.raises(AssertionError, match="complete object RID"):
        oracle.assert_generated_identity_values(binding, [[7]], [["supplier:7", 7, "7"]], [("TENANT_ID", {})], ["TENANT_ID"], "owned")
    plan["mapping"]["rules"][0]["mapping_ir"]["execution_plan"] = [{"type": "type_cast", "params": {"target_type": "string"}}]
    with pytest.raises(AssertionError, match="one full identity opcode"):
        oracle.build_bindings(plan, 1008, {"main_tables": [{"table": "SUPPLIER"}], "view": {"table": "V"}})


def test_json_oracle_keeps_numeric_tokens_and_business_strings_distinct():
    raw = '{"amountNumber":12345678901234567890.123456789012345678,"nested":{"business_key":"001","precise":"12345678901234567890.123456789012345678"}}'
    parsed = oracle.independent_json_extract(raw, {"path": "$", "as_json": True})
    assert parsed["amountNumber"] == Decimal("12345678901234567890.123456789012345678")
    assert oracle.typed_json_token(parsed["amountNumber"]) != oracle.typed_json_token(str(parsed["amountNumber"]))
    assert oracle.independent_json_extract(raw, {"path": "$.nested.business_key"}) == "001"
    assert oracle.independent_json_extract("bad-json", {"path": "$"}) is None
    with pytest.raises(AssertionError, match="Unsupported independent JSON path"):
        oracle.independent_json_extract(raw, {"path": "$.nested[*]"})


def test_unknown_mapping_operation_cannot_be_silently_omitted():
    plan = {"ontology": {"classes": [{"entity_key": "x", "identity_rule": {"datasource_id": 1008, "primary_source_table": "T"}}]},
        "mapping": {"rules": [{"mapping_ir": {"mapping_type": "mystery", "source_refs": [{"datasource_id": 1008, "table_name": "T", "field_name": "A"}],
            "target_ref": {"entity_key": "x", "field_name": "b"}, "execution_plan": [{"type": "mystery"}]}}]}}
    with pytest.raises(AssertionError, match="Unsupported transformation"):
        oracle.build_bindings(plan, 1008, {"main_tables": [{"table": "T"}], "view": {"table": "V"}})


def test_transform_reconciliation_uses_raw_json_and_live_source_dictionary():
    payload = '{"amountNumber":12345678901234567890.123456789012345678,"nested":{"business_key":"001"}}'
    class Acceptance:
        state = {"datasource_id": 1008}
        def dm_sql(self, *, role="target", queries):
            label = queries[0]["label"]
            if label == "lookup_dictionary":
                assert role == "source"
                rows = [["C1", "分类🙂"]]
            elif label == "transformation_source": rows = [["I1", payload, "C1"], ["I2", payload, "absent"]]
            else: rows = [["I1", payload, "分类🙂"], ["I2", payload, None]]
            return {"results": [{"label": label, "ok": True, "rows": rows}]}
    classes = {"item": {"source_table": "ITEM", "table": "item", "fields": {"ID": {"column": "id"}}, "transformed_fields": [
        {"column": "json_body", "source_field": "PAYLOAD", "mapping_definition_id": "json", "step": {"type": "json_extract", "params": {"path": "$", "as_json": True}}},
        {"column": "category_name", "source_field": "CATEGORY", "mapping_definition_id": "lookup", "step": {"type": "lookup_map", "params": {"datasource_id": 1008, "table": "CATEGORY", "match_field": "CODE", "return_field": "NAME"}}}]}}
    results = oracle.reconcile_transformed_fields(Acceptance(), classes, {"ITEM": ["ID"]}, "OWNED_SOURCE", "OWNED_TARGET")
    assert [item["instances_compared"] for item in results] == [2, 2]
    assert results[1]["online_dictionary_rows"] == 1


def test_bare_bridge_row_mapping_to_parent_object_is_not_silently_skipped():
    plan = {"ontology": {"classes": [{"entity_key": "order", "identity_rule": {"datasource_id": 1008, "primary_source_table": "ORDERS"}}]},
        "mapping": {"rules": [{"mapping_ir": {"mapping_type": "direct", "source_refs": [{"datasource_id": 1008, "table_name": "ORDER_TAG", "field_name": "TAG_CODE"}],
            "target_ref": {"entity_key": "order", "field_name": "tag_code"}, "execution_plan": []}}]}}
    with pytest.raises(AssertionError, match="Mapping source differs from class row source"):
        oracle.build_bindings(plan, 1008, {"main_tables": [{"table": "ORDERS"}, {"table": "ORDER_TAG"}], "view": {"table": "V"}})


def test_requested_three_mapping_cases_cannot_be_replaced_with_other_operators():
    with pytest.raises(AssertionError, match="root JSON"):
        oracle.validate_requested_transformation_coverage([])
    cases = [{"source_table": "PROCUREMENT_ORDER", "source_field": "PAYLOAD", "operation": "json_extract", "parameters": params}
        for params in [{"path": "$", "as_json": True}, {"path": "$.nested.business_key"}]]
    with pytest.raises(AssertionError, match="live CATEGORY"):
        oracle.validate_requested_transformation_coverage(cases)
    cases.append({"source_table": "ITEM", "source_field": "CATEGORY_CODE", "operation": "lookup_map", "parameters": {
        "table": "CATEGORY", "match_field": "CATEGORY_CODE", "return_field": "NAME"}})
    oracle.validate_requested_transformation_coverage(cases)


def test_old_passed_relation_evidence_cannot_authorize_acceptance():
    evidence = {"evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v1", "status": "validated",
                "relation_fetch": {"available": True, "endpoint_presence_verified": True}}
    relation = {"relationship_key": "r", "materialization_status": "validated", "evidence_refs": [evidence]}
    plan = {"ontology": {"relationships": [relation]}}
    with pytest.raises(AssertionError, match="Stale"):
        oracle.assert_current_relation_evidence(plan)
    evidence["contract"] = "relationship_source_validation/v2"
    assert oracle.assert_current_relation_evidence(plan)[0]["verified_endpoint_presence"] is True

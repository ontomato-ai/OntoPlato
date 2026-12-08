"""真实 registry → 角色上下文 → IR 执行器的字段授权回归。"""
from copy import deepcopy

import pytest

from app.pipeline.mapping_ir import MappingIRExecutor
from app.sources import reader_factory
from app.sources.api_relation_context import ApiRelationContextReader


@pytest.mark.parametrize("same_source", [False, True])
@pytest.mark.parametrize("legacy", [False, True])
def test_registry_role_projection_preserves_o1_c1_endpoints_without_field_leak(monkeypatch, same_source, legacy):
    sources = [{"scan_id": alias, "scan_alias": alias, "datasource_id": ds,
                "table_name": "shared", "storage": "api_source",
                "schema_name": "public", "table_ref": "public.shared",
                "read_context": {"read_mode": "full"},
                "access_ref": {"resource_binding_id": ds},
                "source_ref": {"connector_key": "http_api", "resource_id": "shared"}}
               for ds, alias in [(1, "orders"), (2, "customers")]]
    if same_source:
        sources = sources[:1]
    source, target = sources[0], sources[-1]
    references = {"source_row": source, "target_row": target}
    endpoints = {"from": "{namespace}_Order:{source_row.order_id}",
                 "to": "{namespace}_Customer:{target_row.customer_id}"}
    relationship = {"relationship_key": "order_customer", "from_class": "Order", "to_class": "Customer",
        "materialization_mode": "source_backed", "materialization_status": "validated",
        "evidence_refs": [{"evidence_type": "relationship_source_validation",
            "contract": "relationship_source_validation/v2", "status": "validated",
            "relation_fetch": {"available": True, "endpoint_presence_verified": True}}],
        "relationship_rule": {"materialization_driver": {"table": "source_row", "datasource_id": 1},
            "table_sources": references, "from_id_expression": endpoints["from"], "to_id_expression": endpoints["to"]},
        "relation_fetch_spec": {"contract": "relation_fetch_spec/v1", "issues": [],
            "driver": {"table": "source_row", "datasource_id": 1}, "table_sources": references,
            "hops": [{"operator": "field_eq", "left_table": "source_row", "left_field": "account",
                      "right_table": "target_row", "right_field": "account"}], "endpoint_ids": endpoints}}
    if not legacy:
        relationship["relationship_definition"] = {"version": "object-relationship/v1", "realization": "materialize",
            "match": {"kind": "attribute_match", "conditions": [
                {"source_attribute": "account", "target_attribute": "account", "operator": "eq"}]}}
        relationship["relationship_compilation"] = {"status": "ready", "dependencies": [], "binding_digest": "digest"}
        relationship["relationship_rule"]["object_binding_digest"] = "digest"
        relationship["relation_fetch_spec"]["object_binding_digest"] = "digest"
    plan = {"project_id": 42, "sources": sources,
        "release_scope": {"api_source_dispatch_key": "dispatch", "api_source_sync": {"checkpoint_version": 1}},
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "ontology": {"publish_namespace": "ns", "identity_value_contract": "typed-numeric/v2",
            "classes": [{"class_name": name, "identity_rule": {"datasource_id": scan["datasource_id"],
                "primary_source_table": scan["scan_alias"], "scan_id": scan["scan_id"],
                "id_expression": "{namespace}_" + name + ":{" + scan["scan_alias"] + "." + field + "}"}}
                for name, scan, field in [("Order", source, "order_id"), ("Customer", target, "customer_id")]],
            "relationships": [relationship]}}
    # 两个来源故意携带另一角色的同名字段；投影不能因同表/同源而取并集。
    rows = {1: [{"order_id": "O1", "account": "A", "customer_id": "C1" if same_source else "WRONG-C", "private": "secret"}],
            2: [{"customer_id": "C1", "account": "A", "order_id": "WRONG-O", "private": "secret"}]}
    calls = []

    class TransportReader:
        def __init__(self, **kwargs):
            self.ds = kwargs["access_ref"]["datasource_id"]

        def iter_rows(self, **kwargs):
            calls.append(self.ds)
            for index, data in enumerate(rows[self.ds]):
                yield {"row_index": index, "data": deepcopy(data)}

    monkeypatch.setattr(reader_factory, "HttpApiSourceReader", TransportReader)
    registry_plan = deepcopy(plan)
    other_relationship = deepcopy(relationship)
    other_relationship["relationship_key"] = "other_relationship"
    other_relationship["relation_fetch_spec"]["endpoint_ids"]["to"] = "{target_row.private}"
    other_relationship["relationship_rule"]["to_id_expression"] = "{target_row.private}"
    registry_plan["ontology"]["relationships"].append(other_relationship)
    registry = reader_factory.build_source_reader_registry(postgres_reader=object(), project_id=42,
        plan=registry_plan, release_batch_id=8)
    reader = registry.create(source)
    assert isinstance(reader, ApiRelationContextReader)
    executor = MappingIRExecutor(plan)
    specs = executor.relation_context_specs_for_scan(source["scan_id"])
    assert len(specs) == 1
    row = next(reader.iter_rows())["data"]
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[0], relation_specs=list(specs), driver_rows={0: row})
    context = contexts[0]["order_customer"][0]
    assert context == {"source_row": {"order_id": "O1", "account": "A"},
                       "target_row": {"customer_id": "C1", "account": "A"}}
    output = executor.transform_row(scan_id=source["scan_id"], row_index=0, row=row, relation_contexts=contexts[0])
    assert output.failures == []
    assert [(edge.from_id, edge.to_id) for edge in output.relations] == [("ns_Order:O1", "ns_Customer:C1")]
    assert calls == [1, target["datasource_id"]]


def test_platform_generated_identity_renderer_matches_platform_backend():
    from app.pipeline.mapping_ir import _render_expression
    from app.pipeline.platform_object_id import platform_identity_rule, render_platform_id

    uid = "objtype_" + "b" * 32
    rule = platform_identity_rule({"primary_source_table": "account", "source_key_fields": ["account_no"]}, uid)
    rows = {"account": {"account_no": "A-001"}}
    expected = render_platform_id(rule["id_expression"], rows)
    actual = _render_expression(rule["id_expression"], namespace="unused", rows_by_table=rows, class_name="account")
    assert expected == actual
    assert expected and len(expected) == 64
    from datetime import date
    date_rule = platform_identity_rule({"primary_source_table": "account", "source_key_fields": ["created"]}, uid)
    assert render_platform_id(date_rule["id_expression"], {"account": {"created": date(2024, 1, 2)}}) == render_platform_id(
        date_rule["id_expression"], {"account": {"created": "2024-01-02"}})


def test_platform_generated_identity_reaches_materialized_object_and_rid():
    from app.pipeline.identity_attribute_contract import identity_step_params
    from app.pipeline.mapping_ir import MappingIRExecutor, _render_expression
    from app.pipeline.platform_object_id import platform_identity_rule, render_platform_id
    from test_generated_identity_attribute import _plan

    uid = "objtype_" + "c" * 32
    rule = platform_identity_rule({"primary_source_table": "ORDERS",
        "source_key_fields": ["TENANT", "LEGACY", "VERSION"]}, uid)
    plan = _plan()
    plan["ontology"]["classes"][0]["identity_rule"] = rule
    plan["mapping"]["rules"][0]["mapping_ir"]["execution_plan"] = [{
        "type": "identity", "params": identity_step_params(identity_rule=rule, entity_key="Order", namespace="owned")
    }]
    row = {"TENANT": 1, "LEGACY": "A", "VERSION": 2, "BUSINESS_ID": "manual-007"}
    output = MappingIRExecutor(plan).transform_row(scan_id="orders", row=row, row_index=0)
    assert not output.failures
    expected = render_platform_id(rule["id_expression"], {"ORDERS": row})
    assert output.objects[0].object_id == output.objects[0].values["system_id"] == expected
    # Relationship endpoints use the same renderer/codec as the object record.
    assert _render_expression(rule["id_expression"], namespace="owned", rows_by_table={"ORDERS": row},
                              class_name="Order") == expected

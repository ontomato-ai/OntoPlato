"""Full compiler regressions for source identity, not source-text assertions."""
from decimal import Decimal

import pytest

from app.pipeline.mapping_ir import MappingIRContractError, MappingIRExecutor


def _plan():
    sources = [{"scan_id": "a", "datasource_id": 7, "table_name": "items"},
               {"scan_id": "b", "datasource_id": 8, "table_name": "items"}]
    classes = [{"class_name": name,
                "source_refs": [{"datasource_id": ds, "table_name": "items"}],
                "identity_rule": {"primary_source_table": "items", "id_expression": f"{{namespace}}_{name}:{{items.id}}"}}
               for ds, name in ((7, "A"), (8, "B"))]
    rules = [{"mapping_definition_id": f"m-{ds}", "status": "ready", "mapping_ir": {
                "source_refs": [{"datasource_id": ds, "table_name": "items", "field_name": "amount"}],
                "target_ref": {"entity_key": name, "field_name": "amount", "canonical_type": "decimal"},
                "execution_plan": []}}
             for ds, name in ((7, "A"), (8, "B"))]
    return {"project_id": 1, "sources": sources,
            "ontology": {"publish_namespace": "ns", "identity_value_contract": "typed-numeric/v2", "classes": classes, "relationships": []},
            "mapping": {"contract": "mapping-ir-bundle/v1", "rules": rules}}


def test_same_table_name_in_two_datasources_routes_objects_and_values_independently():
    executor = MappingIRExecutor(_plan())
    for scan, expected in (("a", "A"), ("b", "B")):
        output = executor.transform_row(scan_id=scan, row_index=0,
            row={"id": "1", "amount": Decimal("9007199254740993.01")})
        assert output.failures == []
        assert [(item.class_name, item.object_id, item.values["amount"]) for item in output.objects] == [
            (expected, f"ns_{expected}:1", Decimal("9007199254740993.01"))]


def test_ambiguous_identity_source_fails_during_compilation():
    plan = _plan()
    plan["ontology"]["classes"][0].pop("source_refs")
    with pytest.raises(MappingIRContractError, match="不唯一"):
        MappingIRExecutor(plan)


def test_same_datasource_same_table_across_schemas_uses_qualified_source_refs():
    plan = _plan()
    for index, schema in enumerate(("sales", "audit")):
        plan["sources"][index].update(datasource_id=7, schema_name=schema, table_ref=f"{schema}.items")
        plan["ontology"]["classes"][index]["source_refs"][0].update(datasource_id=7, schema_name=schema)
        plan["mapping"]["rules"][index]["mapping_ir"]["source_refs"][0].update(datasource_id=7, schema_name=schema)
    executor = MappingIRExecutor(plan)
    assert executor.transform_row(scan_id="a", row_index=0, row={"id": "1", "amount": 3}).objects[0].class_name == "A"
    assert executor.transform_row(scan_id="b", row_index=0, row={"id": "2", "amount": 4}).objects[0].class_name == "B"
    plan["mapping"]["rules"][0]["mapping_ir"]["source_refs"][0].pop("schema_name")
    with pytest.raises(MappingIRContractError, match="不唯一"):
        MappingIRExecutor(plan)


def test_other_datasource_scan_never_emits_an_unmapped_class_or_relation():
    plan = _plan()
    plan["ontology"]["classes"] = plan["ontology"]["classes"][:1]
    plan["mapping"]["rules"] = plan["mapping"]["rules"][:1]
    output = MappingIRExecutor(plan).transform_row(scan_id="b", row_index=0, row={"id": "2", "amount": 4})
    assert output.objects == [] and output.relations == []


def test_narrowed_plan_does_not_attach_absent_source_class_to_same_named_scan():
    plan = _plan()
    plan["release_scope"] = {"scope_type": "incremental"}
    plan["sources"] = plan["sources"][1:]
    plan["ontology"]["classes"] = plan["ontology"]["classes"][:1]
    plan["mapping"]["rules"] = plan["mapping"]["rules"][:1]
    output = MappingIRExecutor(plan).transform_row(scan_id="b", row_index=0, row={"id": "2", "amount": 4})
    assert output.objects == []


def test_full_plan_cannot_silently_drop_class_with_missing_identity_scan():
    plan = _plan()
    plan["ontology"]["classes"][0]["identity_rule"].update(primary_source_table="missing_items", id_expression="{namespace}_A:{missing_items.id}")
    executor = MappingIRExecutor(plan)
    assert executor.materializing_class_names() == ['B']
    assert [(item['code'], item['class_name']) for item in executor.execution_skips] == [
        ('object_source_scan_missing', 'A'),
    ]


def test_cross_source_attribute_mapping_cannot_be_silently_dropped():
    plan = _plan()
    plan["mapping"]["rules"][1]["mapping_ir"]["target_ref"]["entity_key"] = "A"
    with pytest.raises(MappingIRContractError, match="身份主表不在同一扫描"):
        MappingIRExecutor(plan)


def test_relation_with_two_distinct_sources_cannot_share_one_context_name():
    plan = _plan()
    plan["ontology"]["relationships"] = [{"relationship_key": "a_b", "from_class": "A", "to_class": "B",
        "materialization_mode": "source_backed", "materialization_status": "validated", "evidence_refs": [{'evidence_type': 'relationship_source_validation', 'contract': 'relationship_source_validation/v2', 'status': 'validated', 'relation_fetch': {'available': True, 'endpoint_presence_verified': True}}],
        "relationship_rule": {"materialization_driver": {"table": "items", "datasource_id": 7},
            "join_condition": "items.parent_id = items.id", "from_id_expression": "{namespace}_A:{items.id}",
            "to_id_expression": "{namespace}_B:{items.id}"}}]
    with pytest.raises(MappingIRContractError, match="不同扫描别名"):
        MappingIRExecutor(plan)


def test_relation_driver_inherits_unambiguous_endpoint_source_not_first_same_named_scan():
    plan = _plan()
    plan["sources"].append({"scan_id": "dim", "datasource_id": 7, "table_name": "dimensions"})
    plan["ontology"]["classes"].append({"class_name": "C", "source_refs": [{"datasource_id": 7, "table_name": "dimensions"}],
        "identity_rule": {"primary_source_table": "dimensions", "id_expression": "{namespace}_C:{dimensions.id}"}})
    plan["ontology"]["relationships"] = [{"relationship_key": "a_c", "from_class": "A", "to_class": "C",
        "materialization_mode": "source_backed", "materialization_status": "validated", "evidence_refs": [{'evidence_type': 'relationship_source_validation', 'contract': 'relationship_source_validation/v2', 'status': 'validated', 'relation_fetch': {'available': True, 'endpoint_presence_verified': True}}],
        "relationship_rule": {"materialization_driver": {"table": "items", "side": "from"},
            "join_condition": "items.dim_id = dimensions.id", "from_id_expression": "{namespace}_A:{items.id}",
            "to_id_expression": "{namespace}_C:{dimensions.id}"}}]
    executor = MappingIRExecutor(plan)
    row = {"id": "1", "dim_id": "d1", "amount": 3}
    assert [(edge.from_id, edge.to_id) for edge in executor.transform_row(scan_id="a", row_index=0, row=row).relations] == [("ns_A:1", "ns_C:d1")]
    assert executor.transform_row(scan_id="b", row_index=0, row=row).relations == []


@pytest.mark.parametrize("value", [Decimal("1.00"), 1.0, 1])
def test_typed_numeric_identity_renderers_preserve_legacy_integer_hash(value):
    from app.pipeline.mapping_ir import _render_expression
    assert _render_expression("{namespace}_A:{items.id}", namespace="ns", rows_by_table={"items": {"id": value}}, identity_value_contract="typed-numeric/v2") == "ns_A:1"
    assert _render_expression("items.id", namespace="ns", rows_by_table={"items": {"id": value}}, identity_value_contract="typed-numeric/v2") == "1"
    hashed = "{namespace}_A:hash_v1({items.id})"
    assert _render_expression(hashed, namespace="ns", rows_by_table={"items": {"id": value}}, identity_value_contract="typed-numeric/v2") == _render_expression(hashed, namespace="ns", rows_by_table={"items": {"id": 1}})


def test_typed_numeric_key_normalization_keeps_strings_and_precision():
    from app.pipeline.mapping_ir import _render_expression, _apply_step
    from app.pipeline.value_binding import canonical_key_text
    assert [canonical_key_text(value) for value in (Decimal("1.00"), 1.0, 1, "001", "1.00")] == ["1", "1", "1", "001", "1.00"]
    assert canonical_key_text(Decimal("9007199254740993.0100")) == "9007199254740993.01"
    assert canonical_key_text(Decimal("-0.00")) == "0"
    for value in ("001", "1.00"):
        assert _render_expression("{items.id}", namespace="ns", rows_by_table={"items": {"id": value}}) == value
    assert _apply_step(Decimal("1.00"), {"type": "lookup_map", "params": {"mapping": {"1": "numeric", "1.00": "text"}}}, {}) == "numeric"
    assert _apply_step("1.00", {"type": "lookup_map", "params": {"mapping": {"1": "numeric", "1.00": "text"}}}, {}) == "text"


def test_legacy_plan_keeps_integer_and_string_ids_but_rejects_changed_numeric_ids():
    plan = _plan()
    plan["ontology"].pop("identity_value_contract")
    executor = MappingIRExecutor(plan)
    for value, expected in ((1, "1"), ("001", "001"), ("1.00", "1.00")):
        assert executor.transform_row(scan_id="a", row_index=0, row={"id": value, "amount": 1}).objects[0].object_id == f"ns_A:{expected}"
    for value in (Decimal("1.00"), 1.0, Decimal("1E-28")):
        with pytest.raises(MappingIRContractError, match="identity_contract_upgrade_required"):
            executor.transform_row(scan_id="a", row_index=0, row={"id": value, "amount": 1})
    plan["ontology"]["classes"][0]["identity_rule"]["id_expression"] = "{namespace}_A:hash_v1({items.id})"
    with pytest.raises(MappingIRContractError, match="identity_contract_upgrade_required"):
        MappingIRExecutor(plan).transform_row(scan_id="a", row_index=0, row={"id": 1.23, "amount": 1})


def test_legacy_nested_identity_cannot_hide_numeric_scale_change_behind_binding():
    plan = _plan()
    plan["ontology"].pop("identity_value_contract")
    plan["ontology"]["classes"][0]["identity_rule"]["value_bindings"] = {"items.id": {"key_path": "sid"}}
    with pytest.raises(MappingIRContractError, match="identity_contract_upgrade_required"):
        MappingIRExecutor(plan).transform_row(scan_id="a", row_index=0, row={"id": {"sid": Decimal("1.00")}, "amount": 1})


def test_scan_aliases_keep_two_roles_of_same_table_separate():
    plan = _plan()
    for index, alias in enumerate(("child", "parent")):
        plan["sources"][index].update(datasource_id=7, scan_alias=alias)
        cls = plan["ontology"]["classes"][index]
        cls["identity_rule"].update(primary_source_table=alias, id_expression=f"{{namespace}}_{cls['class_name']}:{{{alias}.id}}")
        cls["source_refs"] = [{"datasource_id": 7, "table_name": alias}]
        plan["mapping"]["rules"][index]["mapping_ir"]["source_refs"][0].update(datasource_id=7, scan_id=plan["sources"][index]["scan_id"])
    plan["ontology"]["relationships"] = [{"relationship_key": "child_parent", "edge_name": "parent",
        "from_class": "A", "to_class": "B", "materialization_mode": "source_backed", "materialization_status": "validated", "evidence_refs": [{'evidence_type': 'relationship_source_validation', 'contract': 'relationship_source_validation/v2', 'status': 'validated', 'relation_fetch': {'available': True, 'endpoint_presence_verified': True}}],
        "relationship_rule": {"materialization_driver": {"table": "child", "datasource_id": 7},
            "join_condition": "child.parent_id = parent.id", "from_id_expression": "{namespace}_A:{child.id}",
            "to_id_expression": "{namespace}_B:{parent.id}", "null_handling": "skip"}}]
    executor = MappingIRExecutor(plan)
    output = executor.transform_row(scan_id="a", row_index=0, row={"id": "c1", "parent_id": "p1", "amount": 3})
    assert [(record.from_id, record.to_id) for record in output.relations] == [("ns_A:c1", "ns_B:p1")]
    assert executor.transform_row(scan_id="b", row_index=0, row={"id": "p1", "amount": 4}).relations == []

"""Hash endpoints require actual target atoms; canonical join equality is insufficient."""
from decimal import Decimal

import pytest

from app.pipeline.mapping_ir import MappingIRExecutor, MappingIRContractError
from test_relation_value_binding import _plan


@pytest.mark.parametrize("foreign_key,target,matched", [
    ("1", 1, True), (1, "1", True), (Decimal("1.00"), 1, True),
    (1.0, Decimal("1.00"), True), ("  code  ", "code", True),
    ("code", "  code  ", True), ("001", 1, False), ("1.00", 1, False),
])
def test_cross_table_hash_uses_real_target_atoms_instead_of_foreign_key_type(foreign_key, target, matched):
    plan = _plan()
    expression = "{namespace}_Meeting:hash_v1(meeting.rowid)"
    plan["ontology"]["classes"][1]["identity_rule"]["id_expression"] = expression
    plan["ontology"]["relationships"][0]["relationship_rule"]["to_id_expression"] = expression
    executor = MappingIRExecutor(plan)
    assert executor.relation_context_specs_for_scan("scan-topic")
    row = {"rowid": "t1", "biz_tpc_meeting": foreign_key}
    target_row = {"rowid": target}
    target_id = executor.transform_row(scan_id="scan-meeting", row_index=1, row=target_row).objects[0].object_id
    assert executor.transform_row(scan_id="scan-topic", row_index=1, row=row).relations == []
    output = executor.transform_row(scan_id="scan-topic", row_index=1, row=row,
        relation_contexts={"topic_belongs_to_meeting": [{"meeting": target_row}]})
    assert [edge.to_id for edge in output.relations] == ([target_id] if matched else [])


def test_plain_template_and_same_row_hash_do_not_add_helper_reads():
    assert MappingIRExecutor(_plan()).relation_context_specs_for_scan("scan-topic") == ()
    plan = _plan()
    plan["ontology"]["classes"] = plan["ontology"]["classes"][:1]
    plan["mapping"]["rules"] = plan["mapping"]["rules"][:1]
    relation = plan["ontology"]["relationships"][0]
    relation.update(from_class="Topic", to_class="Topic")
    relation["relationship_rule"].update(join_condition="topic.biz_tpc_meeting = topic.rowid",
        from_id_expression="{namespace}_Topic:{topic.rowid}", to_id_expression="{namespace}_Topic:hash_v1(topic.biz_tpc_meeting)")
    executor = MappingIRExecutor(plan)
    assert executor.relation_context_specs_for_scan("scan-topic") == ()
    assert len(executor.transform_row(scan_id="scan-topic", row_index=1,
        row={"rowid": "t1", "biz_tpc_meeting": "t2"}).relations) == 1


def _aliased_self_plan():
    return {"project_id": 42, "ontology": {"publish_namespace": "ns", "identity_value_contract": "typed-numeric/v2",
        "classes": [{"class_name": "Asset", "identity_rule": {"datasource_id": 7, "primary_source_table": "items", "id_expression": "{namespace}_Asset:hash_v1(items.id)"}}],
        "relationships": [{"relationship_key": "parent", "from_class": "Asset", "to_class": "Asset",
            "materialization_mode": "source_backed", "materialization_status": "validated", "evidence_refs": [{'evidence_type': 'relationship_source_validation', 'contract': 'relationship_source_validation/v2', 'status': 'validated', 'relation_fetch': {'available': True, 'endpoint_presence_verified': True}}],
            "relationship_rule": {"materialization_driver": {"table": "items", "datasource_id": 7},
                "table_sources": {"parent_role": {"datasource_id": 7, "table_name": "items", "schema_name": "owned"}},
                "join_condition": "items.parent = parent_role.id",
                "from_id_expression": "{namespace}_Asset:hash_v1(items.id)",
                "to_id_expression": "{namespace}_Asset:hash_v1(parent_role.id)"}}]},
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "sources": [{"scan_id": "asset", "datasource_id": 7, "schema_name": "owned", "table_name": "items", "storage": "external_source"}]}


def test_role_alias_keeps_context_name_and_inherits_bound_physical_scan_storage():
    executor = MappingIRExecutor(_aliased_self_plan())
    spec = executor.relation_context_specs_for_scan("asset")[0]
    assert spec["joins"][0]["right_table"] == "parent_role"
    assert spec["table_sources"]["parent_role"]["scan_id"] == "asset"
    assert spec["table_sources"]["parent_role"]["storage"] == "external_source"
    assert spec["table_sources"]["parent_role"]["table_name"] == "items"


def test_role_binding_never_picks_an_ambiguous_same_name_scan():
    plan = _aliased_self_plan()
    plan["ontology"]["classes"][0]["identity_rule"]["scan_id"] = "asset"
    plan["sources"].append({**plan["sources"][0], "scan_id": "other", "schema_name": "other"})
    plan["ontology"]["relationships"][0]["relationship_rule"]["table_sources"]["parent_role"].pop("schema_name")
    with pytest.raises(MappingIRContractError, match="不唯一"):
        MappingIRExecutor(plan)


def test_relation_page_reuses_object_identity_and_does_not_reexecute_attribute_rules(monkeypatch):
    import app.pipeline.mapping_ir as module
    plan = _plan()
    plan["mapping"]["rules"][0]["mapping_ir"]["execution_plan"] = [{"type": "clean", "params": {"trim": True}}]
    executor = MappingIRExecutor(plan)
    row = {"rowid": "t1", "biz_tpc_meeting": "m1"}
    initial = executor.transform_row(scan_id="scan-topic", row_index=1, row=row)
    source_ids = {obj.class_name: obj.object_id for obj in initial.objects}
    monkeypatch.setattr(module, "_apply_step", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("must not rerun mapping")))
    output = executor.transform_row(scan_id="scan-topic", row_index=1, row=row,
        relation_contexts={"topic_belongs_to_meeting": [{"meeting": {"rowid": "m1"}}]},
        relationships_only=True, source_object_ids=source_ids, relationship_keys={"topic_belongs_to_meeting"})
    assert output.objects == [] and output.failures == []
    assert [(edge.from_id, edge.to_id) for edge in output.relations] == [(initial.objects[0].object_id, "ns_Meeting:m1")]


def test_relation_page_preserves_failed_object_gate_and_only_processes_requested_relationship():
    executor = MappingIRExecutor(_plan())
    output = executor.transform_row(scan_id="scan-topic", row_index=1,
        row={"rowid": "t1", "biz_tpc_meeting": "m1"},
        relation_contexts={"topic_belongs_to_meeting": [{"meeting": {"rowid": "m1"}}]},
        relationships_only=True, source_object_ids={}, relationship_keys={"topic_belongs_to_meeting"})
    assert output.objects == [] and output.relations == []
    assert output.relation_quality[0].endpoint_id_failure_count == 1
    output = executor.transform_row(scan_id="scan-topic", row_index=1, row={"rowid": "t1"},
        relationships_only=True, source_object_ids={}, relationship_keys=set())
    assert output.relation_quality == []

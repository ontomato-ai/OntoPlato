from copy import deepcopy

from app.publication.published_release import published_release_is_legacy
from app.publication.contracts import _validate_relationship_materialization_drivers
from app.publication.context import is_publishable_relationship
from app.pipeline.mapping_ir import MappingIRExecutor


def ontology():
    return {
        "release_candidate_id": 150,
        "release_candidate_status": "published",
        "release_content_hash": "content-150",
        "validation_snapshot_id": 88,
        "validation_snapshot_hash": "snapshot-88",
        "published_at": "2026-08-01T12:00:00Z",
        "published_release_binding": {
            "contract": "published_release_binding/v1",
            "project_id": 72,
            "candidate_id": 150,
            "content_hash": "content-150",
            "snapshot_id": 88,
            "snapshot_hash": "snapshot-88",
            "published_at": "2026-08-01T12:00:00Z",
            "execution_contract": "legacy-published/v1",
        },
    }


def test_runtime_context_keeps_fixed_release_content_hash():
    from app.main import runtime_context_scope_config
    scope = runtime_context_scope_config({'release_candidate_id': 150, 'release_content_hash': 'fixed-content'})
    assert scope['release_candidate_id'] == 150
    assert scope['release_content_hash'] == 'fixed-content'


def test_legacy_release_proof_requires_full_ontology_binding():
    value = ontology()
    assert published_release_is_legacy(value, 72)
    assert not published_release_is_legacy(value, 73)
    for path in (
        ("published_release_binding", "content_hash"),
        ("published_release_binding", "snapshot_hash"),
        ("published_release_binding", "published_at"),
    ):
        changed = deepcopy(value)
        changed[path[0]][path[1]] += "-tampered"
        assert not published_release_is_legacy(changed, 72)
    changed = deepcopy(value)
    changed["release_candidate_status"] = "draft"
    assert not published_release_is_legacy(changed, 72)


def test_published_legacy_relationship_evidence_still_requires_driver_and_rule():
    row = {
        "relationship_key": "order_customer",
        "materialization_status": "validated",
        "relationship_rule": {"materialization_driver": {"table": "orders"}},
        "evidence_refs": [{"evidence_type": "relationship_source_validation",
                           "contract": "relationship_source_validation/v1", "status": "validated"}],
    }
    _validate_relationship_materialization_drivers(
        {**ontology(), "relationships": [row]}, allow_legacy_published=True
    )
    assert is_publishable_relationship(row, allow_legacy_published=True)
    from app.pipeline.orchestrator import resolve_pipeline_scope
    plan = {'project_id': 72, 'ontology': {**ontology(), 'classes': [{'class_name': 'Order'}, {'class_name': 'Customer'}],
        'relationships': [{**row, 'from_class': 'Order', 'to_class': 'Customer'}]},
        'sources': [{'scan_id': 'orders', 'datasource_id': 7, 'table_name': 'orders'}]}
    assert resolve_pipeline_scope(plan, {'selected_classes': ['Order']})['enabled_classes'] == {'Order', 'Customer'}
    broken = deepcopy(row)
    broken["relationship_rule"] = {}
    try:
        _validate_relationship_materialization_drivers(
            {**ontology(), "relationships": [broken]}, allow_legacy_published=True
        )
    except ValueError as exc:
        assert "materialization_driver.table" in str(exc)
    else:
        raise AssertionError("missing relationship driver was accepted")


def test_legacy_generated_direct_mapping_keeps_old_value_instead_of_rid():
    release_ontology = ontology()
    release_ontology.update({
        "publish_namespace": "legacy",
        "identity_value_contract": "legacy/v1",
        "classes": [{
            "class_name": "Order",
            "identity_rule": {"primary_source_table": "orders", "id_expression": "{orders.order_id}"},
            "attributes": [{"field_name": "system_id", "generation_rule_ref": "identity_rule"}],
            "source_refs": [{"datasource_id": 7, "table_name": "orders"}],
        }],
        "relationships": [],
    })
    plan = {
        "project_id": 72,
        "ontology": release_ontology,
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": [{
            "mapping_definition_id": "legacy-direct-system-id", "status": "ready",
            "mapping_ir": {
                "target_ref": {"entity_key": "Order", "field_name": "system_id", "canonical_type": "string"},
                "source_refs": [{"datasource_id": 7, "table_name": "orders", "field_name": "legacy_code"}],
                "execution_plan": [], "error_policy": {"on_failure": "fail"},
            },
        }]},
        "sources": [{"scan_id": "orders", "datasource_id": 7, "table_name": "orders"}],
    }
    output = MappingIRExecutor(plan).transform_row(
        scan_id="orders", row={"order_id": "RID-9", "legacy_code": "OLD-9"}, row_index=0
    )
    assert not output.failures
    assert output.objects[0].object_id == "RID-9"
    assert output.objects[0].values["system_id"] == "OLD-9"
    from app.targets.sql.model import compile_sql_target_model, bind_object_values
    model = compile_sql_target_model(plan)
    assert model.tables['order'].identity_attributes == frozenset()
    bound = bind_object_values(model.tables['order'], {'class_name': 'Order', 'object_id': 'RID-9', 'values': {'system_id': 'OLD-9'}})
    assert bound['system_id'] == 'OLD-9'

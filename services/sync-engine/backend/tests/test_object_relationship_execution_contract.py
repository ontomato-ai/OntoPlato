"""对象关系定义的结构/数据执行边界，legacy冻结计划不受影响。"""
from copy import deepcopy

import pytest

from app.pipeline.mapping_ir import MappingIRExecutor
from app.pipeline.orchestrator import resolve_pipeline_scope
from app.publication.context import is_materializable_relationship, publication_relationships
from test_relation_fetch_spec_consumption import _plan_with, _relationship_item, _SESSION, _ORDER


def _relationship(realization="materialize"):
    item = _relationship_item(with_spec=True)
    item["relationship_definition"] = {
        "version": "object-relationship/v1", "realization": realization,
        "match": {"kind": "attribute_match", "conditions": [
            {"source_attribute": "owner", "target_attribute": "account", "operator": "eq"}
        ]},
    }
    item["relationship_compilation"] = {"status": "ready", "dependencies": [], "binding_digest": "digest"}
    item["relationship_rule"]["object_binding_digest"] = "digest"
    item["relation_fetch_spec"]["object_binding_digest"] = "digest"
    # 平台spec的端点ID与已编译rule来自同一份绑定。
    item["relationship_rule"]["from_id_expression"] = item["relation_fetch_spec"]["endpoint_ids"]["from"]
    item["relationship_rule"]["to_id_expression"] = item["relation_fetch_spec"]["endpoint_ids"]["to"]
    return deepcopy(item)


def _same_row_plan():
    relationship = _relationship()
    relationship['relationship_definition']['match'] = {'kind': 'same_row'}
    driver = {'table': 'source_row', 'datasource_id': 254}
    sources = {'source_row': {'table_name': _SESSION, 'datasource_id': 254}}
    endpoints = {'from': '{namespace}_ServiceSession:{source_row.dialogue_id}',
                 'to': '{namespace}_ServiceOrder:{source_row.id}'}
    relationship['relationship_rule'].update(edge_generation_strategy='same_table_split', join_condition='',
        source_table=_SESSION, target_table=_SESSION, source_table_alias='source_row', target_table_alias='source_row',
        table_sources=sources, materialization_driver=driver,
        from_id_expression=endpoints['from'], to_id_expression=endpoints['to'])
    relationship['relation_fetch_spec'].update(edge_generation_strategy='same_table_split', driver=driver,
        table_sources=sources, endpoint_ids=endpoints, hops=[], filters=[], not_null=[])
    plan = _plan_with(relationship)
    target = plan['ontology']['classes'][1]
    target['source_refs'][0]['table_name'] = _SESSION
    target['identity_rule'].update(primary_source_table=_SESSION, id_expression='{namespace}_ServiceOrder:{' + _SESSION + '.id}')
    return plan, relationship


def test_same_row_materializes_from_one_scan_without_context():
    plan, relationship = _same_row_plan()
    assert is_materializable_relationship(relationship)
    executor = MappingIRExecutor(plan)
    assert executor.relation_context_specs_for_scan(_SESSION) == ()
    output = executor.transform_row(scan_id=_SESSION, row_index=0, row={'dialogue_id': 's1', 'id': 'o2', 'owner': 'irrelevant'})
    assert [(r.from_id, r.to_id) for r in output.relations] == [('ns_ServiceSession:s1', 'ns_ServiceOrder:o2')]
    output = executor.transform_row(scan_id=_SESSION, row_index=1, row={'dialogue_id': 's2'})
    assert output.relations == []


def test_same_row_rejects_different_endpoint_identity_scan():
    plan, _ = _same_row_plan()
    plan['ontology']['classes'][1]['source_refs'][0]['table_name'] = _ORDER
    plan['ontology']['classes'][1]['identity_rule'].update(primary_source_table=_ORDER,
        id_expression='{namespace}_ServiceOrder:{' + _ORDER + '.id}')
    with pytest.raises(ValueError, match='同一行'):
        MappingIRExecutor(plan)


@pytest.mark.parametrize("realization", ["deferred", "semantic_only"])
def test_deferred_definition_retains_structural_edge_without_relation_data(realization):
    relationship = _relationship(realization)
    # 新用户意图优先于旧状态、旧rule和旧spec。
    relationship["materialization_mode"] = realization
    relationship["materialization_status"] = "pending"
    relationship["relationship_rule"] = {"join_condition": "invalid raw join"}
    relationship.pop("relation_fetch_spec")
    plan = _plan_with(relationship)
    assert publication_relationships(plan) == [relationship]
    from app.targets.m3.mql import M3MQLContract
    assert relationship["relationship_key"] in M3MQLContract(plan).relations
    executor = MappingIRExecutor(plan)
    assert executor._relations_by_table == {}
    output = executor.transform_row(scan_id=_SESSION, row_index=0, row={"dialogue_id": "s1"})
    assert output.relations == []
    assert output.relation_quality == []
    # 只有语义关系时不自动把目标对象纳入数据同步范围。
    scope = resolve_pipeline_scope(plan, {"selected_classes": ["ServiceSession"]})
    assert "ServiceOrder" not in (scope["enabled_classes"] or set())


@pytest.mark.parametrize("realization", ["deferred", "semantic_only"])
def test_whole_publication_plan_accepts_pending_structure_only_definition(realization):
    from app.publication.contracts import validate_publication_plan
    from test_publication_plan_contract import valid_plan
    relationship = _relationship(realization)
    relationship.update(materialization_mode=realization, materialization_status="pending",
                        relationship_rule={}, relationship_compilation={"status": "deferred", "dependencies": []})
    relationship.pop("relation_fetch_spec")
    plan = valid_plan()
    plan["ontology"]["relationships"] = [relationship]
    assert validate_publication_plan(plan, verify_checksum=False) == plan
    assert publication_relationships(plan) == [relationship]


@pytest.mark.parametrize("missing", ["relationship_compilation", "relationship_rule", "relation_fetch_spec"])
def test_whole_publication_plan_rejects_materialize_missing_compiled_dependency(missing):
    from app.publication.contracts import validate_publication_plan
    from test_publication_plan_contract import valid_plan
    relationship = _relationship()
    relationship.pop(missing)
    plan = valid_plan()
    plan["ontology"]["relationships"] = [relationship]
    with pytest.raises(ValueError, match="物化依赖未就绪"):
        validate_publication_plan(plan, verify_checksum=False)


@pytest.mark.parametrize("missing", ["relationship_compilation", "relationship_rule", "relation_fetch_spec"])
def test_materialize_missing_platform_compilation_is_dependency_error(missing):
    relationship = _relationship()
    relationship.pop(missing)
    with pytest.raises(ValueError, match="物化依赖未就绪"):
        MappingIRExecutor(_plan_with(relationship))


@pytest.mark.parametrize("change", ["empty_hops", "issues", "pending", "invalid", "contract"])
def test_materialize_invalid_compilation_cannot_fall_back_to_raw_join(change):
    relationship = _relationship()
    relationship["relationship_rule"]["join_condition"] = f"{_SESSION}.dialogue_id = {_ORDER}.id"
    spec = relationship["relation_fetch_spec"]
    if change == "empty_hops":
        spec["hops"] = []
    elif change == "issues":
        spec["issues"] = [{"code": "mapping_required"}]
    elif change == "pending":
        relationship["relationship_compilation"] = {"status": "pending", "dependencies": [{"code": "mapping_required"}]}
    elif change == "invalid":
        spec["valid"] = False
    else:
        spec["contract"] = "unknown"
    with pytest.raises(ValueError, match="物化依赖未就绪"):
        MappingIRExecutor(_plan_with(relationship))


def test_materialize_uses_compiled_role_aliases_with_physical_scans():
    relationship = _relationship()
    sources = {"source_row": {"datasource_id": 254, "table_name": _SESSION},
               "target_row": {"datasource_id": 254, "table_name": _ORDER}}
    relationship["relationship_rule"] = {
        "object_binding_digest": "digest",
        "materialization_driver": {"table": "source_row", "datasource_id": 254},
        "table_sources": sources, "source_table_alias": "source_row", "target_table_alias": "target_row",
        "join_condition": "invalid raw join must never be parsed",
    }
    relationship["relation_fetch_spec"] = {
        "contract": "relation_fetch_spec/v1", "issues": [], "object_binding_digest": "digest",
        "driver": {"table": "source_row", "datasource_id": 254},
        "table_sources": sources,
        "hops": [{"operator": "field_eq", "left_table": "source_row", "left_field": "owner",
                  "right_table": "target_row", "right_field": "account"}],
        "endpoint_ids": {"from": "{namespace}_ServiceSession:{source_row.dialogue_id}",
                         "to": "{namespace}_ServiceOrder:{target_row.id}"},
    }
    relationship["relationship_rule"].update(
        from_id_expression=relationship["relation_fetch_spec"]["endpoint_ids"]["from"],
        to_id_expression=relationship["relation_fetch_spec"]["endpoint_ids"]["to"],
    )
    plan = _plan_with(relationship)
    executor = MappingIRExecutor(plan)
    specs = executor.relation_context_specs_for_scan(_SESSION)
    assert len(specs) == 1
    assert specs[0]["driver_table"] == "source_row"
    assert specs[0]["table_sources"]["source_row"]["table_name"] == _SESSION
    assert specs[0]["table_sources"]["target_row"]["table_name"] == _ORDER
    output = executor.transform_row(scan_id=_SESSION, row_index=0,
        row={"dialogue_id": "s1", "owner": "account1"},
        relation_contexts={relationship["relationship_key"]: [{
            "source_row": {"dialogue_id": "s1", "owner": "account1"},
            "target_row": {"id": "o1", "account": "account1"},
        }]})
    assert output.failures == []
    assert [(r.from_id, r.to_id) for r in output.relations] == [("ns_ServiceSession:s1", "ns_ServiceOrder:o1")]
    scope = resolve_pipeline_scope(plan, {"selected_classes": ["ServiceSession"]})
    assert scope["enabled_classes"] == {"ServiceSession", "ServiceOrder"}
    from app.sources.reader_factory import build_source_reader_registry
    for scan in plan["sources"]:
        scan["storage"] = "postgresql_view_v2"
    # 仅用API标记启用通用关系适配器，无需建立网络连接。
    plan["sources"].append({"storage": "api_source", "datasource_id": 999, "table_name": "unused"})
    registry = build_source_reader_registry(postgres_reader=object(), project_id=1, plan=plan, release_batch_id=None)
    reader = registry.create(plan["sources"][0])
    source_scan = next(scan for scan in plan["sources"] if scan.get("table_name") == _SESSION)
    target_scan = next(scan for scan in plan["sources"] if scan.get("table_name") == _ORDER)
    assert reader.context_fields[reader.field_scope(relationship["relationship_key"], "source_row", source_scan)] == {"dialogue_id"}
    assert reader.context_fields[reader.field_scope(relationship["relationship_key"], "target_row", target_scan)] == {"id"}
    assert _SESSION not in reader.context_fields and _ORDER not in reader.context_fields


@pytest.mark.parametrize("field", ["missing_digest", "rule_digest", "spec_digest", "driver", "endpoint_ids", "table_sources"])
def test_materialize_rejects_inconsistent_compilation_proof(field):
    relationship = _relationship()
    spec = relationship["relation_fetch_spec"]
    if field == "missing_digest":
        relationship["relationship_compilation"].pop("binding_digest")
    elif field == "rule_digest":
        relationship["relationship_rule"]["object_binding_digest"] = "stale"
    elif field == "spec_digest":
        spec["object_binding_digest"] = "stale"
    elif field == "driver":
        spec["driver"] = {"table": "other", "datasource_id": 254}
    elif field == "endpoint_ids":
        spec["endpoint_ids"]["to"] = "{target_row.other_id}"
    else:
        spec["table_sources"] = {"target_row": {"datasource_id": 999, "table_name": "other"}}
    with pytest.raises(ValueError, match="物化依赖未就绪"):
        MappingIRExecutor(_plan_with(relationship))


def test_identity_reference_requires_real_target_row_even_if_rid_can_be_inferred():
    relationship = _relationship()
    rule, spec = relationship['relationship_rule'], relationship['relation_fetch_spec']
    scope = {'source_row': {'datasource_id': 254, 'table_name': _SESSION},
             'target_row': {'datasource_id': 254, 'table_name': _ORDER}}
    driver = {'table': 'source_row', 'datasource_id': 254}
    expressions = {'from': '{namespace}_ServiceSession:{source_row.dialogue_id}',
                   'to': '{namespace}_ServiceOrder:{target_row.id}'}
    rule.update(require_endpoint_presence=True, materialization_driver=driver, table_sources=scope,
                source_table_alias='source_row', target_table_alias='target_row',
                from_id_expression=expressions['from'], to_id_expression=expressions['to'])
    spec.update(require_endpoint_presence=True, driver=driver, table_sources=scope, endpoint_ids=expressions,
                hops=[{'left_table': 'source_row', 'left_field': 'owner',
                       'right_table': 'target_row', 'right_field': 'id'}], filters=[], not_null=[])
    plan = _plan_with(relationship)
    executor = MappingIRExecutor(plan)
    assert len(executor.relation_context_specs_for_scan(_SESSION)) == 1
    driver_row = {'dialogue_id': 's1', 'owner': 'o1'}
    orphan = executor.transform_row(scan_id=_SESSION, row_index=0, row=driver_row)
    assert orphan.relations == []
    assert orphan.relation_quality[0].unmatched_join_count == 1
    result = executor.transform_row(scan_id=_SESSION, row_index=0, row=driver_row,
        relation_contexts={relationship['relationship_key']: [{'target_row': {'id': 'o1'}}]})
    assert [(edge.from_id, edge.to_id) for edge in result.relations] == [('ns_ServiceSession:s1', 'ns_ServiceOrder:o1')]
    spec.pop('require_endpoint_presence')
    with pytest.raises(ValueError, match='物化依赖未就绪'):
        MappingIRExecutor(_plan_with(relationship))


def test_materialize_missing_driver_scan_cannot_report_empty_success():
    relationship = _relationship()
    relationship["relation_fetch_spec"]["driver"] = {"table": "missing", "datasource_id": 254}
    relationship["relationship_rule"]["materialization_driver"] = {"table": "missing", "datasource_id": 254}
    with pytest.raises(ValueError, match="物化依赖未就绪.*驱动来源"):
        MappingIRExecutor(_plan_with(relationship))


def test_empty_definition_preserves_legacy_rule_and_status_behavior():
    relationship = _relationship_item(with_spec=False)
    relationship["relationship_definition"] = {}
    relationship["evidence_refs"] = [{
        "evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v2",
        "status": "validated", "relation_fetch": {"available": True, "endpoint_presence_verified": True},
    }]
    relationship["relationship_rule"]["join_condition"] = f"{_SESSION}.dialogue_id = {_ORDER}.id"
    executor = MappingIRExecutor(_plan_with(relationship))
    assert executor._relations_by_table
    relationship["materialization_mode"] = "semantic_only"
    assert not is_materializable_relationship(relationship)
    assert publication_relationships(_plan_with(relationship)) == []

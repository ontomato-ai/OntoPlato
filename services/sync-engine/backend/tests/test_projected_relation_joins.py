"""关系 JOIN 使用冻结投影，端点仍使用实际来源行。"""
from copy import deepcopy
import json

import httpx
import pytest

from app.pipeline.mapping_ir import MappingIRExecutor
from app.relation_join_projection import ProvenProjectedContext
from app.publication.context import is_materializable_relationship
from app.sources.reader_factory import build_source_reader_registry
from app.sources.external_db import SourceReadError
from app.sources.hybrid import HybridPersistedSourceReader
from test_external_relation_contexts import _reader
from test_object_relationship_execution_contract import _relationship
from test_relation_fetch_spec_consumption import _ORDER, _SESSION, _plan_with


def _projected_plan(storage="postgresql_view_v2"):
    relationship = _relationship()
    rule, spec = relationship["relationship_rule"], relationship["relation_fetch_spec"]
    driver = {"table": _SESSION, "datasource_id": 254}
    projection = {"target_type": "string", "source_fields": ["code"],
                  "execution_plan": [{"type": "split", "params": {"separator": "-", "index": 1}}]}
    direct = {"target_type": "string", "source_fields": ["id"], "execution_plan": []}
    projection.update(mapping_definition_id=1, rule_version_id=2)
    endpoint_id = "{namespace}_AfterSalesOrder:{%s.raw_identity}" % _ORDER
    rule.update(materialization_driver=driver, to_id_expression=endpoint_id,
                join_projections={f"{_SESSION}.code": projection, f"{_ORDER}.id": direct})
    spec["endpoint_ids"]["to"] = endpoint_id
    relationship["relationship_compilation"]["join_projection_keys"] = sorted(rule["join_projections"])
    spec.update(driver=driver, filters=[], not_null=[], hops=[{
        "left_table": _SESSION, "left_field": "code", "right_table": _ORDER,
        "right_field": "id", "left_projection": deepcopy(projection), "right_projection": deepcopy(direct),
    }])
    plan = _plan_with(relationship)
    for source in plan["sources"]:
        source["storage"] = storage
    return plan, relationship


@pytest.mark.parametrize("mutation", ["missing_hop", "changed_hop", "missing_rule", "wrong_field", "both_dropped"])
def test_projected_plan_rejects_dropped_or_mismatched_hop_projection(mutation):
    _, relationship = _projected_plan()
    hop = relationship["relation_fetch_spec"]["hops"][0]
    if mutation == "missing_hop":
        hop.pop("left_projection")
    elif mutation == "changed_hop":
        hop["left_projection"]["target_type"] = "integer"
    elif mutation == "missing_rule":
        relationship["relationship_rule"].pop("join_projections")
    elif mutation == "both_dropped":
        relationship["relationship_rule"].pop("join_projections")
        hop.pop("left_projection")
        hop.pop("right_projection")
    else:
        hop["left_field"] = "different_field"
    with pytest.raises(ValueError, match="join_projection"):
        is_materializable_relationship(relationship)


def test_entirely_persisted_projected_direct_join_requests_platform_reader():
    plan, relationship = _projected_plan()
    executor = MappingIRExecutor(plan)
    (spec,) = executor.relation_context_specs_for_scan(_SESSION)
    assert spec["joins"][0]["left_projection"] == relationship["relationship_rule"]["join_projections"][f"{_SESSION}.code"]
    assert spec["required_fields"] == {_SESSION: ["code", "dialogue_id"], _ORDER: ["id", "raw_identity"]}
    registry = build_source_reader_registry(postgres_reader=object(), project_id=1, plan=plan, release_batch_id=None)
    reader = registry.create(plan["sources"][0])
    assert reader._remote([spec])
    assert not reader._remote([{"joins": []}])


@pytest.mark.parametrize('source', ['manual', 'detected'])
def test_approved_json_path_is_preserved_in_platform_context_specs(source):
    plan, relationship = _projected_plan()
    rule, spec = relationship['relationship_rule'], relationship['relation_fetch_spec']
    projection = rule['join_projections'][f'{_SESSION}.code']
    projection.pop('mapping_definition_id')
    projection.pop('rule_version_id')
    projection.update(execution_plan=[], path_binding={'key_path': '$.items[*].id', 'source': source})
    spec['hops'][0]['left_projection'] = deepcopy(projection)
    if source == 'detected':
        with pytest.raises(ValueError, match='join_projection'):
            MappingIRExecutor(plan)
        return
    (context_spec,) = MappingIRExecutor(plan).relation_context_specs_for_scan(_SESSION)
    assert context_spec['joins'][0]['left_projection'] == projection


def test_projected_join_api_storage_fails_closed():
    plan, _ = _projected_plan()
    next(source for source in plan["sources"] if source["scan_id"] == _ORDER)["storage"] = "api_source"
    with pytest.raises(ValueError, match="join_projection.*api_source"):
        MappingIRExecutor(plan).relation_context_specs_for_scan(_SESSION)


@pytest.mark.parametrize("proof_status", ["missing", "changed", "missing_match", "missing_row", "matching"])
def test_projected_stream_verifies_platform_proof_and_keeps_distinct_raw_row_identities(proof_status):
    plan, relationship = _projected_plan()
    executor = MappingIRExecutor(plan)
    specs = list(executor.relation_context_specs_for_scan(_SESSION))
    key = relationship["relationship_key"]
    rows = {0: {"dialogue_id": "s1", "code": "ext-X"}, 1: {"dialogue_id": "s2", "code": "ext-Y"}}

    def handler(request):
        payload = json.loads(request.content)
        assert payload["relation_specs"] == specs
        request_id = payload["request_id"]
        meta = {"type": "meta", "stream_contract": "relation_context_stream/v2", "request_id": request_id}
        if proof_status != "missing":
            proof = deepcopy(relationship["relationship_rule"]["join_projections"])
            if proof_status == "changed":
                proof[f"{_SESSION}.code"]["target_type"] = "integer"
            meta["join_projection_proof"] = {key: proof}
        events = [meta]
        targets = ("X",) if proof_status == "missing_row" else ("X", "Y")
        for index, target_id in enumerate(targets):
            events.append({"type": "context", "request_id": request_id, "sequence": index + 1,
                           "row_index": index, "relationship_key": key,
                           "context": {_SESSION: rows[index], _ORDER: {"id": target_id, "raw_identity": f"original-{target_id}"}},
                           **({"join_projection_match": {"matched": True, "driver_blank": False}}
                              if proof_status != "missing_match" else {})})
        events.append({"type": "done", "request_id": request_id, "context_count": len(targets)})
        return httpx.Response(200, content="\n".join(map(json.dumps, events)))

    reader = _reader(handler)
    args = {"project_id": 1, "row_indices": [0, 1], "relation_specs": specs, "driver_rows": rows}
    if proof_status != "matching":
        with pytest.raises(SourceReadError) as error:
            reader.resolve_relation_contexts(**args)
        assert error.value.code == {
            "missing": "join_projection_proof_invalid", "changed": "join_projection_proof_invalid",
            "missing_match": "join_projection_match_invalid", "missing_row": "join_projection_match_incomplete",
        }[proof_status]
        return
    hybrid = HybridPersistedSourceReader(object(), lambda: reader, set())
    contexts = {}
    hybrid.stream_relation_contexts(page_callback=contexts.update, page_rows=1, **args)
    edges = []
    for index, row in rows.items():
        output = executor.transform_row(scan_id=_SESSION, row_index=index, row=row, relation_contexts=contexts[index])
        edges.extend((edge.from_id, edge.to_id) for edge in output.relations)
    assert edges == [("ns_ServiceSession:s1", "ns_AfterSalesOrder:original-X"),
                     ("ns_ServiceSession:s2", "ns_AfterSalesOrder:original-Y")]


@pytest.mark.parametrize("outcome", ["success", "row_budget", "byte_budget", "partial", "single", "unsigned", "wrong_child_proof", "global_scan_budget"])
def test_projected_candidate_budget_splits_only_before_delivery(outcome):
    from app.sources.external_db import _RELATION_CONTEXT_REQUEST_ROWS

    plan, relationship = _projected_plan()
    specs = list(MappingIRExecutor(plan).relation_context_specs_for_scan(_SESSION))
    key = relationship["relationship_key"]
    proof = relationship["relationship_rule"]["join_projections"]
    success = outcome in {"success", "row_budget", "byte_budget"}
    code = {"row_budget": "relation_context_row_budget_exceeded", "byte_budget": "relation_context_byte_budget_exceeded"}.get(
        outcome, "relation_context_projection_candidate_rows_exceeded")
    rows = {index: {"dialogue_id": f"s{index}", "code": "ext-X"}
            for index in range(0, 2 * (_RELATION_CONTEXT_REQUEST_ROWS + 1), 2)}
    if not success and outcome != "single":
        rows = dict(list(rows.items())[:2])
    requests = []

    def handler(request):
        payload = json.loads(request.content)
        ids = [int(index) for index in payload["driver_rows"]]
        request_id = payload["request_id"]
        assert payload["relation_specs"] == specs
        requests.append((ids, request_id))
        meta = {"type": "meta", "stream_contract": "relation_context_stream/v2", "request_id": request_id,
                "join_projection_proof": {key: proof}}
        if outcome == "wrong_child_proof" and len(requests) > 1:
            meta["join_projection_proof"] = {}
        failure = {"type": "error", "request_id": request_id, "code": code, "retryable": False}
        if outcome == "unsigned":
            failure["request_id"] = "wrong-request"
        if outcome == "global_scan_budget":
            failure["code"] = "relation_context_projection_scan_rows_exceeded"
        contexts = [{"type": "context", "request_id": request_id, "sequence": sequence,
                     "row_index": index, "relationship_key": key,
                     "context": {_SESSION: rows[index], _ORDER: {"raw_identity": f"original-{index}"}},
                     "join_projection_match": {"matched": True, "driver_blank": False}}
                    for sequence, index in enumerate(ids, 1)]
        if outcome == "partial":
            events = [meta, contexts[0], failure]
        elif outcome == "single" or len(ids) > len(rows) // 2:
            events = [meta, failure]
        else:
            events = [meta, *contexts, {"type": "done", "request_id": request_id, "context_count": len(contexts)}]
        return httpx.Response(200, content="\n".join(map(json.dumps, events)))

    stream = _reader(handler).iter_relation_contexts(project_id=1, row_indices=list(rows), relation_specs=specs,
                                                    driver_rows=rows)
    if success:
        contexts = list(stream)
        assert [event["row_index"] for event in contexts] == list(rows)
        assert all(isinstance(event["context"], ProvenProjectedContext) for event in contexts)
        assert [event["context"][_ORDER]["raw_identity"] for event in contexts] == [f"original-{index}" for index in rows]
        assert [len(ids) for ids, _ in requests] == [1000, 500, 500, 1]
        assert len({request_id for _, request_id in requests}) == 4
        return
    if outcome == "partial":
        assert next(stream)["row_index"] == 0
    with pytest.raises(SourceReadError) as error:
        next(stream)
    assert error.value.code == {
        "unsigned": "relation_stream_invalid",
        "wrong_child_proof": "join_projection_proof_invalid",
        "global_scan_budget": "relation_context_projection_scan_rows_exceeded",
    }.get(outcome, code)
    if outcome == "single":
        assert [len(ids) for ids, _ in requests] == [1000, 500, 250, 125, 62, 31, 15, 7, 3, 1]
        assert all(ids[0] == 0 for ids, _ in requests)
    else:
        assert len(requests) == (2 if outcome == "wrong_child_proof" else 1)


@pytest.mark.parametrize('identity', [{'id': 'nested'}, ['nested']])
def test_projected_relation_rejects_raw_non_scalar_endpoint_identity(identity):
    plan, relationship = _projected_plan()
    row = {'dialogue_id': 's1', 'code': 'ext-X'}
    context = ProvenProjectedContext({
        _SESSION: row,
        _ORDER: {'id': 'X', 'raw_identity': identity},
    }, matched=True, driver_blank=False)
    output = MappingIRExecutor(plan).transform_row(scan_id=_SESSION, row_index=0, row=row,
        relation_contexts={relationship['relationship_key']: [context]})
    assert not output.relations


def test_projected_context_requires_platform_verdict_even_for_equal_raw_keys():
    plan, relationship = _projected_plan()
    row = {"dialogue_id": "s1", "code": "X"}
    context = {_SESSION: row, _ORDER: {"id": "X", "raw_identity": "identity-X"}}
    with pytest.raises(ValueError, match="join_projection_proof_missing"):
        MappingIRExecutor(plan).transform_row(scan_id=_SESSION, row_index=0, row=row, relation_contexts={
            relationship["relationship_key"]: [context],
        })


@pytest.mark.parametrize("driver_blank", [True, False])
def test_projected_miss_uses_platform_classification(driver_blank):
    plan, relationship = _projected_plan()
    row = {"dialogue_id": "s1", "code": "raw-code"}
    context = ProvenProjectedContext({_SESSION: row, _ORDER: {}}, matched=False, driver_blank=driver_blank)
    output = MappingIRExecutor(plan).transform_row(scan_id=_SESSION, row_index=0, row=row, relation_contexts={
        relationship["relationship_key"]: [context],
    })
    assert not output.relations
    (quality,) = output.relation_quality
    assert (quality.blank_join_count, quality.unmatched_join_count) == (int(driver_blank), int(not driver_blank))

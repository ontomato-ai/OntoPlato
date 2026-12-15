from copy import deepcopy
from decimal import Decimal

import pytest

from app.sources.api_relation_context import ApiRelationContextReader
from app.sources.http_api import _row_scope_keeps
from app.sources.postgres import RelationContextBindingUnsupported, RelationContextLimitExceeded


def scan(ds, alias, table="shared"):
    return {"scan_id": alias, "scan_alias": alias, "datasource_id": ds, "table_name": table,
            "storage": "api_source", "read_context": {"read_mode": "full", "upper_bound": "2026-11-13T00:00:00Z"}}


def setup(rows=None, sources=None, **limits):
    sources = sources or [scan(1, "driver"), scan(2, "helper"), scan(3, "endpoint")]
    calls = []

    class Reader:
        def iter_rows(self, **kwargs):
            calls.append(kwargs)
            payload = (rows or {}).get(kwargs["datasource_id"], [])
            if isinstance(payload, Exception):
                raise payload
            for index, data in enumerate(payload):
                yield {"row_index": index, "data": data}

    class Registry:
        def create(self, source):
            assert source in sources
            return Reader()

    wrapped = ApiRelationContextReader(Reader(), scan=sources[0], sources=sources,
        project_id=42, registry=Registry(), **limits)
    spec = {"relationship_key": "rel", "driver_table": "d", "driver_datasource_id": 1,
        "table_sources": {"d": sources[0], "h": sources[1], "e": sources[2]},
        "joins": [{"left_table": "d", "left_field": "users", "left_binding": {"key_path": "[*].accountId"},
                   "right_table": "h", "right_field": "accountId", "operator": "field_eq"},
                  {"left_table": "h", "left_field": "sid", "right_table": "e", "right_field": "rowid", "operator": "field_eq"}]}
    return wrapped, spec, calls


def resolve(reader, spec, row=None, **kwargs):
    return reader.resolve_relation_contexts(project_id=42, row_indices=[7], relation_specs=[spec],
        driver_rows={7: row if row is not None else {"users": [{"accountId": "account-1"}]}}, **kwargs)


def test_cross_api_three_tables_projected_keys_preserve_business_identity_and_source_binding():
    reader, spec, calls = setup({2: [{"accountId": "account-1", "sid": "row-1"}],
        3: [{"rowid": "row-1", "employeeNo": "EMP-42", "exact": Decimal("9007199254740993.01")}],
        4: [{"rowid": "row-1", "employeeNo": "WRONG"}]})
    context = resolve(reader, spec)[7]["rel"][0]
    assert context["e"]["employeeNo"] == "EMP-42"
    assert context["e"]["exact"] == Decimal("9007199254740993.01")
    assert [call["datasource_id"] for call in calls] == [2, 3]
    assert all(call["project_id"] == 42 and call["table_name"] == "shared" for call in calls)


@pytest.mark.parametrize("row", [{}, {"users": [{"accountId": "missing"}]}])
def test_missing_values_and_zero_matches_are_explicit_empty_contexts(row):
    reader, spec, calls = setup({2: [{"accountId": "other", "sid": "row-1"}]})
    context = resolve(reader, spec, row=row)[7]["rel"][0]
    assert context == {"d": row, "h": {}, "e": {}}
    assert len(calls) == (1 if row else 0)


def test_explicit_wildcard_fans_out_to_all_target_rows_with_zero_and_false_keys():
    reader, spec, _ = setup({2: [{"accountId": 0, "sid": "zero"}, {"accountId": False, "sid": "false"}],
        3: [{"rowid": "zero", "employeeNo": "EMP-0"}, {"rowid": "false", "employeeNo": "EMP-F"}]})
    contexts = resolve(reader, spec, {"users": [{"accountId": 0}, {"accountId": False}]})[7]["rel"]
    assert {context["e"]["employeeNo"] for context in contexts} == {"EMP-0", "EMP-F"}


def test_bound_persisted_helper_requires_row_revision():
    from app.sources.postgres import SourceRevisionMissingError

    sources = [scan(1, "driver"), {**scan(2, "helper"), "storage": "postgresql_view_v2", "data_revision_id": 7},
               scan(3, "endpoint")]
    reader, spec, _ = setup({2: [{"accountId": "account-1", "sid": "row-1"}]}, sources=sources)
    with pytest.raises(SourceRevisionMissingError) as error:
        resolve(reader, spec)
    assert error.value.source_revision == {"datasource_id": 2, "table_name": "shared",
                                           "expected_revision": 7, "observed_revision": None}


def test_upstream_failure_is_not_empty():
    reader, spec, _ = setup({2: RuntimeError("upstream failed")})
    with pytest.raises(RuntimeError, match="upstream failed"):
        resolve(reader, spec)


@pytest.mark.parametrize("mutation", ["unlisted", "ambiguous", "window", "project", "driver"])
def test_binding_validation_precedes_any_read(mutation):
    sources = [scan(1, "driver"), scan(2, "helper"), scan(3, "endpoint")]
    if mutation == "ambiguous":
        sources.append(scan(2, "helper-copy"))
    reader, spec, calls = setup(sources=sources)
    spec = deepcopy(spec)
    if mutation == "unlisted":
        spec["table_sources"]["h"]["datasource_id"] = 99
    elif mutation == "ambiguous":
        spec["table_sources"]["h"].pop("scan_id")
        spec["table_sources"]["h"].pop("scan_alias")
    elif mutation == "window":
        spec["table_sources"]["h"]["read_context"] = {}
    elif mutation == "project":
        reader.sources[1]["project_id"] = 999
    else:
        spec["driver_datasource_id"] = 8
    with pytest.raises(ValueError):
        resolve(reader, spec)
    assert calls == []


def test_multiple_and_constraints_apply_to_same_candidate():
    reader, spec, _ = setup({2: [{"accountId": "account-1", "sid": "row-1", "tenant": "bad"},
        {"accountId": "account-1", "sid": "row-2", "tenant": "good"}],
        3: [{"rowid": "row-1"}, {"rowid": "row-2"}]})
    spec["joins"].append({"left_table": "d", "left_field": "tenant", "right_table": "h", "right_field": "tenant"})
    result = resolve(reader, spec, {"users": [{"accountId": "account-1"}], "tenant": "good"})
    assert [item["e"]["rowid"] for item in result[7]["rel"]] == ["row-2"]


@pytest.mark.parametrize("budget,code", [("max_candidate_rows", "relation_context_candidate_rows_exceeded"),
    ("max_candidate_bytes", "relation_context_candidate_bytes_exceeded")])
def test_candidate_budget_exact_boundary_and_overflow(budget, code):
    rows = {2: [{"accountId": "account-1", "sid": "row-1"}], 3: [{"rowid": "row-1"}]}
    reader, spec, _ = setup(rows, **{budget: 1})
    with pytest.raises(RelationContextLimitExceeded) as error:
        resolve(reader, spec)
    assert error.value.code == code
    if budget == "max_candidate_rows":
        reader, spec, _ = setup(rows, max_candidate_rows=2)
        assert resolve(reader, spec)[7]["rel"][0]["e"]["rowid"] == "row-1"


@pytest.mark.parametrize("argument,code", [("max_fanout_per_row", "relation_fanout_budget_exceeded"),
    ("max_context_rows", "relation_context_row_budget_exceeded"), ("max_context_bytes", "relation_context_byte_budget_exceeded")])
def test_context_budget_never_silently_truncates(argument, code):
    reader, spec, _ = setup({2: [{"accountId": "account-1", "sid": "row-1"}],
        3: [{"rowid": "row-1", "employeeNo": str(index)} for index in range(2)]})
    with pytest.raises(RelationContextLimitExceeded) as error:
        resolve(reader, spec, **{argument: 1})
    assert error.value.code == code


def test_stream_spills_candidates_and_reuses_frozen_api_read_across_driver_pages():
    amount = Decimal("9007199254740993.01")
    rows = {2: [{"accountId": "a", "sid": "s"}],
            3: [{"rowid": "s", "amount": amount + n} for n in range(7)]}
    reader, spec, calls = setup(rows, max_candidate_rows=1, max_candidate_bytes=1,
                                context_fields={"e": ["amount"]})
    try:
        for index in (7, 8):
            pages = []
            reader.stream_relation_contexts(project_id=42, row_indices=[index], relation_specs=[spec],
                driver_rows={index: {"users": [{"accountId": "a"}]}}, page_callback=pages.append,
                page_rows=50, max_context_rows=1, max_context_bytes=1, max_fanout_per_row=1)
            assert [len(page[index]["rel"]) for page in pages] == [1] * 7
            assert [page[index]["rel"][0]["e"]["amount"] for page in pages] == [amount + n for n in range(7)]
        assert [call["datasource_id"] for call in calls] == [2, 3]
    finally:
        reader.close()


def test_streaming_pages_keep_same_shape_and_boundaries():
    reader, spec, _ = setup({2: [{"accountId": "account-1", "sid": "row-1"}],
        3: [{"rowid": "row-1", "employeeNo": str(index)} for index in range(5)]})
    pages = []
    reader.stream_relation_contexts(project_id=42, row_indices=[7], relation_specs=[spec],
        driver_rows={7: {"users": [{"accountId": "account-1"}]}}, page_callback=pages.append, page_rows=2)
    assert [len(page[7]["rel"]) for page in pages] == [2, 2, 1]


@pytest.mark.parametrize("payload,binding,exception", [
    (["a", "b"], None, RelationContextBindingUnsupported),
    ({"nested": {"x": 1}}, {"key_path": "nested"}, RelationContextBindingUnsupported),
    (list(range(1001)), {"key_path": "[*]"}, RelationContextLimitExceeded)])
def test_value_binding_failure_is_not_zero(payload, binding, exception):
    reader, spec, _ = setup()
    spec["joins"][0]["left_binding"] = binding
    with pytest.raises(exception):
        resolve(reader, spec, {"users": payload})


def test_contexts_feed_ir_using_target_employee_number_as_rid():
    from app.pipeline.mapping_ir import MappingIRExecutor
    reader, spec, _ = setup({2: [{"accountId": "account-1", "sid": "row-1"}],
        3: [{"rowid": "row-1", "employeeNo": "EMP-42"}]})
    plan_sources = deepcopy(reader.sources)
    for source, alias in zip(plan_sources, ("d", "h", "e")):
        source["scan_alias"] = alias
    plan = {"project_id": 42, "sources": plan_sources,
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "ontology": {"publish_namespace": "ns", "identity_value_contract": "typed-numeric/v2",
            "classes": [{"class_name": name, "identity_rule": {"datasource_id": ds,
                "primary_source_table": alias, "scan_id": source["scan_id"],
                "id_expression": expression}}
                for name, ds, alias, source, expression in [
                    ("Driver", 1, "d", reader.sources[0], "{namespace}_Driver:{d.id}"),
                    ("Employee", 3, "e", reader.sources[2], "{namespace}_Employee:{e.employeeNo}")]],
            "relationships": [{"relationship_key": "rel", "from_class": "Driver", "to_class": "Employee",
                "materialization_mode": "source_backed", "materialization_status": "validated",
                "evidence_refs": [{"evidence_type": "relationship_source_validation",
                    "contract": "relationship_source_validation/v2", "status": "validated",
                    "relation_fetch": {"available": True, "endpoint_presence_verified": True}}],
                "relationship_rule": {"materialization_driver": {"datasource_id": 1, "table": "d", **reader.sources[0]}},
                "relation_fetch_spec": {"contract": "relation_fetch_spec/v1",
                    "driver": {"datasource_id": 1, "table": "d", **reader.sources[0]},
                    "table_sources": spec["table_sources"], "hops": spec["joins"],
                    "endpoint_ids": {"from": "{namespace}_Driver:{d.id}", "to": "{namespace}_Employee:{e.employeeNo}"}}}]}}
    executor = MappingIRExecutor(plan)
    row = {"id": "driver-1", "users": [{"accountId": "account-1"}]}
    contexts = resolve(reader, spec, row)[7]
    output = executor.transform_row(scan_id="driver", row_index=7, row=row, relation_contexts=contexts)
    assert {(edge.from_id, edge.to_id) for edge in output.relations} == {("ns_Driver:driver-1", "ns_Employee:EMP-42")}
    assert output.failures == []


def test_factory_preserves_separate_grants_and_frozen_windows(monkeypatch):
    from app.sources import reader_factory
    made = []

    class Reader:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            made.append(kwargs)
        def iter_rows(self, **kwargs):
            ds = self.kwargs["access_ref"]["datasource_id"]
            data = {2: {"accountId": "account-1", "sid": "row-1"}, 3: {"rowid": "row-1", "employeeNo": "EMP-42"}}
            yield {"row_index": 0, "data": data[ds]}

    monkeypatch.setattr(reader_factory, "HttpApiSourceReader", Reader)
    _, spec, _ = setup()
    sources = list(spec["table_sources"].values())
    for source in sources:
        source["access_ref"] = {"resource_binding_id": source["datasource_id"] * 10}
        source["source_ref"] = {"connector_key": "http_api", "resource_id": "shared", "provider_key": "generic"}
    plan = {"sources": sources, "release_scope": {"api_source_dispatch_key": "dispatch", "api_source_sync": {"checkpoint_version": 9}},
            "plan_checksum": "a" * 64}
    registry = reader_factory.build_source_reader_registry(postgres_reader=object(), project_id=42, plan=plan, release_batch_id=8)
    wrapped = registry.create(sources[0])
    assert resolve(wrapped, spec)[7]["rel"][0]["e"]["employeeNo"] == "EMP-42"
    assert [entry["access_ref"]["resource_binding_id"] for entry in made] == [10, 20, 30]
    assert all(entry["read_context"]["upper_bound"] == "2026-11-13T00:00:00Z" for entry in made)
    assert all(entry["access_ref"]["dispatch_key"] == "dispatch" and entry["access_ref"]["plan_checksum"] == "a" * 64 for entry in made)
    unauthorized = deepcopy(sources[1])
    unauthorized.update(datasource_id=99, scan_id="unauthorized", scan_alias="unauthorized")
    plan["sources"].append(unauthorized)
    with pytest.raises(ValueError, match="唯一冻结扫描"):
        registry.create(plan["sources"][-1])


def test_legacy_table_datasources_are_resolved_only_with_unique_frozen_scans():
    sources = [scan(1, "driver", "d"), scan(2, "helper", "h"), scan(3, "endpoint", "e")]
    reader, spec, _ = setup({2: [{"accountId": "account-1", "sid": "row-1"}],
                             3: [{"rowid": "row-1", "employeeNo": "EMP-42"}]}, sources=sources)
    spec.pop("table_sources")
    spec["table_datasources"] = {"d": 1, "h": 2, "e": 3}
    assert resolve(reader, spec)[7]["rel"][0]["e"]["employeeNo"] == "EMP-42"


def test_context_projection_keeps_join_and_identity_but_omits_wide_display_payload():
    reader, spec, _ = setup({2: [{"accountId": "account-1", "sid": "row-1", "large": "x" * 10000}],
                            3: [{"rowid": "row-1", "employeeNo": "EMP-42", "large": "x" * 10000}]})
    reader.context_fields = {"e": ["employeeNo"]}
    context = resolve(reader, spec)[7]["rel"][0]
    assert context["e"] == {"rowid": "row-1", "employeeNo": "EMP-42"}
    assert context["h"] == {"accountId": "account-1", "sid": "row-1"}


def test_projected_api_snapshot_is_reused_across_driver_pages():
    reader, spec, calls = setup({
        2: [{"accountId": "account-1", "sid": "row-1", "large": "x" * 10000}],
        3: [{"rowid": "row-1", "employeeNo": "EMP-42", "large": "x" * 10000}],
    }, max_candidate_bytes=1024)
    reader.context_fields = {"e": ["employeeNo"]}
    assert resolve(reader, spec)[7]["rel"][0]["e"]["employeeNo"] == "EMP-42"
    second_page = reader.resolve_relation_contexts(
        project_id=42, row_indices=[8], relation_specs=[spec],
        driver_rows={8: {"users": [{"accountId": "account-1"}]}},
    )
    assert second_page[8]["rel"][0]["e"]["employeeNo"] == "EMP-42"
    assert [call["datasource_id"] for call in calls] == [2, 3]


def test_incremental_api_auxiliary_snapshot_fails_before_remote_read():
    reader, spec, calls = setup()
    reader.sources[1]["read_context"]["read_mode"] = "incremental"
    spec["table_sources"]["h"]["read_context"]["read_mode"] = "incremental"
    with pytest.raises(ValueError, match="api_relation_context_full_snapshot_required"):
        resolve(reader, spec)
    assert calls == []


def test_http_reader_keeps_frozen_scope_and_checks_project_before_grant():
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace
    from app.sources.http_api import HttpApiSourceReader

    class Adapter:
        def iter_rows(self, **kwargs):
            assert kwargs["read_context"]["upper_bound"] == "fixed"
            for index, deleted in enumerate(("1", "0")):
                yield {"row_index": index, "data": {"id": str(index), "deleted": deleted},
                       "source_cursor": {"position": index}}

    reader = HttpApiSourceReader(grant=SimpleNamespace(resource_id="shared", expires_at=datetime.now(UTC) + timedelta(minutes=5)),
        access_ref={"project_id": 42, "datasource_id": 2}, provider_adapter=Adapter(),
        read_context={"upper_bound": "fixed", "row_scope": {"exclusions": [{"column": "deleted", "op": "eq", "value": "1"}]}})
    rows = list(reader.iter_rows(project_id=42, datasource_id=2, table_name="shared"))
    assert rows == [{"row_index": 1, "data": {"id": "1", "deleted": "0"}}]
    assert reader.candidate_cursor == {"position": 1}
    with pytest.raises(ValueError, match="project_id"):
        list(reader.iter_rows(project_id=999, datasource_id=2, table_name="shared"))
    with pytest.raises(ValueError, match="datasource_id"):
        list(reader.iter_rows(project_id=42, datasource_id=99, table_name="shared"))


def test_row_scope_any_all_unknown_conditions_fail_closed():
    scope = {"exclusions": [{"column": "deleted", "op": "eq", "value": "1"},
                              {"column": "name", "op": "starts_with", "value": "private"}]}
    assert not _row_scope_keeps({"deleted": "1"}, scope)
    assert _row_scope_keeps({"deleted": None}, scope)
    assert _row_scope_keeps({"deleted": "1"}, {**scope, "match_mode": "all"})
    with pytest.raises(ValueError, match="unsupported"):
        _row_scope_keeps({}, {"exclusions": [{"column": "x", "op": "unknown"}]})

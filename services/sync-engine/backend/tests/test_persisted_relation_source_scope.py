"""Actual PostgreSQL joins in a private schema; never modify the business views."""
from contextlib import contextmanager
from decimal import Decimal
import json
import importlib.util
import os
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

from app.sources.postgres import PostgresSourceReader, SourceRevisionStaleError, RelationContextBindingUnsupported, RelationContextLimitExceeded

URL = os.getenv("TEST_DATA_SYNC_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="requires the isolated data-sync PostgreSQL test database")


@pytest.fixture(scope="session", autouse=True)
def install_source_json_decoder():
    if not URL:
        return
    path = Path(__file__).resolve().parents[3] / "backend/services/source_value_binding_sql.py"
    spec = importlib.util.spec_from_file_location("source_value_binding_sql_fixture", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with psycopg.connect(URL, autocommit=True) as connection:
        connection.execute(module.DATA_SYNC_TRY_JSONB_SQL)
        connection.execute(module.DATA_SYNC_TRY_JSONB_SQL)


class _Cursor:
    def __init__(self, cursor, qualified_view, statements):
        self.cursor = cursor
        self.qualified_view = qualified_view
        self.statements = statements

    @property
    def itersize(self):
        return self.cursor.itersize

    @itersize.setter
    def itersize(self, value):
        self.cursor.itersize = value

    def execute(self, statement, params):
        self.statements.append(str(statement))
        # Only substitute the view namespace; exercise the production SQL,
        # materialized CTEs, parameters and server cursor against PostgreSQL.
        return self.cursor.execute(str(statement).replace("public.data_sync_source_rows_v2", self.qualified_view), params)

    def fetchmany(self, size):
        return self.cursor.fetchmany(size)

    def close(self):
        self.cursor.close()


class _Connection:
    def __init__(self, connection, qualified_view, statements):
        self.connection = connection
        self.qualified_view = qualified_view
        self.statements = statements

    @property
    def adapters(self):
        return self.connection.adapters

    def execute(self, statement):
        return self.connection.execute(statement)

    def cursor(self, **kwargs):
        return _Cursor(self.connection.cursor(**kwargs), self.qualified_view, self.statements)


@pytest.fixture
def persisted_source():
    schema = "relation_scope_" + uuid4().hex[:12]
    qualified = f'"{schema}".data_sync_source_rows_v2'
    with psycopg.connect(URL, autocommit=True) as connection:
        connection.execute(sql.SQL("create schema {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL("""create table {}.data_sync_source_rows_v2 (
            project_id bigint,datasource_id bigint,table_name text,row_index bigint,
            row_key text,row_data json,data_revision_id bigint,row_state text,
            source_row_ref jsonb default '{{}}'::jsonb)""").format(sql.Identifier(schema)))
    statements = []

    @contextmanager
    def factory():
        with psycopg.connect(URL) as connection:
            yield _Connection(connection, qualified, statements)

    def insert(rows):
        with psycopg.connect(URL, autocommit=True) as connection:
            with connection.cursor() as cursor:
                cursor.executemany(sql.SQL("insert into {}.data_sync_source_rows_v2 (project_id,datasource_id,table_name,row_index,row_key,row_data,data_revision_id,row_state) values (%s,%s,%s,%s,%s,%s::json,%s,%s)").format(sql.Identifier(schema)),
                    [(42, datasource, table, index, key, data if isinstance(data, str) else json.dumps(data), revision, state)
                     for datasource, table, index, key, data, revision, state in rows])

    try:
        yield PostgresSourceReader(factory), insert, statements
    finally:
        with psycopg.connect(URL, autocommit=True) as connection:
            connection.execute(sql.SQL("drop schema {} cascade").format(sql.Identifier(schema)))


def _spec():
    return {"relationship_key": "rel", "driver_table": "from_role", "driver_datasource_id": 7,
        "table_sources": {
            "from_role": {"datasource_id": 7, "table_name": "shared", "data_revision_id": 10},
            "to_role": {"datasource_id": 8, "table_name": "shared", "data_revision_id": 10,
                "row_scope": {"exclusions": [{"field": "exclude", "operator": "eq", "value": "1"}]},
                "row_filter_sql": "coalesce(row_data ->> 'exclude','') <> '1'"}},
        "joins": [{"left_table": "from_role", "left_field": "link", "right_table": "to_role", "right_field": "link", "operator": "field_eq"}]}


def test_aliases_active_scope_and_revision_upper_bound_use_actual_driver_batch(persisted_source):
    reader, insert, statements = persisted_source
    insert([(7, "shared", 1, "driver", {"link": "stale-driver"}, 10, "active"),
            (8, "shared", 1, "keep", {"link": "current", "id": "keep"}, 10, "active"),
            (8, "shared", 2, "old", {"link": "current", "id": "old"}, 9, None),
            (8, "shared", 3, "deleted", {"link": "current", "id": "deleted"}, 10, "deleted"),
            (8, "shared", 4, "filtered", {"link": "current", "id": "filtered", "exclude": "1"}, 10, "active"),
            (9, "shared", 1, "other-source", {"link": "current", "id": "other-source"}, 10, "active")])
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[1], relation_specs=[_spec()],
        driver_rows={1: {"link": "current", "source": "actual-batch"}}, batch_size=1)[1]["rel"]
    assert {context["to_role"]["id"] for context in contexts} == {"keep", "old"}
    assert all(context["from_role"]["source"] == "actual-batch" for context in contexts)
    assert all(context["to_role"]["__datagov_row_key"] in {"keep", "old"} for context in contexts)
    assert "jsonb_to_recordset" in statements[0] and "target_rows_0 as materialized" in statements[0]
    assert "data_sync_source_rows_v1" not in statements[0]


def test_future_candidate_revision_fails_instead_of_being_hidden(persisted_source):
    reader, insert, _ = persisted_source
    insert([(8, "shared", 1, "future", {"link": "current"}, 11, "active")])
    with pytest.raises(SourceRevisionStaleError) as error:
        reader.resolve_relation_contexts(project_id=42, row_indices=[1], relation_specs=[_spec()],
            driver_rows={1: {"link": "current"}})
    assert error.value.code == "source_data_revision_stale"
    assert error.value.expected == 10 and error.value.observed == 11
    assert error.value.source_revision == {'datasource_id': 8, 'table_name': 'shared',
                                           'expected_revision': 10, 'observed_revision': 11}


def test_missing_candidate_revision_fails_but_left_join_miss_still_returns_context(persisted_source):
    from app.sources.postgres import SourceRevisionMissingError

    reader, insert, _ = persisted_source
    kwargs = dict(project_id=42, row_indices=[1], relation_specs=[_spec()], driver_rows={1: {"link": "current"}})
    assert reader.resolve_relation_contexts(**kwargs)[1]["rel"][0]["to_role"] == {}
    insert([(8, "shared", 1, "missing", {"link": "current"}, None, "active")])
    with pytest.raises(SourceRevisionMissingError) as error:
        reader.resolve_relation_contexts(**kwargs)
    assert error.value.code == 'source_data_revision_missing'
    assert error.value.source_revision == {'datasource_id': 8, 'table_name': 'shared',
                                           'expected_revision': 10, 'observed_revision': None}


def test_driver_reread_uses_v2_active_scope_when_no_batch_supplied(persisted_source):
    reader, insert, _ = persisted_source
    insert([(7, "shared", 1, "active", {"link": "current"}, 9, "active"),
            (7, "shared", 2, "deleted", {"link": "current"}, 10, "deleted"),
            (7, "shared", 3, "filtered", {"link": "current", "exclude": "1"}, 10, "active"),
            (7, "shared", 4, "legacy", {"link": "current"}, 9, None),
            (8, "shared", 1, "match", {"link": "current"}, 9, "active")])
    spec = _spec()
    spec["table_sources"]["from_role"]["row_filter_sql"] = "coalesce(row_data ->> 'exclude','') <> '1'"
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[1, 2, 3, 4], relation_specs=[spec])
    assert set(contexts) == {1, 4}


def test_streaming_reuses_supplied_rows_and_flushes_bounded_pages(persisted_source):
    reader, insert, _ = persisted_source
    insert([(8, "shared", index, str(index), {"link": "current"}, 9, "active") for index in range(5)])
    pages = []
    reader.stream_relation_contexts(project_id=42, row_indices=[1], relation_specs=[_spec()],
        driver_rows={1: {"link": "current"}}, page_callback=pages.append, page_rows=2, batch_size=2)
    assert [sum(len(contexts) for relationships in page.values() for contexts in relationships.values()) for page in pages] == [2, 2, 1]


def test_synthetic_row_key_is_available_in_candidate_filter_and_context(persisted_source):
    reader, insert, _ = persisted_source
    insert([(8, "shared", 1, "physical-key", {"id": "target"}, 10, "active")])
    spec = _spec()
    spec["joins"][0]["right_field"] = "__datagov_row_key"
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[1], relation_specs=[spec],
        driver_rows={1: {"link": "physical-key"}})
    assert contexts[1]["rel"][0]["to_role"]["__datagov_row_key"] == "physical-key"


@pytest.mark.parametrize("path,payload", [
    ("custom.business_key", {"custom": {"business_key": "A"}}),
    ("items[0].id", {"items": [{"id": "A"}]}),
    ("items[*].id", {"items": [{"id": "A"}, {"id": "B"}]}),
])
def test_native_explicit_bindings_match_in_postgresql_candidates_and_joins(persisted_source, path, payload):
    reader, insert, _ = persisted_source
    insert([(8, "shared", 1, "a", {"id": "target-a", "link": {"business": {"key": "A"}}}, 10, "active"),
            (8, "shared", 2, "b", {"id": "target-b", "link": {"business": {"key": "B"}}}, 10, "active")])
    spec = _spec()
    spec["joins"][0].update(left_binding={"key_path": path}, right_binding={"key_path": "business.key"})
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[1], relation_specs=[spec], driver_rows={1: {"link": payload}})[1]["rel"]
    assert {context["to_role"]["id"] for context in contexts} == ({"target-a", "target-b"} if "*" in path else {"target-a"})


@pytest.mark.parametrize("decimal_key", [None, "9007199254740993.01", "0.0000000000000000000000000001", "1e-28"])
def test_persisted_wildcard_contexts_materialize_all_ir_edges(persisted_source, decimal_key):
    from app.pipeline.mapping_ir import MappingIRExecutor
    reader, insert, _ = persisted_source
    insert([(8, "shared", 1, "a", {"id": "a", "link": ('{"business":{"key":' + decimal_key + '}}') if decimal_key else {"business": {"key": "A"}}}, 10, "active"),
            (8, "shared", 2, "b", {"id": "b", "link": {"business": {"key": "B"}}}, 10, "active")])
    source_spec = _spec()
    source_spec["joins"][0].update(left_binding=None if decimal_key else {"key_path": "items[*].id"}, right_binding={"key_path": "business.key"})
    plan = {"project_id": 42, "sources": [{**source, "scan_id": alias, "scan_alias": alias}
                for alias, source in source_spec["table_sources"].items()],
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "ontology": {"publish_namespace": "ns", "identity_value_contract": "typed-numeric/v2", "classes": [
            {"class_name": name, "identity_rule": {"datasource_id": ds, "primary_source_table": alias,
                "id_expression": f"{{namespace}}_{name}:{{{alias}.id}}"}}
            for name, ds, alias in (("From", 7, "from_role"), ("To", 8, "to_role"))],
            "relationships": [{"relationship_key": "rel", "from_class": "From", "to_class": "To",
                "materialization_mode": "source_backed", "materialization_status": "validated", "evidence_refs": [{'evidence_type': 'relationship_source_validation', 'contract': 'relationship_source_validation/v2', 'status': 'validated', 'relation_fetch': {'available': True, 'endpoint_presence_verified': True}}],
                "relationship_rule": {"materialization_driver": {"datasource_id": 7, "table": "from_role"}},
                "relation_fetch_spec": {"contract": "relation_fetch_spec/v1", "driver": {"datasource_id": 7, "table": "from_role"},
                    "hops": source_spec["joins"], "endpoint_ids": {"from": "{namespace}_From:{from_role.id}", "to": "{namespace}_To:{to_role.id}"}}}]}}
    executor = MappingIRExecutor(plan)
    row = {"id": "d1", "link": format(Decimal(decimal_key), "f") if decimal_key else {"items": [{"id": "A"}, {"id": "B"}]}}
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[1],
        relation_specs=list(executor.relation_context_specs_for_scan("from_role")), driver_rows={1: row})
    output = executor.transform_row(scan_id="from_role", row_index=1, row=row, relation_contexts=contexts[1])
    expected = {("ns_From:d1", "ns_To:a")} if decimal_key else {("ns_From:d1", "ns_To:a"), ("ns_From:d1", "ns_To:b")}
    assert {(edge.from_id, edge.to_id) for edge in output.relations} == expected
    assert output.failures == []


@pytest.mark.parametrize("payload,binding", [(["A", "B"], None), ({"custom": {"nested": "A"}}, {"key_path": "custom"})])
def test_unsupported_key_shapes_fail_explicitly_instead_of_returning_zero(persisted_source, payload, binding):
    reader, insert, _ = persisted_source
    insert([(8, "shared", 1, "bad", {"link": payload}, 10, "active")])
    spec = _spec()
    spec["joins"][0]["right_binding"] = binding
    with pytest.raises(RelationContextBindingUnsupported):
        reader.resolve_relation_contexts(project_id=42, row_indices=[1], relation_specs=[spec], driver_rows={1: {"link": "A"}})


def test_helper_array_budget_is_not_a_silent_limit(persisted_source):
    reader, insert, _ = persisted_source
    insert([(8, "shared", 1, "large", {"link": list(range(1001))}, 10, "active")])
    spec = _spec()
    spec["joins"][0]["right_binding"] = {"key_path": "[*]"}
    with pytest.raises(RelationContextLimitExceeded) as error:
        reader.resolve_relation_contexts(project_id=42, row_indices=[1], relation_specs=[spec], driver_rows={1: {"link": "0"}})
    assert error.value.code == "relation_value_binding_fanout_exceeded"


@pytest.mark.parametrize("value", [0, False])
def test_auto_object_keys_keep_zero_and_false(persisted_source, value):
    reader, insert, _ = persisted_source
    insert([(8, "shared", 1, "valid", {"link": {"sid": value}}, 10, "active")])
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[1], relation_specs=[_spec()], driver_rows={1: {"link": {"id": value}}})
    assert contexts[1]["rel"][0]["to_role"]["link"]["sid"] == value


def test_single_native_array_uses_the_same_automatic_key_priority(persisted_source):
    reader, insert, _ = persisted_source
    insert([(8, "shared", 1, "one", {"link": [{"sid": "A", "name": "display"}]}, 10, "active")])
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[1], relation_specs=[_spec()], driver_rows={1: {"link": {"id": "A"}}})
    assert contexts[1]["rel"][0]["to_role"]["link"] == [{"sid": "A", "name": "display"}]


@pytest.mark.parametrize("left,right,binding", [
    ('{"id":"A"}', '{"sid":"A"}', None),
    ('{"business":{"key":"A"}}', '{"business":{"key":"A"}}', {"key_path": "business.key"}),
    ('\n {"business":{"key":"A"}}', '\t{"business":{"key":"A"}}', {"key_path": "business.key"}),
    ("[business ID]", "[business ID]", None),
    ("{business ID}", "{business ID}", None),
    ('[{"sid":"A"}]', '[{"sid":"A"}]', {"key_path": "[*].sid"}),
])
def test_json_text_and_invalid_bracket_ids_keep_the_same_key_semantics(persisted_source, left, right, binding):
    reader, insert, _ = persisted_source
    insert([(8, "shared", 1, "text", {"link": right}, 10, "active")])
    spec = _spec()
    spec["joins"][0].update(left_binding=binding, right_binding=binding)
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[1], relation_specs=[spec], driver_rows={1: {"link": left}})
    assert contexts[1]["rel"][0]["to_role"]["link"] == right


def test_json_decoder_is_immutable_strict_invoker_and_idempotently_installed():
    with psycopg.connect(URL) as connection:
        row = connection.execute("select provolatile,proisstrict,prosecdef,proparallel from pg_proc where oid=to_regprocedure('public.data_sync_try_jsonb(text)')").fetchone()
        assert row == ("i", True, False, "s")
        assert connection.execute("select public.data_sync_try_jsonb(%s)", ('[business ID]',)).fetchone()[0] == "[business ID]"
        assert connection.execute("select public.data_sync_try_jsonb(%s)", ('{"sid":"A"}',)).fetchone()[0] == {"sid": "A"}
        if connection.execute("select exists(select 1 from pg_roles where rolname='datagov_sync_reader')").fetchone()[0]:
            assert connection.execute("select has_function_privilege('datagov_sync_reader','public.data_sync_try_jsonb(text)','EXECUTE')").fetchone()[0]


def test_key_whitespace_trim_never_removes_business_letters(persisted_source):
    reader, insert, _ = persisted_source
    insert([(8, "shared", 1, "letter", {"link": "vIDv"}, 10, "active"),
            (8, "shared", 2, "different", {"link": "ID"}, 10, "active")])
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[1], relation_specs=[_spec()],
        driver_rows={1: {"link": "\v vIDv \v"}})
    assert [context["to_role"]["link"] for context in contexts[1]["rel"]] == ["vIDv"]


@pytest.mark.parametrize("foreign_key,target_number", [(Decimal("1.00"), "1"), (1.0, "1.00"), (1, "1.0"),
                                                       (Decimal("9007199254740993.0100"), "9007199254740993.01")])
def test_numeric_fk_sql_ir_and_staged_endpoints_agree_across_scale(persisted_source, foreign_key, target_number):
    from app.database import PostgresRuntime
    from app.pipeline.mapping_ir import MappingIRExecutor
    from app.pipeline.staging import PipelineStageRepository
    reader, insert, _ = persisted_source
    insert([(8, "shared", 1, "target", '{"id":"target","tag":"X","link":' + target_number + '}', 10, "active")])
    source_spec = _spec()
    plan = {"project_id": 42, "sources": [{**source, "scan_id": alias, "scan_alias": alias}
                for alias, source in source_spec["table_sources"].items()],
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "ontology": {"publish_namespace": "ns", "identity_value_contract": "typed-numeric/v2", "classes": [
            {"class_name": "From", "identity_rule": {"datasource_id": 7, "primary_source_table": "from_role", "id_expression": "{namespace}_From:{from_role.id}"}},
            {"class_name": "To", "identity_rule": {"datasource_id": 8, "primary_source_table": "to_role", "id_expression": "{namespace}_To:{to_role.link}:{to_role.tag}"}}],
            "relationships": [{"relationship_key": "rel", "from_class": "From", "to_class": "To",
                "materialization_mode": "source_backed", "materialization_status": "validated", "evidence_refs": [{'evidence_type': 'relationship_source_validation', 'contract': 'relationship_source_validation/v2', 'status': 'validated', 'relation_fetch': {'available': True, 'endpoint_presence_verified': True}}],
                "relationship_rule": {"materialization_driver": {"datasource_id": 7, "table": "from_role"}},
                "relation_fetch_spec": {"contract": "relation_fetch_spec/v1", "driver": {"datasource_id": 7, "table": "from_role"},
                    "hops": source_spec["joins"], "endpoint_ids": {"from": "{namespace}_From:{from_role.id}", "to": "{namespace}_To:{to_role.link}:{to_role.tag}"}}}]}}
    executor = MappingIRExecutor(plan)
    row = {"id": "d1", "link": foreign_key}
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[1],
        relation_specs=list(executor.relation_context_specs_for_scan("from_role")), driver_rows={1: row})
    source = executor.transform_row(scan_id="from_role", row_index=1, row=row, relation_contexts=contexts[1])
    target = executor.transform_row(scan_id="to_role", row_index=1, row=contexts[1]["rel"][0]["to_role"])
    assert source.relations[0].to_id == target.objects[0].object_id
    assert source.failures == [] and target.failures == []
    runtime = PostgresRuntime(URL, schema="numeric_endpoints_" + uuid4().hex[:12])
    try:
        runtime.initialize()
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(run_id="numeric", project_id=42, release_batch_id=None, plan_id="fixture", plan_checksum="a" * 64)
        repository.stage_row(run_id="numeric", scan_id="from_role", row_index=1, output=source)
        repository.stage_row(run_id="numeric", scan_id="to_role", row_index=1, output=target)
        assert len(list(repository.iter_relations(run_id="numeric"))) == 1
        assert repository.relationship_quality_summary(run_id="numeric")[0]["excluded_object_reference_count"] == 0
    finally:
        runtime.drop_schema()
        runtime.close()


def test_composite_hash_uses_actual_typed_candidate_identity_after_and_join(persisted_source):
    from app.pipeline.mapping_ir import MappingIRExecutor
    from app.pipeline.staging import PipelineStageRepository
    from app.database import PostgresRuntime

    reader, insert, _ = persisted_source
    insert([(8, "shared", 1, "native-number", {"link": 1, "tenant": 7, "version": 1, "tag": "001"}, 10, "active"),
            (8, "shared", 2, "business-code", {"link": "001", "tenant": 7, "version": 1, "tag": "001"}, 10, "active")])
    spec = _spec()
    spec["joins"].extend({"left_table": "from_role", "left_field": field, "right_table": "to_role", "right_field": field, "operator": "field_eq"}
        for field in ("tenant", "version"))
    target_identity = "{namespace}_To:hash_v1(to_role.tenant,to_role.link,to_role.version,to_role.tag)"
    plan = {"project_id": 42, "sources": [{**source, "scan_id": alias, "scan_alias": alias}
                for alias, source in spec["table_sources"].items()],
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "ontology": {"publish_namespace": "ns", "identity_value_contract": "typed-numeric/v2", "classes": [
            {"class_name": "From", "identity_rule": {"datasource_id": 7, "primary_source_table": "from_role", "id_expression": "{namespace}_From:{from_role.id}"}},
            {"class_name": "To", "identity_rule": {"datasource_id": 8, "primary_source_table": "to_role", "id_expression": target_identity}}],
            "relationships": [{"relationship_key": "rel", "from_class": "From", "to_class": "To",
                "materialization_mode": "source_backed", "materialization_status": "validated", "evidence_refs": [{'evidence_type': 'relationship_source_validation', 'contract': 'relationship_source_validation/v2', 'status': 'validated', 'relation_fetch': {'available': True, 'endpoint_presence_verified': True}}],
                "relationship_rule": {"materialization_driver": {"datasource_id": 7, "table": "from_role"}},
                "relation_fetch_spec": {"contract": "relation_fetch_spec/v1", "driver": {"datasource_id": 7, "table": "from_role"},
                    "hops": spec["joins"], "endpoint_ids": {"from": "{namespace}_From:{from_role.id}", "to": target_identity}}}]}}
    executor = MappingIRExecutor(plan)
    row = {"id": "d1", "link": Decimal("1.00"), "tenant": 7, "version": 1}
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[1],
        relation_specs=list(executor.relation_context_specs_for_scan("from_role")), driver_rows={1: row})
    candidates = contexts[1]["rel"]
    assert len(candidates) == 1 and candidates[0]["to_role"]["__datagov_row_key"] == "native-number"
    source = executor.transform_row(scan_id="from_role", row_index=1, row=row, relation_contexts=contexts[1])
    target = executor.transform_row(scan_id="to_role", row_index=1, row=candidates[0]["to_role"])
    text_target = executor.transform_row(scan_id="to_role", row_index=2,
        row={"link": "001", "tenant": 7, "version": 1, "tag": "001"})
    assert source.relations[0].to_id == target.objects[0].object_id
    assert target.objects[0].object_id != text_target.objects[0].object_id
    runtime = PostgresRuntime(URL, schema="composite_hash_" + uuid4().hex[:12])
    try:
        runtime.initialize()
        repository = PipelineStageRepository(runtime.connection)
        repository.create_run(run_id="composite", project_id=42, release_batch_id=None, plan_id="fixture", plan_checksum="a" * 64)
        repository.stage_row(run_id="composite", scan_id="from_role", row_index=1, output=source)
        repository.stage_row(run_id="composite", scan_id="to_role", row_index=1, output=target)
        assert len(list(repository.iter_relations(run_id="composite"))) == 1
        assert repository.relationship_quality_summary(run_id="composite")[0]["excluded_object_reference_count"] == 0
    finally:
        runtime.drop_schema()
        runtime.close()


@pytest.mark.parametrize("foreign_key,target_value,matched", [
    ("1", 1, True), (1, "1", True), (Decimal("1.00"), 1, True),
    (1.0, Decimal("1.00"), True), ("  code  ", "code", True),
    ("code", "  code  ", True), ("001", 1, False), ("1.00", 1, False),
])
def test_hash_endpoint_automatic_helper_preserves_real_pg_raw_atoms(persisted_source, foreign_key, target_value, matched):
    from app.pipeline.mapping_ir import MappingIRExecutor
    from test_relation_value_binding import _plan
    reader, insert, _ = persisted_source
    payload = '{"rowid":' + str(target_value) + '}' if isinstance(target_value, Decimal) else {"rowid": target_value}
    insert([(8, "shared", 1, "target", payload, 10, "active")])
    plan = _plan()
    plan["project_id"] = 42
    plan["mapping"]["rules"] = []
    for source, cls, ds, alias in zip(plan["sources"], plan["ontology"]["classes"], (7, 8), ("topic", "meeting")):
        source.update(datasource_id=ds, table_name="shared", scan_alias=alias, storage="postgresql_view_v2", data_revision_id=10)
        cls["source_refs"] = [{"datasource_id": ds, "table_name": alias}]
        cls["identity_rule"]["datasource_id"] = ds
    expression = "{namespace}_Meeting:hash_v1(meeting.rowid)"
    plan["ontology"]["classes"][1]["identity_rule"]["id_expression"] = expression
    plan["ontology"]["relationships"][0]["relationship_rule"]["to_id_expression"] = expression
    executor = MappingIRExecutor(plan)
    row = {"rowid": "t1", "biz_tpc_meeting": foreign_key}
    specs = executor.relation_context_specs_for_scan("scan-topic")
    assert len(specs) == 1
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[1], relation_specs=specs, driver_rows={1: row})
    output = executor.transform_row(scan_id="scan-topic", row_index=1, row=row, relation_contexts=contexts[1])
    target = executor.transform_row(scan_id="scan-meeting", row_index=1, row={"rowid": target_value})
    assert [edge.to_id for edge in output.relations] == ([target.objects[0].object_id] if matched else [])


def test_aliased_self_hash_uses_bound_physical_scan_for_actual_pg_helper(persisted_source):
    from app.pipeline.mapping_ir import MappingIRExecutor
    from test_hash_endpoint_source_contract import _aliased_self_plan
    reader, insert, _ = persisted_source
    insert([(7, "items", 1, "child", {"id": "child", "parent": "1"}, 10, "active"),
            (7, "items", 2, "parent", {"id": 1}, 10, "active")])
    plan = _aliased_self_plan()
    plan["sources"][0].update(storage="postgresql_view_v2", data_revision_id=10)
    executor = MappingIRExecutor(plan)
    specs = executor.relation_context_specs_for_scan("asset")
    assert specs[0]["table_sources"]["parent_role"]["storage"] == "postgresql_view_v2"
    row = {"id": "child", "parent": "1"}
    contexts = reader.resolve_relation_contexts(project_id=42, row_indices=[1], relation_specs=specs, driver_rows={1: row})
    assert contexts[1]["parent"][0]["parent_role"]["__datagov_row_key"] == "parent"
    output = executor.transform_row(scan_id="asset", row_index=1, row=row, relation_contexts=contexts[1])
    target_id = executor.transform_row(scan_id="asset", row_index=2, row={"id": 1}).objects[0].object_id
    assert [edge.to_id for edge in output.relations] == [target_id]

"""关系闭包的 reader → MappingIR → sink 行为矩阵。

运行：python -m pytest tests/test_relation_closure_compatibility_matrix.py -q
边界：Postgres 游标、在线 HTTP 和目标 connector 均为记录型 mock；不声称真库通过。
真实 PostgreSQL 联接另复用 test_persisted_relation_source_scope.py。
"""
from contextlib import contextmanager
from dataclasses import asdict
import json

import httpx
import pytest

from app.pipeline.mapping_ir import MappingIRExecutor
from app.sources.api_relation_context import ApiRelationContextReader
from app.sources.external_db import ExternalDatabaseSourceReader
from app.sources.hybrid import HybridPersistedSourceReader
from app.sources.postgres import PostgresSourceReader
from app.targets.base import PipelineRunContext
from app.targets.m3.sink import M3Sink
from app.targets.plugins.postgresql.sink import PostgreSQLSink
from app.targets.plugins.mysql.sink import MySQLSink
from app.targets.plugins.dm.sink import DMSink
from app.targets.sql.model import compile_sql_target_model, relation_rid_column

from test_postgres_source_reader import FakeConnection
from test_sql_relation_rid_projection import RecordingConnection


PATHS = ["persisted", "external", "hybrid", "api", "api_mixed"]
CASES = ["sid", "accountId", "multi", "zero", "null"]


def fixture(path, case):
    # 三个来源物理表同名，执行期别名和 datasource_id 才能确定身份。
    sources = [{"scan_id": alias, "scan_alias": alias, "datasource_id": ds,
        "table_name": "shared", "storage": "api_source" if path in ("api", "api_mixed") else "postgresql_view_v2",
        "data_revision_id": 10, "read_context": {"read_mode": "full", "upper_bound": "2026-11-13T00:00:00Z"}}
        for ds, alias in [(1, "d"), (2, "h"), (3, "e")]]
    if path == "api_mixed":
        sources[1]["storage"] = "postgresql_view_v2"
        sources[2]["storage"] = "external_source"
    if path == "external":
        for source in sources:
            source["storage"] = "external_source"
    if path == "hybrid":
        sources[1]["storage"] = sources[2]["storage"] = "external_source"
    key = "accountId" if case == "accountId" else "sid"
    requested = ["lookup-1", "lookup-2"] if case == "multi" else ["missing" if case == "zero" else "lookup-1"]
    row = {"id": "driver-1", "users": None if case == "null" else [{key: value, "name": "显示名不得成为RID"} for value in requested]}
    helpers = [{"accountId": f"lookup-{i}", "sid": f"row-{i}"} for i in (1, 2)]
    endpoints = [{"rowid": f"row-{i}", "employeeNo": f"EMP-{i}", "name": "显示名不得成为RID"} for i in (1, 2)]
    hops = [{"left_table": "d", "left_field": "users", "left_binding": {"key_path": f"[*].{key}" if path in ("persisted", "api") or case == "multi" else f"[0].{key}"},
        "right_table": "h", "right_field": "accountId", "operator": "field_eq"},
        {"left_table": "h", "left_field": "sid", "right_table": "e", "right_field": "rowid", "operator": "field_eq"}]
    identities = {"from": "{namespace}_Driver:{d.id}", "to": "{namespace}_Employee:{e.employeeNo}"}
    def rule(alias, ds, field, entity):
        return {"mapping_definition_id": alias, "status": "ready", "mapping_type": "direct", "mapping_ir": {
            "mapping_definition_id": alias, "status": "ready", "mapping_type": "direct",
            "source_refs": [{"datasource_id": ds, "table_name": alias, "field_name": field}],
            "target_ref": {"entity_key": entity, "attribute_key": field, "field_name": field.lower(), "canonical_type": "string"},
            "execution_plan": [], "conditions": [], "error_policy": {"on_failure": "quarantine"}}}
    plan = {"project_id": 42, "sources": sources,
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": [rule("d", 1, "id", "Driver"), rule("e", 3, "employeeNo", "Employee")]},
        "ontology": {"publish_namespace": "ns", "identity_value_contract": "typed-numeric/v2",
            "sql_relation_projection_contract": "relationship-rid/v2",
            "classes": [{"class_name": name, "attributes": [{"field_name": field, "canonical_type": "string"}],
                "identity_rule": {"datasource_id": ds, "primary_source_table": alias, "source_ref": source,
                    "id_expression": expression}}
                for name, ds, alias, source, expression, field in [
                    ("Driver", 1, "d", sources[0], identities["from"], "id"),
                    ("Employee", 3, "e", sources[2], identities["to"], "employeeno")]],
            "relationships": [{"relationship_key": "rel", "edge_name": "employs", "from_class": "Driver", "to_class": "Employee",
                "cardinality": "many_to_many" if case == "multi" else "many_to_one",
                "materialization_mode": "source_backed", "materialization_status": "validated",
                "evidence_refs": [{"evidence_type": "relationship_source_validation", "contract": "relationship_source_validation/v2",
                    "status": "validated", "relation_fetch": {"available": True, "endpoint_presence_verified": True}}],
                "relationship_rule": {"materialization_driver": {**sources[0], "table": "d", "side": "from"}},
                "relation_fetch_spec": {"contract": "relation_fetch_spec/v1", "driver": {**sources[0], "table": "d"},
                    "table_sources": dict(zip(("d", "h", "e"), sources)), "hops": hops, "endpoint_ids": identities}}]}}
    return plan, row, helpers, endpoints


def read_contexts(path, plan, row, helpers, endpoints, specs):
    # API reader 实际执行联接；其余路径测试真实 reader 的游标/NDJSON 解码，联接由上游契约提供。
    matched = []
    for value in row.get("users") or []:
        key = value.get("sid", value.get("accountId"))
        for helper in helpers:
            if key == helper["accountId"]:
                endpoint = next(item for item in endpoints if item["rowid"] == helper["sid"])
                matched.append({"d": row, "h": helper, "e": endpoint})
    contexts = matched or [{"d": row, "h": {}, "e": {}}]
    if path in ("api", "api_mixed"):
        calls = []
        class Rows:
            def iter_rows(self, **kwargs):
                calls.append(kwargs["datasource_id"])
                for index, data in enumerate({2: helpers, 3: endpoints}[kwargs["datasource_id"]]):
                    yield {"row_index": index, "data": data}
        class Registry:
            def create(self, source):
                assert source in plan["sources"]
                return Rows()
        reader = ApiRelationContextReader(Rows(), scan=plan["sources"][0], sources=plan["sources"], project_id=42, registry=Registry())
        result = reader.resolve_relation_contexts(project_id=42, row_indices=[7], relation_specs=specs, driver_rows={7: row})
        assert set(calls) <= {2, 3}
        return result[7]
    if path == "persisted":
        connection = FakeConnection([[{"driver_row_index": 7, "driver_row_data": row,
            "t0_row_data": item["h"] or None, "t1_row_data": item["e"] or None} for item in contexts]])
        @contextmanager
        def factory():
            yield connection
        reader = PostgresSourceReader(factory)
    else:
        def handler(request):
            payload = json.loads(request.content)
            assert payload["driver_rows"]
            request_id = payload["request_id"]
            events = [{"type": "meta", "stream_contract": "relation_context_stream/v2", "request_id": request_id}]
            events += [{"type": "context", "row_index": 7, "relationship_key": "rel", "context": item,
                        "request_id": request_id, "sequence": index} for index, item in enumerate(contexts, 1)]
            events += [{"type": "done", "context_count": len(contexts), "request_id": request_id}]
            return httpx.Response(200, content="\n".join(json.dumps(event) for event in events) + "\n",
                headers={"content-type": "application/x-ndjson"})
        def remote():
            return ExternalDatabaseSourceReader(main_api_base="http://main/api/v1", service_token="test", transport=httpx.MockTransport(handler))
        if path == "external":
            reader = remote()
            try:
                return reader.resolve_relation_contexts(project_id=42, row_indices=[7], relation_specs=specs,
                    driver_rows={7: row})[7]
            finally:
                reader.close()
        else:
            class Persisted:
                def stream_relation_contexts(self, **kwargs):
                    raise AssertionError("混合路径不得读取在线样本")
            reader = HybridPersistedSourceReader(Persisted(), remote, {2, 3})
    pages = []
    try:
        reader.stream_relation_contexts(project_id=42, row_indices=[7], relation_specs=specs,
            driver_rows={7: row}, page_callback=pages.append, page_rows=1)
    finally:
        if path == "external":
            reader.close()
    assert all(len(page[7]["rel"]) == 1 for page in pages)
    return {"rel": [context for page in pages for context in page[7]["rel"]]}


@pytest.mark.asyncio
@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("target", ["postgresql", "mysql", "dm", "m3"])
async def test_reader_to_sink_relation_closure_matrix(path, case, target):
    plan, row, helpers, endpoints = fixture(path, case)
    executor = MappingIRExecutor(plan)
    if path in ("external", "hybrid", "api_mixed") and case == "multi":
        # 当前在线辅助联接能力显式拒绝通配多值，不能算作闭包成功。
        from app.pipeline.mapping_ir import MappingIRContractError
        with pytest.raises(MappingIRContractError, match="relation_context_multivalue_binding_unsupported"):
            executor.relation_context_specs_for_scan("d")
        return
    specs = list(executor.relation_context_specs_for_scan("d"))
    assert len(specs) == 1
    contexts = read_contexts(path, plan, row, helpers, endpoints, specs)
    output = executor.transform_row(scan_id="d", row_index=7, row=row, relation_contexts=contexts)
    expected = [] if case in ("zero", "null") else ["ns_Employee:EMP-1", "ns_Employee:EMP-2"] if case == "multi" else ["ns_Employee:EMP-1"]
    assert sorted(edge.to_id for edge in output.relations) == expected
    assert all(edge.from_id == "ns_Driver:driver-1" for edge in output.relations)
    # 同一目标行单独发布出的对象身份，必须与关系端点身份相同。
    objects = []
    for index, endpoint in enumerate(endpoints):
        objects += executor.transform_row(scan_id="e", row_index=index, row=endpoint).objects
    assert set(expected) <= {obj.object_id for obj in objects}
    assert output.objects[0].object_id == "ns_Driver:driver-1"
    records = [asdict(edge) for edge in output.relations]
    if target != "m3":
        connection = RecordingConnection()
        sink = {"postgresql": PostgreSQLSink, "mysql": MySQLSink, "dm": DMSink}[target](
            {"id": 1, "config": {"schema": "owned"}}, connection_factory=lambda _: connection)
        sink.model, sink.connection = compile_sql_target_model(plan), connection
        await sink.write_relations(records)
        assert sink.relation_count == len(expected)
        writes = [(query, params) for query, params in connection.statements]
        wire = repr(writes)
        assert all(rid in wire for rid in expected)
        assert "显示名不得成为RID" not in wire and "lookup-" not in wire and "row-" not in wire
        if expected and case != "multi":
            assert relation_rid_column("rel") in wire
        if not expected:
            assert writes == []
    else:
        statements = []
        class Transport:
            async def fetch_class_fields(self, namespace): return {}
            async def execute(self, statement):
                statements.append(statement)
                return {"status": "ok"}
            async def close(self): pass
        async def transport_factory(*args, **kwargs): return Transport()
        sink = M3Sink({"id": 1}, transport_factory=transport_factory, concurrency=1)
        await sink.open(PipelineRunContext("matrix", 42, None, "plan", "checksum", plan))
        await sink.write_objects([asdict(obj) for obj in output.objects + objects])
        await sink.write_relations(records)
        # 仅检验 connector 写入契约；不以模拟响应冒充 M3 真实回读。
        from app.targets.m3.schema import m3_object_rid
        for edge in records:
            for cls, rid in [("Driver", edge["from_id"]), ("Employee", edge["to_id"])]:
                normalized = m3_object_rid("ns", cls, rid)
                assert any(normalized in statement for statement in statements if statement.startswith("insert"))
                assert any(normalized in statement for statement in statements if statement.startswith("create ("))
        assert sink.relation_count == len(expected)
        assert "显示名不得成为RID" not in " ".join(statements)
        await sink.abort(RuntimeError("契约矩阵结束，不执行模拟回读"))

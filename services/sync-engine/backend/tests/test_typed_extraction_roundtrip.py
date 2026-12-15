"""Single-step extraction must keep native JSON semantics through staging and target commits."""
from dataclasses import asdict
import json
import os
from uuid import uuid4

import pytest

from app.pipeline.llm_structuring import validate_structured_result
from app.pipeline.mapping_ir import MappingIRExecutor
from app.targets.base import PipelineRunContext
from test_mapping_ir_executor import _llm_compound_rule, _plan, _rule
from test_publication_plan_contract import controlled_edge_evidence


CASES = [("拜访完成", "string"), (["A", "B"], "array"), ([1, 2], "array"),
         ([{"id": "01", "note": "原文"}], "array"), ([], "array"), ([None], "array"), (None, "array")]


async def extract(value, kind, index):
    plan = _plan()
    rule = _llm_compound_rule([], target_field="payload", target_type=kind)
    rule["mapping_type"] = rule["mapping_ir"]["mapping_type"] = "llm_structuring"
    field = {"attribute": "payload", "type": kind, "required": value is not None}
    step = rule["mapping_ir"]["execution_plan"][0]
    step["output_contract"]["fields"] = [field]
    plan["mapping"]["rules"] = [rule]

    class Runner:
        async def run(self, **kwargs):
            return validate_structured_result({"value": {"payload": value}, "evidence": {"payload": "拜访"}},
                                              step)

    result = await MappingIRExecutor(plan, llm_runner=Runner()).transform_row_async(
        scan_id="ds-4676-fact", row_index=index, row={"trade_record_id": str(index), "dialogue": "拜访"})
    assert not result.failures, result.failures
    record = result.objects[0]
    return {"class_name": "VisitResult", "object_id": record.object_id,
            "values": json.loads(json.dumps(record.values))}


@pytest.mark.asyncio
@pytest.mark.parametrize("value,kind", CASES)
async def test_single_step_staged_value(value, kind):
    actual = (await extract(value, kind, 1))["values"]["payload"]
    assert (json.loads(actual) if kind == "array" and actual is not None else actual) == value


@pytest.mark.asyncio
@pytest.mark.parametrize("value,kind", CASES)
async def test_m3_storage_literal_and_plan_typed_readback(value, kind):
    from app.targets.m3.mql import M3MQLContract
    from app.targets.m3.preview import filter_rows
    from app.m3_incremental import m3_strict_literal

    plan = {"ontology": {"publish_namespace": "local", "classes": [{"class_name": "VisitResult",
        "attributes": [{"field_name": "payload", "data_type": kind}]}], "relationships": []}}
    record = await extract(value, kind, 1)
    record["object_id"] = "one"
    wire = record["values"]["payload"]
    statement = M3MQLContract(plan).object_statement(record)
    assert m3_strict_literal(wire, "text") in statement
    assert filter_rows(plan, "VisitResult", [{"payload": wire}])["rows"] == [{"payload": value}]


def test_mysql_derived_foreign_keys_with_a_shared_long_prefix_have_distinct_physical_names():
    from app.targets.plugins.mysql.sink import MySQLSink
    sink = MySQLSink({})
    common = "fk_" + "visit_product_" * 5
    first, second = [sink._constraint_name(common + end) for end in ("visit", "product")]
    assert len(first) <= 64 and len(second) <= 64 and first != second
    assert sink._constraint_name(first) == first


def member_mapping(opportunity, product):
    table = "frozen_member"
    classes = []
    for entity, identity, attributes in [(opportunity, "opp", [("payload", "array"), ("note", "string")]),
                                         (product, "product_id", [("title", "string")])]:
        classes.append({"class_name": entity, "entity_key": entity,
                        "attributes": [{"field_name": name, "data_type": kind} for name, kind in attributes],
                        "source_refs": [{"datasource_id":4676, "table_name":table}],
                        "identity_rule": {"primary_source_table":table, "source_key_fields":[identity],
                            "id_expression":"{namespace}_" + entity + ":{" + table + "." + identity + "}", "strategy":"table_split"}})
    relation = {"relationship_key":"includes", "edge_name":"includes", "from_class":opportunity, "to_class":product,
                "cardinality":"many_to_many","materialization_mode":"source_backed", "materialization_status":"validated",
                "evidence_refs":controlled_edge_evidence("includes"), "relationship_rule":{
                    "edge_generation_strategy":"same_table_split","materialization_driver":{"side":"from","table":table},
                    "join_condition":table+".product_id = "+table+".product_id",
                    "from_id_expression":classes[0]["identity_rule"]["id_expression"],
                    "to_id_expression":classes[1]["identity_rule"]["id_expression"]}}
    plan = {"project_id":89, "ontology":{"publish_namespace":"visit","classes":classes,"relationships":[relation],
                                         "sql_relation_projection_contract":"relationship-rid/v2"},
            "sources":[{"scan_id":"members","datasource_id":4676,"table_name":table}],
            "mapping":{"contract":"mapping-ir-bundle/v1","rules":[
                _rule("opportunity_title",table=table,source_field="product_title",entity=opportunity,target_field="note"),
                _rule("product_title",table=table,source_field="product_title",entity=product,target_field="title")]}}
    output = MappingIRExecutor(plan).transform_row(scan_id="members",row_index=0,
        row={"opp":"A","product_id":"P01","product_title":"报价"})
    assert not output.failures and len(output.objects)==2 and len(output.relations)==1
    assert all("报价" in obj.values.values() for obj in output.objects)
    return plan, [asdict(obj) for obj in output.objects], [asdict(edge) for edge in output.relations]


@pytest.mark.asyncio
async def test_live_target_acknowledged_batch_reopens_with_typed_values():
    """Opt in with a dedicated database/schema ending in _test; the probe only uses that namespace."""
    raw = os.getenv("TEST_EXTRACTION_TARGET")
    if not raw:
        pytest.skip("supply an isolated SQL target")
    from app.targets.plugins.dm.driver import connect_dm
    from app.targets.plugins.mysql.driver import connect_mysql
    from app.targets.plugins.postgresql.driver import connect_postgresql
    from app.targets.plugins.dm.sink import DMSink
    from app.targets.plugins.mysql.sink import MySQLSink
    from app.targets.plugins.postgresql.sink import PostgreSQLSink
    from app.targets.sql.identifiers import safe_identifier

    target = json.loads(raw)
    kind = target["target_type"]
    namespace = target["config"].get("schema") or target["config"]["database"]
    assert namespace.endswith("_test")
    key = "VisitResult" + uuid4().hex[:8]
    # Use separate logical columns so database string columns and JSON columns exercise their own contracts.
    plan, member_objects, edges = member_mapping(key, "Product" + uuid4().hex[:8])
    ctx = PipelineRunContext("array-roundtrip", 89, 1, "local-replay", "a"*64, plan)
    cls = {"dm": DMSink, "mysql": MySQLSink, "postgresql": PostgreSQLSink}[kind]
    records = []
    for i,(v,t) in enumerate(CASES):
        record = await extract(v,t,i)
        record["class_name"] = key
        if t == "string":
            record["values"] = {"note": record["values"]["payload"]}
        records.append(record)
    connect = {'dm': connect_dm, 'mysql': connect_mysql, 'postgresql': connect_postgresql}[kind]
    sink = cls(target, connection_factory=connect)
    await sink.open(ctx)
    await sink.write_objects([*records[:3], *member_objects])
    await sink.abort(RuntimeError("simulated interruption after commit"))
    sink = cls(target, connection_factory=connect)
    await sink.open(ctx)
    try:
        await sink.write_objects(records[3:])
        await sink.write_relations(edges)
        assert await sink.read_relation_presence(edges) == [True]
        table = sink._table_ref_for_read(safe_identifier(key))
        cur = sink.connection.cursor()
        try:
            cur.execute(f"SELECT {sink._q('object_id')}, {sink._q('payload')}, {sink._q('note')} FROM {table}")
            rows = {}
            for identity, value, note in cur.fetchall():
                if hasattr(value, "read"):
                    value = value.read()
                if isinstance(value, (str, bytes)):
                    value = json.loads(value)
                rows[identity] = (value, note)
        finally:
            cur.close()
        assert len(rows) == len(CASES) + 1
        assert rows[member_objects[0]["object_id"]] == (None, "报价")
        for rec,(value,t) in zip(records,CASES):
            assert rows[rec["object_id"]] == ((None,value) if t=="string" else (value,None))
    finally:
        await sink.finish()


@pytest.mark.asyncio
async def test_live_m3_reopens_and_reads_typed_objects_and_relation():
    """Supply TEST_EXTRACTION_M3_TARGET and a dedicated extractionqa_<hex> namespace."""
    import re
    from app.targets.m3.normalization import extract_rows
    from app.targets.m3.preview import filter_rows
    from app.targets.m3.sink import M3Sink

    config = os.getenv("TEST_EXTRACTION_M3_TARGET")
    if not config:
        pytest.skip("supply a writable isolated M3 target")
    namespace = os.environ["TEST_EXTRACTION_M3_NAMESPACE"]
    assert re.fullmatch(r"extractionqa_[a-f0-9]{12}", namespace)
    target = json.loads(config)
    plan, members, edges = member_mapping("visit", "product")
    plan["ontology"]["publish_namespace"] = namespace
    plan["ontology"]["classes"][0]["attributes"].append({"field_name": "sample_key", "data_type": "string"})
    ctx = PipelineRunContext("array-roundtrip", 89, 1, namespace, "a"*64, plan)
    records = []
    for index, (value, kind) in enumerate(CASES):
        record = await extract(value, kind, index)
        record["class_name"] = "visit"
        if kind == "string":
            record["values"] = {"note": record["values"]["payload"]}
        record["values"]["sample_key"] = str(index)
        records.append(record)

    sink = M3Sink(target)
    try:
        await sink.open(ctx)
        await sink.write_objects([*records[:3], *members])
    finally:
        await sink.abort(RuntimeError("interrupted after the first confirmed batch"))

    sink = M3Sink(target)
    try:
        await sink.open(ctx)
        await sink.write_objects(records[3:])
        await sink.write_relations(edges)
        async def read_class(name):
            data = await sink.transport.execute(f"select * from /{namespace}/{name} limit 20")
            return filter_rows(plan, name, extract_rows(data))["rows"]
        visits = await read_class("visit")
        products = await read_class("product")
        assert len(visits) == len(CASES) + 1 and len(products) == 1
        assert products[0]["title"] == "报价"
        samples = {row["sample_key"]:row for row in visits if row.get("sample_key") is not None}
        for index, (value, kind) in enumerate(CASES):
            field = "note" if kind == "string" else "payload"
            assert samples[str(index)].get(field) == value
        receipt = await sink.finish()
        assert receipt["relation_count"] == 1 and receipt["relation_verification"]["verified"]
    finally:
        if sink.transport:
            await sink.abort(RuntimeError("close test connection"))


@pytest.mark.asyncio
async def test_live_pipeline_resumes_frozen_member_writes_without_replaying_acknowledged_objects():
    """Interrupt the second object batch, reinstantiate the orchestrator, read its durable receipts."""
    import re
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository
    from app.release_execution import ReleaseJobLeaseLost
    from app.targets.m3.sink import M3Sink
    from app.targets.plugins.dm.sink import build_dm_sink
    from app.targets.plugins.mysql.sink import build_mysql_sink
    from app.targets.plugins.postgresql.sink import build_postgresql_sink
    from test_pipeline_orchestrator import _plan as bound_plan, _refresh_plan_checksum, _runtime

    m3_config = os.getenv("TEST_EXTRACTION_M3_TARGET")
    raw = m3_config or os.getenv("TEST_EXTRACTION_TARGET")
    if not raw or not os.getenv("TEST_DATA_SYNC_DATABASE_URL"):
        pytest.skip("supply an isolated live target and a local checkpoint database")
    target = json.loads(raw)
    kind = "m3" if m3_config else target["target_type"]
    if m3_config:
        namespace = os.environ["TEST_EXTRACTION_M3_NAMESPACE"]
        assert re.fullmatch(r"extractionqa_[a-f0-9]{12}", namespace)
        visit, product = "resumevisit", "resumeproduct"
    else:
        assert (target["config"].get("schema") or target["config"]["database"]).endswith("_test")
        namespace = "resumeqa"
        suffix = uuid4().hex[:6]
        visit, product = "resumevisit"+suffix, "resumeproduct"+suffix
    make_sink = {"m3":M3Sink, "dm":build_dm_sink, "mysql":build_mysql_sink, "postgresql":build_postgresql_sink}[kind]
    member_plan, _, _ = member_mapping(visit, product)
    plan = {**bound_plan(), **member_plan}
    plan["ontology"]["publish_namespace"] = namespace
    plan["sources"][0]["storage"] = "postgresql_view"
    plan["mapping"]["rules"].append(_rule("frozen_array", table="frozen_member", source_field="tags",
        entity=visit, target_field="payload", target_type="array"))
    _refresh_plan_checksum(plan)
    reads = []
    class Reader:
        def iter_rows(self, *, after_row_index, **kwargs):
            reads.append(after_row_index)
            for index, tags in enumerate([[], ["重点"], [None]], 1):
                if index > after_row_index:
                    yield {"row_index":index, "data":{"opp":str(index), "product_id":"P"+str(index),
                                                      "product_title":"报价", "tags":tags}}

    runtime = _runtime()
    run = uuid4().hex
    committed = []
    def engine():
        return PipelineOrchestrator(repository=PipelineStageRepository(runtime.connection),
            source_reader_factory=lambda _: Reader(), sink_batch_size=1, stream_sealed_scopes=True)
    def observed_sink(interrupt=False):
        sink = make_sink(target)
        write = sink.write_objects
        async def write_and_record(records):
            if interrupt and committed:
                raise ReleaseJobLeaseLost("interrupt after first accepted object")
            await write(records)
            committed.extend((item["class_name"], item["object_id"]) for item in records)
        sink.write_objects = write_and_record
        return sink
    try:
        first = observed_sink(interrupt=True)
        with pytest.raises(ReleaseJobLeaseLost, match="first accepted"):
            await engine().execute(plan=plan, run_id=run, release_batch_id=89, sink=first)
        repo = PipelineStageRepository(runtime.connection)
        assert repo.target_write_summary(run_id=run,target_key=first.target_key)["objects_written"] == len(committed) == 1
        result = await engine().execute(plan=plan, run_id=run, release_batch_id=89, sink=observed_sink())
        assert result["objects_written"] == len(set(committed)) == len(committed) == 6
        assert result["relations_written"] == 3 and len(reads) == 1
        assert repo.get_run(run_id=run)["status"] == "completed"
        assert await engine().execute(plan=plan,run_id=run,release_batch_id=89,sink=observed_sink()) == result
        assert len(committed) == 6
    finally:
        runtime.drop_schema()
        runtime.close()

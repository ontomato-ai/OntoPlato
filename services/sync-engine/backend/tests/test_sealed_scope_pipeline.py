"""Mixed fanout and constrained relations, durable partial writes and sealed scan boundaries."""
import asyncio
import json
import threading
import time
from uuid import uuid4
from collections import Counter

import psycopg
from psycopg import sql
import pytest

from app.pipeline.orchestrator import PipelineOrchestrator
from app.pipeline.staging import PipelineStageRepository
from test_pipeline_orchestrator import _order_station_plan, _refresh_plan_checksum, _runtime, RecordingSink
from test_pipeline_orchestrator import DATABASE_URL


def mixed_plan():
    plan = _order_station_plan()
    relation = plan["ontology"]["relationships"][0]
    relation["cardinality"] = "many_to_many"
    def independent(value):
        text = json.dumps(value)
        for original, replacement in (("customers", "offers"), ("Order", "Offer"),
                                      ("DeliveryStation", "Office"), ("order_delivered", "offer_owned"),
                                      ("map-order", "map-offer"), ("map-station", "map-office")):
            text = text.replace(original, replacement)
        return json.loads(text)
    second = independent(relation)
    second["cardinality"] = "many_to_one"
    plan["ontology"]["relationships"].append(second)
    plan["ontology"]["classes"] += independent(plan["ontology"]["classes"])
    plan["mapping"]["rules"] += independent(plan["mapping"]["rules"])
    plan["sources"] += independent(plan["sources"])
    return _refresh_plan_checksum(plan)


@pytest.mark.asyncio
async def test_independent_deterministic_scan_reaches_postgres_while_model_is_waiting():
    from app.targets.plugins.postgresql.sink import PostgreSQLSink
    from app.pipeline.mapping_ir import MappingIRExecutor

    plan = mixed_plan()  # The original order puts the model scan first.
    plan["ontology"]["sql_relation_projection_contract"] = "relationship-rid/v2"
    rule = plan["mapping"]["rules"][0]
    rule["validation_summary"] = {"status":"passed"}
    rule["mapping_ir"]["execution_plan"] = [{"type":"llm_structuring",
        "input_refs":[{"table":"customers","field":"order_label"}],
        "output_contract":{"target_class":"Order","fields":[{"attribute":"label","type":"string","required":True}]}}]
    for entity in plan["ontology"]["classes"]:
        field = 'label' if entity['class_name'] in {'Order','Offer'} else 'name'
        entity['attributes'] = [{'field_name':field, 'data_type':'string'}]
    _refresh_plan_checksum(plan)
    schema = 'deterministic_first_' + uuid4().hex[:10]
    confirmed = asyncio.Event()
    model_started = asyncio.Event()
    scans_read = []
    first_write = []
    model_finished = []

    class Reader:
        def iter_rows(self, *, table_name, **kwargs):
            scans_read.append(table_name)
            yield {"row_index":1, "data":{"order_id":"one", "station_id":"east", "order_label":"notice","station_name":"station"}}

    class Runner:
        async def run(self, **kwargs):
            model_started.set()
            await asyncio.wait_for(confirmed.wait(), 4)
            model_finished.append(time.perf_counter())
            return {"values":{"label":"extracted"}}

    class Sink(PostgreSQLSink):
        async def write_objects(self, records):
            if records[0]["class_name"] == "Offer":
                await asyncio.wait_for(model_started.wait(), 4)
            await super().write_objects(records)
            if records[0]["class_name"] == "Offer":
                with psycopg.connect(DATABASE_URL) as conn:
                    assert conn.execute(sql.SQL("select count(*) from {}.offer").format(sql.Identifier(schema))).fetchone() == (1,)
                first_write.append(time.perf_counter())
                confirmed.set()

    runtime = _runtime()
    runner = Runner()
    try:
        executor = MappingIRExecutor(plan, llm_runner=runner)
        # A frozen dependency connecting the two scopes must keep original order.
        assert executor.independent_scans_first(plan["sources"], executor.object_scan_dependencies(),
            {"relation:shared":{scan["scan_id"] for scan in plan["sources"]}}) == plan["sources"]
        sink = Sink({"id":11,"config":{"schema":schema}}, connection_factory=lambda _:psycopg.connect(DATABASE_URL))
        result = await PipelineOrchestrator(repository=PipelineStageRepository(runtime.connection),
            source_reader_factory=lambda _:Reader(), llm_runner=runner, stream_sealed_scopes=True).execute(
                plan=plan, run_id="model-wait", release_batch_id=127, sink=sink)
        assert scans_read == ["offers","customers"]
        assert result["objects_written"] == 4 and result["relations_written"] == 2 and result["failure_count"] == 0
        assert first_write[0] < model_finished[0]
        assert 0 < result["performance_metrics"]["first_target_confirmation_seconds"] <= result["performance_metrics"]["total_seconds"]
    finally:
        runtime.drop_schema()
        runtime.close()
        with psycopg.connect(DATABASE_URL) as conn:
            conn.execute(sql.SQL("drop schema if exists {} cascade").format(sql.Identifier(schema)))


def test_overlap_partial_commit_and_resume():
    from app.release_execution import ReleaseJobLeaseLost
    runtime = _runtime()
    repo = PipelineStageRepository(runtime.connection)
    plan = mixed_plan()
    first_receipt = threading.Event()
    source_reads = Counter()
    attempted = []
    stopped = False

    class Reader:
        def iter_rows(self, *, table_name, after_row_index, **kwargs):
            source_reads[table_name] += 1
            if table_name == "offers":
                assert first_receipt.wait(10), "target writer stalled behind the next blocking reader"
            for i in range(1, 33):
                if i > after_row_index:
                    yield {"row_index": i, "data": {"order_id": str(i), "station_id": str(i % 3),
                           "order_label": str(i), "station_name": str(i % 3)}}

    class Sink(RecordingSink):
        async def write_relations(self, records):
            nonlocal stopped
            if first_receipt.is_set() and not stopped:
                stopped = True
                raise ReleaseJobLeaseLost("cancel at batch boundary")
            attempted.extend((r["relationship_key"], r["from_id"], r["to_id"]) for r in records)
            first_receipt.set()
            await asyncio.sleep(0)

    engine = PipelineOrchestrator(repository=repo, source_reader_factory=lambda _: Reader(),
                                  sink_batch_size=4, stream_sealed_scopes=True)
    try:
        with pytest.raises(ReleaseJobLeaseLost):
            asyncio.run(engine.execute(plan=plan, run_id="mixed", release_batch_id=127, sink=Sink()))
        partial = repo.target_write_summary(run_id="mixed", target_key="recording")
        assert partial["relations_written"] == len(attempted) == 4
        stages = []
        result = asyncio.run(engine.execute(plan=plan, run_id="mixed", release_batch_id=127,
                                           sink=Sink(), stage_callback=stages.append))
        assert result["relations_written"] == len(set(attempted)) == len(attempted) == 64
        assert result["objects_written"] == 70
        repeated = asyncio.run(engine.execute(plan=plan, run_id="mixed", release_batch_id=127, sink=Sink()))
        assert repeated == result
        assert len(attempted) == 64
        assert source_reads["customers"] == 1
        assert any(row["synced"] for stage in stages for row in stage["record_progress"]["relations"])
    finally:
        runtime.drop_schema()
        runtime.close()

"""Closed identities can reach a target before the single driver cursor finishes."""
import asyncio
import threading

import pytest

from app.pipeline.mapping_ir import MappingIRExecutor
from app.pipeline.orchestrator import PipelineOrchestrator
from app.pipeline.platform_object_id import platform_identity_rule
from app.pipeline.staging import PipelineStageRepository
from app.release_execution import ReleaseJobLeaseLost
from test_pipeline_orchestrator import _order_station_plan, _refresh_plan_checksum, _runtime, RecordingSink


def window_plan():
    plan = _order_station_plan()
    relation = plan["ontology"]["relationships"][0]
    relation["cardinality"] = "many_to_many"
    rule = relation["relationship_rule"]
    rule["edge_generation_strategy"] = "same_table_split"
    for n, (entity, side) in enumerate(zip(plan["ontology"]["classes"], ("from", "to")), 1):
        # Both identities contain order_id; the station may also vary by station_id.
        identity = platform_identity_rule({"primary_source_table": "customers",
            "source_key_fields": ["order_id"] if n == 1 else ["order_id", "station_id"]},
            "objtype_" + str(n) * 32)
        entity["identity_rule"] = identity
        rule[side + "_id_expression"] = identity["id_expression"]
    return _refresh_plan_checksum(plan)


def test_conditional_object_distinguishes_absence_and_missing_identity():
    plan = window_plan()
    plan["ontology"]["classes"][0]["identity_rule"]["absence_if_all_blank"] = ["notice_status"]
    plan = _refresh_plan_checksum(plan)
    executor = MappingIRExecutor(plan)
    scan = plan["sources"][0]["scan_id"]
    def transform(data):
        return executor.transform_row(scan_id=scan, row_index=1, row=data)
    absent = transform({"order_id": "", "station_id": "X", "notice_status": "  "})
    assert absent.absent_classes == {"Order"}
    assert not any(r.code == "identity_value_missing" and "Order" in r.message for r in absent.failures)
    for value in (False, 0, "created"):
        dirty = transform({"order_id": None, "station_id": "X", "notice_status": value})
        assert not dirty.absent_classes and any(r.code == "identity_value_missing" for r in dirty.failures)
    with pytest.raises(ValueError, match="存在性字段"):
        transform({"order_id": "ok"})


@pytest.mark.asyncio
async def test_one_conflict_keeps_other_sealed_constrained_relations_writable():
    from app.pipeline.orchestrator import PipelineQualityBlocked
    from test_publication_plan_contract import controlled_edge_evidence

    plan = window_plan()
    bad = plan["ontology"]["relationships"][0]
    bad["cardinality"] = "many_to_one"
    good = "permitted_order_to_notices"
    plan["ontology"]["relationships"].append({**bad, "relationship_key": good, "edge_name": good,
                                              "cardinality": "one_to_many", "evidence_refs": controlled_edge_evidence(good)})
    _refresh_plan_checksum(plan)

    class Reader:
        def iter_rows(self, **kwargs):
            for i in (1, 2):
                yield {"row_index": i, "data": {"order_id": "O", "station_id": str(i),
                                                 "order_label": "O", "station_name": str(i)}}

    runtime = _runtime()
    sink = RecordingSink()
    try:
        engine = PipelineOrchestrator(repository=PipelineStageRepository(runtime.connection),
                                      source_reader_factory=lambda _: Reader(), stream_sealed_scopes=True)
        with pytest.raises(PipelineQualityBlocked):
            await engine.execute(plan=plan, run_id="independent", release_batch_id=918, sink=sink,
                                 identity_conflict_policy="exclude_conflicting_objects")
        assert [r["relationship_key"] for batch in sink.relation_batches for r in batch] == [good, good]
    finally:
        runtime.drop_schema()
        runtime.close()


@pytest.mark.asyncio
async def test_sparse_committed_page_reaches_target_while_next_page_is_stalled(monkeypatch):
    from app.pipeline.identity_window import IdentityWindow

    monkeypatch.setattr(IdentityWindow, "max_batch_wait", 0.03)
    plan = window_plan()
    plan["ontology"]["relationships"][0]["cardinality"] = "many_to_one"
    _refresh_plan_checksum(plan)
    runtime = _runtime()
    first_relation = threading.Event()

    class Reader:
        def iter_rows(self, **kwargs):
            for index in (1, 2):
                if index == 2:
                    assert first_relation.wait(5), "sparse sealed page waited for the next page"
                yield {"row_index": index, "page_end": True, "identity_group_count": 1,
                       "data": {"order_id": str(index), "station_id": "s", "order_label": "ok", "station_name": "s"}}

    class Sink(RecordingSink):
        async def write_relations(self, records):
            await super().write_relations(records)
            first_relation.set()

    try:
        engine = PipelineOrchestrator(repository=PipelineStageRepository(runtime.connection),
                                      source_reader_factory=lambda _: Reader(), source_batch_size=32,
                                      sink_batch_size=16, stream_sealed_scopes=True)
        result = await engine.execute(plan=plan, run_id="sparse", release_batch_id=918,
                                      sink=Sink(), identity_conflict_policy="exclude_conflicting_objects")
        assert (result["objects_written"], result["relations_written"]) == (4, 2)
    finally:
        runtime.drop_schema()
        runtime.close()


@pytest.mark.asyncio
async def test_single_scan_target_confirms_before_end_and_resumes_once():
    plan = window_plan()
    scan_id = plan["sources"][0]["scan_id"]
    projection = MappingIRExecutor(plan).local_identity_projection(scan_id, {"Order", "DeliveryStation"})
    assert projection.anchor == "order_id"
    runtime = _runtime()
    repo = PipelineStageRepository(runtime.connection)
    first = threading.Event()
    writes = []
    interrupted = False

    class Reader:
        def iter_rows(self, *, after_row_index, **kwargs):
            for i in range(1, 301):
                if i <= after_row_index:
                    continue
                if i == 257:
                    assert first.wait(10), "no target confirmation before source EOF"
                yield {"row_index": i, "page_end": i % 32 == 0, "identity_group_count": 2 if i in (1, 300) else 1,
                       "data": {"order_id": str(1 if i == 300 else i), "station_id": "east",
                                "order_label": str(i), "station_name": "east"}}

    class Sink(RecordingSink):
        async def write_objects(self, records):
            nonlocal interrupted
            if first.is_set() and not interrupted:
                interrupted = True
                raise ReleaseJobLeaseLost("stop after first confirmed batch")
            writes.extend((r["class_name"], r["object_id"]) for r in records)
            first.set()

    engine = PipelineOrchestrator(repository=repo, source_reader_factory=lambda _: Reader(),
                                  source_batch_size=32, sink_batch_size=16, stream_sealed_scopes=True)
    args = dict(plan=plan, run_id="single", release_batch_id=918, identity_conflict_policy="exclude_conflicting_objects")
    try:
        with pytest.raises(ReleaseJobLeaseLost):
            await engine.execute(sink=Sink(), **args)
        count = repo.target_write_summary(run_id="single", target_key="recording")
        assert 0 < count["objects_written"] == len(writes)
        assert repo.target_write_summary(run_id="single", target_key="other")["objects_written"] == 0
        result = await engine.execute(sink=Sink(), **args)
        assert len(writes) == len(set(writes)) == result["objects_written"] == 597
        assert result["relations_written"] == 298
        assert not repo.closed_receipt_counts("single", "recording")
    finally:
        runtime.drop_schema()
        runtime.close()

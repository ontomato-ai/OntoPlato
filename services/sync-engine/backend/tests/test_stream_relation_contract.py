"""关系流分页必须按逐行转换契约传入上下文，不能再套一层行号。"""
import asyncio
from types import SimpleNamespace
import pytest

from app.pipeline.mapping_ir import RowOutput, RelationQualityRecord
from app.pipeline.orchestrator import PipelineOrchestrator, _RunResourceBudget
from app.release_execution import ReleaseJobLeaseLost


def test_memory_stage_counts_source_batch_once_and_honors_commit_guard():
    from app.pipeline.streaming_stage import StreamingStage, StreamingStageRepository
    store = StreamingStage(max_objects=10, max_relations=10)
    repository = StreamingStageRepository(object(), store)
    guarded = []
    repository.stage_rows(run_id="run", scan_id="s", rows=[(7, RowOutput())], advance_checkpoint=False)
    repository.stage_rows(run_id="run", scan_id="s", rows=[(7, RowOutput())],
                          before_commit=lambda: guarded.append(True))
    assert store.processed_source_row_count == 1 and guarded == [True]


@pytest.mark.parametrize("fail_after_page", [False, True])
def test_streamed_context_reaches_the_selected_relationship(fail_after_page):
    context = {"customers": {"id": 1}, "regions": {"id": 2}}
    calls = []
    staged = []

    class Reader:
        def iter_rows(self, **_):
            yield {"row_index": 7, "row_key": "stable-7", "data": {"id": 1}}

        def stream_relation_contexts(self, *, page_callback, **_):
            page_callback({7: {"belongs_to": [context]}})
            page_callback({7: {"belongs_to": [context]}})
            if fail_after_page:
                raise ConnectionError("source stream disconnected")

    class Executor:
        def relation_context_specs_for_scan(self, _):
            return ({"relationship_key": "belongs_to"},)

        def has_llm_for_scan(self, _):
            return False

        def transform_row(self, *, relation_contexts, **_):
            if relation_contexts is not None:
                assert relation_contexts == {"belongs_to": [context]}
                calls.append(relation_contexts)
            quality = RelationQualityRecord(relationship_key="belongs_to", datasource_id=1,
                table_name="customers", row_index=7, unmatched_join_count=int(relation_contexts is None),
                materialized_relation_count=int(relation_contexts is not None))
            return RowOutput(relation_quality=[quality])

        def record_llm_dataset_checkpoint(self, **_):
            pass

    repository = SimpleNamespace(get_checkpoint=lambda **_: None,
                                 stage_rows=lambda **kw: staged.append(kw), complete_source=lambda **_: None)
    orchestrator = PipelineOrchestrator(repository=repository, source_reader_factory=lambda _: Reader())
    async def run():
        return await orchestrator._stage_source(
            plan={"project_id": 1}, scan={"scan_id": "s", "datasource_id": 1, "table_name": "customers"},
            run_id="stream-contract", executor=Executor(), resource_budget=_RunResourceBudget())
    if fail_after_page:
        with pytest.raises(ConnectionError):
            asyncio.run(run())
        assert all(s.get("advance_checkpoint") is False for s in staged)
    else:
        assert asyncio.run(run())[0] == 1 and len(calls) == 2
        assert [s.get("advance_checkpoint", True) for s in staged] == [True]
        quality = staged[-1]["rows"][0][1].relation_quality[0]
        assert quality.driver_row_count == 1 and quality.materialized_relation_count == 2
        assert quality.unmatched_join_count == 0
    assert all(not s["rows"][0][1].relation_quality for s in staged if not s.get("advance_checkpoint", True))


def _many_row_stream_stage(*, iterator=False, fail=None, byte_limit=32 * 1024 * 1024,
                           target_padding="", has_row_estimate=False, relation_activity_callback=None):
    from app.pipeline.mapping_ir import RelationRecord
    staged, completed, progress = [], [], []
    contexts = {index: {"belongs_to": [{"customers": {"id": index}, "regions": {"id": index}}]}
                for index in range(7)}

    class Reader:
        def iter_rows(self, **_):
            for index in range(7):
                yield {"row_index": index, "data": {"id": index}}

        def stream_relation_contexts(self, *, page_callback, **_):
            assert progress[-1]["relation_substage"] == "resolve_contexts"
            assert progress[-1]["source_rows_read"] == 7
            assert progress[-1]["processed_rows"] == 0
            assert not staged
            page_callback(contexts)
            if fail:
                raise fail("stream interrupted")

        def iter_relation_contexts(self, **_):
            for index, relations in contexts.items():
                yield {"row_index": index, "relationship_key": "belongs_to", "context": relations["belongs_to"][0]}
            if fail:
                raise fail("stream interrupted")

    reader = Reader()
    if iterator:
        reader.stream_relation_contexts = None

    class Executor:
        def relation_context_specs_for_scan(self, _): return ({"relationship_key": "belongs_to"},)
        def has_llm_for_scan(self, _): return False
        def record_llm_dataset_checkpoint(self, **_): pass
        def transform_row(self, *, row_index, relation_contexts, **_):
            quality = RelationQualityRecord(relationship_key="belongs_to", datasource_id=1, table_name="customers",
                row_index=row_index, unmatched_join_count=int(relation_contexts is None),
                materialized_relation_count=int(relation_contexts is not None))
            relations = [] if relation_contexts is None else [RelationRecord(
                relationship_key="belongs_to", edge_name="belongs_to", from_class="Customer", from_id=str(row_index),
                to_class="Region", to_id=str(row_index) + target_padding, datasource_id=1, table_name="customers", row_index=row_index)]
            return RowOutput(relations=relations, relation_quality=[quality])

    repository = SimpleNamespace(get_checkpoint=lambda **_: None, stage_rows=lambda **kw: staged.append(kw),
        complete_source=lambda **kw: completed.append(kw))
    orchestrator = PipelineOrchestrator(repository=repository, source_reader_factory=lambda _: reader,
        source_batch_max_bytes=byte_limit)

    async def run():
        return await orchestrator._stage_source(plan={"project_id": 1},
            scan={"scan_id": "s", "datasource_id": 1, "table_name": "customers",
                  "row_count": 14 if has_row_estimate else 0}, run_id="many-row-page",
            executor=Executor(), resource_budget=_RunResourceBudget(),
            source_table_index=1, source_table_total=1, stage_callback=progress.append,
            relation_activity_callback=relation_activity_callback)

    return run, staged, completed, progress


@pytest.mark.parametrize("ambiguous", [False, True])
def test_stream_composition_and_llm_once_per_object_before_edge_pages(ambiguous):
    from app.pipeline.mapping_ir import MappingIRContractError
    calls, staged = [], []
    class Reader:
        def iter_rows(self, **_):
            yield {"row_index": 2, "data": {"id": 2}}
        def stream_relation_contexts(self, *, page_callback, relation_specs, **_):
            key, = [spec["relationship_key"] for spec in relation_specs]
            if key == "view":
                page_callback({2: {key: [{"helper": {}}]}})
                page_callback({2: {key: [{"helper": {"code": "joined"}}]}})
                if ambiguous:
                    page_callback({2: {key: [{"helper": {"code": "different"}}]}})
            else:
                for n in range(3):
                    page_callback({2: {key: [{"target": {"id": n}}]}})

    class Executor:
        def relation_context_specs_for_scan(self, _):
            return [{"relationship_key": "view", "requires_object_context": True, "inner_roles": ["helper"]},
                    {"relationship_key": "rel"}]
        def has_llm_for_scan(self, _): return True
        def llm_summary(self): return {}
        def record_llm_chunk(self): pass
        def record_llm_dataset_checkpoint(self, **_): pass
        async def transform_row_async(self, *, relation_contexts, **_):
            assert relation_contexts == {"view": [{"helper": {"code": "joined"}}]}
            calls.append("object")
            return RowOutput()
        def transform_row(self, *, relation_contexts, relationships_only, source_object_ids, **_):
            assert relationships_only and source_object_ids == {}
            calls.append(relation_contexts["rel"][0]["target"]["id"])
            return RowOutput()

    repository = SimpleNamespace(get_checkpoint=lambda **_: None, complete_source=lambda **_: None,
                                 stage_rows=lambda **kw: staged.append(kw))
    orchestrator = PipelineOrchestrator(repository=repository, source_reader_factory=lambda _: Reader(),
                                        source_batch_max_bytes=1)
    run = orchestrator._stage_source(plan={"project_id": 1}, scan={"scan_id": "s", "datasource_id": 1,
        "table_name": "d"}, run_id="composition-stream", executor=Executor(), resource_budget=_RunResourceBudget())
    if ambiguous:
        with pytest.raises(MappingIRContractError, match="多条匹配"):
            asyncio.run(run)
        assert not staged and not calls
    else:
        assert asyncio.run(run)[0] == 1
        assert calls == ["object", 0, 1, 2]


def test_relation_pages_report_activity_before_checkpoint(monkeypatch):
    from app.pipeline import orchestrator as module

    activity = []

    class Clock:
        tick = 0

        @classmethod
        def monotonic(cls):
            cls.tick += 3.5
            return cls.tick

        perf_counter = staticmethod(module.time.perf_counter)

    monkeypatch.setattr(module, "time", Clock)
    run, _, _, progress = _many_row_stream_stage(relation_activity_callback=activity.append)
    assert asyncio.run(run())[0] == 7
    assert "本批已读取 7 条关联上下文" in activity[-1]["detail"]
    assert all(item["relation_substage"] == "resolve_contexts" and item["processed_rows"] == 0 for item in activity)
    assert progress[-1]["processed_rows"] == 7


@pytest.mark.parametrize("iterator", [False, True])
def test_helper_page_stages_many_driver_rows_in_one_batch_and_flushes_the_tail(iterator):
    run, staged, completed, progress = _many_row_stream_stage(iterator=iterator, has_row_estimate=True)
    assert asyncio.run(run())[0] == 7
    assert progress[-1]["source_processed_rows"] == 7
    assert progress[-1]["progress_percent"] == 40
    assert len(staged) == 1
    assert sum(len(output.relations) for _, output in staged[0]["rows"]) == 7
    assert len(completed) == 1
    assert len(staged[-1]["rows"]) == 7 and staged[-1].get("advance_checkpoint", True)
    qualities = [output.relation_quality[0] for _, output in staged[-1]["rows"]]
    assert sum(q.driver_row_count for q in qualities) == sum(q.materialized_relation_count for q in qualities) == 7
    assert all(q.unmatched_join_count == 0 for q in qualities)


def test_helper_page_output_buffer_honors_record_budget_and_flushes_partial_chunk(monkeypatch):
    import app.pipeline.orchestrator as module
    monkeypatch.setattr(module, "_DEFAULT_OUTPUT_BATCH_RECORDS", 2)
    run, staged, _, _ = _many_row_stream_stage()
    asyncio.run(run())
    assert [len(call["rows"]) for call in staged if call.get("advance_checkpoint") is False] == [2, 2, 2]
    assert sum(len(output.relations) for _, output in staged[-1]["rows"]) == 1
    assert staged[-1].get("advance_checkpoint", True)


def test_helper_page_output_buffer_honors_byte_budget():
    run, staged, _, _ = _many_row_stream_stage(byte_limit=2500, target_padding="x" * 1000)
    asyncio.run(run())
    chunks = [call["rows"] for call in staged if call.get("advance_checkpoint") is False]
    assert sum(map(len, chunks)) == 6 and max(map(len, chunks)) <= 2
    assert sum(len(output.relations) for _, output in staged[-1]["rows"]) == 1
    assert staged[-1].get("advance_checkpoint", True)


@pytest.mark.parametrize("failure", [ConnectionError, asyncio.CancelledError, ReleaseJobLeaseLost])
@pytest.mark.parametrize("iterator", [False, True])
def test_helper_stream_failure_or_cancel_never_advances_the_source_checkpoint(failure, iterator):
    run, staged, completed, progress = _many_row_stream_stage(iterator=iterator, fail=failure)
    with pytest.raises(failure):
        asyncio.run(run())
    assert not completed
    assert [item["relation_substage"] for item in progress] == ["resolve_contexts"]
    assert progress[0]["source_rows_read"] == 7 and progress[0]["processed_rows"] == 0
    assert all(call.get("advance_checkpoint") is False for call in staged)
    assert all(not output.relation_quality for call in staged for _, output in call["rows"])

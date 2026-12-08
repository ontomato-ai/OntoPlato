"""Fanout must not turn a small input batch into an unbounded output batch."""
import asyncio
from types import SimpleNamespace

from app.pipeline.orchestrator import PipelineOrchestrator, _RunResourceBudget


def test_many_local_relations_are_staged_in_bounded_complete_row_batches():
    batches, checkpoints = [], []
    class Repository:
        def get_checkpoint(self, **kwargs): return None
        def stage_rows(self, *, rows, **kwargs):
            batches.append(sum(len(output.relations) for _, output in rows))
            checkpoints.extend(index for index, _ in rows)
        def complete_source(self, **kwargs): pass
    class Reader:
        def iter_rows(self, **kwargs):
            for index in range(25): yield {"row_index": index, "data": {"id": index}}
    class Executor:
        def relation_context_specs_for_scan(self, scan): return ()
        def has_llm_for_scan(self, scan): return False
        def record_llm_dataset_checkpoint(self, **kwargs): pass
        def transform_row(self, **kwargs):
            return SimpleNamespace(objects=[], relations=[SimpleNamespace(id=index) for index in range(1000)],
                                   failures=[], relation_quality=[])
    result = asyncio.run(PipelineOrchestrator(repository=Repository(), source_reader_factory=lambda scan: Reader(),
        source_batch_size=1000)._stage_source(plan={"project_id": 1}, scan={"scan_id": "s", "datasource_id": 1, "table_name": "t"},
            run_id="bounded", executor=Executor(), resource_budget=_RunResourceBudget()))
    assert batches == [10000, 10000, 5000]
    assert checkpoints == list(range(25))
    assert result[0] == 25

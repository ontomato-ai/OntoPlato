import asyncio


def test_orchestrator_returns_candidate_cursor_only_after_sink_success():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.publication.contracts import recompute_publication_plan_checksum

    class Reader:
        candidate_cursor = {"updated_at": "2026-08-13T00:31:00Z", "record_id": "r9"}
        scan_digest = "a" * 64

        def iter_rows(self, **_kwargs):
            return iter(())

    class Repository:
        def create_run(self, **_kwargs): pass
        checkpoint = None
        def get_checkpoint(self, **_kwargs): return self.checkpoint
        def complete_source(self, **kwargs):
            self.checkpoint = {"status": "completed", "last_row_key": kwargs["last_row_key"], "processed_rows": 0}
        def set_run_status(self, **_kwargs): pass
        def quality_filter_summary(self, **_kwargs):
            return {"excluded_object_count": 0, "excluded_relation_count": 0, "mode": "none"}
        def row_failure_count(self, **_kwargs): return 0
        def row_failure_code_counts(self, **_kwargs): return {}
        def prepare_relation_endpoints(self, **_kwargs): pass
        def sink_progress_counts(self, **_kwargs): return []
        def processed_source_row_count(self, **_kwargs): return 0
        def reset_sink_checkpoints(self, **_kwargs): pass
        def get_sink_checkpoint(self, **_kwargs): return None
        def advance_sink_checkpoint(self, **_kwargs): pass
        def iter_objects(self, **_kwargs): return iter(())
        def iter_relations(self, **_kwargs): return iter(())
        def relationship_quality_summary(self, **_kwargs): return []
        def relationship_quality_skipped_row_count(self, **_kwargs): return 0
        def target_write_summary(self, **_kwargs): return {}
        def discard_staged_records(self, **_kwargs): pass

    class Sink:
        target_key = "test"
        durable_across_process_restarts = False
        async def open(self, _context): pass
        async def write_objects(self, _records): pass
        async def write_relations(self, _records): pass
        async def finish(self): return {}
        async def abort(self, _error): pass

    plan = {
        "contract": "data-sync-plan/v1",
        "project_id": 7,
        "release_scope": {"scope_type": "full"},
        "ontology": {
            "ontology_id": 1,
            "publish_namespace": "test",
            "release_candidate_id": 2,
            "release_candidate_status": "published",
            "release_candidate_hash": "c" * 64,
            "classes": [],
            "relationships": [],
        },
        "mapping": {"contract": "mapping-ir-bundle/v1", "rules": []},
        "sources": [{
            "scan_id": "binding-4", "datasource_id": 8, "table_name": "ws-1",
            "storage": "api_source", "source_ref": {"connector_key": "mingdao_hap_v3"},
        }],
        "quality_policy": {},
        "release_content_hash": "release-2",
        "release_validation_snapshot_id": 3,
        "validation_snapshot_hash": "snapshot-3",
        "release_quality_status": "passed",
        "target_eligibility": {"*": "ready"},
    }
    plan.update({
        "ontology_id": 1,
        "release_candidate_id": 2,
        "release_candidate_status": "published",
        "release_candidate_hash": "c" * 64,
        "version_binding": {
            "ontology_id": 1,
            "release_candidate_id": 2,
            "release_candidate_status": "published",
            "release_candidate_hash": "c" * 64,
            "release_content_hash": "release-2",
            "release_validation_snapshot_id": 3,
            "validation_snapshot_hash": "snapshot-3",
            "release_quality_status": "passed",
            "target_eligibility": {"*": "ready"},
        },
    })
    recompute_publication_plan_checksum(plan)

    repository = Repository()
    orchestrator = PipelineOrchestrator(repository=repository, source_reader_factory=lambda _scan: Reader())
    result = asyncio.run(orchestrator.execute(plan=plan, run_id="run-1", release_batch_id=91, sink=Sink()))

    assert result["source_checkpoints"] == [{
        "scan_id": "binding-4",
        "candidate_cursor": {"updated_at": "2026-08-13T00:31:00Z", "record_id": "r9"},
        "scan_digest": "a" * 64,
    }]

    def unexpected_scan(_scan):
        raise AssertionError("Completed API scan must be recovered from its persisted receipt")

    resumed = asyncio.run(PipelineOrchestrator(
        repository=repository, source_reader_factory=unexpected_scan,
    ).execute(plan=plan, run_id="run-1", release_batch_id=91, sink=Sink()))
    assert resumed["source_checkpoints"] == result["source_checkpoints"]

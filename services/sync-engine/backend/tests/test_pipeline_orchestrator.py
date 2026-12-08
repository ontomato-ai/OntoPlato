import asyncio
import os
import uuid

import pytest
from test_publication_plan_contract import controlled_edge_evidence

from app.database import PostgresRuntime


DATABASE_URL = os.getenv(
    "TEST_DATA_SYNC_DATABASE_URL",
    "postgresql://datagov:datagov@127.0.0.1:15432/datagov_test",
)


def test_pipeline_orchestrator_uses_bounded_source_batch_default():
    from app.pipeline.orchestrator import PipelineOrchestrator

    orchestrator = PipelineOrchestrator(
        repository=object(),
        source_reader_factory=lambda _scan: None,
    )

    assert orchestrator.source_batch_size == 1_000
    assert orchestrator.source_batch_max_bytes == 32 * 1024 * 1024


def test_enrich_relationship_quality_attaches_business_metadata():
    from app.pipeline.orchestrator import enrich_relationship_quality

    plan = {
        "ontology": {
            "classes": [
                {"class_name": "CustomerServiceAgent", "name_zh": "客服"},
                {"class_name": "ServiceSession", "name_zh": "客服会话"},
            ],
            "relationships": [{
                "relationship_key": "agent_handles_session",
                "edge_name": "agent_handles_session",
                "edge_alias": "处理",
                "from_class": "CustomerServiceAgent",
                "to_class": "ServiceSession",
                "description": "客服人员处理某条客服会话",
            }],
        }
    }
    quality = [{
        "relationship_key": "agent_handles_session",
        "excluded_object_reference_count": 2,
        "driver_row_count": 12,
    }]

    enriched = enrich_relationship_quality(quality, plan)

    assert enriched == [{
        "relationship_key": "agent_handles_session",
        "excluded_object_reference_count": 2,
        "driver_row_count": 12,
        "relationship_label": "处理",
        "relationship_name": "处理",
        "relationship_english_name": "agent_handles_session",
        "from_class_key": "CustomerServiceAgent",
        "from_class_name": "客服",
        "to_class_key": "ServiceSession",
        "to_class_name": "客服会话",
        "relationship_description": "客服人员处理某条客服会话",
        "m3_edge_name": "agent_handles_session",
        "m3_edge_predicate": "agent_handles_session",
        "m3_edge_name_scoped": False,
    }]


def test_enrich_class_progress_scopes_colliding_m3_edge_names():
    """M3 边类型必须唯一：重名谓词用完整关系键消歧，且要透出给前端。

    否则用户按业务谓词（如 contains）回查 M3 会报 `field {contains} not exist`，
    看起来像「关系没写进去」。
    """
    from app.pipeline.orchestrator import enrich_class_progress

    plan = {
        "ontology": {
            "classes": [
                {"class_name": "after_sales_order", "name_zh": "售后主单"},
                {"class_name": "after_sales_item", "name_zh": "售后明细"},
                {"class_name": "order_snapshot", "name_zh": "订单快照"},
                {"class_name": "order_item_snapshot", "name_zh": "订单明细快照"},
                {"class_name": "session", "name_zh": "会话"},
                {"class_name": "customer", "name_zh": "客户"},
            ],
            "relationships": [
                {
                    "relationship_key": "after_sales_order_contains_after_sales_item",
                    "edge_name": "contains",
                    "from_class": "after_sales_order",
                    "to_class": "after_sales_item",
                },
                {
                    "relationship_key": "order_snapshot_contains_order_item_snapshot",
                    "edge_name": "contains",
                    "from_class": "order_snapshot",
                    "to_class": "order_item_snapshot",
                },
                {
                    "relationship_key": "session_involves_customer",
                    "edge_name": "involves",
                    "from_class": "session",
                    "to_class": "customer",
                },
            ],
        }
    }
    progress = [
        {
            "class_name": "after_sales_order_contains_after_sales_item",
            "class_label": "contains",
            "class_type": "relation",
            "total_rows": 165,
            "processed_rows": 165,
        },
        {
            "class_name": "session_involves_customer",
            "class_label": "involves",
            "class_type": "relation",
            "total_rows": 300,
            "processed_rows": 300,
        },
    ]

    by_name = {item["class_name"]: item for item in enrich_class_progress(progress, plan)}

    colliding = by_name["after_sales_order_contains_after_sales_item"]
    assert colliding["m3_edge_predicate"] == "contains"
    assert colliding["m3_edge_name"] == "after_sales_order_contains_after_sales_item"
    assert colliding["m3_edge_name_scoped"] is True

    unique = by_name["session_involves_customer"]
    assert unique["m3_edge_predicate"] == "involves"
    assert unique["m3_edge_name"] == "involves"
    assert unique["m3_edge_name_scoped"] is False


def test_enrich_class_progress_falls_back_when_plan_has_no_edges():
    from app.pipeline.orchestrator import enrich_class_progress

    enriched = enrich_class_progress(
        [{"class_name": "orphan_rel", "class_type": "relation", "total_rows": 1}],
        {"ontology": {"classes": [], "relationships": []}},
    )
    assert enriched[0]["class_name"] == "orphan_rel"
    assert "m3_edge_name" not in enriched[0]


def test_enrich_relationship_quality_falls_back_without_metadata():
    from app.pipeline.orchestrator import enrich_relationship_quality

    # 计划里缺少关系/类元数据时，增强字段应回退到技术键，不抛错、不丢原始计数
    enriched = enrich_relationship_quality(
        [{"relationship_key": "unknown_edge", "blank_join_count": 3}],
        {"ontology": {"classes": [], "relationships": []}},
    )
    assert enriched[0]["relationship_key"] == "unknown_edge"
    assert enriched[0]["blank_join_count"] == 3
    assert enriched[0]["relationship_label"] == "unknown_edge"
    assert enriched[0]["from_class_key"] == ""
    assert enriched[0]["from_class_name"] == ""
    assert enriched[0]["to_class_key"] == ""
    assert enriched[0]["to_class_name"] == ""


def _runtime():
    schema = f"data_sync_test_pipeline_{uuid.uuid4().hex[:10]}"
    runtime = PostgresRuntime(DATABASE_URL, schema=schema)
    runtime.reset_schema()
    runtime.initialize()
    return runtime


def _plan() -> dict:
    plan = {
        "contract": "data-sync-plan/v1",
        "project_id": 42,
        "ontology": {
            "publish_namespace": "sales",
            "classes": [{
                "class_name": "Customer",
                "identity_rule": {
                    "primary_source_table": "customers",
                    "id_expression": "{namespace}_Customer:{customers.customer_id}",
                },
            }],
            "relationships": [],
        },
        "mapping": {
            "contract": "mapping-ir-bundle/v1",
            "rules": [{
                "mapping_definition_id": "map-customer-name",
                "status": "ready",
                "mapping_ir": {
                    "source_refs": [{
                        "datasource_id": 7,
                        "table_name": "customers",
                        "field_name": "name",
                    }],
                    "target_ref": {
                        "entity_key": "Customer",
                        "field_name": "name",
                    },
                    "execution_plan": [{"type": "clean", "params": {"trim": True}}],
                    "validation_policy": {"required_before_publish": False},
                    "error_policy": {"on_failure": "quarantine"},
                },
            }],
        },
        "sources": [{
            "scan_id": "customers-scan",
            "datasource_id": 7,
            "table_name": "customers",
            "storage": "postgresql_view",
        }],
        "quality_policy": {},
    }
    version_binding = {
        "ontology_id": 9,
        "ontology_version": "v2",
        "semantic_revision_id": 17,
        "mapping_bundle_id": 23,
        "semantic_revision_hash": "revision-17",
        "mapping_bundle_hash": "bundle-23",
        "release_candidate_id": 31,
        "release_candidate_status": "published",
        "release_candidate_hash": "c" * 64,
        "release_content_hash": "release-31",
        "release_validation_snapshot_id": 82,
        "validation_snapshot_hash": "snapshot-82",
        "release_quality_status": "passed",
        "target_eligibility": {"*": "ready"},
    }
    plan["ontology"].update({
        key: version_binding[key]
        for key in (
            "ontology_id",
            "ontology_version",
            "semantic_revision_id",
            "mapping_bundle_id",
            "semantic_revision_hash",
            "mapping_bundle_hash",
            "release_candidate_id",
            "release_candidate_status",
            "release_candidate_hash",
        )
    })
    plan.update(version_binding)
    plan["version_binding"] = version_binding
    return _refresh_plan_checksum(plan)


def _refresh_plan_checksum(plan: dict) -> dict:
    from app.publication.contracts import recompute_publication_plan_checksum

    binding = plan.get("version_binding") or {}
    plan["ontology"].update({
        key: binding[key]
        for key in (
            "ontology_id",
            "ontology_version",
            "semantic_revision_id",
            "mapping_bundle_id",
            "semantic_revision_hash",
            "mapping_bundle_hash",
            "release_candidate_id",
            "release_candidate_status",
            "release_candidate_hash",
        )
        if key in binding
    })
    from app.publication.sample_evidence import mapping_outcome, observation

    for index, rule in enumerate(plan['mapping']['rules'], 1):
        if rule.get('validation_summary') != {'status': 'passed'}:
            continue
        version_id = rule.setdefault('rule_version_id', index)
        source = rule['mapping_ir']['source_refs'][0]
        summary = {'status': 'passed', 'total_rows': 1, 'passed_rows': 1,
                   'failed_rows': 0, 'skipped_rows': 0,
                   'sample_provenance': {'source': 'controlled_source', 'caller_provided': False,
                                         'trusted_for_publish': True}}
        summary['sample_evidence'] = observation(
            kind='mapping', origin='controlled_source', subject={'rule_version_id': version_id},
            sources=[{'datasource_id': source['datasource_id'], 'schema_hash': 'test-schema'}],
            strategy='fixture', sampled_rows=1, observed_at='2026-12-02T00:00:00Z',
            outcome=mapping_outcome(summary), claim='sample_only',
        )
        rule['validation_summary'] = summary
    return recompute_publication_plan_checksum(plan)


def _order_station_plan() -> dict:
    plan = _plan()
    plan["ontology"] = {
        "publish_namespace": "sales",
        "classes": [
            {
                "class_name": "Order",
                "identity_rule": {
                    "primary_source_table": "customers",
                    "id_expression": "{namespace}_Order:{customers.order_id}",
                },
            },
            {
                "class_name": "DeliveryStation",
                "identity_rule": {
                    "primary_source_table": "customers",
                    "id_expression": "{namespace}_DeliveryStation:{customers.station_id}",
                },
            },
        ],
        "relationships": [{
            "relationship_key": "order_delivered_by_station",
            "materialization_mode": "source_backed",
            "materialization_status": "validated", "evidence_refs": controlled_edge_evidence("order_delivered_by_station"),
            "edge_name": "sales_order_delivered_by_station",
            "from_class": "Order",
            "to_class": "DeliveryStation",
            "relationship_rule": {
                "join_condition": [],
                "from_id_expression": "{namespace}_Order:{customers.order_id}",
                "to_id_expression": "{namespace}_DeliveryStation:{customers.station_id}",
                "materialization_driver": {"side": "from", "table": "customers"},
                "null_handling": "skip",
            },
        }],
    }
    plan["mapping"]["rules"] = [
        {
            "mapping_definition_id": "map-order-label",
            "status": "ready",
            "mapping_ir": {
                "source_refs": [{
                    "datasource_id": 7,
                    "table_name": "customers",
                    "field_name": "order_label",
                }],
                "target_ref": {"entity_key": "Order", "field_name": "label"},
                "execution_plan": [{"type": "clean", "params": {"trim": True}}],
                "validation_policy": {"required_before_publish": False},
                "error_policy": {"on_failure": "quarantine"},
            },
        },
        {
            "mapping_definition_id": "map-station-name",
            "status": "ready",
            "mapping_ir": {
                "source_refs": [{
                    "datasource_id": 7,
                    "table_name": "customers",
                    "field_name": "station_name",
                }],
                "target_ref": {"entity_key": "DeliveryStation", "field_name": "name"},
                "execution_plan": [{"type": "clean", "params": {"trim": True}}],
                "validation_policy": {"required_before_publish": False},
                "error_policy": {"on_failure": "quarantine"},
            },
        },
    ]
    return _refresh_plan_checksum(plan)


def _typed_research_project_plan() -> dict:
    plan = _plan()
    plan["ontology"] = {
        "publish_namespace": "quality",
        "classes": [{
            "class_name": "ResearchProject",
            "identity_rule": {
                "primary_source_table": "research_project",
                "id_expression": "{namespace}_ResearchProject:{research_project.project_code}",
            },
        }],
        "relationships": [],
    }

    def rule(
        mapping_id: str,
        source_field: str,
        target_field: str,
        target_type: str,
        step_type: str,
        params: dict,
    ) -> dict:
        item = {
            "mapping_definition_id": mapping_id,
            "mapping_type": step_type,
            "status": "ready",
            "mapping_ir": {
                "mapping_type": step_type,
                "source_refs": [{
                    "datasource_id": 515,
                    "table_name": "research_project",
                    "field_name": source_field,
                }],
                "target_ref": {
                    "entity_key": "ResearchProject",
                    "field_name": target_field,
                    "canonical_type": target_type,
                },
                "execution_plan": [{"type": step_type, "params": params}],
                "validation_policy": {
                    "required_before_publish": step_type not in {"direct", "identity", "clean"},
                },
                "error_policy": {"on_failure": "fail"},
            },
        }
        if step_type not in {"direct", "identity", "clean"}:
            item["validation_summary"] = {"status": "passed"}
        return item

    plan["mapping"]["rules"] = [
        rule("map-project-code", "project_code", "projectCode", "varchar", "clean", {"trim": True}),
        rule("map-approved-funding", "approved_funding", "approvedFunding", "double", "type_cast", {"target_type": "double"}),
        rule("map-member-count", "member_count", "memberCount", "int", "type_cast", {"target_type": "int"}),
        rule("map-start-date", "start_date", "startDate", "date", "date_format", {}),
        rule("map-updated-at", "updated_at", "updatedAt", "timestamp", "date_format", {}),
        rule("map-active", "active", "active", "boolean", "type_cast", {"target_type": "boolean"}),
        rule("map-completion-rate", "completion_rate", "completionRate", "double", "type_cast", {"target_type": "double"}),
    ]
    plan["sources"] = [{
        "scan_id": "research-project-scan",
        "datasource_id": 515,
        "datasource_type": "excel",
        "table_name": "research_project",
        "storage": "postgresql_view",
        "row_count": 1,
    }]
    return _refresh_plan_checksum(plan)


class FakeSourceReader:
    def __init__(self):
        self.calls = []

    def iter_rows(self, **kwargs):
        self.calls.append(kwargs)
        for row_index, row in (
            (1, {"customer_id": "C-1", "name": " Ada "}),
            (2, {"customer_id": "C-2", "name": "Grace"}),
        ):
            if row_index > kwargs["after_row_index"]:
                yield {"row_index": row_index, "data": row}


class RecordingSink:
    target_key = "recording"
    durable_across_process_restarts = True

    def __init__(self, *, fail_on_object_batch: int | None = None):
        self.fail_on_object_batch = fail_on_object_batch
        self.object_batches = []
        self.relation_batches = []
        self.aborted = []

    async def open(self, _context):
        return None

    async def write_objects(self, records):
        self.object_batches.append(list(records))
        if self.fail_on_object_batch == len(self.object_batches):
            raise RuntimeError("sink interrupted")

    async def write_relations(self, records):
        self.relation_batches.append(list(records))

    async def finish(self):
        return {"verified": True}

    async def abort(self, error):
        self.aborted.append(str(error))


@pytest.mark.parametrize(("cardinality", "pairs", "side"), [
    ("many_to_one", [("O1", "S1"), ("O1", "S2")], "from"),
    ("one_to_many", [("O1", "S1"), ("O2", "S1")], "to"),
    ("one_to_one", [("O1", "S1"), ("O2", "S1")], "to"),
    ("many_to_many", [("O1", "S1"), ("O1", "S2"), ("O2", "S1")], None),
    ("many_to_one", [("O1", "S1"), ("O2", "S1")], None),
    ("one_to_many", [("O1", "S1"), ("O1", "S2")], None),
])
def test_relationship_cardinality_preflight_uses_distinct_edges_across_batches(cardinality, pairs, side):
    from app.pipeline.orchestrator import PipelineOrchestrator, PipelineQualityBlocked
    from app.pipeline.staging import PipelineStageRepository

    class Reader:
        def iter_rows(self, **kwargs):
            # 确切重复跨批出现，不能增加关系数量或触发门禁。
            for index, (owner, reference) in enumerate([*pairs, pairs[0]], start=1):
                if index > kwargs["after_row_index"]:
                    yield {"row_index": index, "data": {"order_id": owner, "station_id": reference,
                        "order_label": owner, "station_name": reference}}

    class Sink(RecordingSink):
        opened = False

        async def open(self, _context):
            self.opened = True

    runtime = _runtime()
    try:
        repository, sink = PipelineStageRepository(runtime.connection), Sink()
        plan = _order_station_plan()
        plan["ontology"]["relationships"][0]["cardinality"] = cardinality
        orchestrator = PipelineOrchestrator(repository=repository, source_reader_factory=lambda _: Reader(),
                                            source_batch_size=1, sink_batch_size=1, stream_objects=True)
        execution = orchestrator.execute(plan=_refresh_plan_checksum(plan), run_id="rel-cardinality",
                                         release_batch_id=None, sink=sink)
        if side is None:
            result = asyncio.run(execution)
            assert result["relations_written"] == len(pairs)
        else:
            with pytest.raises(PipelineQualityBlocked) as error:
                asyncio.run(execution)
            assert error.value.failure_count == 1
            sample, = error.value.samples
            assert sample["code"] == "relationship_cardinality_conflict"
            assert sample["details"]["constrained_side"] == side
            assert not sink.opened and not sink.object_batches and not sink.relation_batches

            # 源 checkpoint 已在 PostgreSQL：恢复后仍扫描整次运行的暂存边，不只看新读取的批次。
            retry_sink = Sink()
            with pytest.raises(PipelineQualityBlocked) as retry:
                asyncio.run(orchestrator.execute(plan=plan, run_id="rel-cardinality",
                                                 release_batch_id=None, sink=retry_sink))
            assert retry.value.samples == error.value.samples
            assert not retry_sink.opened
    finally:
        runtime.drop_schema()
        runtime.close()


def test_target_bad_row_is_processed_but_not_counted_as_written():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    class BadRowSink(RecordingSink):
        async def write_objects(self, records):
            if any(record["object_id"].endswith("C-2") for record in records):
                raise ValueError("value too long for column name")
            self.object_batches.append(list(records))

    runtime = _runtime()
    try:
        repository, sink, updates = PipelineStageRepository(runtime.connection), BadRowSink(), []
        result = asyncio.run(PipelineOrchestrator(repository=repository,
            source_reader_factory=lambda scan: FakeSourceReader(), sink_batch_size=2).execute(
                plan=_plan(), run_id="bad-row-accounting", release_batch_id=100, sink=sink,
                class_progress_callback=updates.extend))
        checkpoint = repository.get_sink_checkpoint(run_id="bad-row-accounting", target_key=sink.target_key, record_kind="object")
        assert (result["objects_written"], result["target_failed_rows"], result["skipped_row_count"]) == (1, 1, 1)
        assert result["partial_commit"] is False
        assert result["write_outcome"] == "completed_with_skips"
        assert (checkpoint["processed_rows"], checkpoint["succeeded_rows"], checkpoint["failed_rows"]) == (2, 1, 1)
        assert updates[-1]["failed_rows"] == 1
    finally:
        runtime.reset_schema()
        runtime.close()


def test_pipeline_error_retains_acknowledged_commits_and_aborts_sink():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        sink = RecordingSink(fail_on_object_batch=2)
        with pytest.raises(RuntimeError, match="sink interrupted") as error:
            asyncio.run(PipelineOrchestrator(repository=PipelineStageRepository(runtime.connection),
                source_reader_factory=lambda scan: FakeSourceReader(), sink_batch_size=1).execute(
                    plan=_plan(), run_id="partial-write-accounting", release_batch_id=100, sink=sink))
        assert error.value.pipeline_result["objects_written"] == 1
        assert error.value.pipeline_result["partial_commit"] is True
        assert error.value.pipeline_result["write_outcome"] == "partially_committed"
        assert sink.aborted
    finally:
        runtime.reset_schema()
        runtime.close()


def test_failure_during_row_isolation_keeps_earlier_sub_batch_acknowledgements():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    class SplitThenDisconnect(RecordingSink):
        async def write_objects(self, records):
            if len(records) > 1:
                raise ValueError("value too long")
            if records[0]["object_id"].endswith("C-2"):
                raise RuntimeError("connection refused")
            self.object_batches.append(list(records))

    runtime = _runtime()
    try:
        repository, sink = PipelineStageRepository(runtime.connection), SplitThenDisconnect()
        with pytest.raises(RuntimeError, match="connection refused") as error:
            asyncio.run(PipelineOrchestrator(repository=repository,
                source_reader_factory=lambda scan: FakeSourceReader(), sink_batch_size=2).execute(
                    plan=_plan(), run_id="split-disconnect", release_batch_id=100, sink=sink))
        assert repository.get_sink_checkpoint(run_id="split-disconnect", target_key=sink.target_key, record_kind="object") is None
        assert error.value.pipeline_result["objects_written"] == 1
        assert error.value.pipeline_result["partial_commit"]
    finally:
        runtime.drop_schema()
        runtime.close()


def test_retry_does_not_reopen_a_completed_and_closed_source_snapshot():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository
    runtime = _runtime()
    try:
        source, repository = FakeSourceReader(), PipelineStageRepository(runtime.connection)
        first_sink = RecordingSink(fail_on_object_batch=2)
        orchestrator = PipelineOrchestrator(repository=repository, source_reader_factory=lambda scan: source, sink_batch_size=1)
        with pytest.raises(RuntimeError, match="sink interrupted"):
            asyncio.run(orchestrator.execute(plan=_plan(), run_id="completed-source-resume", release_batch_id=100, sink=first_sink))
        assert repository.get_checkpoint(run_id="completed-source-resume", scan_id="customers-scan")["status"] == "completed"
        def do_not_reopen(scan): raise AssertionError("completed source snapshot must not be opened again")
        result = asyncio.run(PipelineOrchestrator(repository=repository, source_reader_factory=do_not_reopen, sink_batch_size=1).execute(
            plan=_plan(), run_id="completed-source-resume", release_batch_id=100, sink=RecordingSink()))
        assert result["objects_written"] == 2
        assert len(source.calls) == 1
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_streams_bounded_batches_and_discards_completed_staging():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        source = FakeSourceReader()
        sink = RecordingSink()
        progress: list[int] = []
        repository = PipelineStageRepository(runtime.connection)
        orchestrator = PipelineOrchestrator(
            repository=repository,
            source_reader_factory=lambda _scan: source,
            source_batch_size=2,
            sink_batch_size=1,
        )

        result = asyncio.run(orchestrator.execute(
            plan=_plan(),
            run_id="run-stream",
            release_batch_id=100,
            sink=sink,
            progress_callback=progress.append,
        ))

        assert progress[0] == 10
        assert max(progress) == 98
        assert result["objects_written"] == 2
        assert result["relations_written"] == 0
        assert [batch[0]["object_id"] for batch in sink.object_batches] == [
            "sales_Customer:C-1",
            "sales_Customer:C-2",
        ]
        assert source.calls[0]["after_row_index"] == -1
        assert repository.get_checkpoint(run_id="run-stream", scan_id="customers-scan") == {
            "last_row_index": 2,
            "processed_rows": 2,
            "status": "completed",
        }
        assert repository.get_sink_checkpoint(
            run_id="run-stream",
            target_key="recording",
            record_kind="object",
        )["processed_rows"] == 2
        assert repository.get_run(run_id="run-stream")["status"] == "completed"
        assert list(repository.iter_objects(run_id="run-stream")) == []
    finally:
        runtime.drop_schema()
        runtime.close()


@pytest.mark.parametrize("planning_fails", [False, True])
def test_index_intent_is_generated_after_finish_and_cannot_fail_sync(monkeypatch, planning_fails):
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository
    from app.targets.sql import index_policy

    calls = []

    class Sink(RecordingSink):
        async def finish(self):
            calls.append("data_committed")
            return {"write_completed": True}

    def plan_indexes(sink, *, authoritative):
        assert calls == ["data_committed"]
        calls.append("index_plan")
        if planning_fails:
            raise ValueError("invalid index policy")
        return {"enabled": True}

    monkeypatch.setattr(index_policy, "build_index_intent", plan_indexes)
    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        result = asyncio.run(PipelineOrchestrator(
            repository=repository, source_reader_factory=lambda _scan: FakeSourceReader(),
        ).execute(plan=_plan(), run_id="index-isolation", release_batch_id=100, sink=Sink()))
        assert calls == ["data_committed", "index_plan"]
        assert result["objects_written"] == 2
        assert repository.get_run(run_id="index-isolation")["status"] == "completed"
        assert ("index_maintenance_intent" in result["sink"]) is not planning_fails
    finally:
        runtime.drop_schema()
        runtime.close()


class StreamingSource:
    """4 行、每批 2 行；用事件序列证明"边读边写"而不是读完再写。"""

    def __init__(self, events: list):
        self.events = events

    def iter_rows(self, **kwargs):
        self.events.append("source_start")
        for row_index in range(1, 5):
            if row_index <= kwargs["after_row_index"]:
                continue
            self.events.append(("source_read", row_index))
            yield {"row_index": row_index, "data": {"customer_id": f"C-{row_index}", "name": f"N-{row_index}"}}
        self.events.append("source_done")


class StreamingRecordingSink(RecordingSink):
    supports_incremental_objects = True

    def __init__(self, events: list):
        super().__init__()
        self.events = events

    async def open(self, _context):
        self.events.append("sink_open")

    async def write_objects(self, records):
        await super().write_objects(records)
        self.events.append(("write_objects", len(records)))


def test_pipeline_streams_objects_while_source_is_still_reading():
    """微批直写：源批次一 staging 完成就把对象写目标，关系仍然最后写。

    用户 2026-10-21 现场：百万行必须先全量物化才写目标，等待过久；这条锁定
    "首次写目标发生在源读完之前"的顺序不变量。
    """

    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        events: list = []
        source = StreamingSource(events)
        sink = StreamingRecordingSink(events)
        repository = PipelineStageRepository(runtime.connection)
        result = asyncio.run(PipelineOrchestrator(
            repository=repository,
            source_reader_factory=lambda _scan: source,
            source_batch_size=2,
            sink_batch_size=1,
            stream_objects=True,
        ).execute(
            plan=_plan(),
            run_id="run-stream-objects",
            release_batch_id=200,
            sink=sink,
            progress_callback=lambda _p: None,
        ))

        assert result["objects_written"] == 4
        first_write = next(
            index for index, event in enumerate(events)
            if isinstance(event, tuple) and event[0] == "write_objects"
        )
        last_read = max(
            index for index, event in enumerate(events)
            if isinstance(event, tuple) and event[0] == "source_read"
        )
        # 第一次写目标必须早于源读完（否则又退化成"全量物化后再写"）。
        assert first_write < last_read, events
        # DDL/连接先于任何源读取。
        assert events.index("sink_open") < events.index(("source_read", 1))
        # 对象全部写完后才写关系（本计划无关系，检查没有在对象前写关系）。
        assert not any(
            isinstance(event, tuple) and event[0] == "write_relations"
            for event in events
        )
        checkpoint = repository.get_sink_checkpoint(
            run_id="run-stream-objects",
            target_key="recording",
            record_kind="objects_delta",
        )
        assert checkpoint["processed_rows"] == 4
        assert repository.get_sink_checkpoint(
            run_id="run-stream-objects",
            target_key="recording",
            record_kind="object",
        ) is None
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_emits_source_stage_before_object_relation_progress():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        plan = _plan()
        plan["sources"][0]["row_count"] = 2
        _refresh_plan_checksum(plan)
        events: list[tuple[str, object]] = []

        def stage_callback(snapshot):
            events.append(("stage", snapshot))

        def class_progress_callback(items):
            events.append(("class", items))

        result = asyncio.run(PipelineOrchestrator(
            repository=PipelineStageRepository(runtime.connection),
            source_reader_factory=lambda _scan: FakeSourceReader(),
            source_batch_size=1,
            sink_batch_size=1,
        ).execute(
            plan=plan,
            run_id="run-stage-order",
            release_batch_id=100,
            sink=RecordingSink(),
            stage_callback=stage_callback,
            class_progress_callback=class_progress_callback,
        ))

        assert result["objects_written"] == 2
        source_snapshots = [
            payload
            for event_type, payload in events
            if event_type == "stage" and payload["key"] == "source_prepare"
        ]
        assert source_snapshots
        assert source_snapshots[-1]["processed_rows"] == 2
        write_stage_index = next(
            index
            for index, (event_type, payload) in enumerate(events)
            if event_type == "stage" and payload["key"] == "write_objects"
        )
        first_class_index = next(
            index for index, (event_type, _payload) in enumerate(events) if event_type == "class"
        )
        assert first_class_index > write_stage_index
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_emits_durable_object_and_relation_progress_details():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    class OrderStationSource:
        def iter_rows(self, **kwargs):
            for row_index, row in enumerate((
                {
                    "order_id": "O-1",
                    "order_label": "订单一",
                    "station_id": "S-1",
                    "station_name": "深圳站",
                },
                {
                    "order_id": "O-2",
                    "order_label": "订单二",
                    "station_id": "S-2",
                    "station_name": "长沙站",
                },
            ), start=1):
                if row_index > kwargs["after_row_index"]:
                    yield {"row_index": row_index, "data": row}

    runtime = _runtime()
    try:
        plan = _order_station_plan()
        for class_item in plan["ontology"]["classes"]:
            identity_rule = class_item["identity_rule"]
            identity_rule["id_expression"] = identity_rule["id_expression"].replace(
                "{namespace}",
                "{datasource_7}",
            )
        relationship_rule = plan["ontology"]["relationships"][0][
            "relationship_rule"
        ]
        relationship_rule["from_id_expression"] = relationship_rule[
            "from_id_expression"
        ].replace("{namespace}", "{datasource_7}")
        relationship_rule["to_id_expression"] = relationship_rule[
            "to_id_expression"
        ].replace("{namespace}", "{datasource_7}")
        _refresh_plan_checksum(plan)

        details: list[dict] = []
        result = asyncio.run(PipelineOrchestrator(
            repository=PipelineStageRepository(runtime.connection),
            source_reader_factory=lambda _scan: OrderStationSource(),
            source_batch_size=2,
            sink_batch_size=2,
        ).execute(
            plan=plan,
            run_id="run-progress-details",
            release_batch_id=103,
            sink=RecordingSink(),
            class_progress_callback=details.extend,
        ))

        assert result["objects_written"] == 4
        assert result["relations_written"] == 2
        assert {item["class_name"] for item in details} >= {"Order", "DeliveryStation", "order_delivered_by_station"}
        assert all(item["total_rows"] > 0 for item in details)
        assert any(item["processed_rows"] == item["total_rows"] and item["status"] == "completed" for item in details)
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_skips_required_blank_relation_rows_without_blocking_sink():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    class OptionalStationSource:
        def iter_rows(self, **kwargs):
            rows = (
                {
                    "order_id": "O-1",
                    "order_label": "订单一",
                    "station_id": "S-1",
                    "station_name": "深圳站",
                },
                {
                    "order_id": "O-2",
                    "order_label": "订单二",
                    "station_id": None,
                    "station_name": None,
                },
            )
            for row_index, row in enumerate(rows, start=1):
                if row_index > kwargs["after_row_index"]:
                    yield {"row_index": row_index, "data": row}

    runtime = _runtime()
    try:
        sink = RecordingSink()
        plan = _order_station_plan()
        plan["ontology"]["relationships"][0]["relationship_rule"]["required"] = True
        for rule in plan["mapping"]["rules"]:
            rule["mapping_ir"]["validation_policy"] = {
                "required_before_publish": False
            }
        _refresh_plan_checksum(plan)
        result = asyncio.run(PipelineOrchestrator(
            repository=PipelineStageRepository(runtime.connection),
            source_reader_factory=lambda _scan: OptionalStationSource(),
            source_batch_size=2,
            sink_batch_size=2,
        ).execute(
            plan=plan,
            run_id="run-optional-relation-quality",
            release_batch_id=104,
            sink=sink,
        ))

        assert result["failure_count"] == 1  # DeliveryStation 的空身份仍须留下问题明细。
        assert result["skipped_row_count"] == 1
        assert result["relations_written"] == 1
        assert result["relationship_quality_skipped_row_count"] == 1
        quality, = result["relationship_quality"]
        assert quality["relationship_key"] == "order_delivered_by_station"
        assert {key: quality[key] for key in (
            "driver_row_count", "blank_join_count", "unmatched_join_count",
            "endpoint_id_failure_count", "materialized_relation_count", "required",
        )} == {
            "driver_row_count": 2, "blank_join_count": 0, "unmatched_join_count": 0,
            "endpoint_id_failure_count": 1, "materialized_relation_count": 1, "required": True,
        }
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_executes_llm_structuring_before_target_sink():
    from app.llm_structuring_cache import LLMStructuringCacheRepository
    from app.pipeline.llm_structuring import LLMStructuringRunner
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    plan = _plan()
    plan["sources"][0]["row_count"] = 2
    plan["mapping"]["rules"].append({
        "mapping_definition_id": "map-customer-intent",
        "status": "ready",
        "validation_summary": {"status": "passed"},
        "mapping_ir": {
            "source_refs": [{
                "datasource_id": 7,
                "table_name": "customers",
                "field_name": "name",
            }],
            "target_ref": {
                "entity_key": "Customer",
                "field_name": "intent_type",
            },
            "execution_plan": [{
                "type": "llm_structuring",
                "input_refs": [{"table": "customers", "field": "name"}],
                "output_contract": {
                    "target_class": "Customer",
                    "fields": [{"attribute": "intentType", "type": "string", "required": True}],
                },
            }],
            "validation_policy": {"required_before_publish": True},
            "error_policy": {"on_failure": "quarantine"},
        },
    })
    _refresh_plan_checksum(plan)

    class ModelGateway:
        def __init__(self):
            self.calls = 0

        async def invoke(self, **kwargs):
            self.calls += 1
            return {
                "value": {"intentType": "customer_lookup"}, "evidence": {},
                "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
                "model_audit": {"provider": "test", "model": "lightweight"},
            }

    runtime = _runtime()
    try:
        gateway = ModelGateway()
        def runner():
            return LLMStructuringRunner(cache_repository=LLMStructuringCacheRepository(runtime.connection),
                                        gateway_client=gateway)
        sink = RecordingSink()
        orchestrator = PipelineOrchestrator(
            repository=PipelineStageRepository(runtime.connection),
            source_reader_factory=lambda _scan: FakeSourceReader(),
            source_batch_size=2,
            sink_batch_size=2,
            llm_runner=runner(),
        )

        result = asyncio.run(orchestrator.execute(
            plan=plan,
            run_id="run-llm",
            release_batch_id=None,
            sink=sink,
        ))

        assert result["objects_written"] == 2
        assert gateway.calls == 2
        assert result["llm_structuring"]["max_concurrency"] == 2
        assert [item["values"]["intent_type"] for item in sink.object_batches[0]] == [
            "customer_lookup",
            "customer_lookup",
        ]
        assert result["llm_structuring"] | {} == {
            **result["llm_structuring"],
            "status": "completed",
            "total_rows": 2,
            "processed_rows": 2,
            "success_rows": 2,
            "failed_rows": 0,
            "llm_call_count": 2,
            "cache_hits": 0,
            "cache_misses": 2,
            "generated_rows": 2,
            "prompt_tokens": 24,
            "completion_tokens": 6,
            "total_tokens": 30,
        }
        assert result["llm_structuring"]["model_audit"] == [{
            "provider": "test",
            "model": "lightweight",
            "call_count": 2,
        }]
        # A separately constructed target pipeline shares only durable facts.
        second_sink = RecordingSink()
        second_sink.target_key = "second-target"
        second_result = asyncio.run(PipelineOrchestrator(
            repository=PipelineStageRepository(runtime.connection), source_reader_factory=lambda _: FakeSourceReader(),
            llm_runner=runner(),
        ).execute(plan=plan, sink=second_sink, run_id="run-other-target", release_batch_id=None))
        assert gateway.calls == 2
        assert second_result["llm_structuring"]["llm_call_count"] == 0
        assert second_result["llm_structuring"]["cache_hits"] == 2
        assert second_sink.object_batches == sink.object_batches
    finally:
        runtime.drop_schema()
        runtime.close()


@pytest.mark.parametrize("resume", [False, True])
def test_pipeline_reports_progress_between_bounded_llm_transform_batches(resume):
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    plan = _plan()
    plan["sources"][0]["row_count"] = 0 if resume else 5
    plan["mapping"]["rules"].append({
        "mapping_definition_id": "map-customer-intent-progress",
        "status": "ready",
        "validation_summary": {"status": "passed"},
        "mapping_ir": {
            "source_refs": [{
                "datasource_id": 7,
                "table_name": "customers",
                "field_name": "name",
            }],
            "target_ref": {
                "entity_key": "Customer",
                "field_name": "intent_type",
            },
            "execution_plan": [{
                "type": "llm_structuring",
                "input_refs": [{"table": "customers", "field": "name"}],
                "output_contract": {
                    "target_class": "Customer",
                    "fields": [{"attribute": "intentType", "type": "string", "required": True}],
                },
            }],
            "validation_policy": {"required_before_publish": True},
            "error_policy": {"on_failure": "quarantine"},
        },
    })
    _refresh_plan_checksum(plan)

    class FiveRows:
        def iter_rows(self, **kwargs):
            for row_index in range(1, 6):
                if row_index > kwargs["after_row_index"]:
                    yield {
                        "row_index": row_index,
                        "data": {"customer_id": f"C-{row_index}", "name": f"客户 {row_index}"},
                    }

    called = []
    class Runner:
        async def run(self, **kwargs):
            called.append(kwargs["row_index"])
            if resume and kwargs["row_index"] == 1:
                raise ValueError("unusable model result")
            return {"values": {"intentType": "customer_lookup"}}

    runtime = _runtime()
    try:
        progress: list[int] = []
        llm_progress: list[dict] = []
        pipeline = PipelineOrchestrator(
            repository=PipelineStageRepository(runtime.connection),
            source_reader_factory=lambda _scan: FiveRows(),
            source_batch_size=2_000,
            llm_transform_batch_size=2,
            sink_batch_size=5,
            llm_runner=Runner(),
        )
        def execute(callback):
            return asyncio.run(pipeline.execute(
                plan=plan, run_id="run-llm-progress", release_batch_id=102, sink=RecordingSink(),
                progress_callback=progress.append, llm_progress_callback=callback,
            ))
        if resume:
            def interrupt(summary):
                assert not summary["total_rows_known"]
                if summary["processed_rows"] == 2:
                    raise RuntimeError("pause after checkpoint")
            with pytest.raises(RuntimeError, match="pause after checkpoint"):
                execute(interrupt)
            assert called == [1, 2]
        result = execute(llm_progress.append)

        assert result["objects_written"] == (4 if resume else 5)
        assert called == [1, 2, 3, 4, 5]
        if resume:
            assert llm_progress[0]["processed_rows"] == llm_progress[0]["restored_rows"] == 2
            assert llm_progress[0]["failed_rows"] == 1
            assert not llm_progress[0]["total_rows_known"]
        else:
            assert progress.index(34) < progress.index(58) < progress.index(70)
            assert [item["processed_rows"] for item in llm_progress] == [0, 2, 4, 5, 5]
        assert llm_progress[-2]["status"] == "running"
        assert llm_progress[-1]["status"] == ("completed_with_row_failures" if resume else "completed")
        assert llm_progress[-1]["success_rows"] + llm_progress[-1]["failed_rows"] == 5
        assert llm_progress[-1]["total_rows_known"] and llm_progress[-1]["total_rows"] == 5
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_resumes_from_source_and_sink_checkpoints_after_interruption():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        source = FakeSourceReader()
        repository = PipelineStageRepository(runtime.connection)
        first_sink = RecordingSink(fail_on_object_batch=2)
        orchestrator = PipelineOrchestrator(
            repository=repository,
            source_reader_factory=lambda _scan: source,
            source_batch_size=2,
            sink_batch_size=1,
        )

        with pytest.raises(RuntimeError, match="sink interrupted"):
            asyncio.run(orchestrator.execute(
                plan=_plan(),
                run_id="run-resume",
                release_batch_id=101,
                sink=first_sink,
            ))

        assert first_sink.aborted == ["sink interrupted"]
        assert repository.get_run(run_id="run-resume")["status"] == "failed"
        assert repository.get_sink_checkpoint(
            run_id="run-resume",
            target_key="recording",
            record_kind="object",
        )["processed_rows"] == 1

        resumed_sink = RecordingSink()
        result = asyncio.run(orchestrator.execute(
            plan=_plan(),
            run_id="run-resume",
            release_batch_id=101,
            sink=resumed_sink,
        ))

        assert result["objects_written"] == 2
        # 来源已完成，重试只推进目标检查点，不重开已释放的源快照。
        assert len(source.calls) == 1
        assert source.calls[0]["after_row_index"] == -1
        assert len(resumed_sink.object_batches) == 1
        assert resumed_sink.object_batches[0][0]["object_id"] == "sales_Customer:C-2"
        assert repository.get_run(run_id="run-resume")["status"] == "completed"
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_records_a_completed_checkpoint_for_an_empty_source():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    class EmptySource:
        def iter_rows(self, **_kwargs):
            return iter(())

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        result = asyncio.run(PipelineOrchestrator(
            repository=repository,
            source_reader_factory=lambda _scan: EmptySource(),
        ).execute(
            plan=_plan(),
            run_id="run-empty",
            release_batch_id=102,
            sink=RecordingSink(),
        ))

        assert result["objects_written"] == 0
        assert repository.get_checkpoint(run_id="run-empty", scan_id="customers-scan") == {
            "last_row_index": -1,
            "processed_rows": 0,
            "status": "completed",
        }
    finally:
        runtime.drop_schema()
        runtime.close()


def test_missing_primary_source_returns_explicit_empty_scope_receipt():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.target_scope_baselines import incomplete_write
    from app.pipeline.staging import PipelineStageRepository

    plan = _plan()
    plan["ontology"]["classes"][0]["identity_rule"]["primary_source_table"] = (
        "missing_customers"
    )
    plan["ontology"]["classes"][0]["identity_rule"]["id_expression"] = (
        "{namespace}_Customer:{missing_customers.customer_id}"
    )
    _refresh_plan_checksum(plan)

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        sink = RecordingSink()
        receipt = asyncio.run(PipelineOrchestrator(
            repository=repository,
            source_reader_factory=lambda _scan: FakeSourceReader(),
        ).execute(
            plan=plan,
            run_id="run-empty-object-materialization",
            release_batch_id=104,
            sink=sink,
        ))

        assert receipt["code"] == "no_executable_data_scope"
        assert receipt["write_outcome"] == "completed_with_skips" and incomplete_write(receipt)
        assert any(item["code"] == "object_source_scan_missing" and "missing_customers" in item["message"]
                   for item in receipt["execution_skips"])
        assert receipt["source_checkpoints"] == []
        assert sink.object_batches == []
        assert repository.get_run(run_id="run-empty-object-materialization") is None
    finally:
        runtime.drop_schema()
        runtime.close()


def test_non_durable_sink_restarts_from_the_first_staged_record():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    class NonDurableRecordingSink(RecordingSink):
        target_key = "file"
        durable_across_process_restarts = False

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        first_sink = NonDurableRecordingSink(fail_on_object_batch=2)
        orchestrator = PipelineOrchestrator(
            repository=repository,
            source_reader_factory=lambda _scan: FakeSourceReader(),
            source_batch_size=2,
            sink_batch_size=1,
        )

        with pytest.raises(RuntimeError, match="sink interrupted"):
            asyncio.run(orchestrator.execute(
                plan=_plan(),
                run_id="run-file-resume",
                release_batch_id=None,
                sink=first_sink,
            ))

        resumed_sink = NonDurableRecordingSink()
        asyncio.run(orchestrator.execute(
            plan=_plan(),
            run_id="run-file-resume",
            release_batch_id=None,
            sink=resumed_sink,
        ))

        assert [batch[0]["object_id"] for batch in resumed_sink.object_batches] == [
            "sales_Customer:C-1",
            "sales_Customer:C-2",
        ]
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_skips_bad_rows_and_completes_instead_of_blocking():
    """用户口径（2026-09-21）：行级数据问题**跳过并列出**，不让整批失败。

    源数据本身有问题时用户往往改不了源库；这些行不写目标端，但明细要能在
    「数据同步记录 → 问题清单」逐行看到（pipeline_failures 按 run 持久化）。
    """
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    plan = _plan()
    plan["mapping"]["rules"][0]["mapping_ir"]["execution_plan"] = [{
        "type": "type_cast",
        "params": {"target_type": "integer"},
    }]
    plan["mapping"]["rules"][0]["mapping_ir"]["validation_policy"] = {
        "required_before_publish": True,
    }
    plan["mapping"]["rules"][0]["validation_summary"] = {"status": "passed"}
    _refresh_plan_checksum(plan)
    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        sink = RecordingSink()
        result = asyncio.run(PipelineOrchestrator(
            repository=repository,
            source_reader_factory=lambda _scan: type("Source", (), {
                "iter_rows": lambda _self, **_kwargs: iter([{
                    "row_index": 1,
                    "data": {"customer_id": "C-1", "name": "not-an-int"},
                }])
            })(),
        ).execute(
            plan=plan,
            run_id="run-quality-skip",
            release_batch_id=None,
            sink=sink,
        ))

        assert result["failure_count"] == 1
        assert result["skipped_row_count"] == 1
        assert result["skipped_row_samples"][0]["row_index"] == 1
        assert result["skipped_row_samples"][0]["code"] == "mapping_conversion_error"
        # 坏行不写目标端，但整跑 completed（不是 failed），问题清单里逐行可查
        assert sink.object_batches == []
        assert repository.get_run(run_id="run-quality-skip")["status"] == "completed"
        assert repository.list_row_failures(run_id="run-quality-skip", limit=10)[0]["row_index"] == 1
    finally:
        runtime.drop_schema()
        runtime.close()


def test_synthetic_file_project_converts_business_types_and_skips_anomalous_rows():
    """口径（2026-09-21）：干跑样本问题不阻断，真同步运行期同类问题同样不阻断。

    源库里的「企业」这类脏值用户改不了，正确做法是跳过该行并把它列进
    「数据同步记录 → 问题清单」；好行照常写入目标端。
    """
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    good_row = {
        "project_code": "0001",
        "approved_funding": '"1,234.50"',
        "member_count": "42",
        "start_date": "2026/07/01",
        "updated_at": 1_704_067_200_000,
        "active": "是",
        "completion_rate": "12.5%",
    }

    class Rows:
        def __init__(self, rows):
            self.rows = rows

        def iter_rows(self, **_kwargs):
            return iter(
                {"row_index": index, "data": row}
                for index, row in enumerate(self.rows, start=1)
            )

    runtime = _runtime()
    try:
        repository = PipelineStageRepository(runtime.connection)
        success_sink = RecordingSink()
        success = asyncio.run(PipelineOrchestrator(
            repository=repository,
            source_reader_factory=lambda _scan: Rows([good_row]),
        ).execute(
            plan=_typed_research_project_plan(),
            run_id="run-typed-project-success",
            release_batch_id=None,
            sink=success_sink,
        ))

        assert success["failure_count"] == 0
        written = success_sink.object_batches[0][0]
        assert written["object_id"] == "quality_ResearchProject:0001"
        assert written["values"] == {
            "active": True,
            "approvedFunding": "1234.50",
            "completionRate": "12.5",
            "memberCount": 42,
            "projectCode": "0001",
            "startDate": "2026-07-01",
            "updatedAt": "2024-01-01 00:00:00+00:00",
        }

        bad_row = {**good_row, "project_code": "0002", "approved_funding": "企业"}
        skip_sink = RecordingSink()
        skipped = asyncio.run(PipelineOrchestrator(
            repository=repository,
            source_reader_factory=lambda _scan: Rows([good_row, bad_row]),
        ).execute(
            plan=_typed_research_project_plan(),
            run_id="run-typed-project-skip",
            release_batch_id=None,
            sink=skip_sink,
        ))

        # 好行照写；坏行整体跳过并留下可查明细
        assert skipped["failure_count"] == 1
        assert skipped["skipped_row_count"] == 1
        assert skipped["skipped_row_truncated"] is False
        written_ids = [item["object_id"] for item in skip_sink.object_batches[0]]
        assert written_ids == ["quality_ResearchProject:0001"]

        samples = skipped["skipped_row_samples"]
        assert samples[0]["row_index"] == 2
        assert samples[0]["mapping_definition_id"] == "map-approved-funding"
        assert samples[0]["details"] == {
            "datasource_id": 515,
            "table_name": "research_project",
            "field_name": "approved_funding",
            "target_field": "approvedFunding",
            "sample_value": "企业",
            "target_type": "double",
        }
        persisted = repository.list_row_failures(run_id="run-typed-project-skip", limit=10)
        assert [(row["row_index"], row["mapping_definition_id"]) for row in persisted] == [
            (2, "map-approved-funding"),
        ]
        assert repository.get_run(run_id="run-typed-project-skip")["status"] == "completed"
    finally:
        runtime.drop_schema()
        runtime.close()


def test_conflicting_object_identity_blocks_the_whole_sink_attempt():
    from app.pipeline.orchestrator import PipelineOrchestrator, PipelineQualityBlocked
    from app.pipeline.staging import PipelineStageRepository

    class ConflictingStationRows:
        def iter_rows(self, **_kwargs):
            return iter([
                {
                    "row_index": 1,
                    "data": {
                        "order_id": "O-1",
                        "order_label": "订单一",
                        "station_id": "S-1",
                        "station_name": "长沙站",
                    },
                },
                {
                    "row_index": 2,
                    "data": {
                        "order_id": "O-2",
                        "order_label": "订单二",
                        "station_id": "S-1",
                        "station_name": "深圳站",
                    },
                },
            ])

    runtime = _runtime()
    try:
        sink = RecordingSink()
        with pytest.raises(PipelineQualityBlocked) as exc_info:
            asyncio.run(PipelineOrchestrator(
                repository=PipelineStageRepository(runtime.connection),
                source_reader_factory=lambda _scan: ConflictingStationRows(),
                source_batch_size=2,
                sink_batch_size=10,
            ).execute(
                plan=_order_station_plan(),
                run_id="run-block-conflicting-station",
                release_batch_id=92,
                sink=sink,
            ))

        assert exc_info.value.failure_count == 1
        assert exc_info.value.samples[0]["code"] == "object_field_conflict"
        assert exc_info.value.samples[0]["details"]["class_name"] == "DeliveryStation"
        assert sink.object_batches == []
        assert sink.relation_batches == []
    finally:
        runtime.drop_schema()
        runtime.close()


def test_conflicting_object_identity_is_excluded_without_blocking_other_objects():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    class ConflictingStationRows:
        def iter_rows(self, **_kwargs):
            return iter([
                {
                    "row_index": 1,
                    "data": {
                        "order_id": "O-1",
                        "order_label": "订单一",
                        "station_id": "S-1",
                        "station_name": "长沙站",
                    },
                },
                {
                    "row_index": 2,
                    "data": {
                        "order_id": "O-2",
                        "order_label": "订单二",
                        "station_id": "S-1",
                        "station_name": "深圳站",
                    },
                },
            ])

    runtime = _runtime()
    try:
        sink = RecordingSink()
        repository = PipelineStageRepository(runtime.connection)
        plan = _order_station_plan()
        plan["ontology"]["relationships"][0]["materialization_status"] = "validated"
        result = asyncio.run(PipelineOrchestrator(
            repository=repository,
            source_reader_factory=lambda _scan: ConflictingStationRows(),
            source_batch_size=2,
            sink_batch_size=10,
        ).execute(
            plan=plan,
            run_id="run-exclude-conflicting-station",
            release_batch_id=117,
            sink=sink,
            identity_conflict_policy="exclude_conflicting_objects",
            plan_prevalidated=True,
        ))

        emitted = [item for batch in sink.object_batches for item in batch]
        assert [(item["class_name"], item["object_id"]) for item in emitted] == [
            ("Order", "sales_Order:O-1"),
            ("Order", "sales_Order:O-2"),
        ]
        assert sink.relation_batches == []
        assert result["failure_count"] == 0
        quality_filter = result["quality_filter"]
        assert quality_filter["mode"] == "exclude_conflicting_objects"
        assert quality_filter["excluded_object_count"] == 1
        assert quality_filter["excluded_relation_count"] == 2
        assert quality_filter["excluded_by_entity"] == {"DeliveryStation": 1}
        assert quality_filter["excluded_objects"] == [{
            "class_name": "DeliveryStation",
            "object_id": "sales_DeliveryStation:S-1",
            "table_name": "customers",
            "conflict_fields": ["name"],
            "first_row_index": 1,
            "last_row_index": 2,
        }]
        assert repository.get_run(run_id="run-exclude-conflicting-station")["status"] == "completed"
    finally:
        runtime.drop_schema()
        runtime.close()


def test_exact_duplicate_object_is_deduplicated_without_filtering_its_relations():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    class RepeatedStationRows:
        def iter_rows(self, **_kwargs):
            return iter([
                {
                    "row_index": 1,
                    "data": {
                        "order_id": "O-1",
                        "order_label": "订单一",
                        "station_id": "S-1",
                        "station_name": "长沙站",
                    },
                },
                {
                    "row_index": 2,
                    "data": {
                        "order_id": "O-2",
                        "order_label": "订单二",
                        "station_id": "S-1",
                        "station_name": "长沙站",
                    },
                },
            ])

    runtime = _runtime()
    try:
        sink = RecordingSink()
        result = asyncio.run(PipelineOrchestrator(
            repository=PipelineStageRepository(runtime.connection),
            source_reader_factory=lambda _scan: RepeatedStationRows(),
            source_batch_size=2,
            sink_batch_size=10,
        ).execute(
            plan=_order_station_plan(),
            run_id="run-deduplicate-repeated-station",
            release_batch_id=93,
            sink=sink,
        ))

        emitted = [item for batch in sink.object_batches for item in batch]
        assert [(item["class_name"], item["object_id"]) for item in emitted] == [
            ("DeliveryStation", "sales_DeliveryStation:S-1"),
            ("Order", "sales_Order:O-1"),
            ("Order", "sales_Order:O-2"),
        ]
        relations = [item for batch in sink.relation_batches for item in batch]
        assert len(relations) == 2
        assert result["failure_count"] == 0
        quality_filter = result["quality_filter"]
        assert quality_filter["mode"] == "none"
        assert quality_filter["excluded_object_count"] == 0
        assert quality_filter["excluded_relation_count"] == 0
        assert quality_filter["excluded_objects"] == []
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_rejects_incremental_scope_without_change_set_and_revision():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    plan = _plan()
    plan["release_scope"] = {
        "scope_type": "incremental",
        "change_set_id": "cs-test",
    }
    _refresh_plan_checksum(plan)
    runtime = _runtime()
    try:
        with pytest.raises(ValueError, match="data_revision_id"):
            asyncio.run(PipelineOrchestrator(
                repository=PipelineStageRepository(runtime.connection),
                source_reader_factory=lambda _scan: FakeSourceReader(),
            ).execute(
                plan=plan,
                run_id="run-incremental-rejected",
                release_batch_id=None,
                sink=RecordingSink(),
            ))
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_allows_rows_written_before_plan_snapshot_revision():
    """计划快照版本(32)下，逐行 data_revision_id 更旧(29)的未改动行必须放行。

    回归：早前用 `!=` 比较计划整体版本与逐行最后写入版本，导致托管数据
    增删改后未被触碰的行（仍带旧版本号）被误判为「来源数据版本已变化」。
    """
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    class StaleRowRevisionSource:
        def iter_rows(self, **kwargs):
            for row_index, row in enumerate((
                {"customer_id": "C-1", "name": "Ada"},
                {"customer_id": "C-2", "name": "Grace"},
            ), start=1):
                if row_index > kwargs["after_row_index"]:
                    yield {
                        "row_key": f"customer:C-{row_index}",
                        "row_index": row_index,
                        "data": row,
                        "row_hash": f"hash-{row_index}",
                        "row_version": 1,
                        "data_revision_id": 29,
                        "row_state": "active",
                    }

    runtime = _runtime()
    try:
        plan = _plan()
        plan["sources"][0]["storage"] = "postgresql_view_v2"
        plan["sources"][0]["data_revision_id"] = 32
        plan["sources"][0]["data_fingerprint"] = "f" * 64
        _refresh_plan_checksum(plan)
        sink = RecordingSink()
        result = asyncio.run(PipelineOrchestrator(
            repository=PipelineStageRepository(runtime.connection),
            source_reader_factory=lambda _scan: StaleRowRevisionSource(),
            source_batch_size=2,
            sink_batch_size=2,
        ).execute(
            plan=plan,
            run_id="run-stale-row-revision-allowed",
            release_batch_id=104,
            sink=sink,
        ))
        assert result["objects_written"] == 2
    finally:
        runtime.drop_schema()
        runtime.close()


@pytest.mark.parametrize(("row_revision", "frozen", "code", "message"), [
    (33, False, "source_data_revision_changed", "来源数据版本已变化"),
    (None, False, "source_data_revision_missing", "缺少来源数据版本"),
    (29, True, "source_data_revision_changed", "来源数据版本已变化"),
])
def test_pipeline_rejects_invalid_row_revision_before_advancing_source_checkpoint(row_revision, frozen, code, message):
    """冻结修订访问到无版本或计划发布后的持久化行，停止读取并保留检查点。"""
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    class NewRowRevisionSource:
        def iter_rows(self, **kwargs):
            yield {
                "row_key": "customer:C-1",
                "row_index": 1,
                "data": {"customer_id": "C-1", "name": "Ada"},
                "row_hash": "hash-1",
                "row_version": 1,
                "data_revision_id": row_revision,
                "row_state": "active",
            }

    runtime = _runtime()
    try:
        plan = _plan()
        scan = plan["sources"][0]
        scan["storage"] = "postgresql_view_v2"
        scan["data_revision_id"] = 32
        scan["data_fingerprint"] = "f" * 64
        if frozen:
            scan["prepared_extraction"] = {"result_fingerprint": "e" * 64, "data_revision_id": 32, "result_rows": 1}
        _refresh_plan_checksum(plan)
        repository = PipelineStageRepository(runtime.connection)
        with pytest.raises(ValueError, match=message) as caught:
            asyncio.run(PipelineOrchestrator(
                repository=repository,
                source_reader_factory=lambda _scan: NewRowRevisionSource(),
                source_batch_size=2,
                sink_batch_size=2,
            ).execute(
                plan=plan,
                run_id="run-new-row-revision-rejected",
                release_batch_id=105,
                sink=RecordingSink(),
            ))
        assert caught.value.code == code
        assert caught.value.source_revision == {"datasource_id": scan["datasource_id"], "table_name": scan["table_name"],
                                                "expected_revision": 32, "observed_revision": row_revision}
        checkpoint = repository.get_checkpoint(run_id="run-new-row-revision-rejected", scan_id=scan["scan_id"])
        assert not checkpoint or (checkpoint["status"] != "completed" and not checkpoint["processed_rows"])
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_rejects_incomplete_full_scan_of_frozen_result():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    class EmptySource:
        def iter_rows(self, **kwargs):
            return iter(())

    runtime = _runtime()
    try:
        plan = _plan()
        scan = plan["sources"][0]
        scan.update(storage="postgresql_view_v2", data_revision_id=32, data_fingerprint="f" * 64,
                    prepared_extraction={"data_revision_id": 32, "result_fingerprint": "e" * 64, "result_rows": 2})
        _refresh_plan_checksum(plan)
        repository = PipelineStageRepository(runtime.connection)
        with pytest.raises(ValueError, match="实际读取行数"):
            asyncio.run(PipelineOrchestrator(repository=repository, source_reader_factory=lambda _scan: EmptySource()).execute(
                plan=plan, run_id="run-missing-frozen-rows", release_batch_id=106, sink=RecordingSink(),
            ))
        checkpoint = repository.get_checkpoint(run_id="run-missing-frozen-rows", scan_id=scan["scan_id"])
        assert not checkpoint or checkpoint["status"] != "completed"
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_resource_budget_only_observes_source_rows_without_cumulative_limit():
    from app.pipeline.orchestrator import _RunResourceBudget

    budget = _RunResourceBudget()
    budget.reserve_source_row({"row_index": 1, "data": {"id": 1}})
    budget.reserve_source_row({"row_index": 2, "data": {"id": 2}})
    assert budget.source_rows == 2
    assert budget.payload_bytes > 0


def test_pipeline_resource_budget_only_observes_relation_context_bytes():
    from app.pipeline.orchestrator import _RunResourceBudget

    budget = _RunResourceBudget()
    budget.reserve_source_row({"row_index": 1, "data": {"id": 1}})
    budget.reserve_relation_contexts({
        1: {"customer_orders": [{"orders": {"payload": "x" * 200}}]},
    })
    assert budget.relation_context_rows == 1
    assert budget.relation_context_bytes > 0


def test_pipeline_resource_gate_is_shared_across_worker_threads(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import app.pipeline.orchestrator as orchestrator_module
    from app.runtime_config import apply_settings

    # 运行时注册表（性能调度）控制上限，settings 仅作基线。
    apply_settings({"data_sync_pipeline_max_concurrent_runs": 1}, revision_id=1)
    orchestrator_module._PIPELINE_GATE = None
    active = 0
    peak_active = 0
    counter_lock = __import__("threading").Lock()

    async def use_gate():
        nonlocal active, peak_active
        async with orchestrator_module._pipeline_resource_gate(1):
            with counter_lock:
                active += 1
                peak_active = max(peak_active, active)
            await asyncio.sleep(0.05)
            with counter_lock:
                active -= 1

    def run_one():
        asyncio.run(use_gate())

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(run_one) for _ in range(2)]
        for future in futures:
            future.result(timeout=2)

    assert peak_active == 1


def test_pipeline_resource_gate_limit_can_increase_at_runtime(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import app.pipeline.orchestrator as orchestrator_module
    from app.runtime_config import apply_settings

    # 上限动态上调后，等待中的运行可以并行进入，无需重启。
    apply_settings({"data_sync_pipeline_max_concurrent_runs": 2}, revision_id=2)
    orchestrator_module._PIPELINE_GATE = None
    active = 0
    peak_active = 0
    counter_lock = __import__("threading").Lock()

    async def use_gate():
        nonlocal active, peak_active
        async with orchestrator_module._pipeline_resource_gate(1):
            with counter_lock:
                active += 1
                peak_active = max(peak_active, active)
            await asyncio.sleep(0.05)
            with counter_lock:
                active -= 1

    def run_one():
        asyncio.run(use_gate())

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(run_one) for _ in range(3)]
        for future in futures:
            future.result(timeout=2)

    assert peak_active == 2


def test_pipeline_partial_scope_caps_source_rows_and_materializes_only_selected_classes():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    class FiveRowSource:
        def iter_rows(self, **kwargs):
            for row_index, row in enumerate((
                {"order_id": "O-1", "order_label": "订单一", "station_id": "S-1", "station_name": "深圳站"},
                {"order_id": "O-2", "order_label": "订单二", "station_id": "S-2", "station_name": "长沙站"},
                {"order_id": "O-3", "order_label": "订单三", "station_id": "S-3", "station_name": "武汉站"},
                {"order_id": "O-4", "order_label": "订单四", "station_id": "S-4", "station_name": "西安站"},
                {"order_id": "O-5", "order_label": "订单五", "station_id": "S-5", "station_name": "成都站"},
            ), start=1):
                if row_index > kwargs["after_row_index"]:
                    yield {"row_index": row_index, "data": row}

    runtime = _runtime()
    try:
        source = FiveRowSource()
        sink = RecordingSink()
        plan = _order_station_plan()
        plan["sources"][0]["row_count"] = 5
        _refresh_plan_checksum(plan)

        result = asyncio.run(PipelineOrchestrator(
            repository=PipelineStageRepository(runtime.connection),
            source_reader_factory=lambda _scan: source,
            source_batch_size=2,
            sink_batch_size=5,
        ).execute(
            plan=plan,
            run_id="run-partial-scope",
            release_batch_id=100,
            sink=sink,
            sync_scope={
                "selected_classes": ["Order"],
                "class_row_limits": {"Order": 2},
            },
        ))

        # 只有所选对象及其关系端点对象被物化，且行数上限生效（2 行）。
        assert result["objects_written"] == 4
        written_objects = [
            record for batch in sink.object_batches for record in batch
        ]
        assert {record["class_name"] for record in written_objects} == {
            "Order",
            "DeliveryStation",
        }
        order_ids = [
            record["object_id"]
            for record in written_objects
            if record["class_name"] == "Order"
        ]
        assert order_ids == ["sales_Order:O-1", "sales_Order:O-2"]
        # 关系自动跟随所选对象（同表驱动，同样只读 2 行），
        # 且端点对象已物化，关系数据可以写入。
        assert result["relations_written"] == 2
        checkpoint = PipelineStageRepository(runtime.connection).get_checkpoint(
            run_id="run-partial-scope",
            scan_id="customers-scan",
        )
        assert checkpoint is not None
        assert checkpoint["processed_rows"] == 2
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_partial_scope_skips_scans_of_unselected_classes():
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    runtime = _runtime()
    try:
        plan = _plan()
        # 为未选择对象增加独立来源表与扫描；同步范围只包含 Customer。
        plan["ontology"]["classes"].append({
            "class_name": "Vessel",
            "identity_rule": {
                "primary_source_table": "vessels",
                "id_expression": "{namespace}_Vessel:{vessels.vessel_id}",
            },
        })
        plan["mapping"]["rules"].append({
            "mapping_definition_id": "map-vessel-name",
            "status": "ready",
            "mapping_ir": {
                "source_refs": [{
                    "datasource_id": 7,
                    "table_name": "vessels",
                    "field_name": "name",
                }],
                "target_ref": {"entity_key": "Vessel", "field_name": "name"},
                "execution_plan": [{"type": "clean", "params": {"trim": True}}],
                "validation_policy": {"required_before_publish": False},
                "error_policy": {"on_failure": "quarantine"},
            },
        })
        plan["sources"].append({
            "scan_id": "vessels-scan",
            "datasource_id": 7,
            "table_name": "vessels",
            "storage": "postgresql_view",
        })
        _refresh_plan_checksum(plan)

        created_readers: list[str] = []

        def reader_factory(scan):
            created_readers.append(scan["scan_id"])
            return FakeSourceReader()

        sink = RecordingSink()
        result = asyncio.run(PipelineOrchestrator(
            repository=PipelineStageRepository(runtime.connection),
            source_reader_factory=reader_factory,
            source_batch_size=2,
            sink_batch_size=2,
        ).execute(
            plan=plan,
            run_id="run-skip-scans",
            release_batch_id=101,
            sink=sink,
            sync_scope={"selected_classes": ["Customer"], "class_row_limits": {}},
        ))

        assert result["objects_written"] == 2
        # 未选对象的来源表整体跳过，连读取器都不创建。
        assert created_readers == ["customers-scan"]
    finally:
        runtime.drop_schema()
        runtime.close()


def test_pipeline_passes_driver_rows_to_relation_context_resolver_and_materializes_bridge_relation():
    """在线关系型数据源的多表关系：驱动行必须随解析请求带给读取器，关系数据照常物化。

    背景：`ExternalDatabaseSourceReader` 过去没有 `resolve_relation_contexts`，同步期直接报
    「来源读取器未提供关系上下文解析能力」。修复需要两半同时成立——
    ① 管道把本批驱动行的字段值传下去（平台侧才可能在源库按连接键下钻）；
    ② 读取器用返回的上下文渲染两端 ID。本用例用桥接表关系锁死这条接线。
    """
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository

    seen_driver_rows: list[dict] = []

    class BridgeRelationSource:
        """驱动表 customers 的行 + 桥接表 link/regions 的关系上下文。"""

        def iter_rows(self, **kwargs):
            table_name = str(kwargs["table_name"])
            if table_name == "customers":
                rows = (
                    {"customer_id": "C-1", "name": "甲公司", "region_id": "L-1"},
                    {"customer_id": "C-2", "name": "乙公司", "region_id": "L-2"},
                )
            elif table_name == "regions":
                # 关系端点对象必须真的物化，否则关系行会被「端点对象未写入」剔除
                rows = (
                    {"code": "R-1", "region_name": "区域1"},
                    {"code": "R-2", "region_name": "区域2"},
                )
            else:
                return
            for row_index, row in enumerate(rows, start=1):
                if row_index > kwargs["after_row_index"]:
                    yield {"row_index": row_index, "data": row}

        def resolve_relation_contexts(self, **kwargs):
            seen_driver_rows.append(kwargs.get("driver_rows") or {})
            return {
                row_index: {
                    "customer_in_region": [{
                        "customers": row,
                        # 桥接行必须带齐连接条件引用的字段（平台侧读的是整行，这里如实模拟）
                        "link": {
                            "customer_region_id": row["region_id"],
                            "region_code": f"R-{row_index}",
                        },
                        "regions": {"code": f"R-{row_index}", "region_name": f"区域{row_index}"},
                    }]
                }
                for row_index, row in kwargs["driver_rows"].items()
            }

    runtime = _runtime()
    try:
        plan = _plan()
        plan["ontology"]["classes"] = [
            {
                "class_name": "Customer",
                "identity_rule": {
                    "primary_source_table": "customers",
                    "id_expression": "{namespace}_Customer:{customers.customer_id}",
                },
            },
            {
                "class_name": "Region",
                "identity_rule": {
                    "primary_source_table": "regions",
                    "id_expression": "{namespace}_Region:{regions.code}",
                },
            },
        ]
        plan["ontology"]["relationships"] = [{
            "relationship_key": "customer_in_region",
            "edge_name": "sales_customer_in_region",
            "from_class": "Customer",
            "to_class": "Region",
            "materialization_status": "validated", "evidence_refs": controlled_edge_evidence("customer_in_region"),
            "relationship_rule": {
                # 桥接表 link：两张非驱动表之间的边 → 必须由数据面提供关系上下文
                "join_condition": (
                    "customers.region_id=link.customer_region_id "
                    "and link.region_code=regions.code"
                ),
                "from_id_expression": "{namespace}_Customer:{customers.customer_id}",
                "to_id_expression": "{namespace}_Region:{regions.code}",
                "materialization_driver": {"side": "from", "table": "customers"},
                "null_handling": "skip",
            },
        }]
        plan["sources"] = [
            {"scan_id": "customers-scan", "datasource_id": 7, "table_name": "customers", "storage": "external_source"},
            {"scan_id": "link-scan", "datasource_id": 7, "table_name": "link", "storage": "external_source"},
            {"scan_id": "regions-scan", "datasource_id": 7, "table_name": "regions", "storage": "external_source"},
        ]
        _refresh_plan_checksum(plan)

        sink = RecordingSink()
        result = asyncio.run(PipelineOrchestrator(
            repository=PipelineStageRepository(runtime.connection),
            source_reader_factory=lambda _scan: BridgeRelationSource(),
            source_batch_size=2,
            sink_batch_size=2,
        ).execute(
            plan=plan,
            run_id="run-bridge-relation-context",
            release_batch_id=102,
            sink=sink,
        ))

        assert result["relations_written"] == 2, (result, seen_driver_rows)
        assert result["failure_count"] == 0
        # 驱动行字段值确实随解析请求带给了读取器（平台侧据此在源库下钻）
        assert seen_driver_rows and seen_driver_rows[0] == {
            1: {"customer_id": "C-1", "name": "甲公司", "region_id": "L-1"},
            2: {"customer_id": "C-2", "name": "乙公司", "region_id": "L-2"},
        }

        def _to_id(record):
            if isinstance(record, dict):
                return str(record.get("to_id") or "")
            return str(getattr(record, "to_id", ""))

        to_ids = sorted(_to_id(record) for batch in sink.relation_batches for record in batch)
        assert to_ids == ["sales_Region:R-1", "sales_Region:R-2"]
    finally:
        runtime.drop_schema()
        runtime.close()


def test_relation_result_budget_only_observes_without_cumulative_limit():
    from types import SimpleNamespace
    from app.pipeline.orchestrator import _RunResourceBudget

    def output(count):
        return SimpleNamespace(relations=[SimpleNamespace() for _ in range(count)], objects=[], relation_quality=[], failures=[])

    budget = _RunResourceBudget()
    budget.reserve_outputs([output(2)])
    budget.reserve_outputs([output(3)])
    assert budget.relation_result_rows == 5


def test_target_row_failure_is_classified_and_carries_table_row_field():
    from app.pipeline.orchestrator import PipelineOrchestrator

    orchestrator = PipelineOrchestrator(repository=object(), source_reader_factory=lambda _scan: None)
    error = RuntimeError("value too long for type character varying(1)")
    assert orchestrator._is_target_row_error(error) is True
    assert orchestrator._is_target_row_error(RuntimeError("connection refused")) is False

    failure = orchestrator._target_failure(
        {
            "class_name": "Customer",
            "table_name": "customer",
            "first_row_index": 7,
            "datasource_id": 9,
            "object_id": "sales_Customer:7",
        },
        record_kind="object",
        target_key="postgresql:1",
        exc=error,
    )
    assert failure.code == "target_write_error"
    assert failure.table_name == "customer"
    assert failure.row_index == 7
    assert failure.datasource_id == 9

@pytest.mark.parametrize("stream", [True, False])
def test_27_tables_publish_sequentially_with_live_acknowledged_counts(stream):
    from app.pipeline.orchestrator import PipelineOrchestrator
    from app.pipeline.staging import PipelineStageRepository
    import json
    from psycopg import sql

    plan = _plan()
    names = [f"Class{i:02d}" for i in range(27)]
    classes, rules, sources = [], [], []
    for name in names:
        table = name.lower()
        def adapt(template):
            return json.loads(json.dumps(template).replace('customers', table).replace('Customer', name).replace('map-customer-name', f'map-{table}'))
        classes.append(adapt(plan['ontology']['classes'][0]))
        sources.append(adapt(plan['sources'][0]))
        rules.append(adapt(plan['mapping']['rules'][0]))
    plan['ontology']['classes'], plan['sources'], plan['mapping']['rules'] = classes, sources, rules
    runtime = _runtime()
    stages, writes, reads = [], [], []
    in_write = False

    class Reader:
        def iter_rows(self, **kwargs):
            reads.append(kwargs['table_name'])
            for i in range(1, 4):
                yield {'row_index': i, 'data': {'customer_id': str(i), 'name': str(i)}}

    class Sink(RecordingSink):
        async def open(self, context):
            with runtime.connection() as conn:
                for name in names:
                    conn.execute(sql.SQL('create table {} (id text primary key)').format(sql.Identifier(name)).as_string())

        async def write_objects(self, records):
            nonlocal in_write
            assert not in_write
            in_write = True
            try:
                await asyncio.sleep(0)
                name, = {row['class_name'] for row in records}
                writes.append(name)
                with runtime.connection() as conn:
                    conn.executemany(sql.SQL('insert into {} values (?) on conflict do nothing').format(sql.Identifier(name)).as_string(), [(row['object_id'],) for row in records])
            finally:
                in_write = False

    try:
        asyncio.run(PipelineOrchestrator(repository=PipelineStageRepository(runtime.connection),
                    source_reader_factory=lambda _: Reader(), source_batch_size=2, sink_batch_size=2,
                    stream_objects=stream).execute(plan=_refresh_plan_checksum(plan), run_id='serial-27', release_batch_id=None,
                    sink=Sink(), stage_callback=stages.append))
        assert reads == [source['table_name'] for source in sources]
        assert list(dict.fromkeys(writes)) == names and writes == sorted(writes)
        snapshots = [stage['record_progress']['objects'] for stage in stages]
        assert any(rows[0]['status'] == 'writing' and all(row['status'] in ('queued', 'staged') for row in rows[1:]) for rows in snapshots)
        assert any(rows[0]['synced'] > 0 and rows[-1]['synced'] == 0 for rows in snapshots)
        assert any(rows[0]['remaining'] == 0 and rows[-1]['synced'] == 0 for rows in snapshots)
        assert all(sum(row['status'] == 'writing' for row in rows) <= 1 for rows in snapshots)
        with runtime.connection() as conn:
            for row in snapshots[-1]:
                actual = conn.execute(sql.SQL('select count(*) as n from {}').format(sql.Identifier(row['key'])).as_string()).fetchone()['n']
                assert (row['total'], row['processed'], row['synced'], row['remaining'], row['status']) == (actual, actual, 3, 0, 'completed')
    finally:
        runtime.drop_schema()
        runtime.close()

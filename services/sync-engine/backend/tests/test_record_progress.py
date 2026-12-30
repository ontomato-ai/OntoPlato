from collections import Counter

from app.pipeline.orchestrator import PipelineOrchestrator
from app.pipeline.record_progress import RecordProgress
from app.release_progress import build_stage_payload, project_release_progress, source_scan_progress


class _EstimatingRepository:
    def __init__(self, previous: dict[str, int] | None = None):
        self.previous = previous or {}

    def previous_scan_row_counts(self, *, project_id: int, scan_ids: list[str]):
        return {key: self.previous[key] for key in scan_ids if key in self.previous}


def _orchestrator(previous: dict[str, int] | None = None) -> PipelineOrchestrator:
    return PipelineOrchestrator(
        repository=_EstimatingRepository(previous),
        source_reader_factory=lambda plan: None,
    )


def test_unknown_row_count_uses_previous_run_rows_before_median():
    orchestrator = _orchestrator({"ds-a": 5_000})
    estimates = orchestrator._source_row_estimates(
        project_id=1,
        scans=[
            {"scan_id": "ds-a", "row_count": 0},
            {"scan_id": "ds-b", "row_count": 0},
            {"scan_id": "ds-c", "row_count": 100},
        ],
    )
    assert estimates == {"ds-a": 5_000, "ds-b": 100}


def test_unknown_row_count_without_history_or_known_tables_stays_unknown():
    orchestrator = _orchestrator()
    assert orchestrator._source_row_estimates(
        project_id=1, scans=[{"scan_id": "ds-a", "row_count": 0}],
    ) == {}


def test_known_row_counts_do_not_need_estimates():
    orchestrator = _orchestrator({"ds-a": 5_000})
    assert orchestrator._source_row_estimates(
        project_id=1, scans=[{"scan_id": "ds-a", "row_count": 10}],
    ) == {}


def test_source_scan_progress_keeps_moving_when_the_table_outgrows_the_plan_estimate():
    """源表比计划行数大时不能顶在 69 不动，也不能倒退。"""
    total = 80_000
    values = [source_scan_progress(rows, total, 0, 1) for rows in range(0, 1_000_001, 5_000)]
    assert values == sorted(values), "读阶段进度必须单调不减"
    assert max(values) < 69, "最后一张表读完之前不能顶到 69"
    # 读完计划估计行数时还没走完，留出继续推进的空间
    assert source_scan_progress(total, total, 0, 1) < 69


def test_source_scan_progress_completes_when_all_scans_finish():
    assert source_scan_progress(80_000, 80_000, 1, 1) == 70
    assert source_scan_progress(0, 0, 0, 0) == 10


def test_publication_record_progress_separates_staging_and_target_acknowledgements():
    progress = RecordProgress(
        [{"class_type": "object", "class_name": "Order", "class_label": "订单"},
         {"class_type": "relation", "class_name": "has_item", "relationship_label": "包含明细"}],
        resumed=False, streaming_objects=False, durable=True,
    )
    assert progress.snapshot()["objects"] == [
        {"status": "queued", "key": "Order", "label": "订单", "processed": 0, "total": None,
         "synced": 0, "released": 0, "failed": 0, "remaining": None},
    ]
    progress.add_staged({"object": {"Order": 12}, "relation": {"has_item": 1}})
    assert progress.snapshot()["objects"][0]["synced"] == 0
    progress.seal([{"class_type": "object", "class_name": "Order", "total_rows": 10}])
    progress.add_receipt("object", [{"class_name": "Order"}] * 3, Counter({"Order": 1}))
    current = progress.snapshot()
    assert current["objects"] == [
        # 封账后的持久化总数是权威：暂存阶段累加的 12 包含随后被质量过滤掉
        # 的身份，不能出现「已处理 12 / 总数 10」。
        {"status": "queued", "key": "Order", "label": "订单", "processed": 10, "total": 10,
         "synced": 2, "released": 0, "failed": 1, "remaining": 7},
    ]
    assert current["relations"][0]["total"] == 0
    # 关系层同样以封账总数为上限：暂存过 1 条但没有任何一条进入可写集合，
    # 显示「已处理 1 / 总数 0」同样是自相矛盾。
    assert current["relations"][0]["processed"] == 0


def test_streaming_run_reports_settled_synced_once_finished():
    progress = RecordProgress(
        [{"class_type": "object", "class_name": "Order"},
         {"class_type": "relation", "class_name": "has_item"}],
        resumed=False, streaming_objects=True, durable=True,
    )
    snapshot = progress.snapshot()
    assert snapshot["objects"][0]["synced"] == 0
    # 边读边写只影响对象；关系仍是"先暂存后写入"，运行期间确定性为 0。
    assert snapshot["relations"][0]["synced"] == 0

    progress.settle([
        {"class_type": "object", "class_name": "Order", "total_rows": 165},
        {"class_type": "relation", "class_name": "has_item", "total_rows": 240},
    ])
    settled = progress.snapshot()
    assert settled['objects'][0]['synced'] == 0
    assert settled['objects'][0]['remaining'] == 165
    assert settled['relations'][0]['synced'] == 0


def test_db_target_projection_preserves_record_snapshot_in_running_and_terminal_states():
    snapshot = {"objects": [{"key": "Order", "total": None}], "relations": []}
    stored = build_stage_payload(33, stage_key="source_prepare", source_progress={"record_progress": snapshot})
    for status in ("running", "failed", "completed"):
        result = project_release_progress(
            {"status": status, "target_summary": [{"target_type": "postgresql"}]},
            [{"status": status, "progress_percent": 33, "runtime_summary": {"progress_stage": stored}}],
            [],
        )
        assert result["progress_stage"]["record_progress"] == snapshot


def test_completed_batch_without_per_key_receipts_preserves_unknown_counts():
    """历史批次缺少目标回执时，保留未知的已同步数。"""
    snapshot = {
        "objects": [{"key": "Order", "total": 165, "processed": 165,
                     "synced": None, "failed": None, "remaining": None}],
        "relations": [{"key": "has_item", "total": None, "processed": 240,
                       "synced": None, "failed": None, "remaining": None}],
    }
    stored = build_stage_payload(
        98, stage_key="verify_complete", source_progress={"record_progress": snapshot},
    )
    result = project_release_progress(
        {"status": "completed", "target_summary": [{"target_type": "mysql"}]},
        [{"status": "completed", "progress_percent": 100, "runtime_summary": {"progress_stage": stored}}],
        [],
        class_progress=[
            {"class_type": "object", "class_name": "Order", "total_rows": 165, "failed_rows": 0},
            {"class_type": "relation", "class_name": "has_item", "total_rows": 240, "failed_rows": 2},
        ],
    )
    rows = result["progress_stage"]["record_progress"]
    assert rows["objects"][0]["synced"] is None
    assert rows["objects"][0]["remaining"] is None
    assert rows["relations"][0]["total"] is None
    assert rows["relations"][0]["synced"] is None
    assert rows["relations"][0]["remaining"] is None


def test_completed_batch_without_record_snapshot_is_rebuilt_from_class_progress():
    """历史批次只展示持久化的计数。"""
    result = project_release_progress(
        {"status": "completed", "target_summary": [{"target_type": "mysql"}]},
        [{"status": "completed", "progress_percent": 100, "runtime_summary": {}}],
        [],
        class_progress=[
            {"class_type": "object", "class_name": "audit_record",
             "class_label": "售后审核记录", "total_rows": 165, "processed_rows": 165, "failed_rows": 0},
            {"class_type": "relation", "class_name": "order_owner",
             "total_rows": 0, "processed_rows": 240, "failed_rows": 0},
        ],
    )
    rows = result["progress_stage"]["record_progress"]
    assert rows["objects"][0]["synced"] is None
    assert rows["objects"][0]["remaining"] is None
    assert rows["relations"][0]["total"] == 0
    assert rows["relations"][0]["synced"] is None


def test_running_batch_keeps_unknown_synced_until_finished():
    snapshot = {"objects": [{"key": "Order", "total": 165, "processed": 80,
                             "synced": None, "failed": None, "remaining": None}], "relations": []}
    stored = build_stage_payload(
        55, stage_key="source_prepare", source_progress={"record_progress": snapshot},
    )
    result = project_release_progress(
        {"status": "running", "target_summary": [{"target_type": "mysql"}]},
        [{"status": "running", "progress_percent": 55, "runtime_summary": {"progress_stage": stored}}],
        [],
        class_progress=[{"class_type": "object", "class_name": "Order", "total_rows": 165}],
    )
    assert result["progress_stage"]["record_progress"]["objects"][0]["synced"] is None


def test_resume_counts_new_confirmed_writes_and_labels_missing_earlier_receipts():
    progress = RecordProgress(
        [{"class_type": "object", "class_name": "Order"}],
        resumed=True, streaming_objects=False, durable=True,
    )
    row, = progress.snapshot()["objects"]
    assert row["processed"] is None and row["synced"] == 0 and row["remaining"] is None
    assert "续跑前" in row["receipt_note"]
    progress.add_receipt("object", [{"class_name": "Order"}] * 3, Counter({"Order": 1}))
    assert progress.snapshot()["objects"][0]["synced"] == 2


def test_stream_receipts_track_latest_outcome_for_each_identity():
    progress = RecordProgress([{"class_type": "object", "class_name": "O"}], resumed=False,
                              streaming_objects=True, durable=True)
    batch = [{"class_name": "O", "object_id": key} for key in "abc"]
    try:
        for failed in ({"a"}, {"a", "b"}, {"c"}, set()):
            progress.add_stream_receipt(batch, failed)
            row, = progress.snapshot()["objects"]
            assert (row["synced"], row["failed"]) == (3 - len(failed), len(failed))
    finally:
        progress.close()

from app.release_progress import (
    build_stage_list,
    build_stage_payload,
    project_release_progress,
    source_scan_progress,
    stage_for_progress,
    write_progress_from_records,
)


def test_write_progress_advances_with_sealed_totals_and_respects_phase_boundaries():
    records = {"objects": [{"total": 80, "remaining": 30}, {"total": 20, "remaining": 20}],
               "relations": [{"total": 2000000, "remaining": 1000000}]}
    assert write_progress_from_records("write_objects", records) == 81
    assert write_progress_from_records("write_relations", records) == 93
    records["relations"][0]["remaining"] = 0
    assert write_progress_from_records("write_relations", records) == 97
    records["objects"][0]["remaining"] = None
    assert write_progress_from_records("write_objects", records) is None
    assert write_progress_from_records("source_prepare", records) is None


def test_source_scan_progress_uses_completed_tables_when_total_is_unknown():
    assert source_scan_progress(4000, 0, 0, 3) == 10
    assert source_scan_progress(4000, 0, 1, 3) == 30
    assert source_scan_progress(4500, 0, 2, 3) == 50
    assert source_scan_progress(4500, 0, 2, 3, scan_processed=500, scan_total=1000) == 60
    assert source_scan_progress(4000, 20000, 2, 3) == 22
    assert source_scan_progress(4500, 0, 3, 3) == 70
    assert source_scan_progress(4500, 4000, 2, 3) == 59


def test_stage_for_progress_exposes_source_preparation_at_mid_staging_progress():
    stage = stage_for_progress(38)

    assert stage["key"] == "source_prepare"
    assert stage["label"] == "准备源数据"
    assert "清理" in stage["detail"]


def test_stage_payload_and_list_keep_stage_progress_separate_from_overall_progress():
    payload = build_stage_payload(38, status="running")
    stages = build_stage_list(38, status="running")

    assert payload["stage_index"] == 1
    assert payload["stage_total"] == 6
    assert payload["stage_progress_percent"] == 54
    assert [item["status"] for item in stages] == [
        "running",
        "pending",
        "pending",
        "pending",
        "pending",
        "pending",
    ]


def test_project_release_progress_projects_runtime_stage_and_recent_activity():
    stage = build_stage_payload(38, status="running", updated_at="2026-08-20T10:00:00+00:00")
    projected = project_release_progress(
        {"status": "running", "progress_percent": 38},
        [
            {
                "id": 72,
                "status": "running",
                "progress_percent": 33,
                "runtime_summary": {"progress_stage": stage},
            }
        ],
        [
            {
                "id": 2,
                "level": "INFO",
                "message": "进入阶段：准备源数据",
                "payload": {"stage": stage},
                "created_at": "2026-08-20T10:00:00+00:00",
            }
        ],
    )

    assert projected["current_stage_key"] == "source_prepare"
    assert projected["current_stage_label"] == "准备源数据"
    assert projected["current_stage_detail"]
    assert projected["stage_progress_percent"] == 54
    assert projected["recent_activity"][0]["message"] == "进入阶段：准备源数据"


def test_project_release_progress_keeps_source_materialization_counts_before_class_progress_exists():
    stage = build_stage_payload(38, status="running")
    stage["source_progress"] = {
        "processed_rows": 380,
        "total_rows": 1000,
        "source_table": "customer",
    }
    projected = project_release_progress(
        {"status": "running", "progress_percent": 38},
        [{"status": "running", "progress_percent": 38, "runtime_summary": {"progress_stage": stage}}],
        [],
    )

    assert projected["progress_stage"]["source_progress"]["processed_rows"] == 380
    assert projected["progress_stage"]["source_progress"]["total_rows"] == 1000
    assert projected["stage_progress_percent"] == 38
    assert projected["progress_stages"][0]["progress_percent"] == 38


def test_project_release_progress_uses_batch_progress_when_task_summary_is_missing():
    projected = project_release_progress(
        {"status": "running", "progress_percent": 61},
        [],
        [],
    )

    assert projected["current_stage_key"] == "source_prepare"
    assert projected["current_stage_label"] == "准备源数据"
    assert projected["progress_stage"]["target_progress_percent"] == 61
    assert projected["stage_progress_percent"] == 87


def test_project_release_progress_ignores_malformed_source_counts():
    projected = project_release_progress(
        {"status": "running", "progress_percent": 61},
        [{
            "status": "running",
            "progress_percent": 61,
            "runtime_summary": {
                "progress_stage": {
                    "key": "source_prepare",
                    "label": "准备源数据",
                    "detail": "正在处理源数据",
                    "target_progress_percent": 61,
                    "stage_progress_percent": 87,
                    "source_progress": {
                        "processed_rows": "not-a-number",
                        "total_rows": "1000",
                    },
                },
            },
        }],
        [],
    )

    assert projected["current_stage_key"] == "source_prepare"
    assert projected["progress_stage"]["source_progress"] == {
        "processed_rows": 0,
        "total_rows": 1000,
    }


def test_stage_list_preserves_pending_and_queued_statuses():
    assert build_stage_list(0, status="pending")[0]["status"] == "pending"
    assert build_stage_list(0, status="queued")[0]["status"] == "queued"


def test_terminal_projection_preserves_last_failed_stage_progress():
    stage = build_stage_payload(61, status="running")
    projected = project_release_progress(
        {"status": "failed", "progress_percent": 100},
        [{
            "status": "failed",
            "progress_percent": 100,
            "runtime_summary": {"progress_stage": stage},
        }],
        [],
    )

    assert projected["current_stage_key"] == "source_prepare"
    assert projected["progress_stage"]["target_progress_percent"] == 61
    assert projected["stage_progress_percent"] == 87
    assert projected["progress_stages"][0]["status"] == "failed"
    # 失败批次不能把整体进度显示成 100%；否则页面会出现「失败 + 100%」的矛盾。
    assert projected["progress_percent"] == 61


def _db_batch(**overrides):
    batch = {
        "status": "running",
        "progress_percent": 70,
        "target_summary": [{"target_type": "dm", "config": {"category": "database"}}],
    }
    batch.update(overrides)
    return batch


def test_database_target_has_no_relation_stages_and_remapped_progress():
    stage = build_stage_payload(70, status="running")
    projected = project_release_progress(
        _db_batch(),
        [{"status": "running", "progress_percent": 70, "runtime_summary": {"progress_stage": stage}}],
        [],
    )

    keys = [item["key"] for item in projected["progress_stages"]]
    labels = [item["label"] for item in projected["progress_stages"]]
    assert keys == ["source_write", "verify_complete"]
    assert "关系" not in "".join(label for label in labels if "外键" not in label)
    # 70% 的 pipeline 进度映射到「读取并写入」阶段，不再停在 M3 的 70/72 刻度。
    assert projected["progress_percent"] == round(70 * 95 / 98)
    assert projected["current_stage_key"] == "source_write"
    assert projected["stage_total"] == 2


def test_database_target_completed_shows_two_completed_stages():
    projected = project_release_progress(_db_batch(status="completed", progress_percent=100), [], [])

    assert projected["progress_percent"] == 100
    assert [item["status"] for item in projected["progress_stages"]] == ["completed", "completed"]
    assert projected["current_stage_label"] == "已完成"


def test_object_only_strategy_hides_relation_stage_even_for_m3():
    batch = {
        "status": "running",
        "progress_percent": 50,
        "batch_kind": "object_data_release",
        "target_summary": [{"target_type": "m3", "config": {"category": "application"}}],
    }
    projected = project_release_progress(batch, [], [])

    assert [item["key"] for item in projected["progress_stages"]] == [
        "source_write_objects",
        "verify_complete",
    ]


def test_relation_only_strategy_shows_only_relation_and_verify():
    batch = {
        "status": "running",
        "progress_percent": 50,
        "batch_kind": "relation_data_release",
        "target_summary": [{"target_type": "dm", "config": {"category": "database"}}],
    }
    projected = project_release_progress(batch, [], [])

    assert [item["key"] for item in projected["progress_stages"]] == [
        "write_relations",
        "verify_complete",
    ]
    assert projected["progress_stages"][0]["label"] == "写入关系外键"


def test_structure_and_delete_strategies_have_their_own_stages():
    structure = project_release_progress(
        {
            "status": "running",
            "progress_percent": 50,
            "batch_kind": "structure_release",
            "target_summary": [{"target_type": "mysql", "config": {"category": "database"}}],
        },
        [],
        [],
    )
    delete = project_release_progress(
        {
            "status": "running",
            "progress_percent": 50,
            "batch_kind": "data_delete_batch",
            "target_summary": [{"target_type": "postgresql", "config": {"category": "database"}}],
        },
        [],
        [],
    )

    assert [item["key"] for item in structure["progress_stages"]] == [
        "apply_structure",
        "verify_complete",
    ]
    assert [item["key"] for item in delete["progress_stages"]] == [
        "delete_data",
        "verify_complete",
    ]


def test_failed_target_connect_progress_advances_to_stage_start():
    stage = build_stage_payload(10, status="running", stage_key="target_connect")
    projected = project_release_progress(
        {"status": "failed", "progress_percent": 100},
        [{"status": "failed", "progress_percent": 100, "runtime_summary": {"progress_stage": stage}}],
        [],
    )

    # 前两阶段已完成，整体进度至少到第 3 阶段起点(72%)，不能显示 15% 或 100%。
    assert projected["current_stage_key"] == "target_connect"
    assert projected["progress_percent"] == 72
    assert projected["stage_progress_percent"] == 0


def test_relation_activity_and_independent_source_count_survive_projection():
    activity_at = "2026-12-03T16:43:00+00:00"
    facts = {
        "source_rows_read": 1_000,
        "processed_rows": 0,
        "source_processed_rows": 1_000,
        "source_total_rows": 50_000,
        "source_total_estimated": True,
        "relation_substage": "resolve_contexts",
        "activity_at": activity_at,
    }
    for target_type, current_key in [("m3", "source_prepare"), ("postgresql", "source_write")]:
        stage = build_stage_payload(15, stage_key="source_prepare", source_progress=facts)
        for status in ("running", "failed", "completed"):
            progress = project_release_progress(
                {"status": status, "target_type": target_type},
                [{"status": status, "runtime_summary": {"progress_stage": stage}}],
                [],
            )
            projected = progress["progress_stage"]
            assert all(projected[key] == value for key, value in facts.items())
            assert projected["relation_substage_label"] == "解析源数据关联"
            assert projected["source_progress"]["source_rows_read"] == 1_000
            if status == "running":
                assert projected["key"] == current_key


def test_relation_activity_logs_are_rate_limited(monkeypatch):
    from app import publication_activity

    clock = iter([100.0, 103.0, 120.0, 121.0])
    monkeypatch.setattr(publication_activity.time, "monotonic", lambda: next(clock))
    log = publication_activity.PublicationActivity({})
    stage = {"key": "source_prepare", "detail": "正在解析关系", "relation_substage": "resolve_contexts"}
    assert len(list(log.events(stage))) == 1
    assert list(log.events(stage)) == []
    assert len(list(log.events(stage))) == 1
    assert len(list(log.events({**stage, "key": "relation_prepare", "relation_substage": "quality_check"}))) == 1

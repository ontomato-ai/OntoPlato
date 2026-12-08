from app.main import (
    _error_text,
    aggregate_release_class_progress,
    build_sync_execution_summary_artifact,
    summarize_write_records,
)


def test_error_text_does_not_persist_empty_sync_failures():
    assert _error_text(RuntimeError()) == "RuntimeError: 未提供错误详情"
    assert _error_text(RuntimeError("M3 请求超时")) == "M3 请求超时"


def test_release_summary_reads_unified_pipeline_write_counts():
    summary = summarize_write_records(
        [
            {
                "runtime_summary": {
                    "records": {
                        "objects_written": 1464,
                        "relations_written": 1560,
                    }
                }
            }
        ],
        [],
    )

    assert summary["object_write_total"] == 1464
    assert summary["relation_write_total"] == 1560
    assert summary["total_written"] == 3024


def test_failed_release_compact_counts_preserve_commits_without_counting_result_twice():
    from app.main import compact_release_execution_summary

    records = {"objects_written": 12000, "relations_written": 0, "failure_count": 0,
               "partial_commit": True, "write_outcome": "commit_unknown", "counts_scope": "acknowledged_lower_bound",
               "failure": {"exception_type": "ValueError", "partial_commit": True, "write_outcome": "commit_unknown"}}
    compact = compact_release_execution_summary({"records": records})
    assert compact["partial_commit"] is True
    assert compact["failure"]["exception_type"] == "ValueError"
    for runtime in ({"records": records}, compact):
        summary = summarize_write_records([{"runtime_summary": runtime}], [{"summary": {"records": records}}])
        assert summary["object_write_total"] == 12000
        assert summary["total_written"] == 12000
        assert summary["partial_commit"] is True
        assert summary["write_outcome"] == "commit_unknown"
        assert summary["counts_scope"] == "acknowledged_lower_bound"


def test_onn_terminal_value_error_retains_acknowledged_counts_and_partial_commit(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from app import main

    records = {"objects_written": 12000, "relations_written": 0, "failure_count": 0,
               "partial_commit": True, "write_outcome": "partially_committed", "write_accounting_complete": True,
               "failure": {"exception_type": "ValueError", "partial_commit": True, "write_outcome": "partially_committed"}}
    class DB:
        def execute(self, query, _params):
            if "from release_batches" in query:
                return SimpleNamespace(fetchone=lambda: {"id": 9653, "status": "failed", "progress_percent": 73,
                    "error_message": "ValueError: string data too large"})
            if "from release_tasks" in query:
                return SimpleNamespace(fetchall=lambda: [{"id": 9654, "status": "failed", "progress_percent": 100,
                    "runtime_summary": {"records": records}}])
            return SimpleNamespace(fetchall=lambda: [])

    @contextmanager
    def connection():
        yield DB()

    monkeypatch.setattr(main, "db_conn", connection)
    summary = main.release_batch_progress_summary_for_onn(9653)
    assert summary["object_written"] == summary["written"] == 12000
    assert summary["record_counts"] == {"objects_written": 12000, "relations_written": 0, "failure_count": 0,
                                        "failed_row_count": 0, "schema_operation_error_count": 0}
    assert summary["failed_records"] == 0  # Driver failure is not 40 fabricated bad rows.
    assert summary["partial_commit"] is True
    assert summary["write_outcome"] == "partially_committed"
    assert summary["failure"]["exception_type"] == "ValueError"
    records["write_outcome"] = "commit_unknown"
    records["failure"]["write_outcome"] = "commit_unknown"
    summary = main.release_batch_progress_summary_for_onn(9653)
    assert summary["object_written"] == 12000
    assert summary["counts_scope"] == "acknowledged_lower_bound"


def test_historical_release_summary_exposes_truthful_aggregate_progress_and_artifact():
    write_summary = summarize_write_records(
        [
            {
                "runtime_summary": {
                    "records": {
                        "objects_written": 5031,
                        "relations_written": 4132,
                    }
                }
            }
        ],
        [],
    )

    progress = aggregate_release_class_progress(
        batch_id=199,
        batch_status="completed",
        write_summary=write_summary,
        task_id=234,
    )
    assert [(item["class_type"], item["processed_rows"], item["status"]) for item in progress] == [
        ("object", 5031, "completed"),
        ("relation", 4132, "completed"),
    ]
    assert all(item["aggregate"] is True for item in progress)

    artifact = build_sync_execution_summary_artifact(
        batch_id=199,
        batch_status="completed",
        target_summary=[{"target_type": "m3", "target_key": "onn"}],
        tasks=[
            {
                "id": 234,
                "task_type": "m3_sync",
                "status": "completed",
                "progress_percent": 100,
                "runtime_summary": {
                    "records": {
                        "objects_written": 5031,
                        "relations_written": 4132,
                        "relationship_quality": [
                            {
                                "relationship_key": "order_belongs_customer",
                                "driver_row_count": 240,
                                "blank_join_count": 12,
                                "unmatched_join_count": 0,
                                "endpoint_id_failure_count": 0,
                                "materialized_relation_count": 228,
                                "required": True,
                            }
                        ],
                        "relationship_quality_skipped_row_count": 12,
                    }
                },
            }
        ],
        results=[],
        write_summary=write_summary,
    )
    assert artifact["artifact_type"] == "sync_execution_summary"
    assert artifact["content"]["objects_written"] == 5031
    assert artifact["content"]["relationship_quality"][0]["relationship_key"] == "order_belongs_customer"
    assert artifact["content"]["relationship_quality_skipped_row_count"] == 12
    assert artifact["artifact_metadata"]["virtual"] is True


def test_target_log_explains_zero_and_keeps_other_class_receipts(monkeypatch):
    from app import main

    events = []
    monkeypatch.setattr(main, "append_log", lambda conn, batch, level, message, data: events.append((level, message, data)))
    def row(key, total, synced, failed=0):
        return dict(key=key, label=key, total=total, processed=total, synced=synced, failed=failed)

    result = {
        "quality_filter": {"excluded_by_entity": {"Lookup": 9786}},
        "record_receipts": {"objects": [row("Lookup", 0, None), row("Empty", 0, 0), row("Order", 1, 0, 1), row("Other", 5, 5)]},
        "failures": [{"code": "target_write_error", "message": "column amount out of range", "details": {"record_kind": "object", "class_name": "Order"}}],
    }
    main.append_target_accounting(None, 9, {"id": 27}, result)
    assert "目标已同步 0" in events[0][1] and "身份冲突跳过 9786" in events[0][1]
    assert "没有待写数据" in events[1][1]
    assert events[2][0] == "WARN" and "column amount out of range" in events[2][1]
    assert events[3][2]["synced"] == 5 and not events[3][2]["reason"]
    assert result["record_receipts"]["objects"][2]["receipt_note"] == events[2][2]["reason"]


def test_target_failure_before_class_receipt_logs_driver_reason_and_commit_scope(monkeypatch):
    from app import main

    events = []
    monkeypatch.setattr(main, "append_log", lambda conn, batch, level, message, data: events.append((level, message, data)))
    main.append_target_accounting(None, 9, {"id": 27}, {"write_outcome": "commit_unknown"}, error_message="提交响应超时")
    level, message, data = events[0]
    assert level == "ERROR" and (data["objects_written"], data["relations_written"]) == (0, 0)
    assert "提交响应超时" in message and "提交结果待核对" in message


def test_old_class_log_displays_zero_confirmed_without_changing_original_record():
    from app.main import public_release_log

    old = {"message": "目标 27 / 运行 9 / 对象 A (A)：待写总数 未知，已处理 2，目标已同步 未知，写入失败 未知",
           "payload": {"event": "target_class_accounting", "synced": None}}
    display = public_release_log(old)
    assert "目标已同步 0" in display["message"] and "待写总数 未知" in display["message"]
    assert "历史记录" in display["message"] and display["payload"]["synced"] == 0
    assert old["payload"]["synced"] is None

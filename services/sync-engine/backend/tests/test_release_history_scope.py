"""Real SQL regression for standard wizard histories disappearing from both lists."""
import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.database import PostgresRuntime


def test_selected_and_single_step_batches_remain_visible_while_one_click_is_counted_once(monkeypatch):
    url = os.environ.get("TEST_DATA_SYNC_DATABASE_URL")
    if not url:
        pytest.skip("requires isolated PostgreSQL test database")
    from app import main

    runtime = PostgresRuntime(url, schema="history_scope_" + uuid4().hex[:12])
    try:
        runtime.initialize()
        monkeypatch.setattr(main, "db_conn", runtime.connection)
        clock = datetime(2026, 11, 11, 9, 0, tzinfo=timezone.utc)
        with runtime.connection() as connection:
            for index, (mode, project) in enumerate((("selected", 865), ("single_step", 865), ("one_click", 865), ("selected", 866), ("one_click", 865), ("one_click", 865)), start=1):
                started = clock  # All batches overlap: time cannot establish ownership.
                completed = started + timedelta(minutes=5)
                connection.execute("""insert into onn_sync_runs
                    (id,project_id,run_code,run_mode,status,progress_percent,selected_steps,summary,created_at,updated_at,started_at,completed_at)
                    values (?,?,?,?,'failed',100,'["data"]','{}',?,?,?,?)""",
                    (index, project, f"ONN-{index}", mode, started, completed, started, completed))
                connection.execute("""insert into release_batches
                    (id,project_id,batch_code,name,source_type,scope_type,scope_config,target_summary,status,progress_percent,created_at,updated_at)
                    values (?,?,?,'一键数据同步','data_sync','full','{}','[]','failed',73,?,?)""",
                    (index, project, f"SYNC-{index}", started + timedelta(seconds=1), completed))
            connection.execute("""insert into onn_sync_run_steps
                (run_id,project_id,step_key,label,status,progress_percent,step_index,summary,result_payload,created_at,updated_at)
                values (3,865,'data','数据','failed',100,1,'{}','{"batch_id":3}',?,?)""", (clock, clock))
            # A wrong-project step must never hide another project's real batch.
            connection.execute("""insert into onn_sync_run_steps
                (run_id,project_id,step_key,label,status,progress_percent,step_index,summary,result_payload,created_at,updated_at)
                values (5,865,'data','数据','failed',100,1,'{"batch_id":4}','{}',?,?)""", (clock, clock))
            connection.execute("""insert into onn_sync_run_steps
                (run_id,project_id,step_key,label,status,progress_percent,step_index,summary,result_payload,created_at,updated_at)
                values (6,865,'data','数据','failed',100,1,'{"batch_id":6}','{}',?,?)""", (clock, clock))
        result = asyncio.run(main.summarize_release_batches(865, limit=20)).data
        assert {row["id"] for row in result["items"]} == {1, 2, 5}
        assert result["total"] == result["failed_count"] == 3
        assert {row["id"] for row in result["onn_items"]} == {3, 5, 6}
        assert result["onn_failed_count"] == 3
        other = asyncio.run(main.summarize_release_batches(866, limit=20)).data
        assert [row["id"] for row in other["items"]] == [4]
    finally:
        runtime.drop_schema()
        runtime.close()


def test_active_list_reports_batch_progress_and_latest_target_counts_before_writes(monkeypatch):
    url = os.environ.get("TEST_DATA_SYNC_DATABASE_URL")
    if not url:
        pytest.skip("requires isolated PostgreSQL test database")
    from app import main

    runtime = PostgresRuntime(url, schema="live_progress_" + uuid4().hex[:12])
    try:
        runtime.initialize()
        monkeypatch.setattr(main, "db_conn", runtime.connection)
        now = datetime.now(timezone.utc).isoformat()
        stage = {"key": "source_prepare", "label": "准备源数据", "relation_substage_label": "解析源数据关联",
                 "api_page": 4, "api_rows_received": 4000, "api_source_total": 239985,
                 "extraction_progress": {"status": "running", "processed_rows": 10, "total_rows_known": False, "cache_hits": 4},
                 "record_progress": {"objects": [{"processed": 10, "synced": 0}],
                                     "relations": [{"processed": 300000, "synced": None}]}}
        with runtime.connection() as conn:
            conn.execute("""insert into release_batches
                        (id,project_id,batch_code,name,source_type,scope_type,status,progress_percent,created_at,updated_at)
                        values(1,127,'SYNC-LIVE','test','manual','full','running',53,?,?)""", (now, now))
            conn.execute("""insert into release_tasks
                        (batch_id,task_code,task_type,status,progress_percent,runtime_summary,created_at,updated_at)
                        values(1,'T1','m3','running',75,?,?,?)""", (json.dumps({"progress_stage": stage}), now, now))
        item, = asyncio.run(main.summarize_release_batches(127, include_source_tables=False)).data["items"]
        assert item["batch_progress_percent"] == 53 and item["current_stage_label"] == "解析源数据关联"
        assert item["extraction_progress"] == stage["extraction_progress"]
        assert (item["api_page"], item["api_rows_received"], item["api_source_total"]) == (4, 4000, 239985)
        assert (item["staged_objects"], item["staged_relations"], item["written_objects"]) == (10, 300000, 0)
        assert "written_relations" not in item and "record_progress" not in item
        assert not asyncio.run(main.summarize_release_batches(128, include_source_tables=False)).data["items"]
        legacy = {"records": {"llm_structuring": {"processed_rows": 10, "cache_hits": 4, "model_audit": ["private"]}}}
        with runtime.connection() as conn:
            conn.execute("update release_batches set status='completed' where id=1")
            conn.execute("update release_tasks set status='completed', runtime_summary=? where batch_id=1",
                         (json.dumps(legacy),))
        history, = asyncio.run(main.summarize_release_batches(127, include_source_tables=False)).data["items"]
        assert history["extraction_progress"] == {"processed_rows": 10, "cache_hits": 4}
    finally:
        runtime.drop_schema()
        runtime.close()

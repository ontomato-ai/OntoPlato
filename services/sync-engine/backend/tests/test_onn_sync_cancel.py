"""ONN 一键同步取消端点的契约测试。"""
from __future__ import annotations

import importlib
import json

import pytest

from postgres_test_support import drop_main_database, reset_main_database

main = importlib.import_module("app.main")


@pytest.fixture(autouse=True)
def clean_db():
    reset_main_database(main, "data_sync_test_onn_cancel")
    yield
    drop_main_database(main)


async def _cancel(run_id: int):
    return await main.cancel_onn_sync_run(9003, run_id)


def _insert_onn_run(steps: list[str], status: str = "pending", step_summaries: dict[str, dict] | None = None) -> int:
    timestamp = main.now_iso()
    run_code = f"ONN-TEST-CANCEL-{main.uuid4().hex[:8]}"
    with main.db_conn() as conn:
        cursor = conn.execute(
            """
            insert into onn_sync_runs
            (project_id,run_code,run_mode,status,progress_percent,selected_steps,
             namespace_id,target_id,summary,created_at,started_at,updated_at)
            values (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                9003,
                run_code,
                "one_click",
                status,
                0 if status in {"pending", "running"} else 100,
                json.dumps(steps, ensure_ascii=False),
                3,
                8,
                json.dumps({}, ensure_ascii=False),
                timestamp,
                timestamp,
                timestamp,
            ),
        )
        run_id = int(cursor.lastrowid)
        for index, step_key in enumerate(steps, start=1):
            definition = main.ONN_SYNC_STEP_BY_KEY[step_key]
            conn.execute(
                """
                insert into onn_sync_run_steps
                (run_id,project_id,step_key,label,status,progress_percent,step_index,
                 summary,result_payload,created_at,updated_at)
                values (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    run_id,
                    9003,
                    step_key,
                    definition["label"],
                    "pending",
                    0,
                    index,
                    json.dumps((step_summaries or {}).get(step_key, {}), ensure_ascii=False),
                    json.dumps({}, ensure_ascii=False),
                    timestamp,
                    timestamp,
                ),
            )
    return run_id


def _insert_release_batch(project_id: int, status: str = "running") -> int:
    timestamp = main.now_iso()
    with main.db_conn() as conn:
        cursor = conn.execute(
            """
            insert into release_batches
            (project_id,batch_code,name,source_type,scope_type,status,progress_percent,
             created_at,updated_at)
            values (?,?,?,?,?,?,?,?,?)
            """,
            (
                project_id,
                f"CANCEL-BATCH-{status}",
                "取消测试批次",
                "data_sync",
                "full",
                status,
                50,
                timestamp,
                timestamp,
            ),
        )
        batch_id = int(cursor.lastrowid)
        conn.execute(
            """
            insert into release_tasks
            (batch_id,task_code,task_type,status,created_at,updated_at)
            values (?,?,?,?,?,?)
            """,
            (batch_id, f"CANCEL-TASK-{batch_id}", "data", "running", timestamp, timestamp),
        )
    return batch_id


@pytest.mark.asyncio
async def test_cancel_pending_run_marks_run_and_steps_cancelled():
    run_id = _insert_onn_run(["ontology", "data", "jsonrule"])

    await _cancel(run_id)

    with main.db_conn() as conn:
        run = main.row_to_dict(conn.execute("select * from onn_sync_runs where id=?", (run_id,)).fetchone())
        steps = [main.row_to_dict(row) for row in conn.execute(
            "select * from onn_sync_run_steps where run_id=? order by step_index asc", (run_id,)
        ).fetchall()]
    assert run["status"] == "cancelled"
    assert all(step["status"] == "cancelled" for step in steps)
    assert len(steps) == 3


@pytest.mark.asyncio
async def test_cancel_running_run_cancels_related_release_batch():
    batch_id = _insert_release_batch(9003, status="running")
    run_id = _insert_onn_run(
        ["data"],
        status="running",
        step_summaries={"data": {"batch_id": batch_id, "batch_status": "running"}},
    )

    await _cancel(run_id)

    with main.db_conn() as conn:
        batch = main.row_to_dict(conn.execute("select * from release_batches where id=?", (batch_id,)).fetchone())
        tasks = [main.row_to_dict(row) for row in conn.execute(
            "select * from release_tasks where batch_id=?", (batch_id,)
        ).fetchall()]
    assert batch["status"] == "cancelled"
    assert all(task["status"] == "cancelled" for task in tasks)


@pytest.mark.asyncio
async def test_cancel_completed_run_rejects():
    run_id = _insert_onn_run(["data"], status="completed")

    with pytest.raises(Exception) as exc_info:
        await _cancel(run_id)
    assert exc_info.value.status_code == 409


@pytest.mark.asyncio
async def test_cancel_cancelled_run_is_idempotent():
    run_id = _insert_onn_run(["data"], status="cancelled")

    response = await _cancel(run_id)
    assert response.message == "ONN 一键同步已取消"


def test_onn_sync_run_is_cancelled_detects_status():
    run_id = _insert_onn_run(["data"], status="cancelled")
    assert main.onn_sync_run_is_cancelled(run_id) is True

    pending_id = _insert_onn_run(["data"], status="pending")
    assert main.onn_sync_run_is_cancelled(pending_id) is False


def test_refresh_onn_sync_run_status_preserves_cancelled():
    run_id = _insert_onn_run(["data"], status="cancelled")
    # 模拟后台任务仍在推进步骤进度：把 step 标回 running，
    # 刷新 run 状态时不得把已取消的 run 覆盖回 running。
    with main.db_conn() as conn:
        conn.execute("update onn_sync_run_steps set status='running' where run_id=?", (run_id,))

    refreshed = main.refresh_onn_sync_run_status(run_id)
    assert refreshed["status"] == "cancelled"

@pytest.mark.asyncio
async def test_cancel_keeps_finished_steps_and_partial_progress():
    run_id = _insert_onn_run(["ontology", "data"], status="running")
    with main.db_conn() as conn:
        conn.execute("update onn_sync_run_steps set status='completed', progress_percent=100 where run_id=? and step_key='ontology'", (run_id,))
        conn.execute("update onn_sync_run_steps set status='running', progress_percent=35 where run_id=? and step_key='data'", (run_id,))
    await _cancel(run_id)
    with main.db_conn() as conn:
        steps = conn.execute("select status,progress_percent from onn_sync_run_steps where run_id=? order by step_index", (run_id,)).fetchall()
    assert [(s["status"], s["progress_percent"]) for s in steps] == [("completed", 100), ("cancelled", 35)]

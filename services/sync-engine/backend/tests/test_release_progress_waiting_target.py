"""目标锁等待的持久化与读面投影契约。"""

import json

import pytest

from app.release_progress import build_stage_payload, project_release_progress


WAITING_FOR = {"batch_id": 123, "batch_code": "SYNC-20261113-0123", "target_id": 9}
DETAIL = "等待前序同步 SYNC-20261113-0123 完成，随后自动继续"


def waiting_stage(wait_seconds=61):
    snapshot = {
        "key": "waiting_target",
        "detail": DETAIL,
        "progress_percent": 0,
        "waiting_for": dict(WAITING_FOR),
        "wait_seconds": wait_seconds,
    }
    return build_stage_payload(
        0,
        status="running",
        stage_key=snapshot["key"],
        detail_override=snapshot["detail"],
        source_progress=snapshot,
    )


def test_waiting_callback_snapshot_keeps_stage_and_metadata_in_task_progress():
    stage = waiting_stage(3601)

    assert stage["key"] == "waiting_target"
    assert stage["label"] == "等待目标空闲"
    assert stage["detail"] == DETAIL
    assert stage["status"] == "running"
    assert stage["target_progress_percent"] == 0
    assert stage["stage_progress_percent"] == 0
    assert stage["waiting_for"] == WAITING_FOR
    assert stage["wait_seconds"] == 3601
    assert stage["source_progress"] == {"waiting_for": WAITING_FOR, "wait_seconds": 3601}


@pytest.mark.parametrize("target_type", ["m3", "mysql", "postgresql", "dm"])
@pytest.mark.parametrize("batch_kind", ["data_release_full", "object_data_release", "relation_data_release", "structure_release", "data_delete_batch"])
def test_waiting_target_survives_persisted_json_and_all_target_views(target_type, batch_kind):
    projected = project_release_progress(
        {"status": "running", "target_type": target_type, "batch_kind": batch_kind},
        [{
            "status": "running",
            "progress_percent": 0,
            "runtime_summary": json.dumps({"progress_stage": waiting_stage()}),
        }],
        [{"message": DETAIL}],
    )

    assert projected["current_stage_key"] == "waiting_target"
    assert projected["current_stage_label"] == "等待目标空闲"
    assert projected["current_stage_detail"] == DETAIL
    assert projected["progress_percent"] == 0
    assert projected["progress_stage"]["waiting_for"] == WAITING_FOR
    assert projected["progress_stage"]["wait_seconds"] == 61
    assert projected["progress_stages"][0]["key"] == "waiting_target"
    assert projected["progress_stages"][0]["status"] == "running"
    assert all(item["status"] == "pending" for item in projected["progress_stages"][1:])
    assert projected["recent_activity"] == [{"message": DETAIL}]


@pytest.mark.parametrize("status", ["cancelled", "failed"])
@pytest.mark.parametrize("target_type", ["m3", "postgresql"])
def test_terminal_waiting_keeps_wait_context_without_inventing_write_progress(status, target_type):
    projected = project_release_progress(
        {"status": status, "progress_percent": 100, "target_type": target_type},
        [{
            "status": status,
            "progress_percent": 100,
            "runtime_summary": {"progress_stage": waiting_stage()},
        }],
        [],
    )

    assert projected["current_stage_key"] == "waiting_target"
    assert projected["progress_percent"] == 0
    assert projected["stage_progress_percent"] == 0
    assert projected["progress_stage"]["status"] == status
    assert projected["progress_stage"]["waiting_for"] == WAITING_FOR
    assert projected["progress_stage"]["wait_seconds"] == 61
    assert projected["progress_stages"][0]["status"] == status
    assert all(item["status"] == "pending" for item in projected["progress_stages"][1:])


@pytest.mark.parametrize("target_type,expected_key", [("m3", "source_prepare"), ("postgresql", "source_write")])
def test_execution_resumes_normal_view_after_waiting(target_type, expected_key):
    stage = build_stage_payload(10, status="running", stage_key="source_prepare")
    projected = project_release_progress(
        {"status": "running", "target_type": target_type},
        [{"status": "running", "runtime_summary": {"progress_stage": stage}}],
        [],
    )

    assert projected["current_stage_key"] == expected_key
    assert all(item["key"] != "waiting_target" for item in projected["progress_stages"])
    assert "waiting_for" not in projected["progress_stage"]
    assert "wait_seconds" not in projected["progress_stage"]

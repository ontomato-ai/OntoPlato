"""AI Runtime 执行状态统一口径。"""

from __future__ import annotations

from typing import Optional


EXECUTION_STATUS_PLANNED = "planned"
EXECUTION_STATUS_WAITING_USER_INPUT = "waiting_user_input"
EXECUTION_STATUS_RUNNING = "running"
EXECUTION_STATUS_COMPLETED = "completed"
EXECUTION_STATUS_FAILED = "failed"

CANONICAL_EXECUTION_STATUSES = {
    EXECUTION_STATUS_PLANNED,
    EXECUTION_STATUS_WAITING_USER_INPUT,
    EXECUTION_STATUS_RUNNING,
    EXECUTION_STATUS_COMPLETED,
    EXECUTION_STATUS_FAILED,
}


def normalize_execution_status(status: Optional[str]) -> Optional[str]:
    """把散落在各模块中的运行态统一映射到有限枚举。"""
    if status is None:
        return None

    raw = str(status).strip().lower()
    if not raw:
        return None

    if raw in {"waiting_user_input", "interrupt", "interrupted", "waiting", "waiting_confirmation", "pending_confirmation"}:
        return EXECUTION_STATUS_WAITING_USER_INPUT
    if raw in {"running", "in_progress", "processing", "executing", "queued", "pending"}:
        return EXECUTION_STATUS_RUNNING
    if raw in {"completed", "complete", "success", "succeeded", "done", "merged", "ready", "confirmed"}:
        return EXECUTION_STATUS_COMPLETED
    if raw in {"failed", "error", "timed_out", "timeout", "cancelled", "canceled", "terminated"}:
        return EXECUTION_STATUS_FAILED
    if raw in {"planned", "draft"}:
        return EXECUTION_STATUS_PLANNED

    return raw if raw in CANONICAL_EXECUTION_STATUSES else EXECUTION_STATUS_RUNNING

"""Approval and release eligibility contract for source data change batches.

``SourceDataChangeBatch.status`` describes the source transaction lifecycle
(``committed``, ``release_queued`` ...).  It deliberately does not carry user
approval semantics.  This module owns the small, deterministic state machine
used by API and background writers so all producers enforce the same gate.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping


APPROVAL_PENDING = "pending"
APPROVAL_APPROVED = "approved"
APPROVAL_REJECTED = "rejected"
APPROVAL_STATES = frozenset({APPROVAL_PENDING, APPROVAL_APPROVED, APPROVAL_REJECTED})


class BatchApprovalError(RuntimeError):
    """A user approval action cannot be applied to the current batch state."""

    def __init__(self, message: str, *, code: str = "batch_approval_invalid") -> None:
        super().__init__(message)
        self.code = code


class BatchReleaseGateError(RuntimeError):
    """A data batch is not eligible to create an incremental release."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def normalize_batch_approval_status(value: Any) -> str:
    normalized = str(value or APPROVAL_PENDING).strip().lower()
    return normalized if normalized in APPROVAL_STATES else APPROVAL_PENDING


def batch_is_approved(batch: Any) -> bool:
    """Return true only for the explicit approval state.

    Legacy rows have a null approval column; those rows remain pending even
    when their source transaction status is ``committed``.
    """

    return normalize_batch_approval_status(getattr(batch, "approval_status", None)) == APPROVAL_APPROVED


def _now() -> datetime:
    # The ORM columns use PostgreSQL ``TIMESTAMP WITHOUT TIME ZONE``. Keep a
    # UTC instant but store it as a naive value at this persistence boundary;
    # mixing aware values with asyncpg's naive timestamp codec rejects the
    # entire approval transaction.
    return datetime.now(timezone.utc).replace(tzinfo=None)


def approve_data_change_batch(
    batch: Any,
    *,
    actor_id: int,
    reason: str | None = None,
    action: str = "approve",
) -> dict[str, Any]:
    """Approve a pending data batch, with idempotent replay semantics."""

    current = normalize_batch_approval_status(getattr(batch, "approval_status", None))
    if current == APPROVAL_REJECTED:
        raise BatchApprovalError("已拒绝的数据变更批次不能再次批准", code="batch_approval_rejected")
    if current == APPROVAL_APPROVED:
        return {
            "approval_status": APPROVAL_APPROVED,
            "approved_by": getattr(batch, "approved_by", None),
            "approved_at": getattr(batch, "approved_at", None),
            "approval_payload": dict(getattr(batch, "approval_payload", None) or {}),
            "idempotent": True,
        }

    approved_at = _now()
    payload = dict(getattr(batch, "approval_payload", None) or {})
    payload.update(
        {
            "action": str(action or "approve").strip().lower() or "approve",
            "approved_by": int(actor_id),
            "approved_at": approved_at.isoformat(),
        }
    )
    if reason:
        payload["reason"] = str(reason).strip()[:2000]
    batch.approval_status = APPROVAL_APPROVED
    batch.approved_by = int(actor_id)
    batch.approved_at = approved_at
    batch.approval_payload = payload
    return {
        "approval_status": APPROVAL_APPROVED,
        "approved_by": int(actor_id),
        "approved_at": approved_at,
        "approval_payload": payload,
        "idempotent": False,
    }


def reject_data_change_batch(
    batch: Any,
    *,
    actor_id: int,
    reason: str | None = None,
) -> dict[str, Any]:
    """Reject a pending data batch; repeating rejection is idempotent."""

    current = normalize_batch_approval_status(getattr(batch, "approval_status", None))
    if current == APPROVAL_APPROVED:
        raise BatchApprovalError("已批准的数据变更批次不能再次拒绝", code="batch_approval_approved")
    if current == APPROVAL_REJECTED:
        return {
            "approval_status": APPROVAL_REJECTED,
            "approval_payload": dict(getattr(batch, "approval_payload", None) or {}),
            "idempotent": True,
        }
    rejected_at = _now()
    payload = dict(getattr(batch, "approval_payload", None) or {})
    payload.update({"action": "reject", "rejected_by": int(actor_id), "rejected_at": rejected_at.isoformat()})
    if reason:
        payload["reason"] = str(reason).strip()[:2000]
    batch.approval_status = APPROVAL_REJECTED
    batch.approval_payload = payload
    return {"approval_status": APPROVAL_REJECTED, "approval_payload": payload, "idempotent": False}


def ensure_data_batch_release_eligible(
    batch: Any,
    *,
    sync_enabled: bool,
    published_candidate_id: int | None,
) -> dict[str, Any]:
    """Apply the mandatory gates before creating a downstream release batch."""

    if not batch_is_approved(batch):
        raise BatchReleaseGateError(
            "数据变更批次尚未获得用户批准",
            code="data_batch_approval_required",
        )
    if not bool(sync_enabled):
        raise BatchReleaseGateError(
            "当前项目未启用变更后的下游增量同步策略",
            code="sync_execution_disabled",
        )
    if published_candidate_id is None:
        raise BatchReleaseGateError(
            "缺少已发布的本体发布候选版本，无法创建增量同步批次",
            code="published_release_candidate_required",
        )
    existing_release = getattr(batch, "release_batch_id", None)
    return {
        "allowed": True,
        "replay": existing_release is not None,
        "release_batch_id": int(existing_release) if existing_release is not None else None,
        "published_candidate_id": int(published_candidate_id),
    }


__all__ = [
    "APPROVAL_PENDING",
    "APPROVAL_APPROVED",
    "APPROVAL_REJECTED",
    "APPROVAL_STATES",
    "BatchApprovalError",
    "BatchReleaseGateError",
    "normalize_batch_approval_status",
    "batch_is_approved",
    "approve_data_change_batch",
    "reject_data_change_batch",
    "ensure_data_batch_release_eligible",
]

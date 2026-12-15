"""Release acknowledgement state machine for source data change batches."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any


SOURCE_CHANGE_RELEASE_STATUSES = frozenset({"completed", "failed", "cancelled"})
_TERMINAL_STATUSES = SOURCE_CHANGE_RELEASE_STATUSES


class SourceChangeReleaseAckConflict(RuntimeError):
    """The acknowledgement cannot be applied to the selected source batch."""

    def __init__(self, message: str, *, code: str = "source_change_release_ack_conflict") -> None:
        super().__init__(message)
        self.code = code


def _string(value: Any) -> str:
    return str(value or "").strip()


def _json_safe(value: Any) -> Any:
    """Keep the callback payload deterministic and JSON-serializable."""

    try:
        return json.loads(json.dumps(value, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return str(value)


def _error_value(value: Any) -> Any:
    if value in (None, ""):
        return None
    if isinstance(value, (Mapping, list, tuple)):
        return _json_safe(value)
    return _string(value)[:4000]


def _change_set_ids(batch: Any) -> set[str]:
    identifiers: set[str] = set()
    direct = getattr(batch, "change_set_id", None)
    if direct is not None and _string(direct):
        identifiers.add(_string(direct))
    for container_name in ("summary", "impact_payload", "approval_payload"):
        container = getattr(batch, container_name, None)
        if not isinstance(container, Mapping):
            continue
        for candidate in (container.get("change_set_id"),):
            if candidate is not None and _string(candidate):
                identifiers.add(_string(candidate))
        nested = container.get("change_set")
        if isinstance(nested, Mapping) and _string(nested.get("change_set_id")):
            identifiers.add(_string(nested.get("change_set_id")))
    return identifiers


def source_change_batch_matches(
    batch: Any,
    *,
    project_id: int,
    batch_id: str | int | None = None,
    change_set_id: str | None = None,
) -> bool:
    """Match all supplied immutable identifiers against one project-scoped row."""

    if int(getattr(batch, "project_id", 0) or 0) != int(project_id):
        return False
    supplied_batch = _string(batch_id)
    supplied_change_set = _string(change_set_id)
    if not supplied_batch and not supplied_change_set:
        return False
    if supplied_batch:
        known_batch_ids = {
            _string(getattr(batch, "batch_id", None)),
            _string(getattr(batch, "id", None)),
        }
        known_batch_ids.discard("")
        if supplied_batch not in known_batch_ids:
            return False
    known_change_sets = _change_set_ids(batch)
    # 只有批次**记录了** change set 时才用它当约束。一键同步链路里的批次没有任何平台
    # 写入点把 change set 落到批次上（change set 是按批次内容现算的），此时仅凭
    # batch_id/id + project 精确匹配；批次记录且不一致仍然拒绝。
    if supplied_change_set and known_change_sets and supplied_change_set not in known_change_sets:
        return False
    return True


def build_source_change_release_ack_payload(
    *,
    project_id: int,
    release_batch_id: int,
    batch_id: str | int | None,
    change_set_id: str | None,
    status: str,
    error: Any = None,
    result: Any = None,
) -> dict[str, Any]:
    """Build the stable, replayable acknowledgement stored by the main API."""

    normalized_status = _string(status).lower()
    if normalized_status not in SOURCE_CHANGE_RELEASE_STATUSES:
        raise ValueError(f"unsupported source change release status: {status}")
    normalized_result = _json_safe(result if isinstance(result, Mapping) else {"value": result})
    return {
        "release_batch_id": int(release_batch_id),
        "status": normalized_status,
        "error": _error_value(error),
        "result": normalized_result,
    }


def apply_source_change_release_ack(
    batch: Any,
    *,
    project_id: int,
    release_batch_id: int,
    batch_id: str | int | None,
    change_set_id: str | None,
    status: str,
    error: Any = None,
    result: Any = None,
) -> dict[str, Any]:
    """Apply one terminal acknowledgement with strict idempotent semantics.

    The release binding is owned by the main API: normally the source-change
    creation transaction writes ``release_batch_id`` together with the release.
    The one-click sync chain creates its release batch inside data-sync, so no
    up-front binding exists; there the **first terminal acknowledgement**
    establishes it exactly once (``binding_established``), and every later
    acknowledgement must match it.  A binding is never rewritten.
    """

    normalized_status = _string(status).lower()
    if normalized_status not in SOURCE_CHANGE_RELEASE_STATUSES:
        raise SourceChangeReleaseAckConflict(
            "数据变更回执状态不受支持",
            code="source_change_release_ack_status_invalid",
        )
    if not source_change_batch_matches(
        batch,
        project_id=project_id,
        batch_id=batch_id,
        change_set_id=change_set_id,
    ):
        raise SourceChangeReleaseAckConflict(
            "数据变更回执与项目或数据变更批次不匹配",
            code="source_change_release_ack_batch_mismatch",
        )
    expected_release = getattr(batch, "release_batch_id", None)
    binding_established = False
    if expected_release is None:
        # 一键同步链路：发布批次由 data-sync 创建，源变更创建事务无法代为绑定，
        # 因此由第一条终态回执建立绑定——只写一次，之后不可变。
        batch.release_batch_id = int(release_batch_id)
        binding_established = True
    elif int(expected_release) != int(release_batch_id):
        raise SourceChangeReleaseAckConflict(
            "数据变更回执与发布批次不匹配",
            code="source_change_release_ack_release_mismatch",
        )

    current_status = _string(getattr(batch, "status", None)).lower()
    if current_status in _TERMINAL_STATUSES:
        if current_status == normalized_status:
            return {
                "status": current_status,
                "idempotent": True,
                "binding_established": binding_established,
                "error_payload": getattr(batch, "error_payload", None) or {},
            }
        raise SourceChangeReleaseAckConflict(
            "数据变更批次已处于终态，不能覆盖已有回执",
            code="source_change_release_ack_terminal_conflict",
        )

    payload = build_source_change_release_ack_payload(
        project_id=project_id,
        release_batch_id=release_batch_id,
        batch_id=batch_id,
        change_set_id=change_set_id,
        status=normalized_status,
        error=error,
        result=result,
    )
    batch.status = normalized_status
    batch.error_payload = payload
    return {
        "status": normalized_status,
        "idempotent": False,
        "binding_established": binding_established,
        "error_payload": payload,
    }


__all__ = [
    "SOURCE_CHANGE_RELEASE_STATUSES",
    "SourceChangeReleaseAckConflict",
    "apply_source_change_release_ack",
    "build_source_change_release_ack_payload",
    "source_change_batch_matches",
]

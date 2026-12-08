"""State transitions and scheduling rules for API source synchronization."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
import re
from typing import Any, Mapping, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter


class CheckpointVersionConflict(RuntimeError):
    pass


_PLAN_CHECKSUM_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def bind_dispatch_plan_checksum(
    release_payload: Mapping[str, Any],
    *,
    supplied_checksum: str,
    allow_initial_bind: bool,
) -> tuple[dict[str, Any], bool]:
    """Validate or immutably bind one publication plan to a dispatch."""
    supplied = str(supplied_checksum or "").strip().lower()
    if not _PLAN_CHECKSUM_PATTERN.fullmatch(supplied):
        raise CheckpointVersionConflict("API source publication plan checksum is invalid")
    payload = dict(release_payload or {})
    bound = str(payload.get("plan_checksum") or "").strip().lower()
    if bound:
        if not _PLAN_CHECKSUM_PATTERN.fullmatch(bound) or bound != supplied:
            raise CheckpointVersionConflict("API source publication plan checksum does not match dispatch")
        return payload, False
    if not allow_initial_bind:
        raise CheckpointVersionConflict("API source dispatch has no bound publication plan checksum")
    payload["plan_checksum"] = supplied
    return payload, True


@dataclass(frozen=True)
class SourceCheckpointState:
    committed_version: int
    committed_cursor: Mapping[str, Any]
    committed_batch_id: Optional[int] = None
    candidate_cursor: Optional[Mapping[str, Any]] = None
    candidate_batch_id: Optional[int] = None


def checkpoint_commit_is_idempotent(
    state: SourceCheckpointState,
    *,
    expected_version: int,
    batch_id: int,
    candidate_cursor: Mapping[str, Any],
) -> bool:
    """Return whether a previously committed batch can be acknowledged again.

    The data-sync worker calls the callback before the release batch's final
    status update.  A process/database failure in that small interval can make
    a retry call the callback a second time.  Only the exact next version and
    cursor from the same batch are safe to acknowledge; a different cursor is
    a real CAS conflict and must remain visible to operators.
    """
    if int(state.committed_version) != int(expected_version) + 1:
        return False
    # The callback is idempotent only for the exact batch that produced the
    # committed cursor. A matching cursor alone is insufficient because two
    # batches can legitimately observe the same source watermark.
    if int(state.committed_batch_id or 0) != int(batch_id):
        return False
    if not isinstance(candidate_cursor, Mapping) or not candidate_cursor:
        return False
    if dict(state.committed_cursor or {}) != dict(candidate_cursor):
        return False
    return state.candidate_cursor is None and state.candidate_batch_id is None


def calculate_next_run(cron_expression: str, timezone_name: str, after_utc: datetime) -> datetime:
    try:
        timezone = ZoneInfo(str(timezone_name))
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown timezone: {timezone_name}") from exc
    try:
        base_utc = after_utc.replace(tzinfo=UTC) if after_utc.tzinfo is None else after_utc.astimezone(UTC)
        local_base = base_utc.astimezone(timezone)
        next_local = croniter(str(cron_expression), local_base).get_next(datetime)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid cron expression: {cron_expression}") from exc
    if next_local.tzinfo is None:
        next_local = next_local.replace(tzinfo=timezone)
    return next_local.astimezone(UTC).replace(tzinfo=None)


def commit_candidate_checkpoint(
    state: SourceCheckpointState,
    *,
    expected_version: int,
    batch_id: int,
) -> SourceCheckpointState:
    if int(state.committed_version) != int(expected_version):
        raise CheckpointVersionConflict(
            f"checkpoint version changed from {expected_version} to {state.committed_version}"
        )
    if state.candidate_cursor is None or int(state.candidate_batch_id or 0) != int(batch_id):
        raise CheckpointVersionConflict("candidate checkpoint does not belong to this release batch")
    return replace(
        state,
        committed_version=int(state.committed_version) + 1,
        committed_cursor=dict(state.candidate_cursor),
        committed_batch_id=int(batch_id),
        candidate_cursor=None,
        candidate_batch_id=None,
    )


def select_dispatch_candidate_cursor(
    *,
    binding_id: int,
    binding_ids: list[int] | None = None,
    source_checkpoints: list[Mapping[str, Any]],
) -> dict[str, Any]:
    normalized_binding_ids = list(dict.fromkeys(
        int(value) for value in ([*(binding_ids or []), int(binding_id)]) if int(value) > 0
    ))
    expected_scans = {f"binding-{value}" for value in normalized_binding_ids}
    matches = [
        item
        for item in source_checkpoints or []
        if str(item.get("scan_id") or "") in expected_scans
        and isinstance(item.get("candidate_cursor"), Mapping)
    ]
    if not matches:
        raise CheckpointVersionConflict(
            f"release result must contain a candidate checkpoint for one of {sorted(expected_scans)}"
        )
    by_scan = {
        str(item.get("scan_id")): dict(item.get("candidate_cursor") or {})
        for item in matches
        if dict(item.get("candidate_cursor") or {})
    }
    if not by_scan:
        raise CheckpointVersionConflict("candidate checkpoint is empty")
    if len(normalized_binding_ids) == 1:
        return next(iter(by_scan.values()))
    timestamped = [
        (str(cursor.get("updated_at") or ""), cursor)
        for cursor in by_scan.values()
        if cursor.get("updated_at")
    ]
    latest_cursor = max(timestamped, default=("", {}), key=lambda item: item[0])[1]
    return {
        "sources": by_scan,
        **({"updated_at": latest_cursor.get("updated_at")} if latest_cursor.get("updated_at") else {}),
        **({"record_id": latest_cursor.get("record_id")} if latest_cursor.get("record_id") else {}),
    }


__all__ = [
    "bind_dispatch_plan_checksum",
    "CheckpointVersionConflict",
    "SourceCheckpointState",
    "checkpoint_commit_is_idempotent",
    "calculate_next_run",
    "commit_candidate_checkpoint",
    "select_dispatch_candidate_cursor",
]

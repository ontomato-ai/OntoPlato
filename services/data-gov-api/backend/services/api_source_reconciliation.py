"""Identity inventory reconciliation with explicit completeness and delete guards."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Set


class InventoryIncomplete(RuntimeError):
    pass


class ReconciliationGuardTriggered(RuntimeError):
    pass


@dataclass(frozen=True)
class ReconciliationResult:
    next_missing_counts: dict[str, int]
    confirmed_deleted: Set[str]
    active_ids: Set[str]


def reconcile_inventory(
    *,
    previous: Mapping[str, int],
    observed: Set[str],
    complete: bool,
    confirmations_required: int,
    max_delete_count: int,
    max_delete_ratio: int,
) -> ReconciliationResult:
    if not complete:
        raise InventoryIncomplete("identity inventory was not complete; deletion is forbidden")
    required = max(1, int(confirmations_required))
    normalized_observed = {str(value) for value in observed}
    next_counts: dict[str, int] = {record_id: 0 for record_id in normalized_observed}
    confirmed: set[str] = set()
    for raw_record_id, missing_count in previous.items():
        record_id = str(raw_record_id)
        if record_id in normalized_observed:
            next_counts[record_id] = 0
            continue
        next_count = int(missing_count or 0) + 1
        next_counts[record_id] = next_count
        if next_count >= required:
            confirmed.add(record_id)
    population = max(len(previous), 1)
    delete_ratio = len(confirmed) * 100 / population
    if len(confirmed) > max(0, int(max_delete_count)) or delete_ratio > max(0, int(max_delete_ratio)):
        raise ReconciliationGuardTriggered(
            f"delete guard blocked {len(confirmed)} records ({delete_ratio:.2f}%)"
        )
    return ReconciliationResult(
        next_missing_counts=next_counts,
        confirmed_deleted=confirmed,
        active_ids=normalized_observed,
    )


__all__ = [
    "InventoryIncomplete",
    "ReconciliationGuardTriggered",
    "ReconciliationResult",
    "reconcile_inventory",
]


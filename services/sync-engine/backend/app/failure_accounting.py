"""Separate persisted diagnostic events from rejected source/target records."""
from __future__ import annotations

from typing import Any


def failure_accounting_from_code_counts(counts: dict[str, int]) -> dict[str, int]:
    schema = max(0, int(counts.get("target_schema_error") or 0))
    return {"failed_row_count": sum(max(0, int(value)) for key, value in counts.items() if key != "target_schema_error"),
            "schema_operation_error_count": schema}


def failure_accounting_from_records(records: dict[str, Any]) -> dict[str, int]:
    result = {key: max(0, int(records[key])) for key in ("failed_row_count", "schema_operation_error_count", "source_issue_rows", "target_failed_rows")
              if records.get(key) is not None}
    if "failure_count" not in records:
        return result
    count = max(0, int(records.get("failure_count") or 0))
    samples = records.get("failures")
    if not isinstance(samples, list):
        samples = records.get("records")
    # A truncated legacy sample cannot prove that every remaining event is DDL.
    if count == 0:
        derived = {"failed_row_count": 0, "schema_operation_error_count": 0}
    elif isinstance(samples, list) and len(samples) == count and all(isinstance(item, dict) and item.get("code") for item in samples):
        counts: dict[str, int] = {}
        for item in samples:
            counts[str(item["code"])] = counts.get(str(item["code"]), 0) + 1
        derived = failure_accounting_from_code_counts(counts)
    else:
        derived = {}
    return {**derived, **result}


def project_failure_accounting(payload: dict[str, Any]) -> dict[str, Any]:
    """Enrich an old immutable ONN read payload without rewriting its history."""
    quality = payload.get("data_quality_bypass")
    records = payload.get("records") or payload.get("record_counts")
    accounting = failure_accounting_from_records(quality) if isinstance(quality, dict) else {}
    if isinstance(records, dict):
        accounting.update(failure_accounting_from_records(records))
    return {**payload, **accounting}

from __future__ import annotations

import json
from typing import Any


JSON_COLUMNS = frozenset({
    "auth_config",
    "config",
    "scope_config",
    "target_summary",
    "payload",
    "artifacts",
    "runtime_summary",
    "artifact_metadata",
    "summary",
    "warning_summary",
    "error_summary",
    "verification_summary",
    "rule_payload",
    "context_payload",
    "preview_payload",
    "result_payload",
    "request_payload",
    "error_detail",
    "metadata",
})


def row_to_dict(row: Any) -> dict[str, Any]:
    data = dict(row)
    for key in JSON_COLUMNS:
        if key not in data or not isinstance(data[key], str):
            continue
        try:
            data[key] = json.loads(data[key])
        except json.JSONDecodeError:
            pass
    for key in ("is_primary", "is_active", "is_default"):
        if key in data:
            data[key] = bool(data[key])
    return data


__all__ = ["JSON_COLUMNS", "row_to_dict"]

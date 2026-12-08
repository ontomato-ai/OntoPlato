"""Persist deterministic quality facts observed at the remote-plugin boundary."""
from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from app.database import AsyncSessionLocal
from services.quality_governance_chain import (
    record_mapping_publish_failure,
    record_mapping_publish_success,
    record_remote_sync_execution,
)
from services.quality_report_artifacts import refresh_project_quality_report_artifacts


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _response_payload(content: bytes | str | None) -> dict[str, Any]:
    try:
        decoded = content.decode("utf-8") if isinstance(content, bytes) else str(content or "")
        value = json.loads(decoded)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return _mapping(value)


async def observe_plugin_quality_response(
    *,
    plugin_name: str | None,
    project_id: int | None,
    remote_path: str,
    method: str,
    status_code: int,
    content: bytes | str | None,
) -> int:
    """Observe only the governed data-sync paths; all other plugins are no-ops."""
    if plugin_name != "remote.data_sync_service" or not project_id:
        return 0
    normalized_path = str(remote_path or "").rstrip("/")
    if "/application/onn-sync-runs" not in normalized_path:
        return 0
    payload = _response_payload(content)
    if not payload:
        return 0
    data = _mapping(payload.get("data"))
    detail = _mapping(payload.get("detail"))
    changed = 0

    async with AsyncSessionLocal() as db:
        if normalized_path.endswith("/application/onn-sync-runs/preflight") and 200 <= status_code < 300:
            changed += await record_mapping_publish_success(
                db,
                project_id=int(project_id),
                publish_namespace=data.get("publish_namespace"),
            )
        elif status_code >= 400:
            if (
                str(detail.get("code") or "")
                in {
                    "mapping_publish_blocked",
                    "publication_plan_quality_blocked",
                }
                or bool(detail.get("blockers"))
            ):
                changed += await record_mapping_publish_failure(
                    db,
                    detail={**detail, "project_id": int(project_id)},
                )

        if 200 <= status_code < 300 and data.get("steps"):
            changed += await record_remote_sync_execution(
                db,
                project_id=int(project_id),
                run=data,
            )
        if changed:
            await refresh_project_quality_report_artifacts(db, project_id=int(project_id))
    return changed


__all__ = ["observe_plugin_quality_response"]

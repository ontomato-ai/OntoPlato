"""Queue and worker helpers for datasource catalog reconciliation."""

from __future__ import annotations

from typing import Any, Iterable

from app.database import AsyncSessionLocal
from services.datasource_catalog import (
    RESOURCE_PURPOSE_STRUCTURE_MATERIAL,
    filter_catalog_datasources,
    reconcile_project_datasource_catalog,
)
from services.tasks.celery_app import celery_app, is_celery_runtime_available

DATASOURCE_CATALOG_RECONCILIATION_TASK = "datagov.datasource_catalog.reconcile"


def _normalize_datasource_ids(datasource_ids: Iterable[int] | None) -> list[int]:
    return list(dict.fromkeys(
        int(datasource_id)
        for datasource_id in (datasource_ids or [])
        if int(datasource_id) > 0
    ))


def enqueue_datasource_catalog_reconciliation(
    *,
    project_id: int,
    user_id: int | None,
    datasource_ids: Iterable[int] | None = None,
) -> dict[str, Any]:
    """Submit one project-level reconciliation task for an upload batch."""
    if celery_app is None or not is_celery_runtime_available():
        raise RuntimeError("datasource catalog worker is not available")

    normalized_ids = _normalize_datasource_ids(datasource_ids)
    try:
        result = celery_app.send_task(
            DATASOURCE_CATALOG_RECONCILIATION_TASK,
            kwargs={
                "project_id": int(project_id),
                "user_id": int(user_id) if user_id is not None else None,
                "datasource_ids": normalized_ids,
            },
            queue=celery_app.conf.task_default_queue,
        )
    except Exception as exc:
        raise RuntimeError("failed to submit datasource catalog task") from exc
    return {
        "task_id": str(result.id),
        "status": "PENDING",
        "queue": str(celery_app.conf.task_default_queue),
        "project_id": int(project_id),
        "datasource_ids": normalized_ids,
    }


def get_datasource_catalog_reconciliation_status(task_id: str) -> dict[str, Any]:
    """Return the Celery state for one reconciliation task."""
    if celery_app is None:
        raise RuntimeError("datasource catalog task queue is not configured")

    try:
        result = celery_app.AsyncResult(str(task_id))
        state = str(result.state or "PENDING")
        payload: dict[str, Any] = {
            "task_id": str(task_id),
            "status": state,
            "result": None,
            "error": None,
        }
        if state == "SUCCESS":
            payload["result"] = result.result
        elif state == "FAILURE":
            payload["error"] = str(result.result)
    except Exception as exc:
        raise RuntimeError("failed to read datasource catalog task status") from exc
    return payload


async def run_datasource_catalog_reconciliation(
    *,
    project_id: int,
    user_id: int | None,
    datasource_ids: Iterable[int] | None = None,
) -> dict[str, Any]:
    """Run deterministic catalog reconciliation in a worker-owned DB session."""
    normalized_ids = _normalize_datasource_ids(datasource_ids)
    async with AsyncSessionLocal() as db:
        try:
            rows = await reconcile_project_datasource_catalog(
                db,
                project_id=int(project_id),
                user_id=int(user_id) if user_id is not None else None,
            )
            await db.commit()
        except Exception:
            await db.rollback()
            raise

    visible_count = len(filter_catalog_datasources(rows))
    structure_material_count = sum(
        1
        for row in rows
        if (row.config or {}).get("resource_purpose")
        == RESOURCE_PURPOSE_STRUCTURE_MATERIAL
    )
    return {
        "project_id": int(project_id),
        "datasource_ids": normalized_ids,
        "catalog_count": len(rows),
        "visible_count": visible_count,
        "hidden_count": len(rows) - visible_count,
        "structure_material_count": structure_material_count,
        "status": "completed",
    }

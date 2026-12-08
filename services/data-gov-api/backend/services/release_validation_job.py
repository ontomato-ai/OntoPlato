"""Submission boundary for ontology release validation jobs."""

from __future__ import annotations

import asyncio
from hashlib import sha256
import logging
from typing import Any

from services.tasks.celery_app import celery_app, is_celery_runtime_available

logger = logging.getLogger(__name__)
VALIDATION_TASK_NAME = "datagov.ontology.release_validation"
_LOCAL_TASKS: set[asyncio.Task[Any]] = set()


def build_validation_job_id(*, candidate_id: int, release_content_hash: str) -> str:
    payload = f"{int(candidate_id)}:{str(release_content_hash or '').strip()}"
    return f"release-validation-{sha256(payload.encode('utf-8')).hexdigest()[:32]}"


async def _run_local_validation(candidate_id: int, project_id: int, actor_id: int | None) -> dict[str, Any]:
    from app.database import AsyncSessionLocal
    from services.release_validation_service import ReleaseValidationService

    async with AsyncSessionLocal() as db:
        return await ReleaseValidationService(db).validate_candidate(
            candidate_id=int(candidate_id),
            project_id=int(project_id),
            actor_id=actor_id,
        )


def _track_local_task(task: asyncio.Task[Any]) -> None:
    _LOCAL_TASKS.add(task)
    task.add_done_callback(_LOCAL_TASKS.discard)


def submit_release_validation(
    *,
    candidate_id: int,
    project_id: int,
    actor_id: int | None,
    release_content_hash: str,
) -> dict[str, Any]:
    """Submit to Celery when a worker is live, otherwise use a local task.

    The local path creates its own ``AsyncSessionLocal``; request sessions are
    never shared with the background validator.
    """

    job_id = build_validation_job_id(
        candidate_id=int(candidate_id),
        release_content_hash=release_content_hash,
    )
    if celery_app is not None:
        try:
            queue_name = str(getattr(celery_app.conf, "task_default_queue", "") or "")
            if is_celery_runtime_available(queue_name):
                result = celery_app.send_task(
                    VALIDATION_TASK_NAME,
                    args=[int(candidate_id), int(project_id), actor_id],
                    task_id=job_id,
                    queue=queue_name or None,
                )
                return {
                    "validation_job_id": str(getattr(result, "id", None) or job_id),
                    "backend": "celery",
                    "status": "queued",
                }
        except Exception:
            logger.warning("Unable to submit ontology release validation to Celery", exc_info=True)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return {"validation_job_id": job_id, "backend": "deferred", "status": "queued"}
    task = loop.create_task(_run_local_validation(int(candidate_id), int(project_id), actor_id))
    _track_local_task(task)
    return {"validation_job_id": job_id, "backend": "local", "status": "queued"}


__all__ = [
    "VALIDATION_TASK_NAME",
    "build_validation_job_id",
    "submit_release_validation",
]

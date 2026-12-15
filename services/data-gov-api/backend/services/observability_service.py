"""最小观测面服务（Phase C / PC-06）"""
from __future__ import annotations

from typing import Any, Dict

from app.config import settings
from services.cdc_service import cdc_service
from services.events.redis_streams import redis_stream_service
from services.object_storage import object_storage_service
from services.tasks.celery_app import celery_app, is_celery_runtime_available
from services.tasks.task_queue_service import task_queue_service

try:
    import redis.asyncio as redis
except Exception:  # pragma: no cover
    redis = None  # type: ignore[assignment]


class ObservabilityService:
    """聚合 queue / stream / task / storage 的最小观测摘要。"""

    async def _get_queue_depth(self) -> Dict[str, Any]:
        if redis is None:
            return {"healthy": False, "queue_name": settings.CELERY_TASK_DEFAULT_QUEUE, "depth": None, "error": "redis runtime is not available"}

        try:
            client = redis.from_url(settings.REDIS_URL, decode_responses=True)
            depth = await client.llen(settings.CELERY_TASK_DEFAULT_QUEUE)
            await client.close()
            return {
                "healthy": True,
                "queue_name": settings.CELERY_TASK_DEFAULT_QUEUE,
                "depth": int(depth),
            }
        except Exception as exc:
            return {
                "healthy": False,
                "queue_name": settings.CELERY_TASK_DEFAULT_QUEUE,
                "depth": None,
                "error": str(exc),
            }

    def _get_task_counts(self) -> Dict[str, Any]:
        submitted_task_ids = task_queue_service.get_submitted_task_ids()
        counts = {"PENDING": 0, "STARTED": 0, "SUCCESS": 0, "FAILURE": 0, "OTHER": 0}

        if celery_app is None or not is_celery_runtime_available():
            return {
                "submitted_total": len(submitted_task_ids),
                "counts": counts,
                "healthy": False,
                "error": "celery runtime is not available",
            }

        for task_id in submitted_task_ids:
            state = celery_app.AsyncResult(task_id).state
            if state in counts:
                counts[state] += 1
            else:
                counts["OTHER"] += 1

        return {
            "submitted_total": len(submitted_task_ids),
            "counts": counts,
            "healthy": True,
        }

    async def get_summary(self) -> Dict[str, Any]:
        """返回观测摘要。"""
        queue_metrics = await self._get_queue_depth()
        stream_metrics = await redis_stream_service.get_stream_metrics()
        cdc_metrics = await cdc_service.get_observability_snapshot()
        object_storage_metrics = await object_storage_service.health_check()
        task_metrics = self._get_task_counts()

        healthy = all(
            [
                bool(queue_metrics.get("healthy")),
                bool(stream_metrics.get("healthy")),
                bool(object_storage_metrics.get("healthy")),
            ]
        )

        return {
            "healthy": healthy,
            "queue": queue_metrics,
            "stream": stream_metrics,
            "tasks": task_metrics,
            "cdc": cdc_metrics,
            "object_storage": object_storage_metrics,
        }


observability_service = ObservabilityService()

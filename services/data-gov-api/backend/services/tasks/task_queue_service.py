"""任务队列服务（Phase C / PC-02）"""
from __future__ import annotations

from typing import Any, Dict, Optional

from services.tasks.celery_app import celery_app, is_celery_runtime_available


class TaskQueueService:
    """封装任务提交与状态查询，避免 API 直接依赖 Celery 细节。"""

    def __init__(self) -> None:
        self._submitted_task_ids = []

    def submit_demo_add_task(self, left: int, right: int) -> Dict[str, Any]:
        # 中文注释：在运行时未安装 celery 时给出明确错误，避免 API 进程崩溃
        if celery_app is None or not is_celery_runtime_available():
            raise RuntimeError("celery runtime is not available")

        async_result = celery_app.send_task(
            "datagov.demo_add",
            args=[left, right],
            queue=celery_app.conf.task_default_queue,
        )
        self._submitted_task_ids.append(async_result.id)
        return {
            "task_id": async_result.id,
            "queue": celery_app.conf.task_default_queue,
            "status": "PENDING",
        }

    def get_task_status(self, task_id: str) -> Dict[str, Any]:
        if celery_app is None or not is_celery_runtime_available():
            return {
                "task_id": task_id,
                "status": "UNAVAILABLE",
                "result": None,
                "error": "celery runtime is not available",
            }

        async_result = celery_app.AsyncResult(task_id)
        payload: Dict[str, Optional[Any]] = {
            "task_id": task_id,
            "status": async_result.state,
            "result": None,
            "error": None,
        }
        if async_result.state == "SUCCESS":
            payload["result"] = async_result.result
        elif async_result.state == "FAILURE":
            payload["error"] = str(async_result.result)
        return payload

    def get_submitted_task_ids(self) -> list[str]:
        """返回当前进程已受理过的任务 ID。"""
        return list(self._submitted_task_ids)


task_queue_service = TaskQueueService()

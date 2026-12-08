"""Authenticated AI Workbench runtime diagnostics endpoints."""

from __future__ import annotations

import time
import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas_base import BaseResponse
from services.ai_runtime.runtime_diagnostics import (
    build_preflight_report,
    safe_technical_message,
)
from services.ai_runtime.runtime_policy import (
    get_runtime_policy,
    get_runtime_policy_metadata,
    runtime_celery_task_options,
    runtime_policy_metadata,
)
from services.tasks.celery_app import celery_app, is_celery_runtime_available


router = APIRouter(prefix="/ai/runtime-diagnostics", tags=["AI Runtime Diagnostics"])


class RuntimeDiagnosticsProbeRequest(BaseModel):
    project_id: int = 0


@router.get("/preflight", response_model=BaseResponse)
async def get_runtime_diagnostics_preflight(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BaseResponse:
    report = await build_preflight_report(db=db)
    report["requested_by"] = getattr(current_user, "id", None)
    return BaseResponse.ok(message="AI 运行链路预检完成", data=report)


@router.post("/probe", response_model=BaseResponse)
async def start_runtime_diagnostics_probe(
    request: RuntimeDiagnosticsProbeRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BaseResponse:
    queue_name = settings.CELERY_TASK_DEFAULT_QUEUE
    diagnostic_id = f"diag_{uuid.uuid4().hex[:16]}"
    try:
        runtime_policy = await get_runtime_policy_metadata(db)
    except Exception:
        # Unit callers and a degraded database should still receive a bounded
        # deadline based on deployment defaults.
        runtime_policy = runtime_policy_metadata(await get_runtime_policy(None))
    effective_policy = runtime_policy["policy"]
    run_timeout_seconds = int(effective_policy["run_timeout_seconds"])
    queue_timeout_seconds = int(effective_policy["queue_timeout_seconds"])
    celery_task_options = runtime_celery_task_options(effective_policy)
    submitted_at = time.time()
    deadline_at = submitted_at + queue_timeout_seconds + celery_task_options["time_limit"]
    if celery_app is None or not is_celery_runtime_available(queue_name):
        return BaseResponse.ok(
            message="AI Worker 不可用",
            data={
                "diagnostic_id": diagnostic_id,
                "status": "failed",
                "stage": "worker",
                "error_code": "ai_worker_unavailable",
                "summary": f"目标队列 {queue_name} 没有可用 AI Worker，模型探测未启动。",
                "queue_name": queue_name,
                "runtime_policy": runtime_policy,
                "deadline_at": deadline_at,
            },
        )

    payload = {
        "diagnostic_id": diagnostic_id,
        "project_id": int(request.project_id or 0),
        "requested_by": getattr(current_user, "id", None),
        "queue_name": queue_name,
        "submitted_at": submitted_at,
        "deadline_at": deadline_at,
        "run_timeout_seconds": run_timeout_seconds,
        "queue_timeout_seconds": queue_timeout_seconds,
    }
    task = celery_app.send_task(
        "datagov.ai_runtime.diagnostic_probe",
        args=[payload],
        queue=queue_name,
        **celery_task_options,
    )
    return BaseResponse.accepted(
        message="完整链路测试已提交",
        data={
            "diagnostic_id": diagnostic_id,
            "task_id": str(task.id),
            "status": "running",
            "stage": "queued",
            "queue_name": queue_name,
            "runtime_policy": runtime_policy,
            "deadline_at": deadline_at,
        },
    )


@router.get("/probe/{task_id}", response_model=BaseResponse)
async def get_runtime_diagnostics_probe(
    task_id: str,
    current_user: User = Depends(get_current_user),
) -> BaseResponse:
    del current_user
    if celery_app is None:
        return BaseResponse.ok(
            message="Celery 运行环境不可用",
            data={
                "task_id": task_id,
                "status": "failed",
                "error_code": "celery_runtime_unavailable",
                "summary": "主后端没有可用的 Celery 运行环境。",
            },
        )

    task = celery_app.AsyncResult(task_id)
    state = str(task.state or "PENDING").upper()
    if state in {"PENDING", "RECEIVED", "STARTED", "RETRY"}:
        return BaseResponse.ok(
            message="完整链路测试执行中",
            data={
                "task_id": task_id,
                "status": "running",
                "stage": "queued" if state == "PENDING" else "model_probe",
                "celery_state": state,
            },
        )
    if state == "SUCCESS" and isinstance(task.result, dict):
        return BaseResponse.ok(message="完整链路测试完成", data=task.result)

    return BaseResponse.ok(
        message="完整链路测试失败",
        data={
            "task_id": task_id,
            "status": "failed",
            "stage": "worker_task",
            "celery_state": state,
            "error_code": "model_probe_task_failed",
            "summary": "AI Worker 执行诊断任务失败。",
            "technical_message": safe_technical_message(task.result),
        },
    )

"""任务队列 API（Phase C / PC-02）"""
from pydantic import BaseModel, Field
from fastapi import APIRouter

from app.schemas import BaseResponse
from services.tasks.task_queue_service import task_queue_service

router = APIRouter(prefix="/task-queue", tags=["任务队列"])


class DemoAddTaskRequest(BaseModel):
    """示例任务请求"""
    left: int = Field(..., description="左操作数")
    right: int = Field(..., description="右操作数")


@router.post("/demo-add")
async def submit_demo_add_task(request: DemoAddTaskRequest) -> BaseResponse:
    """提交 demo 加法任务。"""
    try:
        # 中文注释：API 仅负责受理任务，真正执行下沉到 Celery Worker
        data = task_queue_service.submit_demo_add_task(request.left, request.right)
        return BaseResponse.accepted(message="任务已提交", data=data)
    except RuntimeError as exc:
        return BaseResponse.fail(
            code=503,
            message="任务队列不可用",
            error_code="TASK_QUEUE_UNAVAILABLE",
            error_detail=str(exc),
        )


@router.get("/status/{task_id}")
async def get_task_status(task_id: str) -> BaseResponse:
    """查询任务状态。"""
    data = task_queue_service.get_task_status(task_id)
    if data.get("status") == "UNAVAILABLE":
        return BaseResponse.fail(
            code=503,
            message="任务队列不可用",
            error_code="TASK_QUEUE_UNAVAILABLE",
            error_detail=data.get("error"),
        )
    return BaseResponse.ok(message="任务状态已返回", data=data)

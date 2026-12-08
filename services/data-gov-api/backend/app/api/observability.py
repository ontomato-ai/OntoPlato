"""最小观测面 API（Phase C / PC-06）"""
from fastapi import APIRouter

from app.schemas import BaseResponse
from services.observability_service import observability_service

router = APIRouter(prefix="/observability", tags=["观测面"])


@router.get("/summary")
async def get_observability_summary() -> BaseResponse:
    """返回最小观测摘要。"""
    data = await observability_service.get_summary()
    if data.get("healthy"):
        return BaseResponse.ok(message="观测摘要已返回", data=data)
    return BaseResponse.fail(
        code=503,
        message="观测面存在异常",
        error_code="OBSERVABILITY_UNHEALTHY",
        error_detail="queue/stream/object_storage 中至少有一个未就绪",
    )

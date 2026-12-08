"""对象存储 API（Phase C / PC-01）"""
from fastapi import APIRouter

from app.schemas import BaseResponse
from services.object_storage import object_storage_service

router = APIRouter(prefix="/object-storage", tags=["对象存储"])


@router.get("/health")
async def object_storage_health() -> BaseResponse:
    """对象存储健康检查。"""
    health = await object_storage_service.health_check()
    if health.get("healthy"):
        return BaseResponse.ok(message="对象存储连接正常", data=health)
    return BaseResponse.fail(
        code=503,
        message="对象存储不可用",
        error_code="OBJECT_STORAGE_UNHEALTHY",
        error_detail=health.get("detail"),
    )

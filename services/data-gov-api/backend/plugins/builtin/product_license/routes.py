"""产品授权 API"""
from fastapi import APIRouter, Depends

from app.deps import get_current_superuser
from app.schemas_base import BaseResponse
from app.services.license_client import license_client
from app.services.license_runtime import is_license_runtime_enabled, local_development_license_status

router = APIRouter(prefix="/license", tags=["产品授权"])


@router.get("/status", response_model=BaseResponse)
async def license_status():
    if not is_license_runtime_enabled():
        status = local_development_license_status()
        return BaseResponse.ok(message=str(status["message"]), data=status)

    result = await license_client.status()
    return BaseResponse.ok(
        message=result.message or "授权状态已返回",
        data={
            "ok": result.ok,
            "code": result.code,
            "message": result.message,
            **(result.data or {}),
        },
    )


@router.get("/machine-code", response_model=BaseResponse)
async def machine_code():
    result = await license_client.machine_code()
    return BaseResponse.ok(message=result.message or "机器码已返回", data=result.data)


@router.post("/activate", response_model=BaseResponse)
async def activate_license(payload: dict):
    lic = payload.get("lic") or payload.get("license")
    result = await license_client.activate(lic=lic)
    return BaseResponse.ok(
        message=result.message or "授权激活已处理",
        data={
            "ok": result.ok,
            "code": result.code,
            "message": result.message,
            **(result.data or {}),
        },
    )


@router.post("/transfer", response_model=BaseResponse)
async def transfer_license(current_user=Depends(get_current_superuser)):
    result = await license_client.transfer()
    return BaseResponse.ok(message=result.message or "迁移码已返回", data=result.__dict__)


@router.post("/revoke", response_model=BaseResponse)
async def revoke_license(current_user=Depends(get_current_superuser)):
    result = await license_client.revoke()
    return BaseResponse.ok(message=result.message or "销毁凭证已返回", data=result.__dict__)

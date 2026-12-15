"""系统设置 API"""
from typing import List
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.database import get_db
from app.models import SystemSetting, User
from app.schemas.roles import (
    SystemSettingCreate, SystemSettingUpdate, SystemSettingResponse)
from app.deps import get_current_user, require_permission
from app.exceptions import NotFoundException
from app.schemas_base import BaseResponse
from app.services.license_client import license_client
from app.services.license_runtime import is_license_runtime_enabled, local_development_license_status
from plugins import plugin_manager

router = APIRouter(prefix="/settings", tags=["系统设置"])


@router.get("", response_model=List[SystemSettingResponse])
async def list_settings(
    category: str = None,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """获取系统设置列表"""
    query = select(SystemSetting)
    if category:
        query = query.where(SystemSetting.category == category)
    query = query.order_by(SystemSetting.category, SystemSetting.id)

    result = await db.execute(query)
    settings = result.scalars().all()

    response = []
    for s in settings:
        resp = SystemSettingResponse.model_validate(s)
        if s.is_secret and s.value:
            resp.value = "********"
        response.append(resp)

    return response


@router.get("/categories", response_model=List[str])
async def list_setting_categories(
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """获取设置分类列表"""
    from sqlalchemy import func
    result = await db.execute(
        select(SystemSetting.category).distinct().order_by(SystemSetting.category)
    )
    return [r[0] for r in result.all()]


@router.get("/{setting_id}", response_model=SystemSettingResponse)
async def get_setting(
    setting_id: int,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """获取设置详情"""
    result = await db.execute(select(SystemSetting).where(SystemSetting.id == setting_id))
    setting = result.scalar_one_or_none()
    if not setting:
        raise NotFoundException("SystemSetting", setting_id)

    resp = SystemSettingResponse.model_validate(setting)
    if setting.is_secret and setting.value:
        resp.value = "********"
    return resp


@router.post("", response_model=SystemSettingResponse, status_code=201)
async def create_setting(
    data: SystemSettingCreate,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """创建设置项"""
    setting = SystemSetting(**data.model_dump(), updated_by=current_user.id)
    db.add(setting)
    await db.commit()
    await db.refresh(setting)
    return SystemSettingResponse.model_validate(setting)


@router.put("/{setting_id}", response_model=SystemSettingResponse)
async def update_setting(
    setting_id: int,
    data: SystemSettingUpdate,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """更新设置项"""
    result = await db.execute(select(SystemSetting).where(SystemSetting.id == setting_id))
    setting = result.scalar_one_or_none()
    if not setting:
        raise NotFoundException("SystemSetting", setting_id)

    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(setting, field, value)
    setting.updated_by = current_user.id

    await db.commit()
    await db.refresh(setting)
    return SystemSettingResponse.model_validate(setting)


@router.delete("/{setting_id}", status_code=204)
async def delete_setting(
    setting_id: int,
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """删除设置项"""
    result = await db.execute(select(SystemSetting).where(SystemSetting.id == setting_id))
    setting = result.scalar_one_or_none()
    if not setting:
        raise NotFoundException("SystemSetting", setting_id)

    await db.delete(setting)
    await db.commit()


# --- Notification Preferences ---
@router.get("/notifications/config")
async def get_notification_config(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取当前用户的通知偏好"""
    result = await db.execute(
        select(SystemSetting).where(
            SystemSetting.category == "notification",
            SystemSetting.is_active == True,
        )
    )
    settings = result.scalars().all()

    config = {}
    for s in settings:
        if s.value is not None:
            if s.value_type == "boolean":
                config[s.key] = s.value.lower() in ("true", "1", "yes")
            elif s.value_type == "number":
                config[s.key] = float(s.value) if s.value else 0
            elif s.value_type == "json":
                import json
                try:
                    config[s.key] = json.loads(s.value)
                except:
                    config[s.key] = s.value
            else:
                config[s.key] = s.value

    return config


@router.put("/notifications/config")
async def update_notification_config(
    config_data: dict,
    current_user: User = Depends(require_permission("system.notification.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """更新通知配置"""
    for key, value in config_data.items():
        result = await db.execute(
            select(SystemSetting).where(
                SystemSetting.key == key,
                SystemSetting.category == "notification",
            )
        )
        setting = result.scalar_one_or_none()
        if setting:
            str_value = str(value).lower() if isinstance(value, bool) else str(value)
            setting.value = str_value
            setting.updated_by = current_user.id
        else:
            setting = SystemSetting(
                key=key,
                value=str(value),
                value_type="boolean" if isinstance(value, bool) else "string",
                category="notification",
                updated_by=current_user.id,
            )
            db.add(setting)

    await db.commit()
    return BaseResponse.ok(message="设置已更新")


# --- Webhook Config ---
@router.get("/webhooks")
async def list_webhooks(
    current_user: User = Depends(require_permission("system.notification.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """获取 Webhook 配置列表"""
    result = await db.execute(
        select(SystemSetting).where(
            SystemSetting.category == "webhook",
        ).order_by(SystemSetting.id)
    )
    settings = result.scalars().all()
    return [SystemSettingResponse.model_validate(s) for s in settings]


@router.post("/webhooks")
async def create_webhook(
    data: SystemSettingCreate,
    current_user: User = Depends(require_permission("system.notification.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """创建 Webhook 配置"""
    data.category = "webhook"
    setting = SystemSetting(**data.model_dump(), updated_by=current_user.id)
    db.add(setting)
    await db.commit()
    await db.refresh(setting)
    return SystemSettingResponse.model_validate(setting)


@router.put("/webhooks/{webhook_id}")
async def update_webhook(
    webhook_id: int,
    data: SystemSettingUpdate,
    current_user: User = Depends(require_permission("system.notification.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """更新 Webhook 配置"""
    result = await db.execute(
        select(SystemSetting).where(
            SystemSetting.id == webhook_id,
            SystemSetting.category == "webhook",
        )
    )
    setting = result.scalar_one_or_none()
    if not setting:
        raise NotFoundException("Webhook", webhook_id)

    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(setting, field, value)
    setting.updated_by = current_user.id

    await db.commit()
    await db.refresh(setting)
    return SystemSettingResponse.model_validate(setting)


@router.delete("/webhooks/{webhook_id}", status_code=204)
async def delete_webhook(
    webhook_id: int,
    current_user: User = Depends(require_permission("system.notification.manage", ("system", None))),
    db: AsyncSession = Depends(get_db),
):
    """删除 Webhook 配置"""
    result = await db.execute(
        select(SystemSetting).where(
            SystemSetting.id == webhook_id,
            SystemSetting.category == "webhook",
        )
    )
    setting = result.scalar_one_or_none()
    if not setting:
        raise NotFoundException("Webhook", webhook_id)

    await db.delete(setting)
    await db.commit()


@router.get("/license-status", response_model=BaseResponse)
async def get_license_status(
    current_user: User = Depends(require_permission("system.setting.manage", ("system", None))),
):
    """获取产品授权状态"""
    if not plugin_manager.license_gate_enabled():
        return BaseResponse.ok(message="产品授权插件未启用", data={"ok": True, "plugin_enabled": False})

    if not is_license_runtime_enabled():
        status = local_development_license_status()
        return BaseResponse.ok(message=str(status["message"]), data={**status, "plugin_enabled": True})

    result = await license_client.status()
    return BaseResponse.ok(message=result.message or "授权状态已返回", data=result.__dict__)

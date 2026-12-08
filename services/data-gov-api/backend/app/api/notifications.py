"""通知中心路由 - 扩展版本"""
from typing import List, Optional
from datetime import datetime, time
from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, update
from app.database import get_db
from app.models import User, Notification
from app.models.notification_models import NotificationPreference, NotificationTemplate, NotificationChannelConfig
from app.deps import get_current_user
from app.exceptions import NotFoundException, BadRequestException
from app.schemas import BaseResponse
from app.schemas_base import NotificationInboxItemDTO
from services.file_storage import file_storage
from services.ontology_package.export_feedback import export_failure_message, export_failure_reason

router = APIRouter(prefix="/notifications", tags=["通知中心"])
center_router = APIRouter(prefix="/notification-center", tags=["通知中心"])


# ========== Schema 定义 ==========

class NotificationResponse(BaseModel):
    """通知响应"""
    id: int
    user_id: int
    type: str
    title: str
    message: Optional[str] = None
    channel: str = "in_app"
    priority: str = "P3"
    status: str = "pending"
    is_read: bool = False
    related_type: Optional[str] = None
    related_id: Optional[int] = None
    context_data: Optional[dict] = None
    error_message: Optional[str] = None
    created_at: datetime
    sent_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class NotificationUnreadCount(BaseModel):
    """未读数量响应"""
    count: int


class NotificationPreferenceUpdate(BaseModel):
    """通知偏好更新"""
    enabled: Optional[bool] = None
    quiet_hours_enabled: Optional[bool] = None
    quiet_hours_start: Optional[str] = None
    quiet_hours_end: Optional[str] = None
    max_per_hour: Optional[int] = None
    max_per_day: Optional[int] = None
    channels: Optional[dict] = None
    filters: Optional[dict] = None


class NotificationPreferenceResponse(BaseModel):
    """通知偏好响应"""
    enabled: bool
    quiet_hours_enabled: bool
    quiet_hours_start: Optional[str] = None
    quiet_hours_end: Optional[str] = None
    max_per_hour: int
    max_per_day: int
    channels: dict
    filters: dict


class NotificationTemplateResponse(BaseModel):
    """通知模板响应"""
    id: int
    name: str
    type: str
    channel: str
    subject: Optional[str] = None
    content: str
    variables: Optional[dict] = None
    is_active: bool

    class Config:
        from_attributes = True


class NotificationStatisticsResponse(BaseModel):
    """通知统计响应"""
    total: int
    unread: int
    by_type: dict
    by_priority: dict
    by_channel: dict


def _package_failure_text(notification: Notification) -> str | None:
    if notification.related_type != "ontology_package" or notification.status != "failed":
        return None
    project = (notification.context_data or {}).get("project_name") or (notification.context_data or {}).get("project_id")
    return export_failure_message(project, notification.error_message or notification.message)


def _to_notification_inbox_item(notification: Notification) -> NotificationInboxItemDTO:
    """转换为通知中心聚合项。"""
    context = dict(notification.context_data or {})
    return NotificationInboxItemDTO(
        notification_id=str(notification.id),
        notification_type=notification.type,
        title=notification.title,
        message_summary=_package_failure_text(notification) or notification.message,
        source_module=context.get("source_module") or context.get("module") or notification.related_type or "system",
        project_id=context.get("project_id"),
        project_name=context.get("project_name"),
        is_read=notification.is_read,
        related_resource_type=notification.related_type,
        related_resource_id=str(notification.related_id) if notification.related_id is not None else None,
        jump_target=context.get("jump_target"),
        context_data=context,
        created_at=notification.created_at,
    )


class NotificationChannelConfigResponse(BaseModel):
    """渠道配置响应"""
    id: int
    name: str
    type: str
    is_enabled: bool
    priority: int

    class Config:
        from_attributes = True


def _serialize_notification(notification: Notification) -> dict:
    payload = NotificationResponse.model_validate(notification).model_dump(mode="json")
    failure_text = _package_failure_text(notification)
    if failure_text:
        payload["message"] = failure_text
        payload["error_message"] = None
    return payload


def _serialize_notification_list(notifications: List[Notification]) -> dict:
    items = [_serialize_notification(item) for item in notifications]
    return {
        "items": items,
        "notifications": items,
        "total": len(items),
    }


def _serialize_preference(preference: Optional[NotificationPreference]) -> dict:
    if not preference:
        return NotificationPreferenceResponse(
            enabled=True,
            quiet_hours_enabled=False,
            quiet_hours_start=None,
            quiet_hours_end=None,
            max_per_hour=10,
            max_per_day=50,
            channels={"in_app": True, "wecom": False, "email": False},
            filters={"exclude_priorities": [], "exclude_types": []}
        ).model_dump(mode="json")

    return NotificationPreferenceResponse(
        enabled=preference.enabled,
        quiet_hours_enabled=preference.quiet_hours_enabled,
        quiet_hours_start=str(preference.quiet_hours_start) if preference.quiet_hours_start else None,
        quiet_hours_end=str(preference.quiet_hours_end) if preference.quiet_hours_end else None,
        max_per_hour=preference.max_per_hour,
        max_per_day=preference.max_per_day,
        channels=preference.channels or {"in_app": True, "wecom": False, "email": False},
        filters=preference.filters or {"exclude_priorities": [], "exclude_types": []}
    ).model_dump(mode="json")


# ========== 通知查询接口 ==========

@router.get("", response_model=BaseResponse)
async def list_notifications(
    is_read: Optional[bool] = None,
    notification_type: Optional[str] = Query(None, alias="type"),
    priority: Optional[str] = None,
    channel: Optional[str] = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取通知列表 - 支持多维度筛选"""
    query = select(Notification).where(Notification.user_id == current_user.id)

    if is_read is not None:
        query = query.where(Notification.is_read == is_read)

    if notification_type:
        query = query.where(Notification.type == notification_type)

    if priority:
        query = query.where(Notification.priority == priority)

    if channel:
        query = query.where(Notification.channel == channel)

    query = query.order_by(Notification.created_at.desc()).offset(offset).limit(limit)

    result = await db.execute(query)
    notifications = result.scalars().all()

    return BaseResponse.ok(data=_serialize_notification_list(notifications))


async def _list_notification_center_items(
    is_read: Optional[bool] = None,
    notification_type: Optional[str] = Query(None, alias="type"),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """通知中心聚合列表。"""
    query = select(Notification).where(Notification.user_id == current_user.id)
    if is_read is not None:
        query = query.where(Notification.is_read == is_read)
    if notification_type:
        query = query.where(Notification.type == notification_type)
    query = query.order_by(Notification.created_at.desc()).offset(offset).limit(limit)
    result = await db.execute(query)
    rows = result.scalars().all()
    payload = [_to_notification_inbox_item(item).model_dump() for item in rows]
    return BaseResponse.ok(message="通知中心列表已查询", data={"items": payload, "total": len(payload)})


router.add_api_route("/center/items", _list_notification_center_items, methods=["GET"], response_model=BaseResponse)
center_router.add_api_route("/items", _list_notification_center_items, methods=["GET"], response_model=BaseResponse)


@router.get("/unread-count", response_model=BaseResponse)
async def get_unread_count(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取未读通知数"""
    result = await db.execute(
        select(func.count(Notification.id)).where(
            Notification.user_id == current_user.id,
            Notification.is_read == False
        )
    )
    count = result.scalar() or 0

    return BaseResponse.ok(data=NotificationUnreadCount(count=count).model_dump())

@router.get("/statistics", response_model=BaseResponse)
async def get_notification_statistics(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取通知统计信息"""
    # 总数
    total_result = await db.execute(
        select(func.count(Notification.id))
        .where(Notification.user_id == current_user.id)
    )
    total = total_result.scalar() or 0

    # 未读数
    unread_result = await db.execute(
        select(func.count(Notification.id))
        .where(
            Notification.user_id == current_user.id,
            Notification.is_read == False
        )
    )
    unread = unread_result.scalar() or 0

    # 按类型统计
    type_result = await db.execute(
        select(Notification.type, func.count(Notification.id))
        .where(Notification.user_id == current_user.id)
        .group_by(Notification.type)
    )
    by_type = {row[0]: row[1] for row in type_result.all()}

    # 按优先级统计
    priority_result = await db.execute(
        select(Notification.priority, func.count(Notification.id))
        .where(Notification.user_id == current_user.id)
        .group_by(Notification.priority)
    )
    by_priority = {row[0]: row[1] for row in priority_result.all()}

    # 按渠道统计
    channel_result = await db.execute(
        select(Notification.channel, func.count(Notification.id))
        .where(Notification.user_id == current_user.id)
        .group_by(Notification.channel)
    )
    by_channel = {row[0]: row[1] for row in channel_result.all()}

    return BaseResponse.ok(
        data=NotificationStatisticsResponse(
            total=total,
            unread=unread,
            by_type=by_type,
            by_priority=by_priority,
            by_channel=by_channel
        ).model_dump()
    )


@router.get("/preferences", response_model=BaseResponse)
async def get_notification_preferences(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取用户通知配置"""
    result = await db.execute(
        select(NotificationPreference)
        .where(NotificationPreference.user_id == current_user.id)
    )
    pref = result.scalar_one_or_none()

    return BaseResponse.ok(data=_serialize_preference(pref))


@router.get("/by-type/{notification_type}", response_model=BaseResponse)
async def get_notifications_by_type(
    notification_type: str,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """按类型获取通知"""
    result = await db.execute(
        select(Notification)
        .where(
            Notification.user_id == current_user.id,
            Notification.type == notification_type
        )
        .order_by(Notification.created_at.desc())
        .offset(offset)
        .limit(limit)
    )
    notifications = result.scalars().all()

    return BaseResponse.ok(data=_serialize_notification_list(notifications))


@router.get("/{notification_id}/download")
async def download_notification_attachment(
    notification_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """下载通知关联的持久化附件（如本体迁移包）。"""
    result = await db.execute(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.user_id == current_user.id,
        )
    )
    notification = result.scalar_one_or_none()
    if not notification:
        raise NotFoundException("Notification", notification_id)

    attachment = dict(notification.context_data or {}).get("attachment")
    if not isinstance(attachment, dict):
        raise BadRequestException("该通知没有可下载的附件")
    stored_path = str(attachment.get("path") or "").strip()
    filename = str(attachment.get("filename") or "download.bin").strip()
    if not stored_path:
        raise BadRequestException("该通知没有可下载的附件")
    try:
        file_path = file_storage.resolve_file_path(stored_path)
    except ValueError as exc:
        raise BadRequestException("通知附件路径无效") from exc
    if not file_path.is_file():
        raise NotFoundException("NotificationAttachment", notification_id)

    notification.is_read = True
    await db.commit()
    return FileResponse(
        path=str(file_path),
        filename=filename,
        media_type="application/octet-stream",
    )


@router.get("/{notification_id}", response_model=BaseResponse)
async def get_notification(
    notification_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取通知详情 - REQ-NTF-014"""
    result = await db.execute(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.user_id == current_user.id
        )
    )
    notification = result.scalar_one_or_none()
    if not notification:
        raise NotFoundException("Notification", notification_id)
    payload = _serialize_notification(notification)
    if notification.related_type == "ontology_package" and notification.status == "failed":
        context = notification.context_data or {}
        payload["failure_detail"] = {
            "reason": export_failure_reason(notification.error_message or notification.message),
            "task_id": context.get("task_id"),
        }
    return BaseResponse.ok(data=payload)


# ========== 通知操作接口 ==========

@router.post("/{notification_id}/read")
async def mark_as_read(
    notification_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """标记单条为已读"""
    result = await db.execute(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.user_id == current_user.id
        )
    )
    notification = result.scalar_one_or_none()

    if not notification:
        raise NotFoundException("Notification", notification_id)

    notification.is_read = True
    await db.commit()

    return BaseResponse.ok(message="通知已标记为已读")


@router.post("/mark-all-read")
async def mark_all_as_read(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """全部标记为已读"""
    await db.execute(
        update(Notification)
        .where(
            Notification.user_id == current_user.id,
            Notification.is_read == False
        )
        .values(is_read=True)
    )
    await db.commit()

    return BaseResponse.ok(message="所有通知已标记为已读")


@router.delete("/{notification_id}", status_code=204)
async def delete_notification(
    notification_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """删除通知"""
    result = await db.execute(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.user_id == current_user.id
        )
    )
    notification = result.scalar_one_or_none()

    if not notification:
        raise NotFoundException("Notification", notification_id)

    attachment = dict(notification.context_data or {}).get("attachment")
    attachment_path = (
        str(attachment.get("path") or "").strip()
        if isinstance(attachment, dict)
        else ""
    )
    await db.delete(notification)
    await db.commit()
    if attachment_path:
        await file_storage.delete_file(attachment_path)


# ========== 用户偏好配置接口 ==========

@router.put("/preferences", response_model=BaseResponse)
async def update_notification_preferences(
    preferences: NotificationPreferenceUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """更新用户通知配置"""
    result = await db.execute(
        select(NotificationPreference)
        .where(NotificationPreference.user_id == current_user.id)
    )
    pref = result.scalar_one_or_none()

    if not pref:
        pref = NotificationPreference(user_id=current_user.id)
        db.add(pref)

    # 更新字段
    if preferences.enabled is not None:
        pref.enabled = preferences.enabled
    if preferences.quiet_hours_enabled is not None:
        pref.quiet_hours_enabled = preferences.quiet_hours_enabled
    if preferences.quiet_hours_start is not None:
        pref.quiet_hours_start = time.fromisoformat(preferences.quiet_hours_start)
    if preferences.quiet_hours_end is not None:
        pref.quiet_hours_end = time.fromisoformat(preferences.quiet_hours_end)
    if preferences.max_per_hour is not None:
        pref.max_per_hour = preferences.max_per_hour
    if preferences.max_per_day is not None:
        pref.max_per_day = preferences.max_per_day
    if preferences.channels is not None:
        pref.channels = preferences.channels
    if preferences.filters is not None:
        pref.filters = preferences.filters

    await db.commit()
    await db.refresh(pref)

    return BaseResponse.ok(message="通知偏好已更新", data=_serialize_preference(pref))


# ========== 消息模板接口（管理员） ==========

@router.get("/templates", response_model=List[NotificationTemplateResponse])
async def list_notification_templates(
    notification_type: Optional[str] = Query(None, alias="type"),
    channel: Optional[str] = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取通知模板列表"""
    query = select(NotificationTemplate).where(NotificationTemplate.is_active == True)

    if notification_type:
        query = query.where(NotificationTemplate.type == notification_type)
    if channel:
        query = query.where(NotificationTemplate.channel == channel)

    result = await db.execute(query)
    templates = result.scalars().all()

    return [NotificationTemplateResponse.model_validate(t) for t in templates]


# ========== 渠道配置接口（管理员） ==========

@router.get("/channels", response_model=List[NotificationChannelConfigResponse])
async def list_notification_channels(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """获取通知渠道配置列表"""
    result = await db.execute(
        select(NotificationChannelConfig)
        .order_by(NotificationChannelConfig.priority.desc())
    )
    channels = result.scalars().all()

    return [NotificationChannelConfigResponse.model_validate(c) for c in channels]


class ChannelConfigUpdate(BaseModel):
    """渠道配置更新"""
    is_enabled: Optional[bool] = None
    priority: Optional[int] = None
    config: Optional[dict] = None


@router.put("/channels/{channel_name}")
async def update_notification_channel(
    channel_name: str,
    config_update: ChannelConfigUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """更新通知渠道配置"""
    # 检查管理员权限
    if not current_user.is_superuser:
        raise BadRequestException("Only administrators can update channel configurations")

    result = await db.execute(
        select(NotificationChannelConfig)
        .where(NotificationChannelConfig.name == channel_name)
    )
    channel = result.scalar_one_or_none()

    if not channel:
        raise NotFoundException("NotificationChannel", channel_name)

    if config_update.is_enabled is not None:
        channel.is_enabled = config_update.is_enabled
    if config_update.priority is not None:
        channel.priority = config_update.priority
    if config_update.config is not None:
        channel.config = config_update.config

    await db.commit()

    return BaseResponse.ok(message="通知渠道已更新")

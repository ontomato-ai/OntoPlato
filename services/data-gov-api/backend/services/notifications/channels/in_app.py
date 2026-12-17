"""站内信渠道适配器"""
from typing import Dict, Any
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.database import AsyncSessionLocal
from app.models import Notification, User
from app.log_config import get_logger
from .base import ChannelHandler

logger = get_logger(__name__)


class InAppHandler(ChannelHandler):
    """站内信渠道处理器 - 直接写入数据库并推送 WebSocket"""

    async def send(
        self,
        user_id: int,
        title: str,
        content: str,
        context_data: Dict[str, Any] = None,
        **kwargs
    ) -> bool:
        """发送站内信"""
        try:
            notification_id = kwargs.get('notification_id')
            event_type = kwargs.get('event_type', 'system')
            related_type = kwargs.get('related_type')
            related_id = kwargs.get('related_id')
            priority = kwargs.get('priority', 'P3')

            async with AsyncSessionLocal() as db:
                # 如果没有传入 notification_id，则创建
                if not notification_id:
                    notification = Notification(
                        user_id=user_id,
                        type=event_type,
                        title=title,
                        message=content,
                        channel='in_app',
                        priority=priority,
                        context_data=context_data,
                        related_type=related_type,
                        related_id=related_id,
                        status='delivered',
                        delivered_at=datetime.now()
                    )
                    db.add(notification)
                    await db.commit()
                    await db.refresh(notification)
                    notification_id = notification.id
                else:
                    # 更新已有通知状态
                    result = await db.execute(
                        select(Notification).where(Notification.id == notification_id)
                    )
                    notification = result.scalar_one_or_none()
                    if notification:
                        notification.status = 'delivered'
                        notification.delivered_at = datetime.now()
                        await db.commit()

                # 通过 WebSocket 推送给前端
                await self._push_websocket(
                    user_id=user_id,
                    notification_id=notification_id,
                    title=title,
                    content=content,
                    notification_type=event_type,
                    related_type=related_type,
                    related_id=related_id,
                    priority=priority,
                    context_data=context_data or {},
                )

                logger.info(f"In-app notification sent to user {user_id}")
                return True

        except Exception as e:
            logger.exception(f"Failed to send in-app notification: {e}")
            return False

    async def _push_websocket(
        self,
        user_id: int,
        notification_id: int,
        title: str,
        content: str,
        notification_type: str,
        related_type: str = None,
        related_id: int = None,
        priority: str = None,
        context_data: Dict[str, Any] = None,
    ):
        """通过 WebSocket 推送"""
        try:
            from app.api.websocket import user_connection_manager

            # 通过 WebSocket 发送通知
            await user_connection_manager.broadcast_notification(
                user_id=user_id,
                notification_id=notification_id,
                title=title,
                content=content,
                notification_type=notification_type,
                related_type=related_type,
                related_id=related_id,
                priority=priority,
                context_data=context_data or {},
                project_id=(context_data or {}).get("project_id"),
                project_name=(context_data or {}).get("project_name"),
                jump_target=(context_data or {}).get("jump_target"),
            )
            logger.debug(f"WebSocket push for notification {notification_id}")
        except Exception as e:
            logger.debug(f"WebSocket push failed (normal if no active connection): {e}")

    async def validate_config(self, config: Dict[str, Any]) -> bool:
        """站内信无需配置验证"""
        return True

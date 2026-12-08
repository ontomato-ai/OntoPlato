"""通知核心服务 - 负责调度和协调"""
from typing import List, Dict, Any, Optional
from enum import Enum
from datetime import datetime, timedelta
import json

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_
from app.log_config import get_logger
from app.models import Notification, ProjectMember, User
from app.time_utils import utc_now
from app.models.notification_models import NotificationPreference

logger = get_logger(__name__)


class NotificationChannel(str, Enum):
    """通知渠道"""
    IN_APP = "in_app"      # 站内信
    WECOM = "wecom"        # 企业微信
    EMAIL = "email"        # 邮件


class NotificationPriority(str, Enum):
    """通知优先级"""
    P1 = "P1"       # 紧急
    P2 = "P2"         # 高
    P3 = "P3"       # 普通
    P4 = "P4"          # 低


class NotificationStatus(str, Enum):
    """通知状态"""
    PENDING = "pending"
    QUEUED = "queued"
    SENT = "sent"
    DELIVERED = "delivered"
    FAILED = "failed"


class NotificationEvent:
    """通知事件"""
    def __init__(
        self,
        user_id: int,
        event_type: str,
        title: str,
        message: str,
        channel: NotificationChannel = NotificationChannel.IN_APP,
        priority: NotificationPriority = NotificationPriority.P3,
        related_type: str = None,
        related_id: int = None,
        context_data: Dict[str, Any] = None,
        **kwargs
    ):
        self.user_id = user_id
        self.event_type = event_type
        self.title = title
        self.message = message
        self.channel = channel
        self.priority = priority
        self.related_type = related_type
        self.related_id = related_id
        self.context_data = context_data or {}
        self.metadata = kwargs
        self.created_at = datetime.now()

    def to_dict(self) -> dict:
        """转换为字典"""
        return {
            "user_id": self.user_id,
            "event_type": self.event_type,
            "title": self.title,
            "message": self.message,
            "channel": self.channel.value if isinstance(self.channel, NotificationChannel) else self.channel,
            "priority": self.priority.value if isinstance(self.priority, NotificationPriority) else self.priority,
            "related_type": self.related_type,
            "related_id": self.related_id,
            "context_data": self.context_data,
            "created_at": self.created_at.isoformat()
        }


class NotificationService:
    """通知核心服务"""

    def __init__(self):
        self.handlers: Dict[NotificationChannel, Any] = {}
        self.queue = None  # Redis 队列，由 worker 使用

    def register_handler(self, channel: NotificationChannel, handler: Any):
        """注册渠道处理器"""
        self.handlers[channel] = handler
        logger.info(f"Registered handler for channel: {channel.value}")

    async def send_to_user(
        self,
        user_id: int,
        notification_type: str,
        title: str,
        message: str,
        related_type: str = None,
        related_id: int = None,
        db: AsyncSession = None,
    ) -> Optional[Notification]:
        """发送站内通知给单个用户。"""
        event = NotificationEvent(
            user_id=user_id,
            event_type=notification_type,
            title=title,
            message=message,
            channel=NotificationChannel.IN_APP,
            related_type=related_type,
            related_id=related_id,
        )
        return await self.send(event, db=db)

    async def send_to_project(
        self,
        project_id: int,
        notification_type: str,
        title: str,
        message: str,
        related_type: str = None,
        related_id: int = None,
        exclude_user_id: int = None,
        db: AsyncSession = None,
    ):
        """发送站内通知给项目成员。"""
        result = await db.execute(select(ProjectMember).where(ProjectMember.project_id == project_id))
        members = result.scalars().all()
        notifications = []
        for member in members:
            if exclude_user_id and member.user_id == exclude_user_id:
                continue
            notification = await self.send_to_user(
                user_id=member.user_id,
                notification_type=notification_type,
                title=title,
                message=message,
                related_type=related_type,
                related_id=related_id,
                db=db,
            )
            if notification is not None:
                notifications.append(notification)
        return notifications

    async def stage_project_in_app(
        self, *, project_id: int, notification_type: str, title: str, message: str,
        related_type: str, related_id: int, context_data: dict[str, Any], db: AsyncSession,
    ) -> None:
        """创建随业务事务提交的站内信，沿用项目成员和用户通知设置。"""
        recipients = await db.scalars(
            select(ProjectMember.user_id).join(User, User.id == ProjectMember.user_id).where(
                ProjectMember.project_id == project_id, User.status == "active",
            )
        )
        for user_id in recipients:
            event = NotificationEvent(
                user_id=user_id, event_type=notification_type, title=title, message=message,
                related_type=related_type, related_id=related_id, context_data=context_data,
            )
            preferences = await self.get_user_preferences(user_id, db)
            if preferences:
                if not preferences.enabled or not await self.check_rate_limit(user_id, preferences, db):
                    continue
                if preferences.quiet_hours_enabled and self._is_in_quiet_hours(preferences):
                    continue
                if event.priority.value in (preferences.filters or {}).get("exclude_priorities", []):
                    continue
                if (preferences.channels or {}).get(NotificationChannel.IN_APP.value) is False:
                    continue
            rendered = await self._render_message(event, db)
            db.add(Notification(
                user_id=user_id, type=notification_type, title=rendered["title"][:200],
                message=rendered["content"], related_type=related_type, related_id=related_id,
                context_data=context_data, channel=NotificationChannel.IN_APP.value,
                priority=event.priority.value, status=NotificationStatus.DELIVERED.value,
                delivered_at=utc_now(),
            ))

    async def send_modeling_progress(
        self,
        project_id: int,
        task_id: str,
        progress: int,
        step: str,
        metadata: Dict[str, Any] = None,
    ):
        """通过 WebSocket 发送本体建模进度。"""
        from app.api.websocket import manager

        await manager.broadcast(
            project_id=str(project_id),
            message={
                "type": "modeling_progress",
                "task_id": task_id,
                "progress": progress,
                "step": step,
                "timestamp": datetime.now().isoformat(),
                "metadata": metadata or {},
            },
            event_type="modeling_progress",
        )

    async def send_modeling_completed(
        self,
        project_id: int,
        task_id: str,
        ontology_id: int,
        quality_score: float,
        summary: Dict[str, Any] = None,
    ):
        """通过 WebSocket 发送本体建模完成通知。"""
        from app.api.websocket import manager

        await manager.broadcast(
            project_id=str(project_id),
            message={
                "type": "modeling_completed",
                "task_id": task_id,
                "ontology_id": ontology_id,
                "quality_score": quality_score,
                "summary": summary or {},
                "timestamp": datetime.now().isoformat(),
            },
            event_type="modeling_completed",
        )

    async def send_modeling_failed(
        self,
        project_id: int,
        task_id: str,
        error_message: str,
        error_details: Dict[str, Any] = None,
    ):
        """通过 WebSocket 发送本体建模失败通知。"""
        from app.api.websocket import manager

        await manager.broadcast(
            project_id=str(project_id),
            message={
                "type": "modeling_failed",
                "task_id": task_id,
                "error_message": error_message,
                "error_details": error_details or {},
                "timestamp": datetime.now().isoformat(),
            },
            event_type="modeling_failed",
        )

    async def send(self, event: NotificationEvent, db: AsyncSession = None):
        """发送通知 - 主入口

        Args:
            event: 通知事件
            db: 数据库会话
        """
        try:
            # 1. 检查用户配置
            preferences = await self.get_user_preferences(event.user_id, db)
            if preferences and not preferences.enabled:
                logger.info(f"Notifications disabled for user {event.user_id}")
                return None

            # 2. 去重检查
            if await self.is_duplicate(event, db):
                logger.info(f"Duplicate notification skipped: {event.title}")
                return None

            # 3. 频率控制检查
            if preferences and not await self.check_rate_limit(event.user_id, preferences, db):
                logger.warning(f"Rate limit exceeded for user {event.user_id}")
                return None

            # 4. 免打扰时段检查
            if preferences and preferences.quiet_hours_enabled:
                if self._is_in_quiet_hours(preferences):
                    logger.info(f"User {event.user_id} is in quiet hours, deferring notification")
                    # 可以加入延迟队列，这里简化为直接跳过
                    return None

            # 5. 优先级过滤
            if preferences and preferences.filters:
                excluded_priorities = preferences.filters.get('exclude_priorities', [])
                event_priority = event.priority.value if isinstance(event.priority, NotificationPriority) else event.priority
                if event_priority in excluded_priorities:
                    logger.info(f"Notification filtered by priority: {event_priority}")
                    return None

            # 6. 渲染消息
            rendered = await self._render_message(event, db)

            # 7. 选择渠道
            channels = self._select_channels(event, preferences)

            # 8. 发送通知
            notification = None
            for channel in channels:
                result = await self._send_via_channel(
                    channel=channel,
                    user_id=event.user_id,
                    title=rendered.get('title', event.title),
                    content=rendered.get('content', event.message),
                    event=event,
                    db=db
                )
                if result and notification is None:
                    notification = result

            return notification

        except Exception as e:
            logger.exception(f"Failed to send notification: {e}")
            raise

    async def _send_via_channel(
        self,
        channel: NotificationChannel,
        user_id: int,
        title: str,
        content: str,
        event: NotificationEvent,
        db: AsyncSession
    ) -> Optional[Notification]:
        """通过指定渠道发送通知"""
        try:
            # 写入数据库
            notification = Notification(
                user_id=user_id,
                type=event.event_type,
                title=title,
                message=content,
                channel=channel.value,
                priority=event.priority.value if isinstance(event.priority, NotificationPriority) else event.priority,
                related_type=event.related_type,
                related_id=event.related_id,
                context_data=event.context_data,
                status=NotificationStatus.PENDING.value
            )
            db.add(notification)
            await db.flush()

            # 如果是站内信，直接标记为已送达
            if channel == NotificationChannel.IN_APP:
                handler = self.handlers.get(channel)
                if handler:
                    success = await handler.send(
                        user_id=user_id,
                        title=title,
                        content=content,
                        context_data=event.context_data,
                        event_type=event.event_type,
                        related_type=event.related_type,
                        related_id=event.related_id,
                        priority=event.priority.value if isinstance(event.priority, NotificationPriority) else event.priority,
                        notification_id=notification.id
                    )
                    if success:
                        notification.status = NotificationStatus.DELIVERED.value
                        notification.delivered_at = datetime.now()
                        await db.commit()
                        await db.refresh(notification)

                        # 尝试 WebSocket 推送
                        await self._push_websocket(user_id, notification.id, title, content)
                        return notification

            # 其他渠道加入队列异步处理
            notification.status = NotificationStatus.QUEUED.value
            await db.commit()

            # 加入 Redis 队列
            await self._enqueue_to_redis(notification, channel, event)

            return notification

        except Exception as e:
            logger.exception(f"Failed to send via channel {channel.value}: {e}")
            raise

    async def _enqueue_to_redis(self, notification: Notification, channel: NotificationChannel, event: NotificationEvent):
        """将通知加入 Redis 队列"""
        try:
            import redis.asyncio as redis
            from app.config import settings

            r = redis.from_url(settings.REDIS_URL)
            message = {
                "notification_id": notification.id,
                "channel": channel.value,
                "event": event.to_dict(),
                "enqueued_at": datetime.now().isoformat()
            }
            await r.lpush("notifications:queue", json.dumps(message))
            await r.aclose()

        except Exception as e:
            logger.exception(f"Failed to enqueue notification: {e}")

    async def _push_websocket(self, user_id: int, notification_id: int, title: str, content: str):
        """通过 WebSocket 推送通知"""
        try:
            from app.api.websocket import user_connection_manager

            # 通过 WebSocket 发送通知
            await user_connection_manager.broadcast_notification(
                user_id=user_id,
                notification_id=notification_id,
                title=title,
                content=content,
                notification_type="system"
            )
        except Exception as e:
            logger.debug(f"WebSocket push failed (normal if no active connection): {e}")

    async def get_user_preferences(self, user_id: int, db: AsyncSession) -> Optional[NotificationPreference]:
        """获取用户通知配置"""
        try:
            result = await db.execute(
                select(NotificationPreference).where(NotificationPreference.user_id == user_id)
            )
            return result.scalar_one_or_none()
        except Exception as e:
            logger.warning(f"Failed to get user preferences: {e}")
            return None

    async def is_duplicate(self, event: NotificationEvent, db: AsyncSession) -> bool:
        """检查是否重复通知（5分钟内的相同通知）"""
        try:
            time_threshold = datetime.now() - timedelta(minutes=5)
            result = await db.execute(
                select(func.count(Notification.id)).where(
                    and_(
                        Notification.user_id == event.user_id,
                        Notification.title == event.title,
                        Notification.created_at >= time_threshold
                    )
                )
            )
            count = result.scalar() or 0
            return count > 0
        except Exception as e:
            logger.warning(f"Failed to check duplicate: {e}")
            return False

    async def check_rate_limit(self, user_id: int, preferences: NotificationPreference, db: AsyncSession) -> bool:
        """检查频率限制"""
        try:
            now = datetime.now()
            hour_ago = now - timedelta(hours=1)
            day_ago = now - timedelta(days=1)

            # 每小时限制
            hour_result = await db.execute(
                select(func.count(Notification.id)).where(
                    and_(
                        Notification.user_id == user_id,
                        Notification.created_at >= hour_ago
                    )
                )
            )
            hour_count = hour_result.scalar() or 0

            if hour_count >= preferences.max_per_hour:
                return False

            # 每天限制
            day_result = await db.execute(
                select(func.count(Notification.id)).where(
                    and_(
                        Notification.user_id == user_id,
                        Notification.created_at >= day_ago
                    )
                )
            )
            day_count = day_result.scalar() or 0

            return day_count < preferences.max_per_day

        except Exception as e:
            logger.warning(f"Failed to check rate limit: {e}")
            return True  # 出错时放行

    def _is_in_quiet_hours(self, preferences: NotificationPreference) -> bool:
        """检查是否在免打扰时段"""
        if not preferences.quiet_hours_start or not preferences.quiet_hours_end:
            return False

        now = datetime.now().time()
        start = preferences.quiet_hours_start
        end = preferences.quiet_hours_end

        if start <= end:
            return start <= now <= end
        else:
            # 跨天情况，如 22:00 - 08:00
            return now >= start or now <= end

    async def _render_message(self, event: NotificationEvent, db: AsyncSession) -> Dict[str, str]:
        """渲染消息模板"""
        try:
            from app.models.notification_models import NotificationTemplate

            result = await db.execute(
                select(NotificationTemplate).where(
                    NotificationTemplate.type == event.event_type,
                    NotificationTemplate.channel == event.channel.value if isinstance(event.channel, NotificationChannel) else event.channel,
                    NotificationTemplate.is_active == True
                )
            )
            template = result.scalar_one_or_none()

            if not template:
                return {"title": event.title, "content": event.message}

            # 变量替换
            content = template.content
            for key, value in event.context_data.items():
                content = content.replace(f"{{{key}}}", str(value))

            title = template.subject or event.title
            for key, value in event.context_data.items():
                title = title.replace(f"{{{key}}}", str(value))

            return {"title": title, "content": content}

        except Exception as e:
            logger.warning(f"Failed to render message: {e}")
            return {"title": event.title, "content": event.message}

    def _select_channels(self, event: NotificationEvent, preferences: Optional[NotificationPreference]) -> List[NotificationChannel]:
        """根据配置选择渠道"""
        if preferences and preferences.channels:
            enabled_channels = []
            for channel_str, enabled in preferences.channels.items():
                if enabled:
                    try:
                        enabled_channels.append(NotificationChannel(channel_str))
                    except ValueError:
                        pass

            if enabled_channels:
                # 如果用户配置了渠道，使用用户配置的
                if event.channel in enabled_channels:
                    return [event.channel]
                return enabled_channels

        # 默认返回站内信
        return [NotificationChannel.IN_APP]


# 全局实例
notification_service = NotificationService()

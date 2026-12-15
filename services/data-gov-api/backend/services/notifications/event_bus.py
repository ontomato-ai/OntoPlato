"""通知事件总线 - 实现业务模块与通知模块的解耦"""
from typing import Callable, Dict, List, Optional
from dataclasses import dataclass, field
from enum import Enum
import asyncio

from app.log_config import get_logger

logger = get_logger(__name__)


class EventType(str, Enum):
    """事件类型"""
    # 任务事件
    TASK_STARTED = "task_started"
    TASK_COMPLETED = "task_completed"
    TASK_FAILED = "task_failed"
    TASK_CANCELLED = "task_cancelled"

    # 质量评估
    QUALITY_ASSESSMENT_COMPLETED = "quality_assessment_completed"

    # 系统事件
    SYSTEM_ALERT = "system_alert"


@dataclass
class NotificationEvent:
    """通知事件"""
    event_type: EventType
    user_id: int
    title: str
    message: str
    channel: str = "in_app"
    priority: str = "P3"
    related_type: Optional[str] = None
    related_id: Optional[int] = None
    context_data: dict = field(default_factory=dict)


class EventBus:
    """事件总线 - 发布订阅模式"""

    def __init__(self):
        self._subscribers: Dict[EventType, List[Callable]] = {}
        self._notification_service = None
        self._initialized = False

    def set_notification_service(self, service):
        """设置通知服务"""
        self._notification_service = service
        logger.info("Notification service registered with event bus")

    def subscribe(self, event_type: EventType, handler: Callable):
        """订阅事件"""
        if event_type not in self._subscribers:
            self._subscribers[event_type] = []
        self._subscribers[event_type].append(handler)
        logger.info(f"Subscribed handler to event: {event_type.value}")

    def unsubscribe(self, event_type: EventType, handler: Callable):
        """取消订阅"""
        if event_type in self._subscribers:
            self._subscribers[event_type].remove(handler)
            logger.info(f"Unsubscribed handler from event: {event_type.value}")

    def publish(self, event: NotificationEvent):
        """发布事件 - 异步执行所有处理器"""
        event_type = event.event_type
        handlers = self._subscribers.get(event_type, [])

        if not handlers:
            logger.debug(f"No handlers for event: {event_type.value}")
            return

        logger.info(f"Publishing event: {event_type.value} for user {event.user_id}")

        # 异步执行所有处理器
        for handler in handlers:
            try:
                # 如果是协程，直接创建任务
                if asyncio.iscoroutinefunction(handler):
                    asyncio.create_task(self._safe_handler(handler, event))
                else:
                    # 同步函数也在线程池执行
                    loop = asyncio.get_event_loop()
                    loop.run_in_executor(None, handler, event)
            except Exception as e:
                logger.exception(f"Handler error for {event_type.value}: {e}")

    async def _safe_handler(self, handler: Callable, event: NotificationEvent):
        """安全执行处理器"""
        try:
            await handler(event)
        except Exception as e:
            logger.exception(f"Handler exception for {event.event_type.value}: {e}")

    def get_subscribers(self, event_type: EventType) -> List[Callable]:
        """获取事件的所有订阅者"""
        return self._subscribers.get(event_type, [])


# 全局事件总线实例
event_bus = EventBus()


def on_event(event_type: EventType):
    """事件处理器装饰器"""
    def decorator(func: Callable):
        event_bus.subscribe(event_type, func)
        return func
    return decorator


# ========== 事件处理器实现 ==========

@on_event(EventType.TASK_STARTED)
async def handle_task_started(event: NotificationEvent):
    """处理任务开始事件"""
    if not event_bus._notification_service:
        logger.warning("Notification service not available")
        return

    try:
        from services.notifications.notification_service import (
            notification_service,
            NotificationEvent as ServiceEvent,
            NotificationChannel,
            NotificationPriority
        )

        # 转换事件
        service_event = ServiceEvent(
            user_id=event.user_id,
            event_type="task_started",
            title=event.title or f"任务已开始：{event.context_data.get('task_name', '未知')}",
            message=event.message,
            channel=NotificationChannel(event.channel),
            priority=NotificationPriority(event.priority),
            related_type=event.related_type,
            related_id=event.related_id,
            context_data=event.context_data
        )

        # 异步发送
        from app.database import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            await notification_service.send(service_event, db)

        logger.info(f"Task started notification sent to user {event.user_id}")

    except Exception as e:
        logger.exception(f"Failed to handle task started event: {e}")


@on_event(EventType.TASK_COMPLETED)
async def handle_task_completed(event: NotificationEvent):
    """处理任务完成事件"""
    if not event_bus._notification_service:
        logger.warning("Notification service not available")
        return

    try:
        from services.notifications.notification_service import (
            notification_service,
            NotificationEvent as ServiceEvent,
            NotificationChannel,
            NotificationPriority
        )

        # 转换事件
        service_event = ServiceEvent(
            user_id=event.user_id,
            event_type="task_completed",
            title=event.title or f"任务已完成：{event.context_data.get('task_name', '未知')}",
            message=event.message or f"任务已完成，共处理 {event.context_data.get('records_processed', 0)} 条记录",
            channel=NotificationChannel(event.channel),
            priority=NotificationPriority(event.priority),
            related_type=event.related_type,
            related_id=event.related_id,
            context_data=event.context_data
        )

        # 异步发送
        from app.database import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            await notification_service.send(service_event, db)

        logger.info(f"Task completed notification sent to user {event.user_id}")

    except Exception as e:
        logger.exception(f"Failed to handle task completed event: {e}")


@on_event(EventType.TASK_FAILED)
async def handle_task_failed(event: NotificationEvent):
    """处理任务失败事件 - 高优先级"""
    if not event_bus._notification_service:
        logger.warning("Notification service not available")
        return

    try:
        from services.notifications.notification_service import (
            notification_service,
            NotificationEvent as ServiceEvent,
            NotificationChannel,
            NotificationPriority
        )

        # 任务失败使用较高优先级
        service_event = ServiceEvent(
            user_id=event.user_id,
            event_type="task_failed",
            title=event.title or f"任务执行失败：{event.context_data.get('task_name', '未知')}",
            message=event.message or f"任务执行失败：{event.context_data.get('error_message', '未知错误')}",
            channel=NotificationChannel(event.channel),
            priority=NotificationPriority.P2,  # 高优先级
            related_type=event.related_type,
            related_id=event.related_id,
            context_data=event.context_data
        )

        # 异步发送
        from app.database import AsyncSessionLocal
        async with AsyncSessionLocal() as db:
            await notification_service.send(service_event, db)

        logger.info(f"Task failed notification sent to user {event.user_id}")

    except Exception as e:
        logger.exception(f"Failed to handle task failed event: {e}")


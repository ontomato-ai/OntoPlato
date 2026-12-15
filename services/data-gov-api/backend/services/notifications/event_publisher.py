"""事件发布工具 - 供业务模块调用，实现解耦"""
from typing import Optional, Dict, Any

from app.log_config import get_logger

logger = get_logger(__name__)


def publish_task_event(
    event_type: str,
    user_id: int,
    task_name: str,
    task_type: str,
    task_id: int,
    message: str = None,
    priority: str = "P3",
    channel: str = "in_app",
    **context_data
):
    """发布任务事件

    使用示例：
        from services.notifications.event_publisher import publish_task_event

        # 任务完成
        publish_task_event(
            event_type="task_completed",
            user_id=current_user.id,
            task_name="客户数据同步",
            task_type="sync",
            task_id=123,
            message="数据同步任务已完成，共处理 1000 条记录",
            records_processed=1000,
            duration_seconds=120
        )

        # 任务失败
        publish_task_event(
            event_type="task_failed",
            user_id=current_user.id,
            task_name="客户数据同步",
            task_type="sync",
            task_id=123,
            error_message="数据库连接失败",
            error_details="Connection timeout after 30s"
        )
    """
    from .event_bus import event_bus, NotificationEvent, EventType

    # 映射事件类型
    event_type_map = {
        "task_started": EventType.TASK_STARTED,
        "task_completed": EventType.TASK_COMPLETED,
        "task_failed": EventType.TASK_FAILED,
        "task_cancelled": EventType.TASK_CANCELLED,
    }

    target_event_type = event_type_map.get(event_type, EventType.TASK_COMPLETED)

    event = NotificationEvent(
        event_type=target_event_type,
        user_id=user_id,
        title=message or _get_default_title(event_type, task_name),
        message=message or _get_default_message(event_type, task_name, context_data),
        priority=priority,
        channel=channel,
        related_type=task_type,
        related_id=task_id,
        context_data={
            "task_name": task_name,
            "task_type": task_type,
            "task_id": task_id,
            **context_data
        }
    )

    event_bus.publish(event)
    logger.info(f"Published task event: {event_type} for task {task_id} (user: {user_id})")


def publish_quality_event(
    event_type: str,
    user_id: int,
    assessment_id: int,
    quality_score: float,
    message: str = None,
    **context_data
):
    """发布质量评估事件"""
    from .event_bus import event_bus, NotificationEvent, EventType

    event = NotificationEvent(
        event_type=EventType.QUALITY_ASSESSMENT_COMPLETED,
        user_id=user_id,
        title=message or "质量评估完成",
        message=message or f"质量评估得分：{quality_score:.1f}分",
        priority="P3",
        channel="in_app",
        related_type="quality",
        related_id=assessment_id,
        context_data={
            "assessment_id": assessment_id,
            "quality_score": quality_score,
            **context_data
        }
    )

    event_bus.publish(event)
    logger.info(f"Published quality event: {event_type} for assessment {assessment_id}")


def publish_system_alert(
    user_id: int,
    title: str,
    message: str,
    priority: str = "P1",
    **context_data
):
    """发布系统告警事件"""
    from .event_bus import event_bus, NotificationEvent, EventType

    event = NotificationEvent(
        event_type=EventType.SYSTEM_ALERT,
        user_id=user_id,
        title=title,
        message=message,
        priority=priority,  # P1 紧急
        channel="in_app",
        related_type="system",
        context_data=context_data
    )

    event_bus.publish(event)
    logger.warning(f"Published system alert: {title} for user {user_id}")


def _get_default_title(event_type: str, task_name: str) -> str:
    """获取默认标题"""
    verb_map = {
        "task_started": f"任务已开始：{task_name}",
        "task_completed": f"任务已完成：{task_name}",
        "task_failed": f"任务执行失败：{task_name}",
        "task_cancelled": f"任务已取消：{task_name}",
    }
    return verb_map.get(event_type, f"任务通知：{task_name}")


def _get_default_message(event_type: str, task_name: str, context_data: Dict[str, Any]) -> str:
    """获取默认消息"""
    if event_type == "task_completed":
        records = context_data.get('records_processed', 0)
        duration = context_data.get('duration_seconds', 0)
        return f"{task_name} 已完成。处理记录：{records} 条，耗时：{duration}秒"

    elif event_type == "task_failed":
        error = context_data.get('error_message', '未知错误')
        return f"{task_name} 执行失败。错误信息：{error}"

    elif event_type == "task_cancelled":
        return f"{task_name} 已被取消"

    elif event_type == "task_started":
        return f"{task_name} 已开始执行"

    return f"{task_name} 状态变更"

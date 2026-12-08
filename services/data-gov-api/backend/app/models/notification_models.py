"""通知相关数据模型"""
from datetime import datetime, time
from sqlalchemy import (
    Column,
    Integer,
    BigInteger,
    String,
    Text,
    Boolean,
    DateTime,
    Time,
    ForeignKey,
    JSON,
    Index,
)
from sqlalchemy.orm import relationship
from app.database import Base


class NotificationPreference(Base):
    """用户通知偏好配置表"""
    __tablename__ = "notification_preferences"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)

    # 基础开关
    enabled = Column(Boolean, default=True)
    quiet_hours_enabled = Column(Boolean, default=False)
    quiet_hours_start = Column(Time)  # 如 22:00
    quiet_hours_end = Column(Time)    # 如 08:00

    # 频率控制
    max_per_hour = Column(Integer, default=10)
    max_per_day = Column(Integer, default=50)

    # 渠道配置
    channels = Column(JSON)  # {"wecom": True, "email": True, "in_app": True}

    # 过滤规则
    filters = Column(JSON)  # {"exclude_priorities": ["P4"], "exclude_types": []}

    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index("idx_preferences_user", "user_id"),
    )


class NotificationTemplate(Base):
    """通知模板表"""
    __tablename__ = "notification_templates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, unique=True)
    type = Column(String(50), nullable=False)  # task_completed, task_failed, system_alert
    channel = Column(String(20), nullable=False)  # wecom, email, in_app
    subject = Column(String(255))  # 邮件主题
    content = Column(Text, nullable=False)  # 支持变量替换的模板内容
    variables = Column(JSON)  # 支持的变量列表
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index("idx_templates_type", "type", "channel"),
    )


class NotificationChannelConfig(Base):
    """通知渠道配置表"""
    __tablename__ = "notification_channel_configs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False, unique=True)  # wecom, email
    type = Column(String(50), nullable=False)  # wecom, email, webhook
    config = Column(JSON, nullable=False)  # 渠道配置
    is_enabled = Column(Boolean, default=True)
    priority = Column(Integer, default=0)  # 渠道优先级
    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        Index("idx_channel_config_type", "type"),
    )


class NotificationLog(Base):
    """通知发送日志表"""
    __tablename__ = "notification_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    notification_id = Column(Integer, ForeignKey("notifications.id", ondelete="CASCADE"), nullable=False)
    channel = Column(String(20), nullable=False)  # wecom, email, in_app
    status = Column(String(20), nullable=False)  # pending, sent, delivered, failed
    request_data = Column(JSON)  # 发送请求数据
    response_data = Column(JSON)  # 响应数据
    error_message = Column(Text)
    retry_count = Column(Integer, default=0)
    sent_at = Column(DateTime)
    delivered_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.now)

    __table_args__ = (
        Index("idx_notification_log_notification", "notification_id"),
        Index("idx_notification_log_status", "status"),
    )

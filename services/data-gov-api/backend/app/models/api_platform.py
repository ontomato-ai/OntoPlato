"""API 平台数据模型 - 公共层（独立于 tenant schema）"""
from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    Text,
    Boolean,
    DateTime,
    JSON,
    Index,
    ForeignKey,
)
from sqlalchemy.orm import relationship
from app.database import Base


class APIClient(Base):
    """API 客户（平台层）"""
    __tablename__ = "api_clients"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String(100), unique=True, nullable=False, index=True)
    tenant_name = Column(String(200), nullable=False)
    contact_email = Column(String(200), nullable=True)
    contact_phone = Column(String(50), nullable=True)
    plan = Column(String(50), default="free")
    is_active = Column(Boolean, default=True)

    query_quota_monthly = Column(Integer, default=-1)
    current_month = Column(String(7), default=None)
    query_usage = Column(Integer, default=0)

    rate_limit_rpm = Column(Integer, default=60)
    rate_limit_rpd = Column(Integer, default=10000)

    schema_name = Column(String(100), nullable=False)
    project_id = Column(Integer, nullable=True)

    created_at = Column(DateTime, default=datetime.now)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    api_keys = relationship("APIKey", back_populates="client", cascade="all, delete-orphan")
    usage_logs = relationship("APIUsageLog", back_populates="client", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_client_active", "is_active"),
        Index("idx_client_schema", "schema_name"),
    )


class APIKey(Base):
    """API Key（平台层）"""
    __tablename__ = "api_keys"

    id = Column(Integer, primary_key=True, autoincrement=True)
    client_id = Column(Integer, ForeignKey("api_clients.id", ondelete="CASCADE"), nullable=False, index=True)
    key_id = Column(String(64), unique=True, nullable=False, index=True)
    key_secret_hash = Column(String(255), nullable=False)
    name = Column(String(200), nullable=False)
    scopes = Column(JSON, nullable=False, default=list)
    is_active = Column(Boolean, default=True)
    expires_at = Column(DateTime, nullable=True)

    allowed_ips = Column(JSON, nullable=True)

    total_calls = Column(Integer, default=0)
    last_called_at = Column(DateTime, nullable=True)
    last_error_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.now)
    created_by = Column(String(100), nullable=True)

    client = relationship("APIClient", back_populates="api_keys")

    __table_args__ = (
        Index("idx_key_client", "client_id"),
        Index("idx_key_active", "is_active"),
    )


class APIUsageLog(Base):
    """API 调用日志（平台层）"""
    __tablename__ = "api_usage_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    client_id = Column(Integer, ForeignKey("api_clients.id", ondelete="CASCADE"), nullable=False, index=True)
    key_id = Column(String(64), nullable=False, index=True)
    tenant_id = Column(String(100), nullable=False, index=True)

    endpoint = Column(String(500), nullable=False)
    method = Column(String(10), nullable=False)
    status_code = Column(Integer, nullable=False)
    latency_ms = Column(Integer, nullable=True)
    request_size = Column(Integer, nullable=True)
    response_size = Column(Integer, nullable=True)

    ip_address = Column(String(50), nullable=True)
    user_agent = Column(String(500), nullable=True)

    error_message = Column(Text, nullable=True)
    error_code = Column(String(50), nullable=True)

    created_at = Column(DateTime, default=datetime.now, index=True)

    client = relationship("APIClient", back_populates="usage_logs")

    __table_args__ = (
        Index("idx_usage_tenant", "tenant_id"),
        Index("idx_usage_created", "created_at"),
    )


class APIAuditLog(Base):
    """API 审计日志"""
    __tablename__ = "api_audit_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tenant_id = Column(String(100), nullable=False, index=True)
    actor = Column(String(100), nullable=False)
    action = Column(String(100), nullable=False)
    resource_type = Column(String(100), nullable=False)
    resource_id = Column(String(200), nullable=True)

    old_value = Column(JSON, nullable=True)
    new_value = Column(JSON, nullable=True)

    ip_address = Column(String(50), nullable=True)
    user_agent = Column(String(500), nullable=True)

    created_at = Column(DateTime, default=datetime.now, index=True)

    __table_args__ = (
        Index("idx_audit_tenant", "tenant_id"),
        Index("idx_api_audit_created", "created_at"),
    )


# ============== 辅助函数 ==============

def generate_tenant_schema_name(tenant_id: str) -> str:
    """生成 tenant schema 名称"""
    safe = "".join(c if c.isalnum() else "_" for c in tenant_id)
    return f"tenant_{safe[:50]}"

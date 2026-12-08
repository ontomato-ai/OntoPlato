"""Token 使用统计模型"""
from sqlalchemy import (
    Column,
    Integer,
    BigInteger,
    String,
    DateTime,
    Date,
    ForeignKey,
    JSON,
    Index,
    UniqueConstraint,
    Numeric,
)
from sqlalchemy.orm import relationship
from app.database import Base
from app.time_utils import utc_now


class ProjectTokenUsage(Base):
    """项目级 Token 使用统计（按日聚合）"""
    __tablename__ = "project_token_usage"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    date = Column(Date, nullable=False)
    llm_config_id = Column(Integer, ForeignKey("llm_configs.id"), nullable=True)
    request_count = Column(Integer, default=0)
    request_tokens = Column(BigInteger, default=0)
    response_tokens = Column(BigInteger, default=0)
    total_tokens = Column(BigInteger, default=0)
    estimated_cost_usd = Column(Numeric(10, 6), default=0)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)
    
    project = relationship("Project")
    llm_config = relationship("LLMConfig")
    
    __table_args__ = (
        UniqueConstraint('project_id', 'date', 'llm_config_id', name='uq_project_date_model'),
        Index("idx_project_token_usage_project", "project_id"),
        Index("idx_project_token_usage_date", "date"),
    )


class SystemTokenUsage(Base):
    """系统级 Token 使用统计（按日聚合）"""
    __tablename__ = "system_token_usage"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    date = Column(Date, nullable=False, unique=True)
    total_projects = Column(Integer, default=0)
    total_requests = Column(Integer, default=0)
    total_tokens = Column(BigInteger, default=0)
    estimated_cost_usd = Column(Numeric(10, 6), default=0)
    top_models = Column(JSON, default=list)  # [{model_id, tokens, percent}]
    top_projects = Column(JSON, default=list)  # [{project_id, tokens, percent}]
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)
    
    __table_args__ = (
        Index("idx_system_token_usage_date", "date"),
    )

"""记忆模型定义"""
from datetime import datetime
from typing import Dict, List, Optional, Any
from sqlalchemy import (
    Column, Integer, String, Text, Float, Boolean, DateTime,
    JSON, ForeignKey, Index, func
)
from sqlalchemy.orm import relationship
from app.database import Base


class MemoryModel(Base):
    """记忆模型

    存储 Agent 的多维度记忆：
    - System: 系统级知识、规则、成功案例
    - User: 用户偏好、历史交互
    - Project: 项目级上下文、决策历史
    """
    __tablename__ = "memories"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    memory_id = Column(String(64), unique=True, index=True, nullable=False)

    # 记忆类型和维度
    memory_type = Column(String(32), nullable=False, index=True)  # episodic, semantic, procedural
    dimension = Column(String(32), nullable=False, index=True)  # system, user, project

    # 内容
    content = Column(Text, nullable=False)
    embedding = Column(JSON, nullable=True)  # 向量嵌入 [float, ...]

    # 上下文
    context = Column(JSON, default=dict)
    extra_data = Column("metadata", JSON, default=dict)  # SQLAlchemy 保留字，使用别名

    # 标签
    tags = Column(JSON, default=list)

    # 来源
    source_type = Column(String(32), default="agent")  # agent, user, system
    source_id = Column(String(128), default="")

    # 关联
    parent_id = Column(Integer, ForeignKey("memories.id"), nullable=True)
    related_ids = Column(JSON, default=list)

    # 维度关联（冗余存储用于快速查询）
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=True, index=True)
    session_id = Column(String(100), nullable=True, index=True)  # 会话 ID（conversation_id 字符串）

    # 时间戳
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)
    accessed_at = Column(DateTime, default=datetime.now)

    # 统计
    access_count = Column(Integer, default=0)
    relevance_score = Column(Float, default=1.0)
    confidence = Column(Float, default=1.0)

    # 状态
    is_active = Column(Boolean, default=True, index=True)
    is_pinned = Column(Boolean, default=False)
    is_archived = Column(Boolean, default=False, index=True)

    # 关系
    parent = relationship("MemoryModel", remote_side=[id], backref="children")
    user = relationship("User", backref="memories")
    project = relationship("Project", backref="memories")

    __table_args__ = (
        Index("ix_memories_dimension_type", "dimension", "memory_type"),
        Index("ix_memories_project_active", "project_id", "is_active"),
        Index("ix_memories_user_active", "user_id", "is_active"),
        Index("ix_memories_created_at", "created_at"),
    )

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            "id": self.id,
            "memory_id": self.memory_id,
            "memory_type": self.memory_type,
            "dimension": self.dimension,
            "content": self.content,
            "context": self.context or {},
            "metadata": self.extra_data or {},
            "tags": self.tags or [],
            "source_type": self.source_type,
            "source_id": self.source_id,
            "user_id": self.user_id,
            "project_id": self.project_id,
            "session_id": self.session_id,
            "access_count": self.access_count,
            "relevance_score": self.relevance_score,
            "confidence": self.confidence,
            "is_pinned": self.is_pinned,
            "is_active": self.is_active,
            "is_archived": self.is_archived,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "accessed_at": self.accessed_at.isoformat() if self.accessed_at else None,
        }


class MemoryLink(Base):
    """记忆关联模型

    存储记忆之间的关联关系
    """
    __tablename__ = "memory_links"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    link_id = Column(String(64), unique=True, index=True, nullable=False)

    # 关联的记忆
    from_memory_id = Column(Integer, ForeignKey("memories.id"), nullable=False, index=True)
    to_memory_id = Column(Integer, ForeignKey("memories.id"), nullable=False, index=True)

    # 关联类型
    link_type = Column(String(32), nullable=False)  # similar, related, causes, derived
    weight = Column(Float, default=1.0)  # 关联权重

    # 元数据
    extra_data = Column("metadata", JSON, default=dict)

    # 时间戳
    created_at = Column(DateTime, default=datetime.now)

    # 关系
    from_memory = relationship("MemoryModel", foreign_keys=[from_memory_id], backref="outgoing_links")
    to_memory = relationship("MemoryModel", foreign_keys=[to_memory_id], backref="incoming_links")

    __table_args__ = (
        Index("ix_memory_links_from_to", "from_memory_id", "to_memory_id", unique=True),
    )


class FeedbackModel(Base):
    """反馈模型

    存储用户和系统的反馈，用于自我进化
    """
    __tablename__ = "feedbacks"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    feedback_id = Column(String(64), unique=True, index=True, nullable=False)

    # 反馈类型
    feedback_type = Column(String(32), nullable=False, index=True)  # human, auto, system
    source = Column(String(32), nullable=False)  # user, agent, rule, quality_check

    # 关联对象
    object_type = Column(String(32), nullable=False)  # task, model, rule, memory
    object_id = Column(String(128), nullable=False, index=True)

    # 反馈内容
    content = Column(Text, nullable=False)
    sentiment = Column(String(16), nullable=True)  # positive, negative, neutral
    score = Column(Float, nullable=True)  # 反馈分数 0-1

    # 上下文
    context = Column(JSON, default=dict)
    extra_data = Column("metadata", JSON, default=dict)

    # 维度关联
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=True, index=True)

    # 状态
    is_processed = Column(Boolean, default=False, index=True)
    is_valuable = Column(Boolean, default=True)  # 是否值得学习

    # 时间戳
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    processed_at = Column(DateTime, nullable=True)

    # 关系
    user = relationship("User", backref="feedbacks")
    project = relationship("Project", backref="feedbacks")

    __table_args__ = (
        Index("ix_feedbacks_object", "object_type", "object_id"),
        Index("ix_feedbacks_processed", "is_processed", "created_at"),
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "feedback_id": self.feedback_id,
            "feedback_type": self.feedback_type,
            "source": self.source,
            "object_type": self.object_type,
            "object_id": self.object_id,
            "content": self.content,
            "sentiment": self.sentiment,
            "score": self.score,
            "context": self.context or {},
            "is_processed": self.is_processed,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class SuccessCaseModel(Base):
    """成功案例模型

    存储 Agent 成功执行的案例，用于案例库学习
    """
    __tablename__ = "success_cases"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    case_id = Column(String(64), unique=True, index=True, nullable=False)

    # 案例类型
    case_type = Column(String(32), nullable=False, index=True)  # ontology, mapping, sql, etc
    agent_type = Column(String(32), nullable=False)

    # 案例内容
    title = Column(String(256), nullable=False)
    description = Column(Text, nullable=True)

    # 输入输出
    input_summary = Column(JSON, default=dict)  # 输入摘要
    output_summary = Column(JSON, default=dict)  # 输出摘要
    full_context = Column(JSON, default=dict)  # 完整上下文

    # 质量评估
    quality_score = Column(Float, nullable=True)
    quality_level = Column(String(32), nullable=True)

    # 使用统计
    usage_count = Column(Integer, default=0)
    success_count = Column(Integer, default=0)
    last_used_at = Column(DateTime, nullable=True)

    # 标签
    tags = Column(JSON, default=list)

    # 维度关联
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=True, index=True)

    # 状态
    is_active = Column(Boolean, default=True, index=True)
    is_featured = Column(Boolean, default=False)

    # 时间戳
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    # 关系
    user = relationship("User", backref="success_cases")
    project = relationship("Project", backref="success_cases")

    __table_args__ = (
        Index("ix_success_cases_type_active", "case_type", "is_active"),
        Index("ix_success_cases_quality", "quality_score", "usage_count"),
    )


class FailureExperienceModel(Base):
    """失败经验模型

    存储 Agent 失败执行的案例，用于失败模式学习和规则优化。
    包含错误类型、根本原因分析和改进建议。
    """
    __tablename__ = "failure_experiences"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    experience_id = Column(String(64), unique=True, index=True, nullable=False)

    # 案例类型
    case_type = Column(String(32), nullable=False, index=True)  # ontology, mapping, sql, etc
    agent_type = Column(String(32), nullable=False)
    skill_id = Column(String(64), nullable=True, index=True)

    # 案例内容
    title = Column(String(256), nullable=False)
    description = Column(Text, nullable=True)

    # 错误信息
    error_type = Column(String(64), nullable=True, index=True)  # 错误类型
    error_message = Column(Text, nullable=True)
    error_context = Column(JSON, default=dict)  # 错误上下文

    # 根本原因分析
    root_cause = Column(Text, nullable=True)
    failure_pattern = Column(String(64), nullable=True, index=True)  # 失败模式
    failure_features = Column(JSON, default=list)  # 失败特征

    # 改进建议
    suggested_fix = Column(Text, nullable=True)
    related_success_case_id = Column(String(64), nullable=True)  # 关联成功案例
    improvement_score = Column(Float, nullable=True)  # 改进分数

    # 出现次数统计
    occurrence_count = Column(Integer, default=1)
    last_occurred_at = Column(DateTime, nullable=True)

    # 维度关联
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=True, index=True)

    # 状态
    is_resolved = Column(Boolean, default=False, index=True)
    resolution_notes = Column(Text, nullable=True)
    is_active = Column(Boolean, default=True, index=True)

    # 时间戳
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    # 关系
    user = relationship("User", backref="failure_experiences")
    project = relationship("Project", backref="failure_experiences")

    __table_args__ = (
        Index("ix_failure_exp_type_active", "case_type", "is_active"),
        Index("ix_failure_exp_pattern", "failure_pattern", "is_resolved"),
        Index("ix_failure_exp_error_type", "error_type", "occurrence_count"),
    )


class EvolutionLog(Base):
    """进化日志模型

    记录系统的自我进化过程
    """
    __tablename__ = "evolution_logs"

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    log_id = Column(String(64), unique=True, index=True, nullable=False)

    # 进化类型
    evolution_type = Column(String(32), nullable=False, index=True)  # rule_add, rule_update, memory_merge, etc
    trigger = Column(String(32), nullable=False)  # feedback, pattern, manual

    # 详情
    description = Column(Text, nullable=False)
    before_state = Column(JSON, default=dict)
    after_state = Column(JSON, default=dict)

    # 影响
    affected_objects = Column(JSON, default=list)  # 受影响的对象列表
    improvement_score = Column(Float, nullable=True)  # 改进分数

    # 维度关联
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=True)

    # 状态
    status = Column(String(32), default="completed")  # pending, completed, rolled_back

    # 时间戳
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    completed_at = Column(DateTime, nullable=True)

    # 关系
    user = relationship("User", backref="evolution_logs")
    project = relationship("Project", backref="evolution_logs")

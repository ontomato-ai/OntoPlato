"""关系候选人工复核队列。

验证未通过但端点完整的关系候选不再静默丢弃：verify_relationship_candidates
会按幂等键把它们写入本队列（pending）；用户在对话或页面中确认后，确认动作
把端点写为带人工来源标记的项目级 source_relationship_facts，拒绝只记录理由。
"""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)

from app.database import Base
from app.time_utils import utc_now


class RelationshipCandidateReview(Base):
    """待人工确认/拒绝的关系候选（项目级，按端点幂等）。"""

    __tablename__ = "relationship_candidate_reviews"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=True)
    # 项目内端点幂等键：review_key = sha256(project + endpoints)[:32]。
    review_key = Column(String(64), nullable=False)
    source_datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    # 表名/字段名放宽到 1024：文件型数据源的表头/键名可能非常长（20260838 迁移）
    source_table_name = Column(String(1024), nullable=False)
    source_field_name = Column(String(1024), nullable=False)
    target_datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    target_table_name = Column(String(1024), nullable=False)
    target_field_name = Column(String(1024), nullable=False)
    # profile / analyze / verification_rejected / agent / manual
    candidate_source = Column(String(40), default="verification_rejected", nullable=False)
    evidence = Column(JSON, default=dict, nullable=False)
    reason = Column(Text, nullable=True)
    status = Column(String(24), default="pending", nullable=False)
    reject_reason = Column(Text, nullable=True)
    origin_metadata = Column(JSON, default=dict, nullable=False)
    superseded = Column(Boolean, default=False, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    conversation_id = Column(String(100), nullable=True)
    session_id = Column(String(100), nullable=True)
    resolved_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    __table_args__ = (
        UniqueConstraint("project_id", "review_key", name="uq_relationship_review_key"),
        Index("idx_relationship_review_project_status", "project_id", "status"),
        Index("idx_relationship_review_ontology", "ontology_id", "status"),
    )

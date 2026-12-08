"""项目内的关系检查任务及受控证据。"""
from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, JSON, String

from app.database import Base
from app.time_utils import utc_now


class RelationshipValidationJob(Base):
    __tablename__ = 'relationship_validation_jobs'

    id = Column(Integer, primary_key=True)
    relationship_id = Column(Integer, ForeignKey('ontology_relationships.id', ondelete='CASCADE'), nullable=False)
    relationship_version = Column(DateTime)
    relationship_fingerprint = Column(String(64), nullable=False)
    mapping_fingerprint = Column(String(64), nullable=False)
    source_fingerprint = Column(String(64), nullable=False)
    status = Column(String(16), nullable=False)
    check_scope = Column(String(24), nullable=False, server_default="sample")
    review_after = Column(DateTime, index=True)
    reason = Column(String(48))
    attempt = Column(Integer, nullable=False)
    result = Column(JSON)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)
    started_at = Column(DateTime)
    finished_at = Column(DateTime)

    __table_args__ = (
        CheckConstraint("status IN ('queued','running','completed','failed','stale')", name='ck_relationship_validation_job_status'),
        Index('ix_relationship_validation_job_latest', 'relationship_id', 'id'),
        Index('ix_relationship_validation_job_dispatch', 'status', 'updated_at'),
    )

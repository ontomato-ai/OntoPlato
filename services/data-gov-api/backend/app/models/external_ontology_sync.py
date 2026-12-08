"""外部问数本体三方同步状态。"""

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, String, UniqueConstraint

from app.database import Base
from app.time_utils import utc_now


class ExternalOntologySyncState(Base):
    """项目本体与一个外部 namespace 的同步基线和最近差异。"""

    __tablename__ = "external_ontology_sync_states"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    provider = Column(String(50), nullable=False, default="wenshu")
    namespace = Column(String(255), nullable=False)
    normalized_namespace = Column(String(255), nullable=False)
    target_id = Column(Integer, nullable=True)
    remote_api_version = Column(String(80), nullable=True)
    base_revision_id = Column(Integer, ForeignKey("ontology_revisions.id", ondelete="SET NULL"), nullable=True)
    last_applied_revision_id = Column(Integer, ForeignKey("ontology_revisions.id", ondelete="SET NULL"), nullable=True)
    base_snapshot = Column(JSON, nullable=False, default=dict)
    local_snapshot = Column(JSON, nullable=False, default=dict)
    remote_snapshot = Column(JSON, nullable=False, default=dict)
    base_checksum = Column(String(64), nullable=True)
    local_checksum = Column(String(64), nullable=True)
    remote_checksum = Column(String(64), nullable=True)
    last_diff = Column(JSON, nullable=False, default=dict)
    last_idempotency_key = Column(String(64), nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "ontology_id",
            "provider",
            "normalized_namespace",
            name="uq_external_ontology_sync_scope",
        ),
        Index("idx_external_ontology_sync_target", "project_id", "target_id"),
        Index("idx_external_ontology_sync_updated", "project_id", "updated_at"),
    )


__all__ = ["ExternalOntologySyncState"]

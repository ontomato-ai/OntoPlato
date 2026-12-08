"""本体发布候选模型。"""

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, text

from app.database import Base
from app.time_utils import utc_now


class OntologyReleaseCandidate(Base):
    """固定本体、映射包和可执行映射规则集合的发布候选。"""

    __tablename__ = "ontology_release_candidates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    candidate_no = Column(Integer, nullable=False)
    version = Column(String(50), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(32), nullable=False, default="pending_confirmation", index=True)
    risk_level = Column(String(20), nullable=False, default="low")
    semantic_revision_id = Column(Integer, ForeignKey("ontology_revisions.id", ondelete="RESTRICT"), nullable=False, index=True)
    mapping_bundle_id = Column(Integer, ForeignKey("ontology_mapping_bundles.id", ondelete="RESTRICT"), nullable=False, index=True)
    mapping_rule_version_ids = Column(JSON, nullable=False, default=list)
    source_schema_refs = Column(JSON, nullable=False, default=list)
    model_snapshot = Column(JSON, nullable=False, default=dict)
    mapping_snapshot = Column(JSON, nullable=False, default=dict)
    publication_plan = Column(JSON, nullable=False, default=dict)
    quality_policy = Column(JSON, nullable=False, default=dict)
    quality_summary = Column(JSON, nullable=False, default=dict)
    risk_summary = Column(JSON, nullable=False, default=dict)
    release_content_hash = Column(String(128), nullable=True, index=True)
    active_validation_snapshot_id = Column(
        Integer,
        ForeignKey("ontology_release_validation_snapshots.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    validation_status = Column(String(32), nullable=False, default="completed", index=True)
    release_quality_status = Column(String(32), nullable=False, default="blocked", index=True)
    waiver_decision_id = Column(
        Integer,
        ForeignKey("ontology_release_waiver_decisions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    candidate_hash = Column(String(128), nullable=False, index=True)
    confirmation_comment = Column(Text, nullable=True)
    confirmed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_at = Column(DateTime, nullable=True)
    review_comment = Column(Text, nullable=True)
    reviewed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    published_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    published_at = Column(DateTime, nullable=True)
    ontology_version_id = Column(Integer, ForeignKey("ontology_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("ontology_id", "candidate_no", name="uq_ontology_release_candidate_no"),
        UniqueConstraint("ontology_id", "candidate_hash", name="uq_ontology_release_candidate_hash"),
        Index("idx_ontology_release_candidate_status", "project_id", "ontology_id", "status"),
        Index(
            "uq_ontology_release_candidate_published",
            "ontology_id",
            unique=True,
            postgresql_where=text("status = 'published'"),
        ),
    )


__all__ = ["OntologyReleaseCandidate"]

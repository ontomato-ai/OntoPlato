"""本体修订、映射包和样例数据生成任务模型。"""

from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Index, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import relationship

from app.database import Base
from app.time_utils import utc_now


class OntologyRevision(Base):
    """不可变的本体语义修订快照。"""

    __tablename__ = "ontology_revisions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    revision_no = Column(Integer, nullable=False)
    parent_revision_id = Column(Integer, ForeignKey("ontology_revisions.id", ondelete="SET NULL"), nullable=True, index=True)
    snapshot = Column(JSON, nullable=False, default=dict)
    content_hash = Column(String(128), nullable=False)
    change_set_id = Column(Integer, ForeignKey("ontology_change_sets.id", ondelete="SET NULL"), nullable=True, index=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    parent_revision = relationship("OntologyRevision", remote_side=[id], uselist=False)

    __table_args__ = (
        UniqueConstraint("ontology_id", "revision_no", name="uq_ontology_revision_no"),
        UniqueConstraint("ontology_id", "content_hash", name="uq_ontology_revision_hash"),
        Index("idx_ontology_revisions_ontology_created", "ontology_id", "created_at"),
    )


class OntologyMappingBundle(Base):
    """绑定语义修订、字段映射和可执行映射规则版本的不可变映射包。"""

    __tablename__ = "ontology_mapping_bundles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    semantic_revision_id = Column(Integer, ForeignKey("ontology_revisions.id", ondelete="RESTRICT"), nullable=False, index=True)
    bundle_no = Column(Integer, nullable=False)
    manifest = Column(JSON, nullable=False, default=dict)
    source_schema_refs = Column(JSON, nullable=False, default=list)
    content_hash = Column(String(128), nullable=False)
    status = Column(String(32), nullable=False, default="ready", index=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    semantic_revision = relationship("OntologyRevision", uselist=False)

    __table_args__ = (
        UniqueConstraint("ontology_id", "bundle_no", name="uq_ontology_mapping_bundle_no"),
        UniqueConstraint("ontology_id", "content_hash", name="uq_ontology_mapping_bundle_hash"),
        Index("idx_ontology_mapping_bundles_revision", "semantic_revision_id"),
    )


class OntologyGenerationRun(Base):
    """绑定固定本体版本的样例数据生成任务。"""

    __tablename__ = "ontology_generation_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(String(100), nullable=False, unique=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_revision_id = Column(Integer, ForeignKey("ontology_revisions.id", ondelete="RESTRICT"), nullable=False, index=True)
    ontology_release_id = Column(Integer, ForeignKey("ontology_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    mapping_bundle_id = Column(Integer, ForeignKey("ontology_mapping_bundles.id", ondelete="SET NULL"), nullable=True, index=True)
    ontology_snapshot_hash = Column(String(128), nullable=False)
    mode = Column(String(32), nullable=False, default="business_sample")
    seed = Column(BigInteger, nullable=False)
    requested_counts = Column(JSON, nullable=False, default=dict)
    plan_snapshot = Column(JSON, nullable=False, default=dict)
    status = Column(String(32), nullable=False, default="preview", index=True)
    output_datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True, index=True)
    validation_summary = Column(JSON, nullable=False, default=dict)
    error_details = Column(JSON, nullable=False, default=dict)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    completed_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("idx_ontology_generation_runs_scope", "project_id", "ontology_id", "created_at"),
    )

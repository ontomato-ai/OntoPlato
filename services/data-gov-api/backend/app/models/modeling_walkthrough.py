"""逐批建模（walkthrough）状态模型。

批次只是人机推进的工作队列，不是第二套业务事实：表/字段裁决仍落
`ontology_modeling_drafts.payload.decisions`，关系候选仍落
`relationship_candidate_reviews` / `source_relationship_facts`。
"""

from sqlalchemy import (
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
from sqlalchemy.orm import relationship

from app.database import Base
from app.time_utils import utc_now


class ModelingWalkthrough(Base):
    """一次“逐批确认建模”过程。"""

    __tablename__ = "modeling_walkthroughs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    walkthrough_id = Column(String(64), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="SET NULL"), nullable=True, index=True)

    dimension = Column(String(32), default="source", nullable=False, index=True)
    # active / paused / completed
    status = Column(String(24), default="active", nullable=False, index=True)
    batch_size = Column(Integer, default=4, nullable=False)

    scope_json = Column(JSON, default=dict, nullable=True)
    plan_json = Column(JSON, default=dict, nullable=True)
    summary_json = Column(JSON, default=dict, nullable=True)
    current_batch_no = Column(Integer, default=1, nullable=False)
    revision = Column(Integer, default=1, nullable=False)

    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    project = relationship("Project")
    ontology = relationship("OntologyModel")
    creator = relationship("User", foreign_keys=[created_by])
    batches = relationship(
        "ModelingBatch",
        back_populates="walkthrough",
        cascade="all, delete-orphan",
        order_by="ModelingBatch.batch_no",
    )

    __table_args__ = (
        Index("idx_modeling_walkthrough_project_status", "project_id", "status"),
        Index("idx_modeling_walkthrough_project_dimension", "project_id", "dimension"),
    )


class ModelingBatch(Base):
    """一批待确认项。"""

    __tablename__ = "modeling_batches"

    id = Column(Integer, primary_key=True, autoincrement=True)
    walkthrough_pk = Column(
        Integer,
        ForeignKey("modeling_walkthroughs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    batch_no = Column(Integer, nullable=False)
    # source / object / relation / field_mapping
    batch_type = Column(String(32), default="source", nullable=False)
    title = Column(String(400), default="", nullable=False)
    target_refs_json = Column(JSON, default=list, nullable=True)
    # pending / active / completed / skipped
    status = Column(String(24), default="pending", nullable=False, index=True)
    summary_json = Column(JSON, default=dict, nullable=True)
    applied_revision = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    walkthrough = relationship("ModelingWalkthrough", back_populates="batches")
    items = relationship(
        "ModelingBatchItem",
        back_populates="batch",
        cascade="all, delete-orphan",
        order_by="ModelingBatchItem.id",
    )

    __table_args__ = (
        UniqueConstraint("walkthrough_pk", "batch_no", name="uq_modeling_batch_no"),
        Index("idx_modeling_batch_status", "walkthrough_pk", "status"),
    )


class ModelingBatchItem(Base):
    """批次中的单个待确认项。"""

    __tablename__ = "modeling_batch_items"

    id = Column(Integer, primary_key=True, autoincrement=True)
    batch_pk = Column(Integer, ForeignKey("modeling_batches.id", ondelete="CASCADE"), nullable=False, index=True)

    # table_boundary / field_disposition / object_candidate / attribute_candidate / relation_candidate / mapping_candidate
    item_type = Column(String(40), nullable=False, index=True)
    item_key = Column(String(500), nullable=False)
    source_refs_json = Column(JSON, default=list, nullable=True)
    proposal_json = Column(JSON, default=dict, nullable=True)
    evidence_json = Column(JSON, default=dict, nullable=True)

    # pending / accepted / edited / rejected / deferred / applied / conflict
    status = Column(String(24), default="pending", nullable=False, index=True)
    decision_json = Column(JSON, default=dict, nullable=True)
    applied_ref = Column(String(400), nullable=True)
    revision = Column(Integer, default=1, nullable=False)
    note = Column(Text, nullable=True)

    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolved_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    batch = relationship("ModelingBatch", back_populates="items")

    __table_args__ = (
        UniqueConstraint("batch_pk", "item_key", name="uq_modeling_batch_item_key"),
        Index("idx_modeling_batch_item_status", "batch_pk", "status"),
    )





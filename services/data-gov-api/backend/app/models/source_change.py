"""Immutable source data revisions and managed-data change batches."""

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Index, Integer, JSON, String

from app.database import Base
from app.time_utils import utc_now


class SourceDataRevision(Base):
    """Version metadata for a source data plane without copying all rows."""

    __tablename__ = "source_data_revisions"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    datasource_id = Column(
        Integer,
        ForeignKey("data_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    parent_revision_id = Column(
        BigInteger,
        ForeignKey("source_data_revisions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    schema_snapshot_id = Column(
        Integer,
        ForeignKey("schema_snapshots.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    content_fingerprint = Column(String(128), nullable=False)
    row_count = Column(BigInteger, nullable=False, default=0)
    origin = Column(String(40), nullable=False)
    status = Column(String(32), nullable=False, default="accepted", index=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)

    __table_args__ = (
        Index("idx_source_data_revision_scope", "project_id", "datasource_id", "created_at"),
    )


class SourceDataChangeBatch(Base):
    """Auditable mutation batch for managed files and external source events."""

    __tablename__ = "source_data_change_batches"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    batch_id = Column(String(100), nullable=False, unique=True, index=True)
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    datasource_id = Column(
        Integer,
        ForeignKey("data_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    revision_before_id = Column(
        BigInteger,
        ForeignKey("source_data_revisions.id", ondelete="SET NULL"),
        nullable=True,
    )
    revision_after_id = Column(
        BigInteger,
        ForeignKey("source_data_revisions.id", ondelete="SET NULL"),
        nullable=True,
    )
    idempotency_key = Column(String(128), nullable=False, unique=True)
    origin = Column(String(40), nullable=False)
    summary = Column(JSON, nullable=False, default=dict)
    impact_payload = Column(JSON, nullable=False, default=dict)
    # ``status`` tracks the source transaction/release lifecycle.  Approval
    # is a separate explicit contract so ``committed`` never implies user
    # authorization (including for legacy rows where this column is null).
    approval_status = Column(String(24), nullable=False, default="pending")
    approval_payload = Column(JSON, nullable=False, default=dict)
    approved_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at = Column(DateTime, nullable=True)
    status = Column(String(32), nullable=False, default="committed", index=True)
    release_batch_id = Column(BigInteger, nullable=True, index=True)
    rollback_payload = Column(JSON, nullable=False, default=dict)
    error_payload = Column(JSON, nullable=False, default=dict)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)

    __table_args__ = (
        Index("idx_source_data_batch_scope", "project_id", "datasource_id", "created_at"),
    )


__all__ = ["SourceDataRevision", "SourceDataChangeBatch"]

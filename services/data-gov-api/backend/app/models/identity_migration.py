"""Persisted evidence for an immutable identity-contract change."""

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
)
from app.database import Base
from app.time_utils import utc_now


class IdentityMigration(Base):
    __tablename__ = "ontology_identity_migrations"
    id = Column(Integer, primary_key=True)
    project_id = Column(
        Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    ontology_id = Column(
        Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False
    )
    baseline_id = Column(
        Integer, ForeignKey("ontology_versions.id", ondelete="CASCADE"), nullable=False
    )
    revision_id = Column(
        Integer, ForeignKey("ontology_revisions.id", ondelete="CASCADE"), nullable=False
    )
    requested_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"))
    fingerprint = Column(String(64), nullable=False, unique=True)
    status = Column(String(24), nullable=False, default="queued")
    sources = Column(JSON, nullable=False, default=dict)
    report = Column(JSON, nullable=False, default=dict)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class IdentityMigrationRow(Base):
    __tablename__ = "ontology_identity_migration_rows"
    id = Column(BigInteger, primary_key=True)
    migration_id = Column(
        Integer,
        ForeignKey("ontology_identity_migrations.id", ondelete="CASCADE"),
        nullable=False,
    )
    entity = Column(String(255), nullable=False)
    source_row_id = Column(BigInteger, nullable=False)
    old_id = Column(Text)
    new_id = Column(Text)
    old_hash = Column(String(64))
    new_hash = Column(String(64))
    __table_args__ = (
        Index("ix_identity_migration_page", "migration_id", "id"),
        Index(
            "ix_identity_migration_old",
            "migration_id",
            "entity",
            "old_hash",
            "new_hash",
        ),
        Index(
            "ix_identity_migration_new",
            "migration_id",
            "entity",
            "new_hash",
            "old_hash",
        ),
    )

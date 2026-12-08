"""Project-level source scope facts for ontology modeling."""

from hashlib import sha256

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    text,
)
from sqlalchemy.orm import validates

from app.database import Base
from app.time_utils import utc_now


class OntologyModelingScopeState(Base):
    """Optimistic-lock and freshness state for one project's modeling scope."""

    __tablename__ = "ontology_modeling_scope_states"

    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        primary_key=True,
    )
    revision = Column(Integer, nullable=False, default=0, server_default="0")
    scope_hash = Column(String(64), nullable=False, default="", server_default="")
    updated_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class OntologyModelingScopeRule(Base):
    """One explicit include/exclude override for a datasource tree node."""

    __tablename__ = "ontology_modeling_scope_rules"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
    )
    datasource_id = Column(
        Integer,
        ForeignKey("data_sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    table_schema_id = Column(
        Integer,
        ForeignKey("table_schemas.id", ondelete="SET NULL"),
        nullable=True,
    )
    target_type = Column(String(16), nullable=False)
    resource_key = Column(Text, nullable=False)
    resource_hash = Column(String(64), nullable=False)
    field_key = Column(String(512), nullable=True)
    directive = Column(String(16), nullable=False)
    reason = Column(Text, nullable=True)
    resource_snapshot = Column(JSON, nullable=False, default=dict)
    stale_at = Column(DateTime, nullable=True)
    stale_reason = Column(String(100), nullable=True)
    created_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by = Column(
        Integer,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        CheckConstraint(
            "target_type IN ('datasource', 'table', 'field')",
            name="ck_ontology_modeling_scope_target_type",
        ),
        CheckConstraint(
            "directive IN ('include', 'exclude')",
            name="ck_ontology_modeling_scope_directive",
        ),
        Index(
            "uq_ontology_modeling_scope_active_resource",
            "project_id",
            "resource_hash",
            unique=True,
            postgresql_where=text("stale_at IS NULL"),
        ),
        Index(
            "idx_ontology_modeling_scope_project_datasource",
            "project_id",
            "datasource_id",
        ),
        Index(
            "idx_ontology_modeling_scope_stale",
            "project_id",
            "stale_at",
        ),
    )

    @validates("resource_key")
    def sync_resource_hash(self, _key, value):
        normalized = str(value or "")
        self.resource_hash = sha256(normalized.encode("utf-8")).hexdigest()
        return normalized


__all__ = ["OntologyModelingScopeRule", "OntologyModelingScopeState"]

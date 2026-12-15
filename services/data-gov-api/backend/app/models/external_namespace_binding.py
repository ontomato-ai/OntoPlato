"""External namespace to project binding facts."""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.database import Base
from app.time_utils import utc_now


class ExternalNamespaceBinding(Base):
    """Authoritative mapping from an upstream root namespace to one project."""

    __tablename__ = "external_namespace_bindings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    provider = Column(String(50), nullable=False)
    namespace = Column(String(100), nullable=False)
    normalized_namespace = Column(String(100), nullable=False)
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="RESTRICT"),
        nullable=False,
    )
    status = Column(String(20), nullable=False, default="active")
    bound_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    bound_at = Column(DateTime, nullable=False, default=utc_now)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    version = Column(Integer, nullable=False, default=1)
    metadata_json = Column(JSON, nullable=False, default=dict)

    project = relationship("Project")
    binder = relationship("User", foreign_keys=[bound_by])
    updater = relationship("User", foreign_keys=[updated_by])

    __table_args__ = (
        UniqueConstraint(
            "provider",
            "normalized_namespace",
            name="uq_external_namespace_binding_provider_namespace",
        ),
        CheckConstraint(
            "status in ('active', 'disabled')",
            name="ck_external_namespace_binding_status",
        ),
        Index("idx_external_namespace_binding_project", "project_id"),
        Index("idx_external_namespace_binding_status", "status"),
    )

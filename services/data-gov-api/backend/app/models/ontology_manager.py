"""Persistent control-plane facts owned by the ontology manager.

The editable ontology itself remains in the structured ontology tables.  These
tables only record consumers, immutable app-blueprint versions and execution
observability around published ontology contracts.
"""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from app.database import Base
from app.time_utils import utc_now


class OntologyApplicationBinding(Base):
    """One application/environment pinned to one published ontology release."""

    __tablename__ = "ontology_application_bindings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_version_id = Column(Integer, ForeignKey("ontology_versions.id", ondelete="RESTRICT"), nullable=False, index=True)
    mapping_bundle_id = Column(Integer, ForeignKey("ontology_mapping_bundles.id", ondelete="SET NULL"), nullable=True, index=True)
    consumer_key = Column(String(200), nullable=False)
    display_name = Column(String(200), nullable=False)
    consumer_type = Column(String(64), nullable=False, default="application")
    environment_key = Column(String(100), nullable=False, default="default")
    status = Column(String(32), nullable=False, default="active", index=True)
    metadata_json = Column(JSON, nullable=False, default=dict)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    ontology = relationship("OntologyModel")
    ontology_version = relationship("OntologyVersion")

    __table_args__ = (
        UniqueConstraint("project_id", "consumer_key", "environment_key", name="uq_ontology_application_binding_identity"),
        Index("idx_ontology_application_binding_version", "ontology_version_id", "status"),
    )


class OntologyApplicationBindingAudit(Base):
    """Immutable history for a consumer's release-binding transitions."""

    __tablename__ = "ontology_application_binding_audits"

    id = Column(Integer, primary_key=True, autoincrement=True)
    binding_id = Column(Integer, ForeignKey("ontology_application_bindings.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_version_id = Column(Integer, ForeignKey("ontology_versions.id", ondelete="RESTRICT"), nullable=False, index=True)
    event_type = Column(String(32), nullable=False)
    details = Column(JSON, nullable=False, default=dict)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    binding = relationship("OntologyApplicationBinding")

    __table_args__ = (
        Index("idx_ontology_binding_audit_version", "ontology_version_id", "created_at"),
    )


class OntologyAppBlueprint(Base):
    """Stable identity for a disposable ontology-aware application surface."""

    __tablename__ = "ontology_app_blueprints"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    blueprint_key = Column(String(200), nullable=False)
    display_name = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(32), nullable=False, default="draft", index=True)
    draft_version_id = Column(Integer, ForeignKey("ontology_app_blueprint_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    published_version_id = Column(Integer, ForeignKey("ontology_app_blueprint_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    ontology = relationship("OntologyModel")

    __table_args__ = (
        UniqueConstraint("project_id", "blueprint_key", name="uq_ontology_app_blueprint_key"),
        Index("idx_ontology_app_blueprint_scope", "project_id", "ontology_id", "status"),
    )


class OntologyAppBlueprintVersion(Base):
    """Immutable, version-bound blueprint JSON contract."""

    __tablename__ = "ontology_app_blueprint_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    blueprint_id = Column(Integer, ForeignKey("ontology_app_blueprints.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_version_id = Column(Integer, ForeignKey("ontology_versions.id", ondelete="RESTRICT"), nullable=False, index=True)
    version_no = Column(Integer, nullable=False)
    definition = Column(JSON, nullable=False, default=dict)
    content_hash = Column(String(128), nullable=False)
    change_summary = Column(Text, nullable=True)
    status = Column(String(32), nullable=False, default="draft", index=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    published_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    published_at = Column(DateTime, nullable=True)

    blueprint = relationship("OntologyAppBlueprint", foreign_keys=[blueprint_id])
    ontology_version = relationship("OntologyVersion")

    __table_args__ = (
        UniqueConstraint("blueprint_id", "version_no", name="uq_ontology_app_blueprint_version_no"),
        Index("idx_ontology_app_blueprint_version_scope", "project_id", "ontology_id", "ontology_version_id"),
    )


class OntologyCapabilityInvocation(Base):
    """Immutable, credential-safe Action/Function execution observation."""

    __tablename__ = "ontology_capability_invocations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_version_id = Column(Integer, ForeignKey("ontology_versions.id", ondelete="RESTRICT"), nullable=True, index=True)
    entity_id = Column(Integer, ForeignKey("ontology_entities.id", ondelete="SET NULL"), nullable=True, index=True)
    capability_kind = Column(String(32), nullable=False)
    capability_key = Column(String(200), nullable=False)
    source_consumer_key = Column(String(200), nullable=True, index=True)
    execution_id = Column(String(160), nullable=True, index=True)
    idempotency_key = Column(String(256), nullable=True, index=True)
    status = Column(String(32), nullable=False, index=True)
    success = Column(Boolean, nullable=False, default=False)
    request_summary = Column(JSON, nullable=False, default=dict)
    result_summary = Column(JSON, nullable=False, default=dict)
    error_code = Column(String(100), nullable=True)
    duration_ms = Column(Integer, nullable=True)
    conversation_id = Column(String(100), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        Index("idx_ontology_capability_invocation_lookup", "project_id", "ontology_id", "ontology_version_id", "created_at"),
        Index("idx_ontology_capability_invocation_capability", "ontology_id", "capability_kind", "capability_key", "created_at"),
    )


__all__ = [
    "OntologyAppBlueprint",
    "OntologyAppBlueprintVersion",
    "OntologyApplicationBinding",
    "OntologyApplicationBindingAudit",
    "OntologyCapabilityInvocation",
]

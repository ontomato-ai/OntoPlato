"""Semantic package distribution control-plane models."""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text

from app.database import Base
from app.time_utils import utc_now


class OntologyDistributionSubscription(Base):
    __tablename__ = "ontology_distribution_subscriptions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_version_id = Column(Integer, ForeignKey("ontology_versions.id", ondelete="RESTRICT"), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    destination_url = Column(String(1000), nullable=False)
    delivery_mode = Column(String(32), nullable=False, default="webhook")
    status = Column(String(32), nullable=False, default="active", index=True)
    secret_ref = Column(String(100), nullable=True)
    allowed_hosts = Column(JSON, nullable=False, default=list)
    last_delivery_status = Column(String(32), nullable=True)
    last_delivered_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("idx_ontology_distribution_scope", "project_id", "ontology_id", "status"),
    )


class OntologyDistributionDelivery(Base):
    __tablename__ = "ontology_distribution_deliveries"

    id = Column(Integer, primary_key=True, autoincrement=True)
    subscription_id = Column(Integer, ForeignKey("ontology_distribution_subscriptions.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_version_id = Column(Integer, ForeignKey("ontology_versions.id", ondelete="RESTRICT"), nullable=False, index=True)
    content_hash = Column(String(128), nullable=False)
    status = Column(String(32), nullable=False, index=True)
    response_status = Column(Integer, nullable=True)
    error_summary = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)


__all__ = ["OntologyDistributionDelivery", "OntologyDistributionSubscription"]

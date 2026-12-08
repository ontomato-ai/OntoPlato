"""Persisted lightweight modeling advice for source fields."""

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint

from app.database import Base
from app.time_utils import utc_now


class FieldModelingAdvice(Base):
    """Cached field evidence, deterministic treatment, and AI advice."""

    __tablename__ = "field_modeling_advice"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    table_schema_id = Column(Integer, ForeignKey("table_schemas.id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="SET NULL"), nullable=True)
    schema_name = Column(String(200), nullable=True)
    schema_name_key = Column(String(200), nullable=False, default="")
    table_name = Column(String(200), nullable=False)
    field_name = Column(String(255), nullable=False)
    evidence_fingerprint = Column(String(64), nullable=False, default="")
    status = Column(String(32), nullable=False, default="generating")
    current_treatment = Column(JSON, nullable=False, default=dict)
    sample_summary = Column(JSON, nullable=False, default=dict)
    advice = Column(JSON, nullable=False, default=dict)
    evidence_summary = Column(JSON, nullable=False, default=dict)
    model_metadata = Column(JSON, nullable=False, default=dict)
    generation_token = Column(String(64), nullable=True)
    lease_expires_at = Column(DateTime, nullable=True)
    error_message = Column(Text, nullable=True)
    generated_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "datasource_id",
            "schema_name_key",
            "table_name",
            "field_name",
            name="uq_field_modeling_advice_locator",
        ),
        Index(
            "idx_field_modeling_advice_lookup",
            "project_id",
            "datasource_id",
            "table_name",
            "field_name",
        ),
        Index("idx_field_modeling_advice_status_lease", "status", "lease_expires_at"),
    )

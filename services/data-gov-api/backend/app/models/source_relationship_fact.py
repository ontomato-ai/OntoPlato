"""Project-scoped, verified relationships between source fields."""

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.database import Base
from app.time_utils import utc_now


class SourceRelationshipFact(Base):
    """Canonical source relationship evidence.

    Unlike ``table_schemas.foreign_keys`` this model can represent endpoints
    in different datasources while retaining project isolation.
    """

    __tablename__ = "source_relationship_facts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    relationship_key = Column(String(255), nullable=False)
    source_datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    # 表名/字段名放宽到 1024：文件型数据源的表头/键名可能非常长（20260838 迁移）
    source_table_name = Column(String(1024), nullable=False)
    source_field_name = Column(String(1024), nullable=False)
    target_datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    target_table_name = Column(String(1024), nullable=False)
    target_field_name = Column(String(1024), nullable=False)
    status = Column(String(50), nullable=False, default="verified", server_default="verified")
    semantic_reason = Column(String(2000), nullable=True)
    validation_evidence = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    origin_metadata = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    created_at = Column(DateTime, nullable=False, default=utc_now, server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now, server_default=text("CURRENT_TIMESTAMP"))

    project = relationship("Project")
    source_datasource = relationship("DataSource", foreign_keys=[source_datasource_id])
    target_datasource = relationship("DataSource", foreign_keys=[target_datasource_id])

    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "source_datasource_id",
            "source_table_name",
            "source_field_name",
            "target_datasource_id",
            "target_table_name",
            "target_field_name",
            name="uq_source_relationship_fact_endpoints",
        ),
        UniqueConstraint(
            "project_id",
            "relationship_key",
            name="uq_source_relationship_fact_key",
        ),
        Index("idx_source_relationship_fact_project", "project_id"),
        Index("idx_source_relationship_fact_source", "project_id", "source_datasource_id"),
        Index("idx_source_relationship_fact_target", "project_id", "target_datasource_id"),
    )

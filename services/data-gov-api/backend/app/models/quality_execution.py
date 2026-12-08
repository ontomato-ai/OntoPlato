"""Durable facts for large-data quality execution."""

from sqlalchemy import BigInteger, Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint

from app.database import Base
from app.time_utils import utc_now


class QualityRun(Base):
    __tablename__ = "quality_runs"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    run_id = Column(String(100), nullable=False, unique=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    source_revision = Column(String(128), nullable=False)
    schema_revision = Column(String(128), nullable=False)
    check_plan_digest = Column(String(128), nullable=False)
    scan_scope = Column(String(16), nullable=False, default="full")
    execution_mode = Column(String(64), nullable=False, default="pending")
    status = Column(String(32), nullable=False, default="queued", index=True)
    progress = Column(Integer, nullable=False, default=0)
    total_partitions = Column(Integer, nullable=False, default=0)
    completed_partitions = Column(Integer, nullable=False, default=0)
    summary = Column(JSON, nullable=False, default=dict)
    error = Column(JSON, nullable=True)
    worker_id = Column(String(128), nullable=True)
    attempt = Column(Integer, nullable=False, default=0)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("idx_quality_runs_scope", "project_id", "datasource_id", "source_revision"),
        Index("idx_quality_runs_status_created", "status", "created_at"),
    )


class QualityRunFinding(Base):
    """Immutable snapshot linking a quality finding to one concrete run."""

    __tablename__ = "quality_run_findings"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    run_id = Column(
        String(100), ForeignKey("quality_runs.run_id", ondelete="CASCADE"), nullable=False
    )
    finding_id = Column(
        String(80),
        nullable=False,
    )
    finding_snapshot = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        UniqueConstraint("run_id", "finding_id", name="uq_quality_run_finding"),
        Index("idx_quality_run_findings_run", "run_id", "id"),
    )


class QualityCheckRun(Base):
    __tablename__ = "quality_check_runs"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    check_run_id = Column(String(100), nullable=False, unique=True, index=True)
    run_id = Column(String(100), ForeignKey("quality_runs.run_id", ondelete="CASCADE"), nullable=False)
    check_key = Column(String(128), nullable=False)
    dimension = Column(String(64), nullable=False)
    table_name = Column(String(255), nullable=True)
    field_name = Column(String(255), nullable=True)
    status = Column(String(32), nullable=False, default="queued", index=True)
    scan_scope = Column(String(16), nullable=False, default="unknown")
    execution_mode = Column(String(64), nullable=False, default="pending")
    query_digest = Column(String(128), nullable=True)
    metrics = Column(JSON, nullable=False, default=dict)
    error = Column(JSON, nullable=True)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        Index("idx_quality_check_runs_run_status", "run_id", "status"),
        Index("idx_quality_check_runs_scope", "run_id", "table_name", "field_name"),
    )


class QualityMetric(Base):
    __tablename__ = "quality_metrics"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    run_id = Column(String(100), ForeignKey("quality_runs.run_id", ondelete="CASCADE"), nullable=False)
    check_run_id = Column(String(100), ForeignKey("quality_check_runs.check_run_id", ondelete="CASCADE"), nullable=False)
    check_key = Column(String(128), nullable=False)
    dimension = Column(String(64), nullable=False)
    status = Column(String(32), nullable=False)
    scan_scope = Column(String(16), nullable=False)
    evidence_basis = Column(String(128), nullable=False)
    actual_value = Column(JSON, nullable=True)
    expected_value = Column(JSON, nullable=True)
    denominator = Column(BigInteger, nullable=True)
    affected_count = Column(BigInteger, nullable=True)
    affected_percentage = Column(JSON, nullable=True)
    score = Column(JSON, nullable=True)
    execution_ref = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        Index("idx_quality_metrics_run_dimension", "run_id", "dimension", "check_key"),
    )


class QualityFailureLocator(Base):
    __tablename__ = "quality_failure_locators"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    locator_id = Column(String(100), nullable=False, unique=True, index=True)
    run_id = Column(String(100), ForeignKey("quality_runs.run_id", ondelete="CASCADE"), nullable=False)
    check_run_id = Column(String(100), ForeignKey("quality_check_runs.check_run_id", ondelete="CASCADE"), nullable=False)
    source_revision = Column(String(128), nullable=False)
    table_name = Column(String(255), nullable=False)
    field_name = Column(String(255), nullable=True)
    locator_kind = Column(String(32), nullable=False)
    row_locator = Column(JSON, nullable=False, default=dict)
    business_key = Column(JSON, nullable=True)
    sample_value = Column(JSON, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        Index("idx_quality_failure_locators_scope", "run_id", "table_name", "field_name"),
    )

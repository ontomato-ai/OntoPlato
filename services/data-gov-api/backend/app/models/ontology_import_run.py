"""迁移导入的持久回执与同事务任务发件箱（PostgreSQL）。"""
from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from app.database import Base
from app.time_utils import utc_now


class OntologyImportRun(Base):
    __tablename__ = "ontology_import_runs"
    id = Column(String(36), primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    idempotency_key = Column(String(128), nullable=False)
    request_hash = Column(String(64), nullable=False)
    mode = Column(String(24), nullable=False)
    target_project_id = Column(Integer, nullable=True)
    package_hash = Column(String(64), nullable=False)
    selection_hash = Column(String(64), nullable=False)
    project_id = Column(Integer, nullable=True)
    ontology_id = Column(Integer, nullable=True)
    status = Column(String(24), nullable=False, default="staged")
    compile_status = Column(String(24), nullable=False, default="pending")
    task_id = Column(String(36), nullable=True)
    result = Column(JSONB, nullable=False, default=dict)
    compile_result = Column(JSONB, nullable=False, default=dict)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now)
    __table_args__ = (UniqueConstraint("user_id", "idempotency_key", name="uq_ontology_import_user_key"),)


class OntologyImportOutbox(Base):
    __tablename__ = "ontology_import_outbox"
    run_id = Column(String(36), ForeignKey("ontology_import_runs.id", ondelete="CASCADE"), primary_key=True)
    task_id = Column(String(36), nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    status = Column(String(16), nullable=False, default="pending")
    available_at = Column(DateTime, nullable=False, default=utc_now)
    error = Column(Text, nullable=True)
    __table_args__ = (Index("ix_ontology_import_outbox_due", "available_at", postgresql_where=text("status = 'pending'")),)

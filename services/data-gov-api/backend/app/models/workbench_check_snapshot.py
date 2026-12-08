"""可重建的工作台检查读模型，不作为发布或同步的授权依据。"""
from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint

from app.database import Base


class WorkbenchCheckSnapshot(Base):
    __tablename__ = "workbench_check_snapshots"

    id = Column(Integer, primary_key=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    input_fingerprint = Column(String(64), nullable=True)
    payload = Column(JSON, nullable=False, default=dict)
    checked_at = Column(DateTime, nullable=True)
    status = Column(String(20), nullable=False, default="pending")
    lease_token = Column(String(36), nullable=True)
    requested_at = Column(DateTime, nullable=True)
    error = Column(Text, nullable=True)

    __table_args__ = (UniqueConstraint("project_id", "ontology_id", name="uq_workbench_check_identity"),)

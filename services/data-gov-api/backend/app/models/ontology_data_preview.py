"""持久化本体数据预览快照。"""

from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text

from app.database import Base
from app.time_utils import utc_now


class OntologyDataPreviewSnapshot(Base):
    """按输入指纹复用的本体数据预览结果。

    快照保存完整聚合结果，避免 LLM 结构化规则在相同输入上重复调用模型。
    """

    __tablename__ = "ontology_data_preview_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    fingerprint = Column(String(128), nullable=False, index=True)
    request_limit = Column(Integer, nullable=False, default=20)
    status = Column(String(32), nullable=False, default="ready", index=True)
    llm_structuring_used = Column(Boolean, nullable=False, default=False)
    source_snapshot = Column(JSON, nullable=False, default=dict)
    rule_snapshot = Column(JSON, nullable=False, default=dict)
    result_payload = Column(JSON, nullable=False, default=dict)
    summary = Column(JSON, nullable=False, default=dict)
    error_message = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now, index=True)

    __table_args__ = (
        Index(
            "idx_ontology_data_preview_snapshot_lookup",
            "project_id",
            "ontology_id",
            "fingerprint",
            "status",
            "created_at",
        ),
    )

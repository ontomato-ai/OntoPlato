"""文件接入确定性流水线模型（Phase 1）。

上传文件后由确定性编排器按固定步骤执行（解析工作簿 → Sheet 分类 → 结构写入 →
行物化 → 语义翻译 → 关系识别 → 主键识别 → 完成校验）。遇到需要用户确定的决策点
（Sheet 歧义、布局修正、行准入、主键/关系确认）时暂停为 awaiting_decision，并把
决策请求落到 HumanReviewTask；回答后从断点继续。本模块独立于
``app.models`` 主文件，避免整文件覆盖影响其他会话的模型改动。
"""
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import relationship

from app.database import Base
from app.time_utils import utc_now


class FileOnboardingJob(Base):
    """文件接入确定性流水线任务记录。"""

    __tablename__ = "file_onboarding_jobs"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    job_id = Column(String(64), unique=True, nullable=False, index=True)
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    datasource_id = Column(
        BigInteger,
        ForeignKey("data_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # queued / running / awaiting_decision / completed / failed / cancelled
    status = Column(String(40), nullable=False, default="queued", index=True)
    # ai_assisted（AI 辅助接入） / template（模板化确定性接入）
    mode = Column(String(20), nullable=False, default="ai_assisted", server_default="ai_assisted")
    current_step = Column(String(80), nullable=True)
    step_index = Column(Integer, nullable=False, default=0)
    # [{key, label, status, started_at, finished_at, summary, error}]
    steps = Column(JSON, nullable=False, default=list)
    # 断点上下文：决策回答后从哪一步继续、需要携带什么中间产物
    checkpoint = Column(JSON, nullable=True)
    # 决策暂停上下文：{decision_id, kind, step, questions, evidence}
    decision = Column(JSON, nullable=True)
    progress = Column(Integer, nullable=False, default=0)
    # 各步骤产出摘要（tables_total、storage_mode、schema_recognition_report 等）
    result = Column(JSON, nullable=True)
    error = Column(Text, nullable=True)
    created_by = Column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    project = relationship("Project")
    datasource = relationship("DataSource")

    __table_args__ = (
        Index("idx_file_onboarding_project_status", "project_id", "status"),
        Index("idx_file_onboarding_datasource_active", "datasource_id", "status"),
    )

"""本体组合版本发布校验依据与缺陷豁免模型。

口径（2026-11-06 用户拍板）：**发布校验 findings 是发布门禁 / 风险豁免 / 同步分层 /
审计的内部证据，不是用户问题清单。** 用户可见问题清单一律来自
``build_governance_todos_payload``（见 docs/architecture/2026-11-06-发布检查与待提交版本单一清单口径.md）。
不要在页面、AI 工具或导出里把 findings 当第二套“待处理问题”展示。
"""

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint

from app.database import Base
from app.time_utils import utc_now


class OntologyReleaseValidationSnapshot(Base):
    """绑定候选固定内容的不可变发布校验快照。"""

    __tablename__ = "ontology_release_validation_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    candidate_id = Column(Integer, ForeignKey("ontology_release_candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_version_id = Column(Integer, ForeignKey("ontology_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    validation_no = Column(Integer, nullable=False)
    policy_key = Column(String(128), nullable=False)
    policy_version = Column(String(32), nullable=False)
    release_content_hash = Column(String(128), nullable=False)
    input_fingerprint = Column(String(128), nullable=False, index=True)
    source_context_hash = Column(String(128), nullable=False)
    target_context_hash = Column(String(128), nullable=False)
    llm_runtime_fingerprint = Column(String(128), nullable=False)
    preview_snapshot_id = Column(Integer, ForeignKey("ontology_data_preview_snapshots.id", ondelete="SET NULL"), nullable=True)
    publication_plan_checksum = Column(String(128), nullable=True)
    status = Column(String(32), nullable=False, default="completed", index=True)
    quality_status = Column(String(32), nullable=False, default="blocked", index=True)
    summary = Column(JSON, nullable=False, default=dict)
    snapshot_hash = Column(String(128), nullable=False, unique=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    completed_at = Column(DateTime, nullable=True)
    error_details = Column(JSON, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint("candidate_id", "validation_no", name="uq_release_validation_snapshot_no"),
        Index(
            "idx_release_validation_snapshot_lookup",
            "project_id",
            "ontology_id",
            "input_fingerprint",
            "created_at",
        ),
    )


class OntologyReleaseValidationFinding(Base):
    """发布校验快照中的一条确定性检查结果。"""

    __tablename__ = "ontology_release_validation_findings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    snapshot_id = Column(
        Integer,
        ForeignKey("ontology_release_validation_snapshots.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    check_key = Column(String(128), nullable=False)
    check_version = Column(String(32), nullable=False)
    category = Column(String(128), nullable=False, index=True)
    target_ref = Column(JSON, nullable=False, default=dict)
    target_ref_hash = Column(String(128), nullable=False)
    status = Column(String(32), nullable=False, index=True)
    severity = Column(String(16), nullable=False, index=True)
    principle_code = Column(String(128), nullable=False)
    principle_title = Column(String(255), nullable=False)
    principle_description = Column(Text, nullable=False, default="")
    evidence_refs = Column(JSON, nullable=False, default=list)
    expected_result = Column(JSON, nullable=False, default=dict)
    actual_result = Column(JSON, nullable=False, default=dict)
    impact = Column(Text, nullable=False, default="")
    recommendation = Column(Text, nullable=False, default="")
    action_key = Column(String(128), nullable=True)
    action_payload = Column(JSON, nullable=False, default=dict)
    skip_reason = Column(Text, nullable=True)
    waivable = Column(Boolean, nullable=False, default=False)
    blocks_version_publish = Column(Boolean, nullable=False, default=False)
    blocks_data_sync = Column(Boolean, nullable=False, default=False)
    finding_hash = Column(String(128), nullable=False, index=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        UniqueConstraint(
            "snapshot_id",
            "check_key",
            "target_ref_hash",
            name="uq_release_validation_finding_target",
        ),
        Index(
            "idx_release_validation_finding_snapshot_severity",
            "snapshot_id",
            "severity",
            "status",
        ),
    )


class OntologyReleaseWaiverDecision(Base):
    """候选版本绑定检查快照的风险豁免记录。"""

    __tablename__ = "ontology_release_waiver_decisions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    candidate_id = Column(Integer, ForeignKey("ontology_release_candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    validation_snapshot_id = Column(
        Integer,
        ForeignKey("ontology_release_validation_snapshots.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status = Column(String(32), nullable=False, default="recorded", index=True)
    reason = Column(Text, nullable=False)
    business_impact = Column(Text, nullable=False)
    accepted_risk = Column(Text, nullable=False)
    follow_up_owner = Column(String(255), nullable=False)
    due_at = Column(DateTime, nullable=True)
    requested_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    requested_at = Column(DateTime, nullable=False, default=utc_now)
    reviewed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    review_comment = Column(Text, nullable=True)
    decision_hash = Column(String(128), nullable=False, unique=True)

    __table_args__ = (
        Index("idx_release_waiver_candidate_status", "candidate_id", "status"),
    )


class OntologyReleaseWaiverItem(Base):
    """豁免决定逐条覆盖的 Finding 快照。"""

    __tablename__ = "ontology_release_waiver_items"

    id = Column(Integer, primary_key=True, autoincrement=True)
    decision_id = Column(
        Integer,
        ForeignKey("ontology_release_waiver_decisions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    finding_id = Column(
        Integer,
        ForeignKey("ontology_release_validation_findings.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    finding_hash = Column(String(128), nullable=False)
    accepted_risk = Column(Text, nullable=False)

    __table_args__ = (
        UniqueConstraint("decision_id", "finding_id", name="uq_release_waiver_item_finding"),
    )


__all__ = [
    "OntologyReleaseValidationSnapshot",
    "OntologyReleaseValidationFinding",
    "OntologyReleaseWaiverDecision",
    "OntologyReleaseWaiverItem",
]

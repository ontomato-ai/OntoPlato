"""知识提取 V2 模型。"""
from datetime import datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.types import UserDefinedType

from app.database import Base


class ChunkVector(UserDefinedType):
    """最小 pgvector 类型声明（不依赖 pgvector Python 包）。

    只用于 ORM metadata：真实 DDL 由迁移 `20261028_chunk_embeddings` 创建，
    写入/检索走原生 SQL（CAST(:vec AS vector)）。
    """

    cache_ok = True

    def __init__(self, dimensions=1024):
        self.dimensions = int(dimensions)

    def get_col_spec(self, **_kwargs) -> str:
        return f"vector({self.dimensions})"


class ModelingInputSnapshot(Base):
    """本体建模与知识增强共享的事实输入快照。"""

    __tablename__ = "modeling_input_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, index=True)

    bundle_id = Column(String(128), nullable=False, unique=True, index=True)
    analysis_run_id = Column(String(128), nullable=False, index=True)

    manifest_uri = Column(String(1000), nullable=False)
    source_analysis_uri = Column(String(1000), nullable=True)
    logical_tables_uri = Column(String(1000), nullable=True)
    semantic_hints_uri = Column(String(1000), nullable=True)
    profiling_report_uri = Column(String(1000), nullable=True)

    review_required = Column(Boolean, default=False, nullable=False)
    recommended_next_action = Column(String(64), nullable=True)
    status = Column(String(32), default="ready", nullable=False, index=True)

    quality_score = Column(Float, default=0.0, nullable=False)
    diagnosis_confidence = Column(Float, default=0.0, nullable=False)
    semantic_confidence = Column(Float, default=0.0, nullable=False)

    summary_json = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    project = relationship("Project")
    data_source = relationship("DataSource")


class OntologyModelingSession(Base):
    """基于建模输入快照创建的本体建模会话。"""

    __tablename__ = "ontology_modeling_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(100), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    snapshot_id = Column(Integer, ForeignKey("modeling_input_snapshots.id", ondelete="CASCADE"), nullable=False, index=True)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="SET NULL"), nullable=True, index=True)

    entry_mode = Column(String(64), default="direct_modeling", nullable=False)
    status = Column(String(32), default="active", nullable=False, index=True)
    knowledge_overlay_enabled = Column(Boolean, default=True, nullable=False)
    context_json = Column(JSON, default=dict)

    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    project = relationship("Project")
    snapshot = relationship("ModelingInputSnapshot")
    data_source = relationship("DataSource")
    ontology = relationship("OntologyModel")
    creator = relationship("User", foreign_keys=[created_by])


class SemanticHintSet(Base):
    """将语义提示结构化落库，供建模和知识增强共用。"""

    __tablename__ = "semantic_hint_sets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False, index=True)
    snapshot_id = Column(Integer, ForeignKey("modeling_input_snapshots.id", ondelete="CASCADE"), nullable=False, index=True)

    table_key = Column(String(200), nullable=True, index=True)
    hint_type = Column(String(64), nullable=False, index=True)
    subject_name = Column(String(255), nullable=True)
    payload_json = Column(JSON, default=dict)

    confidence = Column(Float, default=0.0, nullable=False)
    status = Column(String(32), default="ready", nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    snapshot = relationship("ModelingInputSnapshot")


class KnowledgeSource(Base):
    """知识来源抽象，统一承接 Artifact、文档与人工录入。"""

    __tablename__ = "knowledge_sources"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)

    source_kind = Column(String(32), nullable=False, index=True)
    source_name = Column(String(255), nullable=False)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True, index=True)
    bundle_id = Column(String(128), nullable=True, index=True)
    source_uri = Column(String(1000), nullable=True)

    # 文档内容存储（用于 document 类型的 source）
    content = Column(Text, nullable=True)
    content_type = Column(String(255), nullable=True)  # text/plain, text/markdown, application/json, application/vnd.openxmlformats-officedocument.wordprocessingml.document
    metadata_json = Column(JSON, nullable=True)  # 文档元数据（页数、字数等）

    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    project = relationship("Project")
    data_source = relationship("DataSource")
    creator = relationship("User", foreign_keys=[created_by])


class KnowledgeExtractionJob(Base):
    """可选知识增强任务，而非建模前置门禁。"""

    __tablename__ = "knowledge_extraction_jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    source_id = Column(Integer, ForeignKey("knowledge_sources.id", ondelete="SET NULL"), nullable=True, index=True)
    snapshot_id = Column(Integer, ForeignKey("modeling_input_snapshots.id", ondelete="SET NULL"), nullable=True, index=True)

    job_type = Column(String(32), default="artifact_enrichment", nullable=False, index=True)
    status = Column(String(32), default="pending", nullable=False, index=True)
    progress = Column(Integer, default=0, nullable=False)
    current_step = Column(String(100), nullable=True)
    review_required = Column(Boolean, default=False, nullable=False)

    options_json = Column(JSON, default=dict)
    result_counts_json = Column(JSON, default=dict)
    logs = Column(JSON, default=list)

    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    project = relationship("Project")
    source = relationship("KnowledgeSource")
    snapshot = relationship("ModelingInputSnapshot")
    creator = relationship("User", foreign_keys=[created_by])


class KnowledgeObject(Base):
    """项目级业务对象。"""

    __tablename__ = "knowledge_objects"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)

    canonical_name = Column(String(255), nullable=False, index=True)
    display_name = Column(String(255), nullable=False)
    english_name = Column(String(255), nullable=True)
    domain = Column(String(128), nullable=True, index=True)
    object_type = Column(String(64), nullable=True, index=True)
    definition = Column(Text, nullable=True)

    source_summary = Column(JSON, default=dict)
    confidence = Column(Float, default=0.0, nullable=False)
    is_core = Column(Boolean, default=False, nullable=False)

    # 风险标记字段
    has_risk = Column(Boolean, default=False, nullable=False)
    risk_reasons = Column(JSON, default=list)
    merge_decision = Column(JSON, default=dict)
    merge_strategy = Column(String(50), nullable=True)
    # 资产状态：candidate（默认，尚未被本体采纳）/ adopted（平台按本体引用维护）/ deprecated（明确不用了）
    # 「落点」不冗余存储——由 ontology_knowledge_references 实时聚合：**状态是决定，落点是事实**。
    status = Column(String(32), default="candidate", server_default="candidate", nullable=False)

    created_from_job_id = Column(Integer, ForeignKey("knowledge_extraction_jobs.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    attributes = relationship(
        "KnowledgeObjectAttribute",
        back_populates="object",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="select",
    )
    actions = relationship(
        "KnowledgeObjectAction",
        back_populates="object",
        cascade="all, delete-orphan",
        passive_deletes=True,
        lazy="select",
    )


class KnowledgeObjectAction(Base):
    """业务对象的动作/函数候选。

    业务流程中的活动/事件节点沉淀为所属业务对象的动作（function）或事件（event），
    与属性并列——对象不止有属性，还有「能做什么」。
    """

    __tablename__ = "knowledge_object_actions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    object_id = Column(Integer, ForeignKey("knowledge_objects.id", ondelete="CASCADE"), nullable=False, index=True)

    name = Column(String(255), nullable=False)
    display_name = Column(String(255), nullable=True)
    kind = Column(String(32), nullable=False, default="function")  # function | event
    definition = Column(Text, nullable=True)

    source_summary = Column(JSON, default=dict)
    confidence = Column(Float, default=0.0, nullable=False)

    object = relationship("KnowledgeObject", back_populates="actions")


class KnowledgeObjectAttribute(Base):
    """业务对象属性。"""

    __tablename__ = "knowledge_object_attributes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    object_id = Column(Integer, ForeignKey("knowledge_objects.id", ondelete="CASCADE"), nullable=False, index=True)

    name = Column(String(255), nullable=False)
    display_name = Column(String(255), nullable=True)
    data_type = Column(String(64), nullable=True)
    definition = Column(Text, nullable=True)

    nullable = Column(Boolean, default=True, nullable=False)
    is_identifier = Column(Boolean, default=False, nullable=False)
    is_required = Column(Boolean, default=False, nullable=False)

    source_field_hint = Column(JSON, default=dict)
    # source_column 列在数据库中不存在，已移除
    confidence = Column(Float, default=0.0, nullable=False)

    object = relationship("KnowledgeObject", back_populates="attributes")


class KnowledgeTerm(Base):
    """业务术语表。"""

    __tablename__ = "knowledge_terms"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)

    term = Column(String(255), nullable=False, index=True)
    aliases_json = Column(JSON, default=list)
    english_name = Column(String(255), nullable=True)
    definition = Column(Text, nullable=True)
    domain = Column(String(128), nullable=True, index=True)

    related_object_id = Column(Integer, ForeignKey("knowledge_objects.id", ondelete="SET NULL"), nullable=True, index=True)
    field_mapping_hint = Column(Text, nullable=True)

    confidence = Column(Float, default=0.0, nullable=False)

    # 风险标记字段
    has_risk = Column(Boolean, default=False, nullable=False)
    risk_reasons = Column(JSON, default=list)
    merge_decision = Column(JSON, default=dict)
    merge_strategy = Column(String(50), nullable=True)
    # 资产状态：candidate（默认）/ adopted（平台按本体引用维护）/ deprecated（明确不用了）
    # 「落点」由 ontology_knowledge_references 实时聚合，不冗余存储。
    status = Column(String(32), default="candidate", server_default="candidate", nullable=False)

    created_from_job_id = Column(Integer, ForeignKey("knowledge_extraction_jobs.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class KnowledgeRule(Base):
    """业务规则表。"""

    __tablename__ = "knowledge_rules"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)

    name = Column(String(255), nullable=False, index=True)
    rule_kind = Column(String(64), nullable=True, index=True)
    description = Column(Text, nullable=True)

    applicable_scope = Column(String(64), nullable=True)
    applicable_object_id = Column(Integer, ForeignKey("knowledge_objects.id", ondelete="SET NULL"), nullable=True, index=True)

    condition_expression = Column(Text, nullable=True)
    business_formula = Column(Text, nullable=True)
    severity = Column(String(32), nullable=True)

    confidence = Column(Float, default=0.0, nullable=False)

    # 风险标记字段
    has_risk = Column(Boolean, default=False, nullable=False)
    risk_reasons = Column(JSON, default=list)
    merge_decision = Column(JSON, default=dict)
    merge_strategy = Column(String(50), nullable=True)
    # 资产状态：candidate（默认）/ adopted（平台按本体引用维护）/ deprecated（明确不用了）
    # 「落点」由 ontology_knowledge_references 实时聚合，不冗余存储。
    status = Column(String(32), default="candidate", server_default="candidate", nullable=False)

    created_from_job_id = Column(Integer, ForeignKey("knowledge_extraction_jobs.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class KnowledgeRelation(Base):
    """业务对象间关系。"""

    __tablename__ = "knowledge_relations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)

    subject_object_id = Column(Integer, ForeignKey("knowledge_objects.id", ondelete="CASCADE"), nullable=False, index=True)
    predicate = Column(String(128), nullable=False, index=True)
    object_object_id = Column(Integer, ForeignKey("knowledge_objects.id", ondelete="CASCADE"), nullable=False, index=True)

    relation_type = Column(String(32), nullable=True)
    description = Column(Text, nullable=True)
    evidence_type = Column(String(64), nullable=True)

    confidence = Column(Float, default=0.0, nullable=False)

    # 风险标记字段
    has_risk = Column(Boolean, default=False, nullable=False)
    risk_reasons = Column(JSON, default=list)
    merge_decision = Column(JSON, default=dict)
    merge_strategy = Column(String(50), nullable=True)
    # 资产状态：candidate（默认）/ adopted（平台按本体引用维护）/ deprecated（明确不用了）
    # 「落点」由 ontology_knowledge_references 实时聚合，不冗余存储。
    status = Column(String(32), default="candidate", server_default="candidate", nullable=False)

    created_from_job_id = Column(Integer, ForeignKey("knowledge_extraction_jobs.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class KnowledgeFlow(Base):
    """业务流程知识。"""

    __tablename__ = "knowledge_flows"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)

    name = Column(String(255), nullable=False, index=True)
    flow_type = Column(String(64), nullable=True, index=True)
    description = Column(Text, nullable=True)

    participants_json = Column(JSON, default=list)
    nodes_json = Column(JSON, default=list)
    edges_json = Column(JSON, default=list)
    # 空泳道（无成员节点）的拖动位置：{泳道名: 垂直偏移}，画布布局时叠加到默认槽位
    lane_positions_json = Column(JSON, default=dict, nullable=False)

    confidence = Column(Float, default=0.0, nullable=False)

    # 风险标记字段
    has_risk = Column(Boolean, default=False, nullable=False)
    risk_reasons = Column(JSON, default=list)
    merge_decision = Column(JSON, default=dict)
    merge_strategy = Column(String(50), nullable=True)
    # 资产状态：candidate（默认）/ adopted（平台按本体引用维护）/ deprecated（明确不用了）
    # 「落点」由 ontology_knowledge_references 实时聚合，不冗余存储。
    status = Column(String(32), default="candidate", server_default="candidate", nullable=False)

    created_from_job_id = Column(Integer, ForeignKey("knowledge_extraction_jobs.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)


class KnowledgeFlowParticipant(Base):
    """项目级共享的业务流程业务对象（泳道）。

    同名业务对象在项目内唯一；流程通过名称引用业务对象（participants_json 仍是名称数组），
    重命名业务对象时由服务层把新名称传播到该项目的所有流程（participants/nodes.actor/lane_positions）。
    """

    __tablename__ = "knowledge_flow_participants"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)

    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_knowledge_flow_participants_project_name"),
    )


class KnowledgeEvidence(Base):
    """知识依据，用于溯源和解释。"""

    __tablename__ = "knowledge_evidences"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)

    knowledge_type = Column(String(32), nullable=False, index=True)
    knowledge_id = Column(Integer, nullable=False, index=True)

    evidence_type = Column(String(64), nullable=False, index=True)
    source_id = Column(Integer, ForeignKey("knowledge_sources.id", ondelete="SET NULL"), nullable=True, index=True)

    # 分片链接（可查询）：把「这条依据来自哪份资料的哪个分片」从 locator_json 自由字典
    # 提升为真实列，代价是旧档案这两列为 NULL——读取侧一律按「未知」处理，不回填不判错。
    # 用途：① 分片 → 知识反查（下钻展示）；② 文档抽取覆盖/差集（未引用分片清单）。
    source_chunk_index = Column(Integer, nullable=True)
    source_chunk_key = Column(String(191), nullable=True)

    artifact_uri = Column(String(1000), nullable=True)
    locator_json = Column(JSON, default=dict)
    snippet = Column(Text, nullable=True)
    structured_payload_json = Column(JSON, default=dict)

    confidence = Column(Float, default=0.0, nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)

    __table_args__ = (
        Index(
            "idx_knowledge_evidence_source_chunk",
            "project_id",
            "source_id",
            "source_chunk_index",
        ),
    )


class KnowledgeCanonicalEntity(Base):
    """知识融合后的项目级语义主实体。"""

    __tablename__ = "knowledge_canonical_entities"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)

    entity_type = Column(String(32), nullable=False, index=True)
    canonical_name = Column(String(255), nullable=False, index=True)
    display_name = Column(String(255), nullable=True)
    aliases_json = Column(JSON, default=list)
    merged_asset_ids_json = Column(JSON, default=list)

    confidence = Column(Float, default=0.0, nullable=False)
    merge_reason = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    metadata_json = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    project = relationship("Project")
    creator = relationship("User", foreign_keys=[created_by])

    __table_args__ = (
        UniqueConstraint("project_id", "entity_type", "canonical_name", name="uq_knowledge_canonical_entity_name"),
        Index("idx_knowledge_canonical_entity_scope", "project_id", "entity_type"),
    )


class OntologyKnowledgeReference(Base):
    """本体建模实际使用知识资产的结构化引用事实。"""

    __tablename__ = "ontology_knowledge_references"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)

    knowledge_type = Column(String(32), nullable=False, index=True)
    knowledge_id = Column(Integer, nullable=False, index=True)

    target_type = Column(String(32), nullable=False, index=True)
    target_key = Column(String(255), nullable=False, index=True)
    reference_role = Column(String(64), nullable=False)

    confidence = Column(Float, default=0.0, nullable=False)
    source = Column(String(32), default="agent", nullable=False)
    reason = Column(Text, nullable=True)
    metadata_json = Column(JSON, default=dict)

    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now)

    project = relationship("Project")
    ontology = relationship("OntologyModel")
    creator = relationship("User", foreign_keys=[created_by])

    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "ontology_id",
            "knowledge_type",
            "knowledge_id",
            "target_type",
            "target_key",
            "reference_role",
            name="uq_ontology_knowledge_reference_target",
        ),
        Index("idx_ontology_knowledge_ref_scope", "project_id", "ontology_id"),
        Index("idx_ontology_knowledge_ref_knowledge", "knowledge_type", "knowledge_id"),
        Index("idx_ontology_knowledge_ref_target", "target_type", "target_key"),
    )


class KnowledgeChangeRecord(Base):
    """项目知识库增强记录。"""

    __tablename__ = "knowledge_change_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)

    record_no = Column(Integer, nullable=False)
    summary_json = Column(JSON, default=dict)

    change_type = Column(String(64), nullable=True)
    change_ref_id = Column(String(128), nullable=True)

    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)


class KnowledgeRetrievalLog(Base):
    """检索质量日志：问了什么、召回了什么、有没有被用上。

    「采纳」是可观测的确定性事实：后续写入的知识依据引用了这次返回的分片，或后续按引用
    回读了它。用来区分两类问题——**召回没找到**（`zero_hit`）与**找到但没被采用**
    （`hit_count > 0 and adopted_count == 0`），两者的处置完全不同。
    """

    __tablename__ = "knowledge_retrieval_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    session_id = Column(String(128), nullable=True)

    query = Column(Text, nullable=False)
    retrieval_mode = Column(String(16), nullable=False, default="vector")
    degraded_reason = Column(String(64), nullable=True)
    keywords = Column(JSON, nullable=False, default=list)
    evidence_scope = Column(JSON, nullable=False, default=dict)
    score_gate = Column(JSON, nullable=False, default=dict)

    hit_count = Column(Integer, nullable=False, default=0)
    zero_hit = Column(Boolean, nullable=False, default=False)
    evidence_sufficient = Column(Boolean, nullable=False, default=False)

    hits = Column(JSON, nullable=False, default=list)
    adopted_hits = Column(JSON, nullable=False, default=list)
    adopted_count = Column(Integer, nullable=False, default=0)

    created_at = Column(DateTime, default=datetime.now, nullable=False)


Index("idx_knowledge_retrieval_logs_project_created", KnowledgeRetrievalLog.project_id, KnowledgeRetrievalLog.created_at)
Index("idx_knowledge_retrieval_logs_project_zero_hit", KnowledgeRetrievalLog.project_id, KnowledgeRetrievalLog.zero_hit)


class KnowledgeMiningLedger(Base):
    """文档深挖覆盖账本（项目级工作产物）。

    账本要跨会话、跨上下文压缩存活，所以由**项目持有**，工作区文件只作视图；页面对它
    只读展示。它**不是业务实体**：不引入审批/状态语义，也不做成完成门禁——"还差什么"
    由数据库的权威覆盖数字与账本里已解释的部分相减得出，是否收敛是事实，不是关卡。
    """

    __tablename__ = "knowledge_mining_ledgers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    # 每次写入 +1：让"这轮改了什么"可对账（不做乐观锁，冲突取并集而不是报错）
    revision = Column(Integer, nullable=False, default=1)
    # 账本正文按段存放（dimensions / matrix / chunk_notes / conflicts / budget / gaps / corpus），
    # 段内结构属方法论范畴，平台只做键级校验，不把字段写死
    sections = Column(JSON, nullable=False, default=dict)
    last_session_id = Column(String(128), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=False)


class ChunkEmbedding(Base):
    """原文分片向量（独立表，pgvector HNSW 可索引）。

    2026-10-28：分片向量从 memories 迁出；`embedding` 固定 1024 维（text-embedding-v4）。
    内容哈希用于增量：content_hash 不变时无需重新嵌入。
    """

    __tablename__ = "chunk_embeddings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    chunk_id = Column(
        Integer,
        ForeignKey("document_chunks.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    model = Column(String(100), nullable=True)
    dim = Column(Integer, nullable=True)
    content_hash = Column(String(64), nullable=True)
    embedding = Column(ChunkVector(), nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=True)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=True)


class StructuredDocumentFact(Base):
    """机器结构化文件（SLCL/XML 等）的确定性事实。

    2026-10-28：结构化文件不再只靠原文分片 + 向量；解析器把屏柜/装置/端子/连接
    写成可查询事实，工具优先读这张表，缺失时才回退到源文件解析。
    """

    __tablename__ = "structured_document_facts"
    __table_args__ = (
        UniqueConstraint(
            "project_id", "source_id", "fact_type", "fact_key",
            name="uq_structured_fact_source_type_key",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_id = Column(
        Integer,
        ForeignKey("knowledge_sources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    fact_type = Column(String(32), nullable=False, index=True)
    fact_key = Column(String(512), nullable=False)
    parent_key = Column(String(512), nullable=True)
    name = Column(String(512), nullable=True)
    path = Column(Text, nullable=True)
    payload = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, onupdate=datetime.now, nullable=True)


Index("idx_modeling_snapshot_project_datasource", ModelingInputSnapshot.project_id, ModelingInputSnapshot.datasource_id)
Index("idx_modeling_session_project_snapshot", OntologyModelingSession.project_id, OntologyModelingSession.snapshot_id)
Index("idx_semantic_hint_snapshot_type", SemanticHintSet.snapshot_id, SemanticHintSet.hint_type)
Index("idx_knowledge_object_project_name", KnowledgeObject.project_id, KnowledgeObject.canonical_name)
Index("idx_knowledge_term_project_term", KnowledgeTerm.project_id, KnowledgeTerm.term)
Index("idx_knowledge_rule_project_name", KnowledgeRule.project_id, KnowledgeRule.name)
Index("idx_knowledge_relation_project_predicate", KnowledgeRelation.project_id, KnowledgeRelation.predicate)
Index("idx_knowledge_flow_project_name", KnowledgeFlow.project_id, KnowledgeFlow.name)

"""数据模型包"""
from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    BigInteger,
    String,
    Text,
    text,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    JSON,
    Index,
    CheckConstraint,
    UniqueConstraint,
    event,
)
from sqlalchemy.orm import relationship, validates
from sqlalchemy.dialects.postgresql import JSONB
from app.database import Base
from app.models.workbench_check_snapshot import WorkbenchCheckSnapshot
from app.models.project_compatibility import project_compatibility_runs
from app.schemas.field_mapping import mapping_disposition
from app.time_utils import utc_now

# Import memory models
from app.models.memory import (
    MemoryModel,
    MemoryLink,
    FeedbackModel,
    SuccessCaseModel,
    EvolutionLog,
)

# Import API Platform models
from app.models.api_platform import (
    APIClient,
    APIKey,
    APIUsageLog,
    APIAuditLog,
)

# AI Runtime 运行态模型
from app.models.ai_runtime import (
    AuthorizationEnvelope,
    ConversationSession,
    ConversationMessage,
    ConversationAttachment,
    ConversationContextItem,
    ConversationBranch,
    ExecutionContextSnapshot,
    TraceEvent,
    ModuleExecutionRecord,
    ConversationTimelineEvent,
    ConversationGoal,
    ConversationQueueItem,
)
from app.models.ai_agent_run import AIAgentRun
# 专家 Agent 平面（2026-11-02 反转 2026-09-25「撤回 Agent 平面」，重新支持用户自定义 Agent）
from app.models.ai_agent import AiAgent, AiAgentVersion  # noqa: F401
from app.models.ai_observability import AIExecutionSpanIndex, AIModelUsageLedger, AITraceIndex
# 注册文件接入作业模型（20260836_file_onboarding_jobs 迁移对应 ORM 元数据）
from app.models.file_onboarding import FileOnboardingJob  # noqa: F401
from app.models.ontology_versioning import (
    OntologyGenerationRun,
    OntologyMappingBundle,
    OntologyRevision,
)
from app.models.ontology_release_candidate import OntologyReleaseCandidate
from app.models.ontology_import_run import OntologyImportRun, OntologyImportOutbox
from app.models.ontology_manager import (
    OntologyApplicationBinding,
    OntologyApplicationBindingAudit,
    OntologyAppBlueprint,
    OntologyAppBlueprintVersion,
    OntologyCapabilityInvocation,
)
from app.models.ontology_release_validation import (
    OntologyReleaseValidationFinding,
    OntologyReleaseValidationSnapshot,
    OntologyReleaseWaiverDecision,
    OntologyReleaseWaiverItem,
)
from app.models.api_source_sync import (
    ApiProviderDefinition,
    ApiSourceOnboardingDraft,
    ApiSourceCheckpoint,
    ApiSourceRecordInventory,
    ApiSourceRecordLineage,
    ApiSourceResourceBinding,
    ApiSourceSyncDispatch,
    ApiSourceSyncPolicy,
    DataSourceSecret,
)
from app.models.ontology_distribution import (
    OntologyDistributionDelivery,
    OntologyDistributionSubscription,
)
from app.models.scheduled_task import (
    ScheduledTaskAuthorizationRevision,
    ScheduledTaskCapacityLease,
    ScheduledTaskOutbox,
    ScheduledTaskPlan,
    ScheduledTaskRun,
)
from app.models.source_change import SourceDataChangeBatch, SourceDataRevision
from app.models.source_relationship_fact import SourceRelationshipFact
from app.models.relationship_candidate_review import RelationshipCandidateReview
from app.models.relationship_bridge_declaration import RelationshipBridgeDeclaration
from app.models.relationship_validation_job import RelationshipValidationJob
from app.models.relationship_profile_run import RelationshipProfileRun
from app.models.column_embedding_cache import ColumnEmbeddingCache
from app.models.quality_execution import (
    QualityCheckRun,
    QualityFailureLocator,
    QualityMetric,
    QualityRun,
    QualityRunFinding,
)

# Import RBAC models
from app.models.roles import (
    Permission,
    Role,
    UserRole,
    RolePermission,
    Department,
    UserGroup,
    UserGroupMember,
    Domain,
    AuthEventLog,
    SystemSetting,
    AuditLog,
)

# Import notification models
from app.models.notification_models import (
    NotificationPreference,
    NotificationTemplate,
    NotificationChannelConfig,
    NotificationLog,
)

# Import support center models
from app.models.support import (
    SupportIssue,
    SupportIssueEvent,
    SupportFeedback,
    SupportKnowledgeSource,
)

# Import knowledge v2 models
from app.models.knowledge_v2 import (
    ModelingInputSnapshot,
    OntologyModelingSession,
    SemanticHintSet,
    KnowledgeSource,
    KnowledgeExtractionJob,
    KnowledgeObject,
    KnowledgeObjectAttribute,
    KnowledgeObjectAction,
    KnowledgeTerm,
    KnowledgeRule,
    KnowledgeRelation,
    KnowledgeFlow,
    KnowledgeFlowParticipant,
    KnowledgeEvidence,
    KnowledgeCanonicalEntity,
    OntologyKnowledgeReference,
    KnowledgeChangeRecord,
    KnowledgeRetrievalLog,
    KnowledgeMiningLedger,
    ChunkEmbedding,
    StructuredDocumentFact,
)

# 逐批建模 walkthrough（批次状态；业务事实仍落建模草稿/关系候选）
from app.models.modeling_walkthrough import (
    ModelingBatch,
    ModelingBatchItem,
    ModelingWalkthrough,
)

# Token 使用统计
from app.models.token_usage import ProjectTokenUsage, SystemTokenUsage

# 业务问题层
from app.models.business_question import (
    BusinessQuestionSet,
    BusinessQuestion,
    BusinessQuestionEvidence,
    OntologyQuestionValidation,
    OntologyQuestionReference,
    QuestionEvaluationRun,
    QuestionEvaluationItem,
)

# 模型库
from app.models.model_library import (
    ModelIndustry,
    ModelObject,
    ModelProperty,
    ModelRelationship,
)

from app.models.industry_knowledge import (
    IndustryKnowledgePack,
    IndustryKnowledgeAsset,
    IndustryKnowledgeGenerationJob,
    ProjectIndustryPackBinding,
    ProjectIndustryAssetAdoption,
)

from app.models.mapping_rule_canvas import (
    OntologyMappingRuleVersion,
    OntologyMappingRuleNode,
    OntologyMappingRuleEdge,
    OntologyMappingRuleValidationRun,
    OntologyMappingRuleValidationResult,
)
from app.models.ontology_data_preview import OntologyDataPreviewSnapshot
from app.models.field_modeling_advice import FieldModelingAdvice
from app.models.external_namespace_binding import ExternalNamespaceBinding
from app.models.external_ontology_sync import ExternalOntologySyncState
from app.models.password_reset import PasswordResetToken
from app.models.ontology_modeling_scope import (
    OntologyModelingScopeRule,
    OntologyModelingScopeState,
)


# ============ 核心模型 ============

class User(Base):
    """用户表"""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    username = Column(String(100), unique=True, nullable=False, index=True)
    email = Column(String(200), unique=True, nullable=True)
    password_hash = Column(String(255), nullable=False)
    full_name = Column(String(200), nullable=True)
    department_id = Column(Integer, ForeignKey("departments.id", ondelete="SET NULL"), nullable=True)
    status = Column(String(50), default="pending_initial_password", nullable=False, index=True)
    is_active = Column(Boolean, default=True)  # 兼容旧字段，真实状态以 status 为准
    is_superuser = Column(Boolean, default=False)
    must_change_password = Column(Boolean, default=True)
    failed_login_attempts = Column(Integer, default=0)
    locked_until = Column(DateTime, nullable=True)
    password_changed_at = Column(DateTime, nullable=True)
    last_login_at = Column(DateTime, nullable=True)
    # 用户 2026-10-19：登录后自动落地哪个项目改由**服务端记忆**（不依赖浏览器缓存）。
    # 语义 = 该用户最近一次进入的项目；项目被删除时由数据库外键置空，入口回退到项目列表第一项。
    # 注意：不要用 `projects.updated_at` 推断"最近打开"—— 它会被调度器/工具等非用户写入抬高。
    last_project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    settings = Column(JSON, default=dict, nullable=False, server_default=text("'{}'"))
    # 用户 2026-10-19：密保问题（无邮件/短信能力下的自助找回密码）。
    # 结构：[{"code": "primary_school", "answer_hash": "<bcrypt>", "updated_at": "..."}]
    # 只存答案哈希与题目 code；题目文案由前后端 catalog 按 code 映射，不随用户数据漂移。
    security_questions = Column(JSON, default=list, nullable=False, server_default=text("'[]'"))
    source_type = Column(String(50), default="manual", nullable=False, server_default="manual")
    source_ref = Column(String(200), nullable=True)
    token_version = Column(Integer, default=1, nullable=False)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    department = relationship("Department", back_populates="users", foreign_keys=[department_id])
    projects = relationship("ProjectMember", back_populates="user", foreign_keys="ProjectMember.user_id")
    notifications = relationship("Notification", back_populates="user")
    # 用户 2026-09-30（等保「安全审计」）：**去掉 delete-orphan** —— 原来删用户会被 ORM 连带删除其审计日志
    # （等于抹掉操作痕迹）；现在改为把删除交给数据库外键 ON DELETE SET NULL，
    # 审计记录保留、user_id 置空，配合 audit_logs 的只追加触发器。
    audit_logs = relationship("AuditLog", back_populates="user", passive_deletes=True)
    user_roles = relationship("UserRole", back_populates="user", cascade="all, delete-orphan", foreign_keys="UserRole.user_id")
    assigned_review_tasks = relationship(
        "HumanReviewTask",
        foreign_keys="HumanReviewTask.assignee_id",
        back_populates="assignee",
        overlaps="assignee",
    )
    confirmed_logical_tables = relationship(
        "ConfirmedLogicalTable",
        foreign_keys="ConfirmedLogicalTable.confirmed_by",
        back_populates="confirmer",
        overlaps="confirmer",
    )


class ExternalIdentity(Base):
    """外部平台用户与本地用户映射。"""
    __tablename__ = "external_identities"

    id = Column(Integer, primary_key=True, autoincrement=True)
    provider = Column(String(50), nullable=False, index=True)
    external_user_id = Column(String(200), nullable=False)
    local_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    external_username = Column(String(200), nullable=True)
    external_email = Column(String(200), nullable=True)
    external_mobile = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=utc_now)
    last_login_at = Column(DateTime, nullable=True)

    local_user = relationship("User")

    __table_args__ = (
        Index("idx_external_identity_unique", "provider", "external_user_id", unique=True),
    )


class ExternalSmartqaDomain(Base):
    """本系统用户 ↔ 问数系统业务域 的绑定（用户 × 每套问数系统 × 每个域 一行）。

    口径见 `docs/integration/2026-09-21-问数业务域与默认目标系统方案.md` §8 与
    `docs/lessons/decisions.md` 2026-10-16 条目：

    - **目标级（项目 × 目标）**：本次同步落到哪个域，存 `publish_targets.config.domain_id`
      —— 同一用户的不同项目、不同目标可以各用不同的域；
    - **用户级注册表（本表）**：该用户在**某套问数系统**上创建/绑定过的域，一个域一行；
      同一套系统内可以有多行（用户在问数侧被加进多个域、或不同项目选了不同域）；
    - 问数按「用户名 + 域」区分成员：``admin_login_code`` 相同但域不同时，SSO 认人要靠
      票据里的 ``domain_id`` 消歧，只给账号名时**不猜**。
    """

    __tablename__ = "external_smartqa_domains"

    id = Column(Integer, primary_key=True, autoincrement=True)
    provider = Column(String(50), nullable=False, default="wenshu")
    local_user_id = Column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    domain_id = Column(String(100), nullable=False)
    domain_name = Column(String(200), nullable=False)
    admin_login_code = Column(String(200), nullable=False)
    # 建域时使用的问数地址（区分测试/生产，避免测试域被生产复用）
    endpoint = Column(String(500), nullable=False, default="")
    status = Column(String(30), nullable=False, default="active")
    version = Column(Integer, nullable=False, default=1)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)
    metadata_json = Column(JSON, default=dict)

    local_user = relationship("User", foreign_keys=[local_user_id])

    __table_args__ = (
        # 2026-10-16：唯一键 (provider, endpoint, local_user_id, domain_id)。
        # - 按 endpoint 分行：域 ID 是登录凭据的一部分（问数 4.0 不带 domainId 拿不到 tk），
        #   客户接两套问数系统时不能互相覆盖；
        # - 同一套系统内允许一个用户有多行：用户在问数侧可能被加进多个域，且**同一个用户的
        #   不同项目/目标可以显式选用不同域**（项目级选择存 publish_targets.config.domain_id）。
        Index(
            "idx_external_smartqa_domain_scope",
            "provider",
            "endpoint",
            "local_user_id",
            "domain_id",
            unique=True,
        ),
        Index("idx_external_smartqa_domain_code", "provider", "admin_login_code"),
        Index(
            "idx_external_smartqa_domain_endpoint_code",
            "provider",
            "endpoint",
            "admin_login_code",
        ),
    )


class SsoTicket(Base):
    """一次性 SSO 登录票据。"""
    __tablename__ = "sso_tickets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ticket = Column(String(128), unique=True, nullable=False, index=True)
    provider = Column(String(50), nullable=False, index=True)
    external_user_id = Column(String(200), nullable=False)
    local_user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    target_path = Column(String(500), nullable=False, default="/platform")
    entry_type = Column(String(50), nullable=True)
    namespace = Column(String(100), nullable=True)
    normalized_namespace = Column(String(100), nullable=True)
    class_path = Column(String(300), nullable=True)
    class_name = Column(String(200), nullable=True)
    entry_context_id = Column(String(128), unique=True, nullable=True, index=True)
    entry_context_expires_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now)

    local_user = relationship("User")


class TrainingInvitation(Base):
    """受控自助注册链接。"""
    __tablename__ = "training_invitations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(200), nullable=False)
    token_hash = Column(String(128), unique=True, nullable=False, index=True)
    token_value = Column(String(255), nullable=True)
    department_id = Column(Integer, ForeignKey("departments.id", ondelete="SET NULL"), nullable=True)
    default_role_code = Column(String(50), nullable=False, default="platform_user")
    max_uses = Column(Integer, nullable=False, default=50)
    used_count = Column(Integer, nullable=False, default=0)
    expires_at = Column(DateTime, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    department = relationship("Department")
    creator = relationship("User", foreign_keys=[created_by])

    __table_args__ = (
        Index("idx_training_invitation_active", "is_active", "expires_at"),
    )


class AnalyticsSemanticAsset(Base):
    """面向问数/查数的语义资产，与本体建模依据分库存放。"""
    __tablename__ = "analytics_semantic_assets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    asset_type = Column(String(50), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    aliases = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    expression = Column(Text, nullable=True)
    conditions = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    ontology_refs = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    field_refs = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    question_refs = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    evidence_refs = Column(JSON, nullable=False, default=list, server_default=text("'[]'"))
    status = Column(String(50), nullable=False, default="draft", server_default="draft", index=True)
    confidence = Column(Float, nullable=False, default=0.0, server_default="0")
    created_by_agent_run_id = Column(String(100), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    metadata_json = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    project = relationship("Project")
    creator = relationship("User", foreign_keys=[created_by])

    __table_args__ = (
        CheckConstraint("asset_type in ('term', 'rule', 'metric')", name="ck_analytics_semantic_asset_type"),
        Index("idx_analytics_semantic_project_type", "project_id", "asset_type"),
        Index("idx_analytics_semantic_project_name", "project_id", "name"),
    )


class AnalyticsSemanticQuestionReference(Base):
    """问数语义资产与业务问题的引用关系。"""
    __tablename__ = "analytics_semantic_question_refs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    asset_id = Column(Integer, ForeignKey("analytics_semantic_assets.id", ondelete="CASCADE"), nullable=False, index=True)
    question_id = Column(Integer, ForeignKey("business_questions.id", ondelete="CASCADE"), nullable=True, index=True)
    question_key = Column(String(200), nullable=True)
    role = Column(String(50), nullable=False, default="supports", server_default="supports")
    confidence = Column(Float, nullable=False, default=0.0, server_default="0")
    metadata_json = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    created_at = Column(DateTime, default=utc_now)

    project = relationship("Project")
    asset = relationship("AnalyticsSemanticAsset")

    __table_args__ = (
        Index("idx_analytics_semantic_question_asset", "asset_id", "question_id"),
    )


class AnalyticsSemanticOntologyReference(Base):
    """问数语义资产与本体对象、属性、关系的引用关系。"""
    __tablename__ = "analytics_semantic_ontology_refs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    asset_id = Column(Integer, ForeignKey("analytics_semantic_assets.id", ondelete="CASCADE"), nullable=False, index=True)
    target_type = Column(String(50), nullable=False, index=True)
    target_key = Column(String(255), nullable=False)
    role = Column(String(50), nullable=False, default="explains", server_default="explains")
    confidence = Column(Float, nullable=False, default=0.0, server_default="0")
    metadata_json = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    created_at = Column(DateTime, default=utc_now)

    project = relationship("Project")
    asset = relationship("AnalyticsSemanticAsset")

    __table_args__ = (
        Index("idx_analytics_semantic_ontology_target", "project_id", "target_type", "target_key"),
    )


class AnalyticsSemanticEvidenceReference(Base):
    """问数语义资产的依据来源引用。"""
    __tablename__ = "analytics_semantic_evidence_refs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    asset_id = Column(Integer, ForeignKey("analytics_semantic_assets.id", ondelete="CASCADE"), nullable=False, index=True)
    evidence_type = Column(String(50), nullable=False, index=True)
    evidence_ref = Column(String(500), nullable=False)
    excerpt = Column(Text, nullable=True)
    confidence = Column(Float, nullable=False, default=0.0, server_default="0")
    metadata_json = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    created_at = Column(DateTime, default=utc_now)

    project = relationship("Project")
    asset = relationship("AnalyticsSemanticAsset")

    __table_args__ = (
        Index("idx_analytics_semantic_evidence_ref", "project_id", "evidence_type", "evidence_ref"),
    )


class Project(Base):
    """项目表"""
    __tablename__ = "projects"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(200), nullable=False)
    description = Column(Text)
    work_dir = Column(String(500), nullable=False)
    status = Column(String(50), default="active", index=True)  # active | archived
    industry_template_id = Column(String(50), ForeignKey("model_industries.id", ondelete="SET NULL"), nullable=True, index=True)
    config = Column(JSON, nullable=False, default=dict)
    created_at = Column(
        DateTime,
        default=utc_now,
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )
    updated_at = Column(
        DateTime,
        default=utc_now,
        onupdate=utc_now,
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )

    members = relationship("ProjectMember", back_populates="project", cascade="all, delete-orphan")
    data_sources = relationship("DataSource", back_populates="project", cascade="all, delete-orphan")
    ontology_models = relationship("OntologyModel", back_populates="project", cascade="all, delete-orphan")
    sync_tasks = relationship("SyncTask", back_populates="project", cascade="all, delete-orphan")
    schema_changes = relationship("SchemaChange", back_populates="project", cascade="all, delete-orphan")
    artifact_bundles = relationship("ArtifactBundle", back_populates="project", cascade="all, delete-orphan")
    logical_table_candidates = relationship("LogicalTableCandidate", back_populates="project", cascade="all, delete-orphan")
    confirmed_logical_tables = relationship("ConfirmedLogicalTable", back_populates="project", cascade="all, delete-orphan")
    human_review_tasks = relationship("HumanReviewTask", back_populates="project", cascade="all, delete-orphan")
    release_batches = relationship("ReleaseBatch", back_populates="project", cascade="all, delete-orphan")
    remote_operations = relationship("RemoteOperation", back_populates="project", cascade="all, delete-orphan")
    # passthrough_records 关系已随透传模式删除（2026-10-10）；历史表保留，见文件末尾说明。
    industry_template = relationship("ModelIndustry", foreign_keys=[industry_template_id])


class ProjectMember(Base):
    """项目成员表"""
    __tablename__ = "project_members"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    default_identity = Column(String(50), nullable=True)
    is_favorite = Column(Boolean, default=False, nullable=False)
    added_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    joined_at = Column(DateTime, default=utc_now)
    created_at = Column(DateTime, default=utc_now)

    project = relationship("Project", back_populates="members")
    user = relationship("User", back_populates="projects", foreign_keys=[user_id])
    creator = relationship("User", foreign_keys=[added_by])

    __table_args__ = (
        Index("idx_project_member_unique", "project_id", "user_id", unique=True),
    )


class DataSource(Base):
    """数据源表"""
    __tablename__ = "data_sources"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(200), nullable=False)
    type = Column(String(50), nullable=False)  # polardb, excel, csv)
    config = Column(JSON, nullable=False)  # 连接配置)
    status = Column(String(50), default="pending")
    current_schema_snapshot_id = Column(Integer, ForeignKey("schema_snapshots.id", ondelete="SET NULL"), nullable=True, index=True)
    accepted_schema_snapshot_id = Column(Integer, ForeignKey("schema_snapshots.id", ondelete="SET NULL"), nullable=True, index=True)
    current_data_revision_id = Column(BigInteger, ForeignKey("source_data_revisions.id", ondelete="SET NULL"), nullable=True, index=True)
    connected_at = Column(DateTime)
    created_at = Column(
        DateTime,
        default=utc_now,
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )
    updated_at = Column(
        DateTime,
        default=utc_now,
        onupdate=utc_now,
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )

    project = relationship("Project", back_populates="data_sources")
    table_schemas = relationship("TableSchema", back_populates="data_source", cascade="all, delete-orphan")
    physical_assets = relationship("PhysicalAsset", back_populates="data_source", cascade="all, delete-orphan")
    schema_snapshots = relationship(
        "SchemaSnapshot",
        back_populates="data_source",
        cascade="all, delete-orphan",
        foreign_keys="SchemaSnapshot.data_source_id",
    )
    schema_changes = relationship("SchemaChange", back_populates="data_source", cascade="all, delete-orphan")
    artifact_bundles = relationship("ArtifactBundle", back_populates="data_source", cascade="all, delete-orphan")
    logical_table_candidates = relationship("LogicalTableCandidate", back_populates="data_source", cascade="all, delete-orphan")
    confirmed_logical_tables = relationship("ConfirmedLogicalTable", back_populates="data_source", cascade="all, delete-orphan")
    human_review_tasks = relationship("HumanReviewTask", back_populates="data_source", cascade="all, delete-orphan")
    cdc_tasks = relationship("CDCTask", back_populates="data_source", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_datasource_project", "project_id"),
    )


class TableSchema(Base):
    """表结构缓存表"""
    __tablename__ = "table_schemas"

    id = Column(Integer, primary_key=True, autoincrement=True)
    data_source_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    schema_name = Column(String(200), nullable=True)
    table_name = Column(String(200), nullable=False)
    table_ref = Column(String(500), nullable=True)
    table_comment = Column(String(500), nullable=True)
    columns = Column(JSON, nullable=False)
    primary_key = Column(JSON, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    foreign_keys = Column(JSON)
    indexes = Column(JSON, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    semantic_metadata = Column(JSON, nullable=False, default=dict)
    row_count = Column(Integer)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    data_source = relationship("DataSource", back_populates="table_schemas")

    __table_args__ = (
        Index("idx_tableschema_unique", "data_source_id", "schema_name", "table_name", unique=True),
    )


class PhysicalAsset(Base):
    """数据源物理对象表"""
    __tablename__ = "physical_assets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    data_source_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    parent_asset_id = Column(Integer, ForeignKey("physical_assets.id", ondelete="SET NULL"), nullable=True)
    asset_type = Column(String(50), nullable=False, index=True)
    asset_path = Column(String(500), nullable=False, index=True)
    display_name = Column(String(255), nullable=True)
    native_name = Column(String(255), nullable=True)
    schema_name = Column(String(255), nullable=True)
    table_name = Column(String(255), nullable=True)
    sheet_name = Column(String(255), nullable=True)
    file_path = Column(String(1000), nullable=True)
    ordinal = Column(Integer, nullable=True)
    raw_metadata = Column(JSON, nullable=True)
    discovered_at = Column(DateTime, default=utc_now)
    last_seen_at = Column(DateTime, default=utc_now)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    data_source = relationship("DataSource", back_populates="physical_assets")
    parent_asset = relationship("PhysicalAsset", remote_side=[id], back_populates="children")
    children = relationship("PhysicalAsset", back_populates="parent_asset")

    __table_args__ = (
        Index("idx_physical_asset_datasource_type", "data_source_id", "asset_type"),
        Index("idx_physical_asset_datasource_path", "data_source_id", "asset_path", unique=True),
    )


class SchemaSnapshot(Base):
    """结构快照归档表"""
    __tablename__ = "schema_snapshots"

    id = Column(Integer, primary_key=True, autoincrement=True)
    data_source_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    resource_ref = Column(String(500), nullable=True, index=True)
    parent_snapshot_id = Column(Integer, ForeignKey("schema_snapshots.id", ondelete="SET NULL"), nullable=True, index=True)
    snapshot_type = Column(String(50), nullable=False, index=True)
    snapshot_version = Column(String(20), nullable=False, default="v1")
    source_run_id = Column(String(64), nullable=True, index=True)
    fingerprint = Column(String(128), nullable=True, index=True)
    # Migration 20260822_source_change_contract stores this as JSONB. Keep the
    # ORM type aligned so equality predicates bind JSONB rather than JSON.
    source_position = Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    completeness = Column(String(24), nullable=False, default="complete", server_default="complete", index=True)
    observation_run_id = Column(String(100), nullable=True, index=True)
    status = Column(String(24), nullable=False, default="observed", server_default="observed", index=True)
    summary = Column(JSON, nullable=True)
    content = Column(JSON, nullable=False)
    generated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    generated_at = Column(DateTime, default=utc_now)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    data_source = relationship(
        "DataSource",
        back_populates="schema_snapshots",
        foreign_keys=[data_source_id],
    )
    generator = relationship("User", foreign_keys=[generated_by])

    __table_args__ = (
        Index("idx_schema_snapshot_datasource_type_time", "data_source_id", "snapshot_type", "generated_at"),
    )


class ArtifactBundle(Base):
    """源分析产物包"""
    __tablename__ = "artifact_bundles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    bundle_id = Column(String(64), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    data_source_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=True)
    analysis_run_id = Column(String(64), nullable=False, index=True)
    bundle_type = Column(String(50), nullable=False, default="source_analysis_pack")
    schema_version = Column(String(20), nullable=False, default="v1")
    status = Column(String(50), nullable=False, default="building", index=True)
    review_required = Column(Boolean, default=False)
    risk_level = Column(String(20), default="low")
    recommended_next_action = Column(String(50), nullable=True)
    manifest_uri = Column(String(1000), nullable=True)
    summary = Column(JSON, nullable=True)
    revision = Column(Integer, default=1)
    source_revision_of_bundle_id = Column(String(64), nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    conversation_id = Column(String(100), nullable=True, index=True)
    source_message_id = Column(String(100), nullable=True, index=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    project = relationship("Project", back_populates="artifact_bundles")
    data_source = relationship("DataSource", back_populates="artifact_bundles")
    creator = relationship("User", foreign_keys=[created_by])
    updater = relationship("User", foreign_keys=[updated_by])
    items = relationship("ArtifactItem", back_populates="bundle", cascade="all, delete-orphan")
    logical_candidates = relationship("LogicalTableCandidate", back_populates="bundle")
    confirmed_tables = relationship("ConfirmedLogicalTable", back_populates="bundle")
    review_tasks = relationship("HumanReviewTask", back_populates="bundle")

    __table_args__ = (
        Index("idx_artifact_bundle_project", "project_id"),
        Index("idx_artifact_bundle_datasource_created", "data_source_id", "created_at"),
        Index("idx_artifact_bundle_conversation_message", "conversation_id", "source_message_id"),
    )


class ArtifactItem(Base):
    """产物包内单个产物索引"""
    __tablename__ = "artifact_items"

    id = Column(Integer, primary_key=True, autoincrement=True)
    bundle_id = Column(Integer, ForeignKey("artifact_bundles.id", ondelete="CASCADE"), nullable=False)
    artifact_type = Column(String(50), nullable=False, index=True)
    artifact_version = Column(String(20), nullable=False, default="v1")
    storage_uri = Column(String(1000), nullable=False)
    content_hash = Column(String(128), nullable=True)
    content_size = Column(Integer, nullable=True)
    mime_type = Column(String(100), default="application/json")
    inline_summary = Column(JSON, nullable=True)
    is_latest = Column(Boolean, default=True)
    created_at = Column(DateTime, default=utc_now)

    bundle = relationship("ArtifactBundle", back_populates="items")

    __table_args__ = (
        Index("idx_artifact_item_bundle_type", "bundle_id", "artifact_type"),
    )


class LogicalTableCandidate(Base):
    """文件识别出的候选逻辑表"""
    __tablename__ = "logical_table_candidates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    candidate_id = Column(String(64), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    data_source_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    bundle_id = Column(Integer, ForeignKey("artifact_bundles.id", ondelete="CASCADE"), nullable=False)
    physical_asset_id = Column(Integer, nullable=True)
    sheet_name = Column(String(255), nullable=True)
    block_id = Column(String(100), nullable=True)
    display_name = Column(String(255), nullable=True)
    header_config = Column(JSON, nullable=False)
    data_region = Column(JSON, nullable=False)
    column_candidates = Column(JSON, nullable=False)
    key_candidates = Column(JSON, nullable=True)
    diagnosis_summary = Column(JSON, nullable=True)
    confidence = Column(Float, nullable=True)
    review_required = Column(Boolean, default=False)
    status = Column(String(50), nullable=False, default="detected", index=True)
    rank_order = Column(Integer, default=0)
    analysis_run_id = Column(String(64), nullable=True, index=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    project = relationship("Project", back_populates="logical_table_candidates")
    data_source = relationship("DataSource", back_populates="logical_table_candidates")
    bundle = relationship("ArtifactBundle", back_populates="logical_candidates")
    confirmed_tables = relationship("ConfirmedLogicalTable", back_populates="candidate")

    __table_args__ = (
        Index("idx_ltc_datasource_sheet_block", "data_source_id", "sheet_name", "block_id"),
        Index("idx_ltc_bundle_rank", "bundle_id", "rank_order"),
    )


class ConfirmedLogicalTable(Base):
    """已确认可治理逻辑表"""
    __tablename__ = "confirmed_logical_tables"

    id = Column(Integer, primary_key=True, autoincrement=True)
    confirmed_table_id = Column(String(64), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    data_source_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    bundle_id = Column(Integer, ForeignKey("artifact_bundles.id", ondelete="SET NULL"), nullable=True)
    candidate_id = Column(Integer, ForeignKey("logical_table_candidates.id", ondelete="SET NULL"), nullable=True)
    name = Column(String(255), nullable=False)
    display_name = Column(String(255), nullable=True)
    source_object_ref = Column(JSON, nullable=False)
    columns = Column(JSON, nullable=False)
    field_mappings = Column(JSON, nullable=True)
    primary_key_strategy = Column(String(50), nullable=False, default="none_confirmed")
    primary_key_fields = Column(JSON, nullable=True)
    surrogate_key_enabled = Column(Boolean, default=False)
    incremental_hint = Column(JSON, nullable=True)
    profiling_summary = Column(JSON, nullable=True)
    semantic_summary = Column(JSON, nullable=True)
    preview_data = Column(JSON, nullable=True)  # 缓存的前 N 行数据，避免每次预览重读 Excel
    review_status = Column(String(50), nullable=False, default="auto_confirmed")
    status = Column(String(50), nullable=False, default="confirmed", index=True)
    confirmed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    confirmed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    project = relationship("Project", back_populates="confirmed_logical_tables")
    data_source = relationship("DataSource", back_populates="confirmed_logical_tables")
    bundle = relationship("ArtifactBundle", back_populates="confirmed_tables")
    candidate = relationship("LogicalTableCandidate", back_populates="confirmed_tables")
    confirmer = relationship(
        "User",
        foreign_keys=[confirmed_by],
        back_populates="confirmed_logical_tables",
        overlaps="confirmed_logical_tables",
    )


def build_legacy_datasource_row_key(
    datasource_id: int | None,
    table_name: str | None,
    row_index: int | None,
) -> str | None:
    """Build the deterministic key used for rows created before key-aware imports.

    The source-change migration uses the same identity for existing rows.  Keeping
    the fallback at the model boundary lets older internal callers continue to
    insert rows without weakening the database ``NOT NULL`` contract.
    """

    if datasource_id is None or table_name is None or row_index is None:
        return None
    return f"legacy:{int(datasource_id)}:{str(table_name)}:{int(row_index)}"


class DatasourceRow(Base):
    """数据源业务数据行存储。

    Excel/CSV 等文件型数据源在 AI 识别后，将全部业务数据
    逐行存入此表，供预览、知识提取、源分析、本体建模等
    后续流程直接使用，避免每次重读源文件。
    """
    __tablename__ = "datasource_rows"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if not str(getattr(self, "row_key", "") or "").strip():
            fallback = build_legacy_datasource_row_key(
                getattr(self, "datasource_id", None),
                getattr(self, "table_name", None),
                getattr(self, "row_index", None),
            )
            if fallback:
                self.row_key = fallback

    id = Column(Integer, primary_key=True, autoincrement=True)
    # 冗余索引合并：datasource_id / data_revision_id 的单列索引分别由
    # idx_dr_ds_table_row（datasource_id 前缀）与 idx_dr_data_revision 覆盖，
    # 不再单独声明，减少大数据量导入时的索引写入放大。外键级联依赖
    # 前缀索引即可满足 PostgreSQL 的索引要求。
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    table_name = Column(String(255), nullable=False)
    row_key = Column(String(512), nullable=False)
    row_index = Column(Integer, nullable=False)
    row_data = Column(JSON, nullable=False)
    row_hash = Column(String(128), nullable=True)
    row_version = Column(Integer, nullable=False, default=1, server_default="1")
    data_revision_id = Column(BigInteger, ForeignKey("source_data_revisions.id", ondelete="SET NULL"), nullable=True)
    row_state = Column(String(24), nullable=False, default="active", server_default="active", index=True)
    deleted_at = Column(DateTime, nullable=True)
    source_row_ref = Column(JSON, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    created_at = Column(DateTime, default=utc_now)

    __table_args__ = (
        Index("idx_dr_ds_table_row", "datasource_id", "table_name", "row_index"),
        Index("idx_dr_ds_table_key", "datasource_id", "table_name", "row_key", unique=True, postgresql_where=text("row_state <> 'deleted'")),
    )


@event.listens_for(DatasourceRow, "before_insert")
def _populate_datasource_row_legacy_key(mapper, connection, target):
    """Cover callers that assign row fields after ORM construction."""

    if str(getattr(target, "row_key", "") or "").strip():
        return
    fallback = build_legacy_datasource_row_key(
        getattr(target, "datasource_id", None),
        getattr(target, "table_name", None),
        getattr(target, "row_index", None),
    )
    if fallback:
        target.row_key = fallback


class HumanReviewTask(Base):
    """人工确认任务"""
    __tablename__ = "human_review_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    review_task_id = Column(String(64), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    data_source_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    bundle_id = Column(Integer, ForeignKey("artifact_bundles.id", ondelete="SET NULL"), nullable=True)
    review_type = Column(String(50), nullable=False)
    target_type = Column(String(50), nullable=False)
    target_id = Column(Integer, nullable=True)
    risk_level = Column(String(20), default="medium")
    blocking = Column(Boolean, default=True)
    questions = Column(JSON, nullable=False)
    context_snapshot = Column(JSON, nullable=True)
    status = Column(String(50), nullable=False, default="pending", index=True)
    assignee_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    result_payload = Column(JSON, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)
    resolved_at = Column(DateTime, nullable=True)

    project = relationship("Project", back_populates="human_review_tasks")
    data_source = relationship("DataSource", back_populates="human_review_tasks")
    bundle = relationship("ArtifactBundle", back_populates="review_tasks")
    assignee = relationship(
        "User",
        foreign_keys=[assignee_id],
        back_populates="assigned_review_tasks",
        overlaps="assigned_review_tasks",
    )
    creator = relationship("User", foreign_keys=[created_by])

    __table_args__ = (
        Index("idx_review_task_target", "target_type", "target_id"),
    )


class OntologyModel(Base):
    """本体模型表"""
    __tablename__ = "ontology_models"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    namespace = Column(String(100), nullable=False)
    model_json = Column(JSON, nullable=False)
    version = Column(String(50), default="v1.0")
    status = Column(String(50), default="draft")  # draft, pending, approved, published)
    confidence = Column(Integer)  # AI 置信度 0-100)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)  # 新增
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    project = relationship("Project", back_populates="ontology_models")
    creator = relationship("User", foreign_keys=[created_by])  # 新增

    __table_args__ = (
        Index("idx_ontology_project", "project_id"),
    )


class OntologyVersion(Base):
    """本体版本表 - 记录每次发布的快照"""
    __tablename__ = "ontology_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    version = Column(String(50), nullable=False)  # v1.0, v1.1, v2.0
    model_snapshot = Column(JSON, nullable=False)  # 发布时的 model_json 全量快照
    change_summary = Column(Text)  # 用户填写的变更说明
    change_details = Column(JSON)  # AI 生成的变更细节 {added:[], removed:[], modified:[]}
    published_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    published_at = Column(DateTime, default=utc_now)
    semantic_revision_id = Column(Integer, ForeignKey("ontology_revisions.id", ondelete="RESTRICT"), nullable=True, index=True)
    mapping_bundle_id = Column(Integer, ForeignKey("ontology_mapping_bundles.id", ondelete="RESTRICT"), nullable=True, index=True)
    release_manifest = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    content_hash = Column(String(128), nullable=True, index=True)
    release_kind = Column(String(32), nullable=False, default="published", server_default="published")
    compatibility = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    release_validation_snapshot_id = Column(
        Integer,
        ForeignKey("ontology_release_validation_snapshots.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    release_quality_status = Column(String(32), nullable=False, default="legacy_unverified", index=True)
    waiver_decision_id = Column(
        Integer,
        ForeignKey("ontology_release_waiver_decisions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    known_defect_count = Column(Integer, nullable=False, default=0, server_default="0")

    ontology = relationship("OntologyModel")
    publisher = relationship("User", foreign_keys=[published_by])

    __table_args__ = (
        UniqueConstraint("ontology_id", "version", name="uq_ontology_version"),
        Index("idx_ontology_versions_ontology", "ontology_id"),
    )


class OntologyDomain(Base):
    """结构化本体业务域。"""
    __tablename__ = "ontology_domains"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    domain_key = Column(String(200), nullable=False)
    name_zh = Column(String(200), nullable=False)
    name_en = Column(String(200), nullable=True)
    description = Column(Text, nullable=True)
    color = Column(String(32), nullable=True)
    parent_domain_id = Column(Integer, ForeignKey("ontology_domains.id", ondelete="SET NULL"), nullable=True)
    merge_signature = Column(String(255), nullable=True)
    sort_order = Column(Integer, default=0)
    entity_count_cache = Column(Integer, default=0)
    source_refs = Column(JSON, default=dict)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    ontology = relationship("OntologyModel")
    parent_domain = relationship("OntologyDomain", remote_side=[id])

    __table_args__ = (
        UniqueConstraint("ontology_id", "domain_key", name="uq_ontology_domain_key"),
        Index("idx_ontology_domains_project", "project_id"),
        Index("idx_ontology_domains_ontology", "ontology_id"),
    )


class OntologyLock(Base):
    """本体锁定：业务域 / 对象 / 属性 / 关系的不可变契约。

    口径见 `docs/architecture/2026-10-01-本体锁定与写门禁口径.md`：
    有效锁 = 自身被锁 ∪ 任一祖先被锁（域 → 对象 → 属性）；命中即整批拒绝写入。
    解锁只走 REST / UI（Harness 不暴露解锁工具）。
    """
    __tablename__ = "ontology_locks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    target_type = Column(String(32), nullable=False)
    target_key = Column(String(400), nullable=False)
    cascade = Column(Boolean, default=True)
    allow_extend = Column(Boolean, default=False)
    reason = Column(Text, nullable=True)
    locked_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    locked_at = Column(DateTime, default=utc_now)
    unlocked_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    unlocked_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index("ix_ontology_locks_target", "ontology_id", "target_type", "target_key"),
    )


class OntologyModelingDraft(Base):
    """本体建模草稿：AI / 人**声明式**写下的建模意图，编译后才落进正式本体。

    口径见 `docs/architecture/2026-10-01-建模草稿与编译器口径.md`：
    - 草稿体就是手动建模画布的 payload（`objects` / `domains` / `include_relationships` /
      `scope_hash`），与画布**同一份契约**，不是第二套 schema；
    - 一次调用可以写一整批（几十个对象），可 diff、可重放、可留痕；
    - 落库只有一条路：`preview`（只读，给出将新增/修改什么 + 编译诊断）→ `apply`
      （复用 `commit_canvas_modeling`，照样过写门禁与锁定）。
    """
    __tablename__ = "ontology_modeling_drafts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    # 逻辑键：同一个 draft_key 反复 save 视为同一份草稿的修订（revision 递增）
    draft_key = Column(String(200), nullable=False)
    revision = Column(Integer, default=1, nullable=False)
    title = Column(String(400), nullable=True)
    status = Column(String(32), default="draft", nullable=False)
    payload = Column(JSON, default=dict)
    summary = Column(JSON, default=dict)
    last_preview = Column(JSON, default=dict)
    last_error = Column(JSON, default=dict)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_by_conversation_id = Column(String(100), nullable=True)
    created_by_agent_run_id = Column(String(100), nullable=True)
    applied_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("ix_ontology_modeling_drafts_key", "ontology_id", "draft_key"),
        Index("ix_ontology_modeling_drafts_project", "project_id", "status"),
    )


class OntologyEntity(Base):
    """结构化本体对象。"""
    __tablename__ = "ontology_entities"
    # V2.0 governance metadata (owner, synonyms, core/extended, capability tags, lifecycle/process metadata).
    # Kept as one additive JSON carrier so older rows and importers need no backfill.
    governance_spec = Column(JSON, nullable=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    entity_key = Column(String(200), nullable=False)
    name_zh = Column(String(200), nullable=False)
    name_en = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    entity_type = Column(String(80), default="business_entity")
    # OntologyEntity is a fact-layer contract; capabilities are stored separately.
    ontology_layer = Column(String(24), nullable=False, default="fact", server_default=text("'legacy'"))
    # NULL preserves the rendering contract of historical and imported legacy objects.
    platform_identity_uid = Column(String(40), nullable=True)
    domain_id = Column(Integer, ForeignKey("ontology_domains.id", ondelete="SET NULL"), nullable=True)
    source_refs = Column(JSON, default=list)
    evidence_refs = Column(JSON, default=list)
    source_datasource_ids = Column(JSON, default=list)
    quality_status = Column(String(50), default="draft")
    quality_findings = Column(JSON, default=list)
    created_by_conversation_id = Column(String(100), nullable=True)
    created_by_agent_run_id = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    ontology = relationship("OntologyModel")
    domain = relationship("OntologyDomain")

    __table_args__ = (
        UniqueConstraint("platform_identity_uid", name="uq_ontology_entity_platform_identity_uid"),
        UniqueConstraint("ontology_id", "entity_key", name="uq_ontology_entity_key"),
        UniqueConstraint("ontology_id", "name_zh", name="uq_ontology_entity_name_zh"),
        UniqueConstraint("ontology_id", "name_en", name="uq_ontology_entity_name_en"),
        Index("idx_ontology_entities_project", "project_id"),
        Index("idx_ontology_entities_ontology", "ontology_id"),
        Index("idx_ontology_entities_domain", "domain_id"),
    )


class OntologyAttribute(Base):
    """结构化本体属性。"""
    __tablename__ = "ontology_attributes"
    governance_spec = Column(JSON, nullable=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    entity_id = Column(Integer, ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=False)
    ontology_layer = Column(String(24), nullable=False, default="fact", server_default=text("'legacy'"))
    attr_key = Column(String(200), nullable=False)
    name_zh = Column(String(200), nullable=False)
    name_en = Column(String(200), nullable=False)
    data_type = Column(String(80), default="string")
    required = Column(Boolean, default=False)
    constraint_spec = Column(JSON, nullable=False, default=dict)
    generation_spec = Column(JSON, nullable=False, default=dict)
    description = Column(Text, nullable=True)
    source_field_refs = Column(JSON, default=dict)
    evidence_refs = Column(JSON, default=list)
    mapping_status = Column(String(50), default="unmapped")
    # Visibility is a publication behavior, not a lifecycle/approval state.
    # Hidden attributes remain part of the ontology and can retain source
    # lineage without being exposed by downstream JSONRule consumers.
    enabled = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    quality_status = Column(String(50), default="draft")
    # ── 业务度量口径（measure contract，2026-11-01）─────────────────────────
    # 单位、行粒度、可加性、分子/分母、时间基准、空值行为。空 dict 表示"未声明"；
    # 发布检查据此提示（不阻断），避免把"能算出一个数字"当成口径成立。
    measure_contract = Column(JSON, nullable=False, default=dict)
    # 派生定义：源字段 / 表达式 / 派生类型（"按日汇总"这类周期性派生属性靠它落地）。
    derivation = Column(JSON, nullable=False, default=dict)
    # ── 敏感标签（2026-11-01）────────────────────────────────────────────
    # 字段级敏感标签（pii / sensitive / confidential ...）：贴在属性上才能进映射与
    # 发布链路做脱敏。"心理数据"这类的正解是字段级标签 + 传播，不是独立建对象。
    sensitivity_label = Column(String(50), nullable=True)
    # ── AI 建议 vs 人已认证（2026-11-01）──────────────────────────────────
    # 内容来源与评审状态分开记：AI/编译只写 suggested，人工确认才写 accepted；
    # 存量统一 unknown/unreviewed，避免迁移后存量全显示"未认证"而被误当阻断。
    origin = Column(
        String(20),
        nullable=False,
        default="unknown",
        server_default=text("'unknown'"),
    )
    review_status = Column(
        String(20),
        nullable=False,
        default="unreviewed",
        server_default=text("'unreviewed'"),
    )
    reviewed_by = Column(Integer, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    ontology = relationship("OntologyModel")
    entity = relationship("OntologyEntity")

    __table_args__ = (
        UniqueConstraint("entity_id", "attr_key", name="uq_ontology_attribute_key"),
        Index("idx_ontology_attributes_ontology", "ontology_id"),
        Index("idx_ontology_attributes_entity", "entity_id"),
    )


class OntologyRelationship(Base):
    """结构化本体关系。"""
    __tablename__ = "ontology_relationships"
    governance_spec = Column(JSON, nullable=True)

    id = Column(Integer, primary_key=True, autoincrement=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    relationship_key = Column(String(200), nullable=False)
    ontology_layer = Column(String(24), nullable=False, default="fact", server_default=text("'legacy'"))
    source_entity_id = Column(Integer, ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=True)
    target_entity_id = Column(Integer, ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=True)
    predicate_zh = Column(String(200), nullable=False)
    predicate_en = Column(String(200), nullable=True)
    description = Column(Text, nullable=True)
    cardinality = Column(String(50), nullable=True)
    direction = Column(String(50), default="forward")
    relationship_definition = Column(JSON, nullable=False, default=dict, server_default="{}")
    relationship_mapping = Column(JSON, nullable=False, default=dict, server_default="{}")
    relationship_rule = Column(JSON, default=dict)
    evidence_refs = Column(JSON, default=list)
    source_field_refs = Column(JSON, default=list)
    # Semantic definition and executable materialization have independent
    # lifecycles.  Historical rows are deliberately treated as source-backed
    # and pending by the migration so they cannot be published accidentally.
    materialization_mode = Column(String(24), nullable=False, default="source_backed", server_default="source_backed")
    materialization_status = Column(String(24), nullable=False, default="pending", server_default="pending")
    semantic_strength = Column(String(16), nullable=False, default="medium", server_default="medium")
    decision_reason = Column(Text, nullable=True)
    source_scope_hash = Column(String(128), nullable=True)
    schema_fingerprint = Column(String(128), nullable=True)
    quality_status = Column(String(50), default="draft")
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    ontology = relationship("OntologyModel")
    source_entity = relationship("OntologyEntity", foreign_keys=[source_entity_id])
    target_entity = relationship("OntologyEntity", foreign_keys=[target_entity_id])

    __table_args__ = (
        UniqueConstraint("ontology_id", "relationship_key", name="uq_ontology_relationship_key"),
        Index("idx_ontology_relationships_project", "project_id"),
        Index("idx_ontology_relationships_ontology", "ontology_id"),
        Index("idx_ontology_relationships_source", "source_entity_id"),
        Index("idx_ontology_relationships_target", "target_entity_id"),
    )


class OntologyAction(Base):
    """本体对象的有副作用、可授权业务操作声明。"""
    __tablename__ = "ontology_actions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    entity_id = Column(Integer, ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=False)
    ontology_layer = Column(String(24), nullable=False, default="capability", server_default=text("'legacy'"))
    action_key = Column(String(200), nullable=False)
    name_zh = Column(String(200), nullable=False)
    name_en = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    input_schema = Column(JSON, nullable=False, default=dict)
    preconditions = Column(JSON, nullable=False, default=dict)
    effects = Column(JSON, nullable=False, default=list)
    permission_policy = Column(JSON, nullable=False, default=dict)
    execution_binding = Column(JSON, nullable=False, default=dict)
    status = Column(String(50), nullable=False, default="draft")
    risk_level = Column(String(20), nullable=False, default="medium")
    requires_confirmation = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    # Governance anchors explain why the capability exists and how it was
    # verified; they are separate from the execution binding itself.
    capability_anchor = Column(JSON, nullable=False, default=dict)
    capability_evidence = Column(JSON, nullable=False, default=list)
    runtime_feedback = Column(JSON, nullable=False, default=dict)
    sort_order = Column(Integer, nullable=False, default=0)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    ontology = relationship("OntologyModel")
    project = relationship("Project")
    entity = relationship("OntologyEntity")

    __table_args__ = (
        UniqueConstraint("ontology_id", "action_key", name="uq_ontology_action_key"),
        Index("idx_ontology_actions_project", "project_id"),
        Index("idx_ontology_actions_ontology", "ontology_id"),
        Index("idx_ontology_actions_entity", "entity_id"),
    )


class OntologyFunction(Base):
    """本体对象的查询、计算和派生能力声明。"""
    __tablename__ = "ontology_functions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    entity_id = Column(Integer, ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=False)
    ontology_layer = Column(String(24), nullable=False, default="capability", server_default=text("'legacy'"))
    function_key = Column(String(200), nullable=False)
    name_zh = Column(String(200), nullable=False)
    name_en = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    input_schema = Column(JSON, nullable=False, default=dict)
    output_schema = Column(JSON, nullable=False, default=dict)
    expression = Column(Text, nullable=True)
    purity = Column(String(30), nullable=False, default="pure")
    data_scope = Column(JSON, nullable=False, default=dict)
    permission_policy = Column(JSON, nullable=False, default=dict)
    execution_binding = Column(JSON, nullable=False, default=dict)
    # http_api: governed external read binding; sandbox_code: immutable Python
    # code version with policy-filtered ontology/platform context.
    execution_mode = Column(String(32), nullable=False, default="http_api", server_default="http_api")
    capability_anchor = Column(JSON, nullable=False, default=dict)
    capability_evidence = Column(JSON, nullable=False, default=list)
    runtime_feedback = Column(JSON, nullable=False, default=dict)
    draft_version_id = Column(Integer, ForeignKey("ontology_function_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    published_version_id = Column(Integer, ForeignKey("ontology_function_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    status = Column(String(50), nullable=False, default="draft")
    sort_order = Column(Integer, nullable=False, default=0)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    ontology = relationship("OntologyModel")
    project = relationship("Project")
    entity = relationship("OntologyEntity")

    __table_args__ = (
        UniqueConstraint("ontology_id", "function_key", name="uq_ontology_function_key"),
        Index("idx_ontology_functions_project", "project_id"),
        Index("idx_ontology_functions_ontology", "ontology_id"),
        Index("idx_ontology_functions_entity", "entity_id"),
    )


class OntologyFunctionVersion(Base):
    """One immutable, revision-bound Python Function source package."""
    __tablename__ = "ontology_function_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    function_id = Column(Integer, ForeignKey("ontology_functions.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id = Column(Integer, ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_revision_id = Column(Integer, ForeignKey("ontology_revisions.id", ondelete="RESTRICT"), nullable=False, index=True)
    version_no = Column(Integer, nullable=False)
    source_code = Column(Text, nullable=False)
    language = Column(String(32), nullable=False, default="python")
    runtime_profile = Column(JSON, nullable=False, default=dict)
    dependency_spec = Column(JSON, nullable=False, default=list)
    capability_policy = Column(JSON, nullable=False, default=dict)
    input_schema = Column(JSON, nullable=False, default=dict)
    output_schema = Column(JSON, nullable=False, default=dict)
    validation_report = Column(JSON, nullable=False, default=dict)
    test_inputs = Column(JSON, nullable=False, default=list)
    test_results = Column(JSON, nullable=False, default=list)
    change_summary = Column(Text, nullable=True)
    content_hash = Column(String(128), nullable=False)
    status = Column(String(32), nullable=False, default="draft", index=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    published_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    restored_from_version_id = Column(Integer, ForeignKey("ontology_function_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    validated_at = Column(DateTime, nullable=True)
    published_at = Column(DateTime, nullable=True)

    function = relationship("OntologyFunction", foreign_keys=[function_id])
    semantic_revision = relationship("OntologyRevision", foreign_keys=[ontology_revision_id])
    restored_from = relationship("OntologyFunctionVersion", remote_side=[id], foreign_keys=[restored_from_version_id])

    __table_args__ = (
        UniqueConstraint("function_id", "version_no", name="uq_ontology_function_version_no"),
        Index("idx_ontology_function_versions_hash", "function_id", "content_hash"),
        Index("idx_ontology_function_versions_scope", "project_id", "ontology_id", "function_id"),
    )


class OntologyFunctionCodeGenerationJob(Base):
    """Auditable background request for the dedicated Function CodeGen agent."""
    __tablename__ = "ontology_function_codegen_jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String(100), nullable=False, unique=True, index=True)
    function_id = Column(Integer, ForeignKey("ontology_functions.id", ondelete="CASCADE"), nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False, index=True)
    entity_id = Column(Integer, ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=False, index=True)
    ontology_revision_id = Column(Integer, ForeignKey("ontology_revisions.id", ondelete="RESTRICT"), nullable=False, index=True)
    request_snapshot = Column(JSON, nullable=False, default=dict)
    model_snapshot = Column(JSON, nullable=False, default=dict)
    result_version_id = Column(Integer, ForeignKey("ontology_function_versions.id", ondelete="SET NULL"), nullable=True, index=True)
    celery_task_id = Column(String(100), nullable=True, index=True)
    status = Column(String(32), nullable=False, default="pending", index=True)
    error_details = Column(JSON, nullable=False, default=dict)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    function = relationship("OntologyFunction", foreign_keys=[function_id])
    result_version = relationship("OntologyFunctionVersion", foreign_keys=[result_version_id])

    __table_args__ = (
        Index("idx_ontology_function_codegen_jobs_scope", "project_id", "ontology_id", "function_id", "created_at"),
    )


class OntologyCapabilityDraftGenerationJob(Base):
    """Auditable non-conversational Action / Function draft generation job."""
    __tablename__ = "ontology_capability_draft_generation_jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String(100), nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    entity_id = Column(Integer, ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=False)
    ontology_revision_id = Column(Integer, ForeignKey("ontology_revisions.id", ondelete="SET NULL"), nullable=True)
    capability_kind = Column(String(32), nullable=False)
    capability_key = Column(String(200), nullable=True)
    request_snapshot = Column(JSON, nullable=False, default=dict)
    result_snapshot = Column(JSON, nullable=False, default=dict)
    model_snapshot = Column(JSON, nullable=False, default=dict)
    celery_task_id = Column(String(100), nullable=True)
    status = Column(String(32), nullable=False, default="pending")
    progress_stage = Column(String(64), nullable=False, default="queued")
    error_details = Column(JSON, nullable=False, default=dict)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)

    entity = relationship("OntologyEntity", foreign_keys=[entity_id])
    semantic_revision = relationship("OntologyRevision", foreign_keys=[ontology_revision_id])

    __table_args__ = (
        Index("idx_cap_draft_job_id", "job_id", unique=True),
        Index("idx_cap_draft_project", "project_id"),
        Index("idx_cap_draft_ontology", "ontology_id"),
        Index("idx_cap_draft_entity", "entity_id"),
        Index("idx_cap_draft_revision", "ontology_revision_id"),
        Index("idx_cap_draft_kind", "capability_kind"),
        Index("idx_cap_draft_task", "celery_task_id"),
        Index("idx_cap_draft_status", "status"),
        Index("idx_cap_draft_creator", "created_by"),
        Index(
            "idx_ontology_capability_draft_jobs_scope",
            "project_id",
            "ontology_id",
            "entity_id",
            "created_at",
        ),
    )


class OntologyGraphLayout(Base):
    """结构化本体图谱布局投影。"""
    __tablename__ = "ontology_graph_layouts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    view_key = Column(String(100), nullable=False, default="default")
    node_positions = Column(JSON, default=dict)
    viewport = Column(JSON, default=dict)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    ontology = relationship("OntologyModel")

    __table_args__ = (
        UniqueConstraint("ontology_id", "view_key", name="uq_ontology_graph_layout_view"),
        Index("idx_ontology_graph_layouts_project", "project_id"),
        Index("idx_ontology_graph_layouts_ontology", "ontology_id"),
    )


class OntologyFieldMapping(Base):
    """结构化源字段到本体属性映射。"""
    __tablename__ = "ontology_field_mappings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True)
    table_name = Column(String(255), nullable=False)
    field_name = Column(String(255), nullable=False)
    entity_id = Column(Integer, ForeignKey("ontology_entities.id", ondelete="SET NULL"), nullable=True)
    attribute_id = Column(Integer, ForeignKey("ontology_attributes.id", ondelete="SET NULL"), nullable=True)
    mapping_key = Column(String(255), nullable=True)
    mapping_type = Column(String(80), default="direct")
    confidence = Column(Float, nullable=True)
    evidence_refs = Column(JSON, default=list)
    # A mapping row is a persisted source-to-target fact, not an approval item.
    # Only explicit ``ignored``/``unresolved`` dispositions are stored here.
    status = Column(String(50), nullable=True)
    scope_suppressed = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    scope_suppressed_reason = Column(Text, nullable=True)
    scope_suppressed_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    scope_suppressed_at = Column(DateTime, nullable=True)
    scope_suppressed_scope_hash = Column(String(64), nullable=True)
    raw_payload = Column(JSON, default=dict)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    ontology = relationship("OntologyModel")
    entity = relationship("OntologyEntity")
    attribute = relationship("OntologyAttribute")

    __table_args__ = (
        Index(
            "uq_ontology_field_mappings_mapping_key",
            "ontology_id",
            "mapping_key",
            unique=True,
            postgresql_where=text("mapping_key IS NOT NULL AND btrim(mapping_key) <> ''"),
        ),
        Index("idx_ontology_field_mappings_scope", "project_id", "ontology_id", "datasource_id"),
        Index("idx_ontology_field_mappings_source", "project_id", "datasource_id", "table_name", "field_name"),
        Index("idx_ontology_field_mappings_entity", "entity_id"),
    )

    @validates("status")
    def normalize_disposition(self, _key, value):
        return mapping_disposition(value)


class FieldMappingReviewCandidate(Base):
    """字段映射复核队列候选（分层流水线 P2 人机复核）。

    仅承载低置信度建议（轻量模型同义确认候选等）；确认后经
    save_ontology_field_mappings 契约写入，拒绝只记录理由。
    """

    __tablename__ = "field_mapping_review_candidates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True)
    table_name = Column(String(255), nullable=False)
    field_name = Column(String(255), nullable=False)
    class_name = Column(String(255), nullable=False)
    attribute_name = Column(String(255), nullable=False)
    confidence = Column(Float, nullable=False)
    reason = Column(Text, nullable=True)
    source = Column(String(40), nullable=False, default="synonym")
    status = Column(String(24), nullable=False, default="pending")
    reject_reason = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolved_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)
    resolved_at = Column(DateTime, nullable=True)

    __table_args__ = (
        Index(
            "idx_field_mapping_review_scope",
            "project_id",
            "ontology_id",
            "status",
        ),
        Index(
            "idx_field_mapping_review_source",
            "project_id",
            "ontology_id",
            "datasource_id",
            "table_name",
            "field_name",
        ),
        Index(
            "uq_field_mapping_review_pending",
            "project_id",
            "ontology_id",
            "table_name",
            "field_name",
            "attribute_name",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )


class OntologyModelingReport(Base):
    """结构化本体建模分析报告。"""
    __tablename__ = "ontology_modeling_reports"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    conversation_id = Column(String(100), nullable=True)
    report_type = Column(String(80), default="modeling")
    summary = Column(Text, nullable=True)
    report_payload = Column(JSON, default=dict)
    evidence_refs = Column(JSON, default=list)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("idx_ontology_modeling_reports_ontology", "ontology_id"),
        Index("idx_ontology_modeling_reports_conversation", "conversation_id"),
    )


class OntologyModelingEvidenceAnalysis(Base):
    """写入本体前的结构化依据分析档案。"""
    __tablename__ = "ontology_modeling_evidence_analyses"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=True)
    conversation_id = Column(String(100), nullable=True)
    analysis_type = Column(String(80), default="prewrite_evidence_analysis")
    drive_mode = Column(String(80), nullable=True)
    summary = Column(Text, nullable=True)
    confidence = Column(Float, default=0.0)
    analysis_payload = Column(JSON, default=dict)
    evidence_refs = Column(JSON, default=list)
    commit_blockers = Column(JSON, default=list)
    created_by_agent_run_id = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("idx_ontology_evidence_analyses_project", "project_id", "ontology_id"),
        Index("idx_ontology_evidence_analyses_conversation", "conversation_id"),
        Index("idx_ontology_evidence_analyses_type", "analysis_type"),
    )


class OntologyQualityFinding(Base):
    """结构化本体质量发现。"""
    __tablename__ = "ontology_quality_findings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    finding_type = Column(String(100), nullable=False)
    severity = Column(String(30), default="warning")
    status = Column(String(50), default="open")
    target_type = Column(String(80), nullable=True)
    target_id = Column(Integer, nullable=True)
    message = Column(Text, nullable=False)
    details = Column(JSON, default=dict)
    evidence_refs = Column(JSON, default=list)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("idx_ontology_quality_findings_ontology", "ontology_id", "severity", "status"),
        Index("idx_ontology_quality_findings_target", "target_type", "target_id"),
    )


class OntologyIdentityAudit(Base):
    """Content-addressed full-data evidence for one modeled object identity."""

    __tablename__ = "ontology_identity_audits"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    entity_id = Column(Integer, ForeignKey("ontology_entities.id", ondelete="CASCADE"), nullable=False)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    table_name = Column(String(255), nullable=False)
    source_revision = Column(String(64), nullable=False)
    audit_fingerprint = Column(String(64), nullable=False, unique=True)
    result_payload = Column(JSON, nullable=False)
    created_at = Column(DateTime, default=utc_now, nullable=False)

    __table_args__ = (
        Index(
            "idx_ontology_identity_audits_scope",
            "project_id",
            "ontology_id",
            "entity_id",
        ),
        Index(
            "idx_ontology_identity_audits_source",
            "datasource_id",
            "table_name",
            "source_revision",
        ),
    )


class OntologyChangeSet(Base):
    """结构化本体变更集。"""
    __tablename__ = "ontology_change_sets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="CASCADE"), nullable=False)
    conversation_id = Column(String(100), nullable=True)
    agent_run_id = Column(String(100), nullable=True)
    change_type = Column(String(80), default="modeling")
    summary = Column(Text, nullable=True)
    change_payload = Column(JSON, default=dict)
    evidence_refs = Column(JSON, default=list)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now)

    __table_args__ = (
        Index("idx_ontology_change_sets_ontology", "ontology_id", "created_at"),
        Index("idx_ontology_change_sets_conversation", "conversation_id"),
    )


class OntologyValidationReport(Base):
    """本体验证报告表 - 记录每次建模的质量评估结果"""
    __tablename__ = "ontology_validation_reports"

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(String(100), ForeignKey("modeling_tasks.task_id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="SET NULL"), nullable=True)
    principle_results = Column(JSON, nullable=False)  # 12条原则逐条: [{principle, passed, score, issues, evidence}]
    checker_results = Column(JSON, nullable=False)  # 8个checker: [{checker, passed, score, details}]
    quality_score = Column(Float, nullable=False)
    quality_level = Column(String(20), nullable=False)  # A/B/C/D
    dimension_scores = Column(JSON)  # {completeness, consistency, standard, explainability}
    ai_reasoning = Column(Text)  # AI 评分推理过程
    issues = Column(JSON, default=[])
    suggestions = Column(JSON, default=[])
    created_at = Column(DateTime, default=utc_now)

    task = relationship("ModelingTask")
    ontology = relationship("OntologyModel")

    __table_args__ = (
        Index("idx_validation_reports_task", "task_id"),
        Index("idx_validation_reports_ontology", "ontology_id"),
    )


class OntologyDecision(Base):
    """本体决策记录表 - 记录 AI 建模过程中的关键决策"""
    __tablename__ = "ontology_decisions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(String(100), ForeignKey("modeling_tasks.task_id", ondelete="CASCADE"), nullable=False)
    decision_type = Column(String(50), nullable=False)  # merge, split, relation, attribute
    description = Column(Text, nullable=False)  # 决策描述
    reasoning = Column(Text, nullable=False)  # AI 推理
    evidence = Column(JSON, default=[])  # 依据列表
    confidence = Column(Float)  # AI 置信度
    status = Column(String(20), default="accepted")  # accepted, rejected, modified
    modified_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)  # 谁修改了 AI 决策
    modified_reason = Column(Text)  # 修改理由
    created_at = Column(DateTime, default=utc_now)

    task = relationship("ModelingTask")
    modifier = relationship("User", foreign_keys=[modified_by])

    __table_args__ = (
        Index("idx_decisions_task", "task_id"),
    )


class ModelingTask(Base):
    """本体建模任务表"""
    __tablename__ = "modeling_tasks"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    task_id = Column(String(100), unique=True, nullable=False, index=True)
    project_id = Column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    ontology_id = Column(BigInteger, ForeignKey("ontology_models.id", ondelete="SET NULL"), nullable=True)
    status = Column(String(50), default="pending")
    progress = Column(Integer, default=0)
    current_step = Column(String(100))
    quality_score = Column(Float)
    quality_level = Column(String(50))
    passed_principles = Column(JSON)
    failed_principles = Column(JSON)
    iterations = Column(Integer, default=0)
    error_message = Column(Text)
    context_assembly = Column(JSON)
    checker_results = Column(JSON)
    decision_trace = Column(JSON)
    runtime_trace = Column(JSON)
    created_at = Column(DateTime, default=utc_now)
    started_at = Column(DateTime)
    completed_at = Column(DateTime)

    project = relationship("Project")
    ontology = relationship("OntologyModel")


class SyncTask(Base):
    """同步任务表"""
    __tablename__ = "sync_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(200), nullable=True)
    trigger_type = Column(String(50), nullable=True)  # manual, scheduled, change)
    trigger_source = Column(String(50), nullable=True)
    sync_scope = Column(String(50), nullable=True)  # full, incremental)
    sync_mode = Column(String(50), nullable=True, default="full")
    execution_engine = Column(String(50), nullable=False, default="platform_native", index=True)
    datasource_ids = Column(JSON, default=list)
    execution_config = Column(JSON, default=dict)
    execution_job_id = Column(String(100), nullable=True, index=True)
    execution_job_status = Column(String(50), nullable=True)
    execution_metadata = Column(JSON, default=dict)
    status = Column(String(50), default="pending", index=True)  # pending, running, completed, failed)
    current_step = Column(Integer, default=0)  # 0-5)
    progress = Column(Integer, default=0)
    total_records = Column(Integer)
    pushed_records = Column(Integer, default=0)
    failed_records = Column(Integer, default=0)
    duration = Column(Float, default=0.0)
    error_message = Column(Text)
    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    created_at = Column(DateTime, default=utc_now)

    project = relationship("Project", back_populates="sync_tasks")
    logs = relationship("SyncTaskLog", back_populates="task", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_sync_project", "project_id"),
    )


class SyncTaskLog(Base):
    """同步任务日志表"""
    __tablename__ = "sync_task_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(Integer, ForeignKey("sync_tasks.id", ondelete="CASCADE"), nullable=False)
    step = Column(Integer, nullable=False)
    message = Column(Text)
    level = Column(String(20), default="INFO")  # INFO, WARNING, ERROR)
    created_at = Column(DateTime, default=utc_now)

    task = relationship("SyncTask", back_populates="logs")


class ReleaseBatch(Base):
    """发布批次表"""
    __tablename__ = "release_batches"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    batch_code = Column(String(100), unique=True, nullable=False, index=True)
    name = Column(String(200), nullable=False)
    trigger_type = Column(String(50), nullable=False, default="manual")
    source_type = Column(String(50), nullable=False, default="full_publish")
    scope_type = Column(String(50), nullable=False, default="full")
    scope_config = Column(JSON, nullable=False, default=dict)
    status = Column(String(50), nullable=False, default="draft", index=True)
    current_stage_key = Column(String(100), nullable=True)
    current_stage_label = Column(String(200), nullable=True)
    stage_index = Column(Integer, default=0)
    stage_total = Column(Integer, default=0)
    progress_percent = Column(Integer, default=0)
    eta_seconds = Column(Integer, nullable=True)
    target_summary = Column(JSON, nullable=False, default=list)
    statistics = Column(JSON, nullable=False, default=dict)
    impact_summary = Column(JSON, nullable=False, default=dict)
    trigger_context = Column(JSON, nullable=False, default=dict)
    namespace_id = Column(Integer, nullable=True)
    namespace_name = Column(String(255), nullable=True)  # 冗余存储，方便列表直接展示
    error_message = Column(Text, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    deleted_at = Column(DateTime, nullable=True, index=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    project = relationship("Project", back_populates="release_batches")
    creator = relationship("User", foreign_keys=[created_by])
    tasks = relationship("ReleaseTask", back_populates="batch", cascade="all, delete-orphan")
    artifact_refs = relationship("ReleaseArtifactRef", back_populates="batch", cascade="all, delete-orphan")
    results = relationship("ReleaseResult", back_populates="batch", cascade="all, delete-orphan")
    logs = relationship("ReleaseLog", back_populates="batch", cascade="all, delete-orphan")
    class_progresses = relationship("ClassSyncProgress", back_populates="batch", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_release_batch_project_status", "project_id", "status"),
        Index("idx_release_batch_project_source", "project_id", "source_type"),
        Index("idx_release_batch_project_created", "project_id", "created_at"),
    )


class ReleaseTask(Base):
    """发布任务表"""
    __tablename__ = "release_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    batch_id = Column(Integer, ForeignKey("release_batches.id", ondelete="CASCADE"), nullable=False)
    target_id = Column(Integer, nullable=False)
    task_code = Column(String(100), unique=True, nullable=False, index=True)
    task_type = Column(String(50), nullable=False, index=True)
    status = Column(String(50), nullable=False, default="pending", index=True)
    step_index = Column(Integer, default=0)
    step_total = Column(Integer, default=0)
    progress_percent = Column(Integer, default=0)
    total_units = Column(Integer, default=0)
    processed_units = Column(Integer, default=0)
    failed_units = Column(Integer, default=0)
    eta_seconds = Column(Integer, nullable=True)
    runtime_summary = Column(JSON, nullable=False, default=dict)
    error_message = Column(Text, nullable=True)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    batch = relationship("ReleaseBatch", back_populates="tasks")
    result = relationship("ReleaseResult", back_populates="task", uselist=False, cascade="all, delete-orphan")
    logs = relationship("ReleaseLog", back_populates="task", cascade="all, delete-orphan")
    class_progresses = relationship("ClassSyncProgress", back_populates="task", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_release_task_batch_status", "batch_id", "status"),
        Index("idx_release_task_target_status", "target_id", "status"),
        Index("idx_release_task_batch_type", "batch_id", "task_type"),
    )


class ReleaseArtifactRef(Base):
    """发布产物引用表"""
    __tablename__ = "release_artifact_refs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    batch_id = Column(Integer, ForeignKey("release_batches.id", ondelete="CASCADE"), nullable=False)
    artifact_type = Column(String(50), nullable=False, index=True)
    artifact_key = Column(String(100), nullable=False, index=True)
    artifact_version = Column(String(50), nullable=False)
    artifact_uri = Column(String(1000), nullable=False)
    checksum = Column(String(255), nullable=True)
    artifact_metadata = Column("metadata", JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=utc_now)

    batch = relationship("ReleaseBatch", back_populates="artifact_refs")

    __table_args__ = (
        Index("idx_release_artifact_batch_type", "batch_id", "artifact_type"),
    )


class ReleaseResult(Base):
    """发布结果表"""
    __tablename__ = "release_results"

    id = Column(Integer, primary_key=True, autoincrement=True)
    batch_id = Column(Integer, ForeignKey("release_batches.id", ondelete="CASCADE"), nullable=False)
    task_id = Column(Integer, ForeignKey("release_tasks.id", ondelete="CASCADE"), nullable=False, unique=True)
    target_id = Column(Integer, nullable=False)
    success = Column(Boolean, nullable=False, default=False)
    summary = Column(JSON, nullable=False, default=dict)
    warning_summary = Column(JSON, nullable=False, default=dict)
    error_summary = Column(JSON, nullable=False, default=dict)
    verification_summary = Column(JSON, nullable=False, default=dict)
    result_uri = Column(String(1000), nullable=True)
    created_at = Column(DateTime, default=utc_now)

    batch = relationship("ReleaseBatch", back_populates="results")
    task = relationship("ReleaseTask", back_populates="result")

    __table_args__ = (
        Index("idx_release_result_batch_target", "batch_id", "target_id"),
    )


class ReleaseLog(Base):
    """发布日志表"""
    __tablename__ = "release_logs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    batch_id = Column(Integer, ForeignKey("release_batches.id", ondelete="CASCADE"), nullable=False)
    task_id = Column(Integer, ForeignKey("release_tasks.id", ondelete="CASCADE"), nullable=True)
    target_id = Column(Integer, nullable=True)
    stage_key = Column(String(100), nullable=True, index=True)
    level = Column(String(20), nullable=False, default="INFO")
    message = Column(Text, nullable=False)
    payload = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=utc_now)

    batch = relationship("ReleaseBatch", back_populates="logs")
    task = relationship("ReleaseTask", back_populates="logs")

    __table_args__ = (
        Index("idx_release_log_batch_created", "batch_id", "created_at"),
        Index("idx_release_log_task_created", "task_id", "created_at"),
    )


class ClassSyncProgress(Base):
    """类级同步进度表——追踪每个对象类/关系类在数据同步批次中的独立进度"""
    __tablename__ = "class_sync_progress"

    id = Column(Integer, primary_key=True, autoincrement=True)
    release_batch_id = Column(Integer, ForeignKey("release_batches.id", ondelete="CASCADE"), nullable=False, index=True)
    release_task_id = Column(Integer, ForeignKey("release_tasks.id", ondelete="CASCADE"), nullable=True, index=True)

    # 类标识
    class_name = Column(String(255), nullable=False)
    class_label = Column(String(255), nullable=True)
    class_type = Column(String(32), nullable=False, index=True)  # "object" | "relation"
    source_table = Column(String(255), nullable=True)

    # 进度数据
    total_rows = Column(BigInteger, default=0)
    processed_rows = Column(BigInteger, default=0)
    failed_rows = Column(BigInteger, default=0)
    total_chunks = Column(Integer, default=1)
    completed_chunks = Column(Integer, default=0)
    current_chunk = Column(Integer, nullable=True)

    # 状态
    status = Column(String(32), nullable=False, default="queued", index=True)
    error_message = Column(Text, nullable=True)

    # 时间
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    eta_seconds = Column(Integer, nullable=True)

    # 吞吐统计
    mapping_rule_count = Column(Integer, default=0)
    throughput_rows_per_sec = Column(Integer, nullable=True)

    # 变更联动
    affected_by_ddl = Column(Boolean, default=False)

    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    batch = relationship("ReleaseBatch", back_populates="class_progresses")
    task = relationship("ReleaseTask", back_populates="class_progresses")

    __table_args__ = (
        Index("idx_csp_batch_class", "release_batch_id", "class_name"),
        Index("idx_csp_batch_status", "release_batch_id", "status"),
        Index("idx_csp_batch_type_status", "release_batch_id", "class_type", "status"),
    )


class ManualExportRecord(Base):
    """手动导出记录表——独立于 ReleaseBatch 体系，仅记录文件生成历史。"""
    __tablename__ = "manual_export_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    namespace = Column(String(200), nullable=False)
    namespace_id = Column(Integer, nullable=True)
    artifacts = Column(JSON, nullable=False, default=list)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=utc_now)


class Notification(Base):
    """通知表"""
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    type = Column(String(50), nullable=False)  # task_complete, task_failed, system_alert
    title = Column(String(200), nullable=False)
    message = Column(Text)
    related_type = Column(String(50), nullable=True)  # task, ontology, quality, knowledge, release
    related_id = Column(Integer)
    is_read = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utc_now)

    # 新增字段
    channel = Column(String(20), default="in_app")  # in_app, wecom, email
    priority = Column(String(20), default="P3")  # P1, P2, P3, P4
    status = Column(String(20), default="pending")  # pending, queued, sent, delivered, failed
    context_data = Column(JSON)  # 任务上下文信息
    error_message = Column(Text)
    retry_count = Column(Integer, default=0)
    sent_at = Column(DateTime)
    delivered_at = Column(DateTime)

    user = relationship("User", back_populates="notifications")

    __table_args__ = (
        Index("idx_notification_user", "user_id", "is_read"),
        Index("idx_notification_status", "status"),
        Index("idx_notification_priority", "priority"),
        Index("idx_notification_created", "created_at"),
    )


class LLMProvider(Base):
    """模型连接与凭据（2026-10-08 从 llm_configs 拆出）。

    背景：模型档案原本一行同时装"连接（端点 + 密钥）+ 模型名 + 采样 + 能力"，
    于是同一个端点上再加一条候选模型也要**重新填一次 API Key**（真机踩过）。
    拆出连接后：同一连接可被多条档案复用，改密钥/端点一处生效。

    兼容：`llm_configs` 仍保留 `base_url` / `api_key_encrypted` 作为**回退快照**
    （provider_id 为空、或 provider 被删时行为与拆分前完全一致），运行时以 provider 为准。
    """
    __tablename__ = "llm_providers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(150), nullable=False)
    base_url = Column(String(500), nullable=False)  # API 端点
    api_key_encrypted = Column(Text)  # 加密存储的 Key（可选，如内网免鉴权）
    # 凭据指纹：`sha256(base_url + "\n" + 解密后的 api_key)`（迁移
    # `20261008_llm_provider_credential_fingerprint`）。**不存明文密钥**。
    # 为什么需要它：Fernet 加密带随机 IV，**同一密钥每次加密的密文都不同**，
    # 拿 `api_key_encrypted` 判等会把同一个端点裂成多条连接（真机踩过），
    # 所以唯一性只能用"解密后再算的稳定指纹"表达。
    # 允许为 NULL：只影响"是否参与唯一约束"；Postgres 唯一索引不去重 NULL，
    # 因此服务层（`LLMService.create_provider/update_provider`）必须每次写入指纹。
    credential_fingerprint = Column(String(64), nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("idx_llm_provider_active", "is_active"),
        # 同一端点 + 同一密钥只允许一条连接，防止"重复连接再长出来"。
        Index("uq_llm_providers_credential", "credential_fingerprint", unique=True),
    )


class LLMConfig(Base):
    """大模型配置表（模型档案：模型名 + 能力/采样 + 连接引用）。

    2026-10-08：同一个受管场景允许存在多条**档案**（候选模型池），但**至多一条生效**
    （`uq_llm_configs_active_scene` 部分唯一索引）。原来的 `uq_llm_configs_managed_scene`
    把每场景锁死成一行，导致"对话框里快捷切换模型"没有候选项、切换等于改全局默认。
    """
    __tablename__ = "llm_configs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=True)
    scene = Column(String(50), nullable=False, default="default")  # default（通用）, lightweight（轻量）, embedding（向量）
    model_name = Column(String(200), nullable=False)  # 模型名称
    base_url = Column(String(500), nullable=False)  # API 端点（连接的兼容快照；运行时以 provider 为准）
    api_key_encrypted = Column(Text)  # 兼容快照（可选）
    provider_id = Column(
        Integer,
        ForeignKey("llm_providers.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    is_active = Column(Boolean, default=True, nullable=False)  # 是否启用（同场景内唯一生效者；NOT NULL，见 20261008_llm_config_active_not_null）
    priority = Column(Integer, default=0)  # 优先级，数字越小优先级越高
    config = Column(JSON)  # 其他配置（温度、最大 token、可选超时覆盖等）
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        Index("idx_llm_config_scene", "scene"),
        Index("idx_llm_config_active", "is_active"),
        # 每场景至多一条生效配置（候选池里其余行 is_active=false）。
        Index(
            "uq_llm_configs_active_scene",
            "scene",
            unique=True,
            postgresql_where=text(
                "scene IN ('default', 'lightweight', 'embedding') AND is_active"
            ),
        ),
    )


class PromptConfig(Base):
    """Prompt 配置定义表"""
    __tablename__ = "prompt_configs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    prompt_key = Column(String(150), nullable=False, unique=True, index=True)
    name = Column(String(200), nullable=False)
    module = Column(String(100), nullable=False)
    scene = Column(String(100), nullable=False)
    node_name = Column(String(100), nullable=True)
    stage = Column(String(100), nullable=True)
    scope_type = Column(String(50), nullable=False, default="system")
    owner_type = Column(String(50), nullable=False, default="platform")
    status = Column(String(30), nullable=False, default="active")
    description = Column(Text, nullable=True)
    metadata_json = Column(JSON, nullable=True)
    created_by = Column(Integer, nullable=True)
    updated_by = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    versions = relationship("PromptVersion", back_populates="prompt_config", cascade="all, delete-orphan")
    overrides = relationship("PromptOverride", back_populates="prompt_config", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_prompt_config_module_scene", "module", "scene"),
        Index("idx_prompt_config_status", "status"),
    )


class PromptVersion(Base):
    """Prompt 版本表"""
    __tablename__ = "prompt_versions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    prompt_config_id = Column(Integer, ForeignKey("prompt_configs.id", ondelete="CASCADE"), nullable=False)
    version = Column(Integer, nullable=False)
    system_prompt_template = Column(Text, nullable=False)
    user_prompt_template = Column(Text, nullable=True)
    input_schema = Column(JSON, nullable=True)
    output_contract = Column(JSON, nullable=True)
    render_hints = Column(JSON, nullable=True)
    quality_hints = Column(JSON, nullable=True)
    status = Column(String(30), nullable=False, default="draft")
    is_active = Column(Boolean, default=False)
    published_by = Column(Integer, nullable=True)
    published_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    prompt_config = relationship("PromptConfig", back_populates="versions")

    __table_args__ = (
        UniqueConstraint("prompt_config_id", "version", name="uq_prompt_version_config_version"),
        Index("idx_prompt_version_active", "prompt_config_id", "is_active"),
    )


class PromptOverride(Base):
    """Prompt 覆盖表"""
    __tablename__ = "prompt_overrides"

    id = Column(Integer, primary_key=True, autoincrement=True)
    prompt_config_id = Column(Integer, ForeignKey("prompt_configs.id", ondelete="CASCADE"), nullable=False)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=True)
    scope_type = Column(String(50), nullable=False, default="project")
    scope_id = Column(Integer, nullable=True)
    base_version = Column(Integer, nullable=True)
    override_mode = Column(String(30), nullable=False, default="replace")
    override_payload = Column(JSON, nullable=False, default=dict)
    status = Column(String(30), nullable=False, default="active")
    created_by = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    prompt_config = relationship("PromptConfig", back_populates="overrides")
    project = relationship("Project")

    __table_args__ = (
        Index("idx_prompt_override_project", "project_id"),
        Index("idx_prompt_override_scope", "scope_type", "scope_id"),
    )






class SchemaChange(Base):
    """Schema 变更记录表"""
    __tablename__ = "schema_changes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    data_source_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=True)
    event_id = Column(String(128), nullable=True, index=True)
    idempotency_key = Column(String(128), nullable=True, unique=True, index=True)
    source_name = Column(String(200), nullable=True)
    change_type = Column(String(50), nullable=False)  # table_added, column_added, column_removed, column_modified, table_removed
    table_name = Column(String(200), nullable=True)
    column_name = Column(String(200), nullable=True)
    description = Column(Text, nullable=True)
    old_value = Column(JSON, nullable=True)
    new_value = Column(JSON, nullable=True)
    snapshot_before_id = Column(Integer, ForeignKey("schema_snapshots.id", ondelete="SET NULL"), nullable=True, index=True)
    snapshot_after_id = Column(Integer, ForeignKey("schema_snapshots.id", ondelete="SET NULL"), nullable=True, index=True)
    fingerprint_before = Column(String(128), nullable=True)
    fingerprint_after = Column(String(128), nullable=True)
    compatibility_class = Column(String(32), nullable=True, index=True)
    impact_status = Column(String(32), nullable=True, index=True)
    impact_payload = Column(JSON, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    policy_revision = Column(String(128), nullable=True)
    policy_decision = Column(String(32), nullable=True)
    approval_payload = Column(JSON, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    applied_at = Column(DateTime, nullable=True)
    failed_at = Column(DateTime, nullable=True)
    failure_payload = Column(JSON, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    batch_id = Column(String(100), nullable=True, index=True)
    risk_level = Column(String(20), default="low")  # low, medium, high
    status = Column(String(20), default="detected")  # detected -> resolved（acknowledged 已废弃，统一视为 detected）
    ai_suggestion = Column(Text, nullable=True)
    detected_at = Column(DateTime, default=utc_now)
    acknowledged_at = Column(DateTime, nullable=True)
    acknowledged_by_name = Column(String(200), nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    processed_at = Column(DateTime, nullable=True)
    processed_by_name = Column(String(200), nullable=True)
    created_at = Column(DateTime, default=utc_now)

    project = relationship("Project")
    data_source = relationship("DataSource")

    __table_args__ = (
        Index("idx_schema_change_project", "project_id"),
        Index("idx_schema_change_status", "status"),
        Index("idx_schema_change_detected", "detected_at"),
    )


class CDCEventRecord(Base):
    """CDC 变更事件持久化记录表"""
    __tablename__ = "cdc_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_id = Column(String(100), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    data_source_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=True)
    task_id = Column(String(100), nullable=True, index=True)
    batch_id = Column(String(100), nullable=True, index=True)
    dedupe_key = Column(String(128), nullable=True, unique=True, index=True)
    table_name = Column(String(200), nullable=False)
    event_type = Column(String(20), nullable=False)  # insert, update, delete
    before_data = Column(JSON, nullable=True)
    after_data = Column(JSON, nullable=True)
    source = Column(String(200), nullable=True)
    transaction_id = Column(String(100), nullable=True)
    source_position = Column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    schema_snapshot_id = Column(Integer, ForeignKey("schema_snapshots.id", ondelete="SET NULL"), nullable=True, index=True)
    origin = Column(String(40), nullable=False, default="external_cdc", server_default="external_cdc", index=True)
    processing_status = Column(String(24), nullable=False, default="pending", server_default="pending", index=True)
    processed = Column(Boolean, default=False)
    processed_at = Column(DateTime, nullable=True)
    error = Column(Text, nullable=True)
    detected_at = Column(DateTime, default=utc_now, index=True)

    project = relationship("Project")
    data_source = relationship("DataSource")

    __table_args__ = (
        Index("idx_cdc_event_project_ds", "project_id", "data_source_id"),
        Index("idx_cdc_event_task", "task_id"),
    )


class QualityReport(Base):
    """质量评估报告表"""
    __tablename__ = "quality_reports"

    id = Column(Integer, primary_key=True, autoincrement=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=True)
    report_id = Column(String(100), unique=True, nullable=False, index=True)
    overall_score = Column(Float, nullable=True)
    quality_level = Column(String(50), default="unknown")  # excellent, good, acceptable, poor, critical, unknown
    dimension_scores = Column(JSON, default=dict)  # {"completeness": 92.5, "accuracy": 88.0, ...}
    summary = Column(JSON, default=dict)  # {"total_tables": 5, "total_rows": 10000, "total_issues": 12, ...}
    report_data = Column(JSON, nullable=True)  # 完整报告数据（含表级/字段级详情）
    issues = Column(JSON, default=list)  # 质量问题列表
    duration_seconds = Column(Float, default=0.0)
    started_at = Column(DateTime, default=utc_now)
    completed_at = Column(DateTime)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    project = relationship("Project")
    data_source = relationship("DataSource")

    __table_args__ = (
        Index("idx_quality_report_project", "project_id"),
        Index("idx_quality_report_datasource", "datasource_id"),
        Index("idx_quality_report_created", "created_at"),
    )


class GovernanceQualityFinding(Base):
    """跨治理阶段、可归属到项目或数据源的确定性质量发现。"""
    __tablename__ = "governance_quality_findings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    finding_id = Column(String(80), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=True)
    ontology_id = Column(Integer, ForeignKey("ontology_models.id", ondelete="SET NULL"), nullable=True)
    detected_stage = Column(String(50), nullable=False, index=True)
    responsibility = Column(String(50), nullable=False, default="governance_config")
    severity = Column(String(30), nullable=False, default="medium")
    blocking = Column(Boolean, nullable=False, default=False)
    status = Column(String(30), nullable=False, default="open", index=True)
    table_name = Column(String(255), nullable=True)
    field_name = Column(String(255), nullable=True)
    target_field = Column(String(255), nullable=True)
    row_number = Column(Integer, nullable=True)
    sample_value = Column(JSON, nullable=True)
    description = Column(Text, nullable=False)
    cause = Column(Text, nullable=True)
    downstream_impact = Column(Text, nullable=True)
    recommendation = Column(Text, nullable=True)
    source_type = Column(String(80), nullable=False)
    source_ref = Column(JSON, nullable=False, default=dict)
    first_detected_at = Column(DateTime, default=utc_now, nullable=False)
    last_detected_at = Column(DateTime, default=utc_now, nullable=False)
    resolved_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    project = relationship("Project")
    data_source = relationship("DataSource")
    ontology = relationship("OntologyModel")

    __table_args__ = (
        Index(
            "idx_governance_quality_finding_scope",
            "project_id",
            "datasource_id",
            "detected_stage",
            "status",
        ),
        Index(
            "idx_governance_quality_finding_updated",
            "project_id",
            "last_detected_at",
        ),
    )


class File(Base):
    """文件元数据表 - 统一管理所有上传文件"""
    __tablename__ = "files"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    file_id = Column(String(32), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    module = Column(String(50), nullable=False)
    entity_type = Column(String(50), nullable=True)
    entity_id = Column(String(50), nullable=True)
    file_name = Column(String(255), nullable=False)
    file_path = Column(String(512), nullable=False)
    file_type = Column(String(255), nullable=True)
    file_size = Column(BigInteger, nullable=True)
    checksum = Column(String(64), nullable=True)
    uploader_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    uploaded_at = Column(DateTime, default=utc_now)
    is_active = Column(Boolean, default=True, nullable=False)
    deleted_at = Column(DateTime, nullable=True)
    version = Column(Integer, default=1, nullable=False)
    parent_file_id = Column(String(32), nullable=True)
    extra_data = Column(JSON, default=dict)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)
    
    project = relationship("Project")
    uploader = relationship("User")
    
    __table_args__ = (
        Index("idx_files_module", "project_id", "module"),
        Index("idx_files_entity", "project_id", "entity_type", "entity_id"),
        Index("idx_files_uploader", "uploader_id"),
        Index("idx_files_created", "created_at"),
        Index("idx_files_deleted_at", "deleted_at"),
    )


class FileAccessLog(Base):
    """文件访问日志表 - 记录所有文件操作"""
    __tablename__ = "file_access_logs"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    file_id = Column(String(32), ForeignKey("files.file_id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    action = Column(String(20), nullable=False)
    ip_address = Column(String(45), nullable=True)
    user_agent = Column(Text, nullable=True)
    created_at = Column(DateTime, default=utc_now)
    
    file = relationship("File")
    user = relationship("User")
    
    __table_args__ = (
        Index("idx_logs_user", "user_id"),
        Index("idx_logs_created", "created_at"),
        Index("idx_logs_action", "action"),
    )


class FileUploadSession(Base):
    """文件上传会话表 - 跟踪分片上传进度"""
    __tablename__ = "file_upload_sessions"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    upload_id = Column(String(64), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    module = Column(String(50), nullable=False)
    entity_type = Column(String(50), nullable=True)
    entity_id = Column(String(50), nullable=True)
    file_name = Column(String(255), nullable=False)
    file_size = Column(BigInteger, nullable=False)
    chunk_size = Column(Integer, default=5 * 1024 * 1024)  # 5MB
    total_chunks = Column(Integer, nullable=False)
    uploaded_chunks = Column(Integer, default=0)
    status = Column(String(20), default="pending")
    uploader_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    extra_data = Column(JSON, default=dict)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)
    completed_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    
    project = relationship("Project")
    uploader = relationship("User")
    
    __table_args__ = (
        Index("idx_upload_sessions_project", "project_id"),
        Index("idx_upload_sessions_status", "status"),
        Index("idx_upload_sessions_expires", "expires_at"),
    )


class FileChunk(Base):
    """文件分片表 - 存储分片上传信息"""
    __tablename__ = "file_chunks"
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    chunk_id = Column(String(64), unique=True, nullable=False, index=True)
    upload_id = Column(String(64), nullable=False, index=True)
    file_id = Column(String(32), ForeignKey("files.file_id"), nullable=True, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    chunk_index = Column(Integer, nullable=False)
    chunk_size = Column(Integer, nullable=False)
    chunk_hash = Column(String(64), nullable=True)
    chunk_path = Column(String(512), nullable=False)
    status = Column(String(20), default="pending")
    uploaded_at = Column(DateTime, default=utc_now)
    expires_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now)

    project = relationship("Project")
    file = relationship("File")

    __table_args__ = (
        Index("idx_file_chunks_project", "project_id"),
        Index("idx_file_chunks_status", "status"),
        Index("idx_file_chunks_expires", "expires_at"),
    )


class DocumentChunk(Base):
    """文档型建模源的解析分块。"""
    __tablename__ = "document_chunks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    document_id = Column(String(128), nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    datasource_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=True, index=True)
    file_id = Column(String(32), ForeignKey("files.file_id", ondelete="SET NULL"), nullable=True, index=True)

    chapter_no = Column(Integer, nullable=True)
    chapter_title = Column(String(500), nullable=True)
    chunk_index = Column(Integer, nullable=False)
    chunk_key = Column(String(128), nullable=False)
    content = Column(Text, nullable=False)
    summary = Column(Text, nullable=True)
    keywords = Column(JSON, default=list)
    token_count = Column(Integer, default=0, nullable=False)
    char_count = Column(Integer, default=0, nullable=False)
    embedding_id = Column(String(128), nullable=True)
    source_ref = Column(JSON, default=dict)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    project = relationship("Project")
    datasource = relationship("DataSource")
    file = relationship("File")

    __table_args__ = (
        UniqueConstraint("datasource_id", "chunk_index", name="uq_document_chunks_datasource_index"),
        Index("idx_document_chunks_project_datasource", "project_id", "datasource_id"),
        Index("idx_document_chunks_document", "document_id"),
    )


class RemoteOperation(Base):
    """远端治理轻量操作记录：结构发布、JSONRule 发布、远端删除等。"""
    __tablename__ = "remote_operations"

    id = Column(Integer, primary_key=True, autoincrement=True)
    operation_code = Column(String(64), unique=True, nullable=False, index=True)
    project_id = Column(Integer, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    namespace_id = Column(Integer, nullable=True, index=True)
    namespace_name = Column(String(100), nullable=True)
    target_id = Column(Integer, nullable=True, index=True)

    operation_type = Column(String(64), nullable=False, index=True)
    operation_name = Column(String(200), nullable=False)
    target_kind = Column(String(64), nullable=True)
    target_name = Column(String(200), nullable=True)
    risk_level = Column(String(16), nullable=False, default="L1", index=True)
    status = Column(String(32), nullable=False, default="pending", index=True)

    preview_content_type = Column(String(100), nullable=True)
    preview_filename = Column(String(255), nullable=True)
    preview_text = Column(Text, nullable=True)
    preview_payload = Column(JSON, default=dict, nullable=False)
    summary = Column(JSON, default=dict, nullable=False)
    result_payload = Column(JSON, default=dict, nullable=False)
    error_message = Column(Text, nullable=True)

    created_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now, index=True)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    project = relationship("Project", back_populates="remote_operations")
    creator = relationship("User")

    __table_args__ = (
        Index("idx_remote_operations_project_created", "project_id", "created_at"),
        Index("idx_remote_operations_namespace_created", "namespace_id", "created_at"),
        Index("idx_remote_operations_type_status", "operation_type", "status"),
    )


class CDCTask(Base):
    """CDC 增量监控任务持久化记录。

    用途：将 CDCService 的内存任务状态落地到数据库，实现重启恢复。
    """
    __tablename__ = "cdc_tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    task_id = Column(String(64), unique=True, nullable=False, index=True)
    source_id = Column(Integer, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    project_id = Column(Integer, nullable=False, index=True)
    # idle / running / paused / stopped / error
    status = Column(String(50), nullable=False, default="idle", index=True)
    # 序列化的 CDCConfig（tables, polling_interval, batch_size 等）
    config_snapshot = Column(JSON, nullable=True)
    # 各表断点：{table_name: {last_sync_time, last_event_id}}
    checkpoints = Column(JSON, nullable=True)
    # 进度快照：events_processed, errors_count 等
    progress_snapshot = Column(JSON, nullable=True)
    # Redis Streams 发布统计：{published, publish_errors}
    stream_stats = Column(JSON, nullable=True)
    started_at = Column(DateTime, nullable=True)
    stopped_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    data_source = relationship("DataSource", back_populates="cdc_tasks")

    __table_args__ = (
        Index("idx_cdc_tasks_source", "source_id"),
        Index("idx_cdc_tasks_project_status", "project_id", "status"),
    )


class SourceAnalysisTask(Base):
    """源数据分析任务表"""
    __tablename__ = "source_analysis_tasks"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    task_id = Column(String(100), unique=True, nullable=False, index=True)
    project_id = Column(BigInteger, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    datasource_id = Column(BigInteger, ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    status = Column(String(50), default="pending", nullable=False, index=True)
    progress = Column(Integer, default=0)
    current_step = Column(String(100))
    sample_rows = Column(Integer, default=100)
    error_message = Column(Text)
    result_bundle_id = Column(String(100))
    result_summary = Column(JSON)
    created_by = Column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=utc_now)
    started_at = Column(DateTime)
    completed_at = Column(DateTime)

    project = relationship("Project")
    datasource = relationship("DataSource")
    creator = relationship("User")

    __table_args__ = (
        Index("idx_source_analysis_project_status", "project_id", "status"),
        Index("idx_source_analysis_datasource", "datasource_id"),
    )


# PassthroughRecord（透传模式 JSONRule 生成记录）已随透传模式删除（2026-10-10）。
# 物理表 `passthrough_records` 由迁移 `20261010_remove_passthrough_mode` 删除，
# 并在 `app/database_schema.py` 的 RETIRED_PUBLIC_TABLES 登记（未跑迁移的库会明确报 retired）。

from .identity_migration import IdentityMigration, IdentityMigrationRow
from .joint_preparation import JointPreparationRun, JointPreparationGroup

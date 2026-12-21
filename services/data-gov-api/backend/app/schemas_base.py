"""Pydantic Schema 定义"""
from datetime import datetime
from typing import Optional, List, Any, Dict, Union
from pydantic import BaseModel, Field, ConfigDict, model_validator, AliasChoices, field_validator

from app.api_time import UtcApiDatetime
# 延迟导入对象分类契约，避免 services 包初始化反向加载 schemas_base。
def _validate_ontology_entity_type(value):
    from services.ontology_entity_kind import validate_entity_type
    return validate_entity_type(value)

_ONTOLOGY_ENTITY_TYPE_DESCRIPTION = "对象分类：business_entity 业务实体；association_entity 业务关联实体（独立业务身份或属性）；兼容历史自定义字符串，纯技术桥表只作为关系映射。"


USERNAME_PATTERN = r"^[A-Za-z0-9_.-]{3,100}$"
EMAIL_PATTERN = r"^[^\s@]+@[^\s@]+\.[^\s@]+$"


# ============ 通用 Schema ============

class BaseSchema(BaseModel):
    """基础 Schema"""
    model_config = ConfigDict(protected_namespaces=(), from_attributes=True)


class PaginatedResponse(BaseModel):
    """分页响应"""
    total: int
    page: int
    page_size: int
    items: List[Any]


class BaseResponse(BaseModel):
    """通用响应格式（规范要求：所有 API 必须返回此格式）

    字段规范：
    - code: 业务状态码（200=成功，201=创建，202=异步接受，4xx=客户端错误，5xx=服务端错误）
    - message: 人类可读的中文消息
    - data: 业务数据，失败时为 None
    - error: 错误详情，仅错误响应携带
    """
    code: int = 200
    message: Optional[str] = "success"
    data: Optional[Any] = None
    error: Optional[Dict[str, Any]] = None

    @classmethod
    def ok(cls, message: str = None, data: Any = None, code: int = 200) -> "BaseResponse":
        return cls(
            code=code,
            message=message or "success",
            data=data,
            error=None
        )

    @classmethod
    def created(cls, message: str = None, data: Any = None) -> "BaseResponse":
        return cls(code=201, message=message or "创建成功", data=data, error=None)

    @classmethod
    def accepted(cls, message: str = None, data: Any = None) -> "BaseResponse":
        """用于异步任务创建（202 Accepted）"""
        return cls(code=202, message=message or "任务已接受", data=data, error=None)

    @classmethod
    def fail(cls, code: int, message: str = None, error_code: str = None, error_detail: str = None) -> "BaseResponse":
        return cls(
            code=code,
            message=message or "操作失败",
            data=None,
            error={"code": error_code, "detail": error_detail} if error_code else None
        )


class LicenseStatusData(BaseModel):
    """产品授权状态"""
    licensed: bool = False
    code: str = "UNKNOWN"
    message: str = "unknown"
    checked_at: Optional[datetime] = None
    data: Optional[Dict[str, Any]] = None


# ============ 认证 Schema ============

class LoginRequest(BaseModel):
    """登录请求"""
    username: str = Field(..., min_length=1, max_length=100)
    password: str = Field(..., min_length=1)


class LoginResponse(BaseModel):
    """登录响应"""
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: "UserResponse"


class RefreshTokenRequest(BaseModel):
    """刷新 Token 请求"""
    refresh_token: str


class ChangePasswordRequest(BaseModel):
    """修改密码请求"""
    old_password: str
    new_password: str = Field(..., min_length=6)


class PasswordResetRequest(BaseModel):
    """Public password recovery request without account enumeration."""

    account: str = Field(..., min_length=1, max_length=200)

    @field_validator("account", mode="before")
    @classmethod
    def normalize_account(cls, value: str) -> str:
        return str(value or "").strip()


class PasswordResetConfirmRequest(BaseModel):
    """Consume a single-use recovery token and choose a new password."""

    token: str = Field(..., min_length=20, max_length=512)
    new_password: str = Field(..., min_length=8, max_length=72)

    @field_validator("new_password")
    @classmethod
    def validate_bcrypt_byte_length(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("新密码不能超过 72 个字节")
        return value


class SecurityQuestionAnswer(BaseModel):
    """一条密保问题答案（设置与找回共用）。"""

    code: str = Field(..., min_length=1, max_length=64)
    answer: str = Field(..., max_length=200)

    @field_validator("code", mode="before")
    @classmethod
    def normalize_code(cls, value: str) -> str:
        return str(value or "").strip()

    @field_validator("answer", mode="before")
    @classmethod
    def normalize_answer_text(cls, value: str) -> str:
        return str(value or "").strip()


class SecurityQuestionsUpdate(BaseModel):
    """当前用户设置/更新密保问题（需要当前登录密码确认身份）。"""

    current_password: str = Field(..., min_length=1, max_length=200)
    questions: List[SecurityQuestionAnswer] = Field(default_factory=list)


class SecurityQuestionResetStartRequest(BaseModel):
    """Public: begin self-service recovery by answering security questions."""

    account: str = Field(..., min_length=1, max_length=200)

    @field_validator("account", mode="before")
    @classmethod
    def normalize_account(cls, value: str) -> str:
        return str(value or "").strip()


class SecurityQuestionResetConfirmRequest(BaseModel):
    """Public: consume the challenge token, verify answers, set a new password."""

    challenge_token: str = Field(..., min_length=20, max_length=512)
    answers: List[SecurityQuestionAnswer] = Field(default_factory=list)
    new_password: str = Field(..., min_length=8, max_length=72)

    @field_validator("new_password")
    @classmethod
    def validate_bcrypt_byte_length(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("新密码不能超过 72 个字节")
        return value


# ============ 用户 Schema ============

class UserBase(BaseSchema):
    """用户基础"""
    username: str = Field(..., min_length=3, max_length=100, pattern=USERNAME_PATTERN)
    email: Optional[str] = Field(default=None, max_length=200, pattern=EMAIL_PATTERN)
    full_name: Optional[str] = None
    department_id: Optional[int] = None
    status: Optional[str] = "pending_initial_password"
    must_change_password: bool = False

    @field_validator("username", mode="before")
    @classmethod
    def normalize_username(cls, value: str) -> str:
        return str(value or "").strip()

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class UserCreate(UserBase):
    """创建用户"""
    password: str = Field(..., min_length=6)
    role_ids: Optional[List[int]] = None


class UserUpdate(BaseModel):
    """更新用户"""
    email: Optional[str] = Field(default=None, max_length=200, pattern=EMAIL_PATTERN)
    full_name: Optional[str] = None
    department_id: Optional[int] = None
    status: Optional[str] = None
    must_change_password: Optional[bool] = None
    is_active: Optional[bool] = None

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class UserProfileUpdate(BaseModel):
    """当前用户可自助维护的个人资料。

    用户 2026-10-19：个人账户「编辑资料」只开放**姓名**；邮箱由企业 SSO / 管理员维护，
    部门与状态由管理员维护，均不在此接口开放，避免用户自助改组织归属。
    """
    full_name: Optional[str] = Field(default=None, max_length=200)

    @field_validator("full_name", mode="before")
    @classmethod
    def normalize_full_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = str(value).strip()
        return normalized or None


class UserResponse(UserBase):
    """用户响应"""
    id: int
    is_active: bool
    is_superuser: bool
    token_version: int = 1
    last_login_at: Optional[UtcApiDatetime] = None
    created_at: UtcApiDatetime


# ============ 项目 Schema ============

class ProjectBase(BaseSchema):
    """项目基础"""
    name: str = Field(..., min_length=1, max_length=200)
    description: Optional[str] = None


class ProjectCreate(ProjectBase):
    """创建项目"""
    work_dir: str = Field(..., min_length=1, max_length=500)
    industry_template_id: Optional[str] = None


class ProjectUpdate(BaseModel):
    """更新项目"""
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = None
    status: Optional[str] = None


class ProjectResponse(ProjectBase):
    """项目响应"""
    id: int
    work_dir: str
    status: str
    industry_template_id: Optional[str] = None
    industry_template_name: Optional[str] = None
    is_favorite: bool = False
    class_count: int = 0
    domain_count: int = 0
    table_count: int = 0
    datasource_count: int = 0
    last_ontology_updated_at: Optional[UtcApiDatetime] = None
    creator_name: Optional[str] = None
    #: 项目上仍在后台执行的任务（用户 2026-10-20：迁移包导入后的映射规则编译）。
    #: 前端项目列表据此在项目行右侧显示转圈，任务结束后自然消失；不新造任务中心体系。
    background_task: Optional[dict] = None
    created_at: UtcApiDatetime
    updated_at: UtcApiDatetime


class ProjectEntry(BaseModel):
    """登录后项目落点决策（用户 2026-10-19：服务端记忆最近打开的项目，不依赖浏览器缓存）。

    mode=project → 前端进 `/project/<project_id>/workbench`；
    mode=start   → 没有任何可进的项目，前端进零项目引导页。
    """
    mode: str = Field(default="start", pattern="^(project|start)$")
    project_id: Optional[int] = None


class ProjectVisitResult(BaseModel):
    """记录「最近打开的项目」后回给前端的权威值。"""
    project_id: int


class ProjectOverview(BaseModel):
    """项目概览"""
    total_data_sources: int = 0
    total_tables: int = 0
    total_ontology_models: int = 0
    total_mapping_rules: int = 0
    ready_mapping_rules: int = 0
    pending_mapping_rules: int = 0
    total_sync_tasks: int = 0
    completed_tasks: int = 0
    failed_tasks: int = 0


class ProjectMemberBase(BaseSchema):
    """项目成员基础"""
    user_id: int
    default_identity: Optional[str] = None


class ProjectMemberCreate(ProjectMemberBase):
    """添加项目成员"""
    pass


class ProjectMemberUpdate(BaseSchema):
    """更新项目成员"""
    default_identity: Optional[str] = None


class ProjectMemberResponse(ProjectMemberBase):
    """项目成员响应"""
    id: int
    user: UserResponse
    added_by: Optional[int] = None
    joined_at: Optional[UtcApiDatetime] = None
    created_at: UtcApiDatetime


class PermissionSnapshotCurrentUser(BaseModel):
    """权限快照中的当前用户信息"""
    id: int
    username: str
    full_name: Optional[str] = None
    email: Optional[str] = None
    is_superuser: bool
    status: str
    must_change_password: bool
    department_id: Optional[int] = None
    token_version: int


class PermissionSnapshotResponse(BaseModel):
    """前端权限快照"""
    current_user: PermissionSnapshotCurrentUser
    system_permissions: List[str] = Field(default_factory=list)
    project_permissions: Dict[str, List[str]] = Field(default_factory=dict)
    domain_permissions: Dict[str, List[str]] = Field(default_factory=dict)
    memberships: Dict[str, List[int]] = Field(default_factory=dict)
    data_access_summary: Dict[str, Any] = Field(default_factory=dict)
    meta: Dict[str, Any] = Field(default_factory=dict)


# ============ 数据源 Schema ============

class DataSourceBase(BaseSchema):
    """数据源基础"""
    name: str = Field(..., min_length=1, max_length=200)
    type: Optional[str] = Field(None, description="数据源类型: mysql, polardb, postgresql, oracle, sqlserver, mongodb, redis, excel, csv, json, parquet, document_source")


class DataSourceCreate(DataSourceBase):
    """创建数据源
    
    支持两种格式:
    1. 标准格式: { "type": "mysql", "config": {...}, "name": "..." }
    2. 扁平化格式: { "name": "...", "type": "...", "host": "...", "port": ..., ... }
    """
    project_id: Optional[int] = Field(None, description="项目 ID（可选，也可通过 query 参数传递）")
    config: Optional[dict] = Field(None, description="标准格式的连接配置")
    # 扁平化格式的字段（可选）
    description: Optional[str] = Field(None)
    tags: Optional[List[str]] = Field(default_factory=list)
    host: Optional[str] = Field(None)
    port: Optional[int] = Field(None)
    database: Optional[str] = Field(None)
    schema: Optional[str] = Field(None)
    username: Optional[str] = Field(None)
    password: Optional[str] = Field(None)
    driver: Optional[str] = Field(None)
    encrypt: Optional[str] = Field(None)
    trustServerCertificate: Optional[bool] = Field(None)
    charset: Optional[str] = Field(default="utf8")
    file: Optional[str] = Field(None, validation_alias=AliasChoices('file', 'file_path'))
    hasHeader: Optional[bool] = Field(default=True)
    csvDelimiter: Optional[str] = Field(default=",")
    apiUrl: Optional[str] = Field(None)
    method: Optional[str] = Field(default="GET")
    authType: Optional[str] = Field(default="none")
    token: Optional[str] = Field(None)
    poolMin: Optional[int] = Field(default=5)
    poolMax: Optional[int] = Field(default=20)
    timeout: Optional[int] = Field(default=30)
    enableCDC: Optional[bool] = Field(default=False)
    cdcTables: Optional[List[str]] = Field(default_factory=list)
    cdcPollingInterval: Optional[int] = Field(default=10)
    cdcBatchSize: Optional[int] = Field(default=1000)
    enableCompression: Optional[bool] = Field(default=True)
    remark: Optional[str] = Field(None)

    def get_type(self) -> Optional[str]:
        """获取数据源类型"""
        if self.type:
            return self.type
        # 尝试从配置推断类型
        if self.host and self.database:
            return "mysql"  # 默认类型
        if self.file:
            if self.file.endswith('.csv'):
                return "csv"
            elif self.file.endswith(('.xlsx', '.xls')):
                return "excel"
            elif self.file.endswith(('.txt', '.md', '.markdown', '.pdf', '.docx')):
                return "document_source"
        return None

    def get_config(self) -> dict:
        """获取配置字典（自动从扁平化字段构建）"""
        if self.config:
            return self.config
        
        # 从扁平化字段构建配置
        config = {}
        if self.host is not None:
            config['host'] = self.host
        if self.port is not None:
            config['port'] = self.port
        if self.database is not None:
            config['database'] = self.database
        if self.schema is not None:
            config['schema'] = self.schema
        if self.username is not None:
            config['username'] = self.username
        if self.password is not None:
            config['password'] = self.password
        if self.driver is not None:
            config['driver'] = self.driver
        if self.encrypt is not None:
            config['encrypt'] = self.encrypt
        if self.trustServerCertificate is not None:
            config['trust_server_certificate'] = self.trustServerCertificate
        if self.charset is not None:
            config['charset'] = self.charset
        if self.file is not None:
            config['file_path'] = self.file
        if self.hasHeader is not None:
            config['has_header'] = self.hasHeader
        if self.csvDelimiter is not None:
            config['delimiter'] = self.csvDelimiter
        if self.apiUrl is not None:
            config['api_url'] = self.apiUrl
        if self.method is not None:
            config['method'] = self.method
        if self.authType is not None:
            config['auth_type'] = self.authType
        if self.token is not None:
            config['token'] = self.token
        if self.poolMin is not None:
            config['pool_min'] = self.poolMin
        if self.poolMax is not None:
            config['pool_max'] = self.poolMax
        if self.timeout is not None:
            config['timeout'] = self.timeout
        if self.enableCDC is not None:
            config['enable_cdc'] = self.enableCDC
        if self.cdcTables is not None:
            config['cdc_tables'] = self.cdcTables
        if self.cdcPollingInterval is not None:
            config['cdc_polling_interval'] = self.cdcPollingInterval
        if self.cdcBatchSize is not None:
            config['cdc_batch_size'] = self.cdcBatchSize
        if self.enableCompression is not None:
            config['enable_compression'] = self.enableCompression
        if self.remark is not None:
            config['remark'] = self.remark
        
        return config if config else None


class DataSourceUpdate(BaseModel):
    """更新数据源"""
    name: Optional[str] = None
    description: Optional[str] = None
    tags: Optional[List[str]] = Field(default=None)
    config: Optional[dict] = None
    status: Optional[str] = None


class DataSourceResponse(DataSourceBase):
    """数据源响应"""
    id: int
    project_id: int
    status: str
    config: Optional[dict] = Field(None, description="连接配置（包含 host/port/file_path 等）")
    operation_mode: Optional[str] = Field(None, description="运行模式: mirror_mode / streaming / batch")
    mirror_mode: Optional[str] = Field(None, description="镜像策略: schema_only / schema_with_sample / full")
    current_schema_snapshot_id: Optional[int] = Field(None, description="最近一次完整结构观测快照")
    accepted_schema_snapshot_id: Optional[int] = Field(None, description="已接受并可用于发布的结构快照")
    current_data_revision_id: Optional[int] = Field(None, description="当前托管数据版本")
    table_count: Optional[int] = Field(None, description="表数量")
    pending_changes: Optional[int] = Field(0, description="待处理变更数")
    uploaded_by: Optional[dict] = Field(None, description="上传人信息 {name: str}")
    uploaded_at: Optional[str] = Field(None, description="上传时间")
    connected_at: Optional[UtcApiDatetime] = None
    created_at: UtcApiDatetime
    updated_at: UtcApiDatetime


class TableSchemaResponse(BaseSchema):
    """表结构响应"""
    id: int
    schema_name: Optional[str] = None
    table_name: str
    table_ref: Optional[str] = None
    table_comment: Optional[str] = None
    columns: list
    primary_key: list = Field(default_factory=list)
    foreign_keys: Optional[list] = None
    indexes: list = Field(default_factory=list)
    row_count: Optional[int] = None
    # 数据量（row_count）的**取得口径**（2026-11-06 新增，可选）：
    # exact=精确计数 / estimated=来源统计估算 / reported=来源方上报总数 /
    # unknown=未知（视图、未物化、无法分类的来源）。未知不等于 0，前端据此区分展示。
    # 由 `app/api/data_access/support/serializers.py::resolve_row_count_kind` 统一计算；
    # 其它按单表返回的接口不带该字段时按 unknown 处理。
    row_count_kind: Optional[str] = None
    # 来源对象种类（table/view/sql_dataset/document_dataset…）：前端来源树与下拉靠它
    # 区分「物理表 / 视图 / 逻辑数据集」，缺失时按物理表处理（历史数据兼容）。
    source_object_kind: Optional[str] = None


class TableSchemasResponse(BaseModel):
    """表结构列表响应"""
    tables: List[TableSchemaResponse]
    table_count: int
    column_count: int
    loaded_from: str


class DataPreviewResponse(BaseModel):
    """数据预览响应"""
    schema_name: Optional[str] = None
    table_name: str
    table_ref: Optional[str] = None
    columns: list
    rows: list
    total_count: Optional[int]
    returned_count: int
    limit: int
    offset: int = 0
    strategy: Optional[str] = None
    sampled: bool
    sampling_meta: dict = Field(default_factory=dict)
    row_metadata: list = Field(default_factory=list)
    issue_scope: str = "none"
    filtered_count: Optional[int] = None


class RefreshSchemasResponse(BaseModel):
    """刷新表结构响应"""
    total: int
    table_count: int
    column_count: int
    new_tables: int
    updated_tables: int
    loaded_from: str = "connector"
    tables: List[TableSchemaResponse]


class PhysicalAssetResponse(BaseSchema):
    """物理对象响应"""
    id: int
    data_source_id: int
    parent_asset_id: Optional[int] = None
    asset_type: str
    asset_path: str
    display_name: Optional[str] = None
    native_name: Optional[str] = None
    schema_name: Optional[str] = None
    table_name: Optional[str] = None
    sheet_name: Optional[str] = None
    file_path: Optional[str] = None
    ordinal: Optional[int] = None
    raw_metadata: Optional[dict] = None
    discovered_at: datetime
    last_seen_at: datetime
    is_active: bool
    created_at: datetime
    updated_at: datetime


class SchemaSnapshotResponse(BaseSchema):
    """结构快照响应"""
    id: int
    data_source_id: int
    resource_ref: Optional[str] = None
    parent_snapshot_id: Optional[int] = None
    snapshot_type: str
    snapshot_version: str
    source_run_id: Optional[str] = None
    fingerprint: Optional[str] = None
    source_position: dict = Field(default_factory=dict)
    completeness: str = "complete"
    observation_run_id: Optional[str] = None
    status: str = "observed"
    summary: Optional[dict] = None
    content: dict
    generated_by: Optional[int] = None
    generated_at: datetime
    created_at: datetime
    updated_at: datetime


class ConnectionTestMetadataResponse(BaseModel):
    """连接测试元数据"""
    table_count: int
    total_rows: int
    response_time_ms: int
    tableCount: int
    totalRows: int
    responseTime: int


class ConnectionTestResponse(BaseModel):
    """连接测试响应"""
    connected: bool
    status: str
    message: str
    metadata: ConnectionTestMetadataResponse


class ArtifactItemResponse(BaseSchema):
    """产物文件索引响应"""
    id: int
    artifact_type: str
    artifact_version: str
    storage_uri: str
    content_hash: Optional[str] = None
    content_size: Optional[int] = None
    mime_type: Optional[str] = None
    inline_summary: Optional[dict] = None
    is_latest: bool
    created_at: datetime


class ArtifactBundleSummaryResponse(BaseSchema):
    """产物包摘要响应"""
    id: int
    bundle_id: str
    project_id: int
    data_source_id: Optional[int] = None
    analysis_run_id: str
    bundle_type: str
    schema_version: str
    status: str
    review_required: bool
    risk_level: Optional[str] = None
    recommended_next_action: Optional[str] = None
    manifest_uri: Optional[str] = None
    summary: Optional[dict] = None
    revision: int
    created_at: datetime
    updated_at: datetime
    conversation_id: Optional[str] = None
    source_message_id: Optional[str] = None


class ArtifactBundleDetailResponse(ArtifactBundleSummaryResponse):
    """产物包详情响应"""
    items: List[ArtifactItemResponse] = Field(default_factory=list)


class LogicalTableCandidateBase(BaseSchema):
    """候选逻辑表基础"""
    sheet_name: Optional[str] = None
    block_id: Optional[str] = None
    display_name: Optional[str] = None
    header_config: dict
    data_region: dict
    column_candidates: list
    key_candidates: Optional[dict] = None
    diagnosis_summary: Optional[dict] = None
    confidence: Optional[float] = None
    review_required: bool = False
    status: str
    rank_order: int = 0


class LogicalTableCandidateResponse(LogicalTableCandidateBase):
    """候选逻辑表响应"""
    id: int
    candidate_id: str
    project_id: int
    data_source_id: int
    bundle_id: int
    analysis_run_id: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class LogicalCandidateConfirmEdits(BaseModel):
    """候选逻辑表确认编辑项"""
    header_row_index: Optional[int] = None
    header_row_span: Optional[int] = None
    data_start_row: Optional[int] = None
    data_end_row: Optional[int] = None
    included_columns: List[str] = Field(default_factory=list)
    renamed_columns: Dict[str, str] = Field(default_factory=dict)
    primary_key_strategy: str = "none_confirmed"
    primary_key_fields: List[str] = Field(default_factory=list)
    surrogate_key_enabled: bool = False


class LogicalCandidateConfirmRequest(BaseModel):
    """确认候选逻辑表请求"""
    bundle_id: str
    decision: str = "confirm"
    edits: LogicalCandidateConfirmEdits


class LogicalCandidateRejectRequest(BaseModel):
    """退回候选逻辑表请求"""
    bundle_id: str
    reason: str = Field(..., min_length=1, max_length=500)


class ConfirmedLogicalTableBase(BaseSchema):
    """确认逻辑表基础"""
    name: str
    display_name: Optional[str] = None
    source_object_ref: dict
    columns: list
    field_mappings: Optional[dict] = None
    primary_key_strategy: str
    primary_key_fields: Optional[list] = None
    surrogate_key_enabled: bool = False
    incremental_hint: Optional[dict] = None
    profiling_summary: Optional[dict] = None
    semantic_summary: Optional[dict] = None
    review_status: str
    status: str


class ConfirmedLogicalTableResponse(ConfirmedLogicalTableBase):
    """确认逻辑表响应"""
    id: int
    confirmed_table_id: str
    project_id: int
    data_source_id: int
    bundle_id: Optional[int] = None
    candidate_id: Optional[int] = None
    confirmed_by: Optional[int] = None
    confirmed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class HumanReviewTaskBase(BaseSchema):
    """人工确认任务基础"""
    review_type: str
    target_type: str
    target_id: Optional[int] = None
    risk_level: str = "medium"
    blocking: bool = True
    questions: list
    context_snapshot: Optional[dict] = None
    status: str
    assignee_id: Optional[int] = None
    result_payload: Optional[dict] = None


class HumanReviewTaskResponse(HumanReviewTaskBase):
    """人工确认任务响应"""
    id: int
    review_task_id: str
    project_id: int
    data_source_id: int
    bundle_id: Optional[int] = None
    created_by: Optional[int] = None
    created_at: datetime
    updated_at: datetime
    resolved_at: Optional[datetime] = None


class ReviewTaskAssignRequest(BaseModel):
    """人工确认任务分配请求"""
    assignee_id: int


class ReviewTaskResolveRequest(BaseModel):
    """人工确认任务处理请求"""
    resolution: str
    result_payload: Dict[str, Any] = Field(default_factory=dict)


class ReviewWorkspaceResponse(BaseModel):
    """文件确认工作台聚合响应"""
    datasource: dict
    bundle: ArtifactBundleSummaryResponse
    logical_candidates: List[LogicalTableCandidateResponse] = Field(default_factory=list)
    confirmed_logical_tables: List[ConfirmedLogicalTableResponse] = Field(default_factory=list)
    review_tasks: List[HumanReviewTaskResponse] = Field(default_factory=list)
    profiling_report_summary: Optional[dict] = None
    semantic_hints_summary: Optional[dict] = None
    execution_hints_summary: Optional[dict] = None
    sample_preview: Optional[dict] = None


# ============ 本体建模 Schema ============

class OntologyGenerateRequest(BaseModel):
    """生成本体请求"""
    datasource_ids: List[int] = Field(..., description="数据源 ID 列表")
    config: Optional[dict] = Field(default_factory=dict)


class OntologyBase(BaseSchema):
    """本体基础"""
    model_config = {"protected_namespaces": ()}

    namespace: str
    model_json: "OntologyModelPayload"


def _reject_retired_nested_mapping_fields(data: Any, *field_names: str) -> Any:
    """拒绝已退出协议、且过去会被静默丢弃的嵌套映射字段。"""
    if isinstance(data, dict):
        present = [field_name for field_name in field_names if field_name in data]
        if present:
            raise ValueError(
                f"{', '.join(present)} 已退出本体模型协议；字段映射必须通过 ontology_field_mappings 接口保存"
            )
    return data


class OntologyAttributePayload(BaseModel):
    """本体属性输出负载"""
    model_config = {"extra": "allow"}
    name: str
    alias: Optional[str] = None
    type: str = "string"
    description: Optional[str] = None
    nullable: bool = True
    is_primary_key: bool = False
    is_foreign_key: bool = False
    source_table: Optional[str] = None
    source_field: Optional[str] = None
    lineage: Optional[dict] = None
    constraint_spec: dict = Field(default_factory=dict)
    generation_spec: dict = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def reject_retired_mapping_fields(cls, data: Any) -> Any:
        return _reject_retired_nested_mapping_fields(data, "mapped_from", "mappedFrom")


class OntologyClassPayload(BaseModel):
    """本体对象输出负载"""
    model_config = {"extra": "allow"}
    id: Optional[str] = None
    class_name: str
    class_alias: Optional[str] = None
    domain: Optional[str] = None
    semantic_layer: Optional[str] = None
    description: Optional[str] = None
    source_table: Optional[str] = None
    source_tables: List[str] = Field(default_factory=list)
    source_fields: List[str] = Field(default_factory=list)
    source_doc: Optional[str] = None
    lineage: Optional[dict] = None
    attributes: List[OntologyAttributePayload] = Field(default_factory=list)

    @model_validator(mode='before')
    @classmethod
    def normalize_fields(cls, data: Any) -> Any:
        """自动规范化 AI 可能用的字段名：name→class_name 等"""
        _reject_retired_nested_mapping_fields(data, "field_mappings", "fieldMappings")
        if isinstance(data, dict):
            if 'name' in data and 'class_name' not in data:
                data['class_name'] = data.pop('name')
            if 'alias' in data and 'class_alias' not in data:
                data['class_alias'] = data.pop('alias')
            if 'nickname' in data and 'class_alias' not in data:
                data['class_alias'] = data.pop('nickname')
        return data
    ai_confidence: Optional[float] = None


class OntologyRelationshipPayload(BaseModel):
    """本体关系输出负载"""
    model_config = {"extra": "allow"}
    id: Optional[str] = None

    @model_validator(mode='before')
    @classmethod
    def normalize_fields(cls, data: Any) -> Any:
        """自动规范化 AI 可能用的字段名"""
        _reject_retired_nested_mapping_fields(data, "field_mappings", "fieldMappings")
        if isinstance(data, dict):
            if 'source' in data and 'from_class' not in data:
                data['from_class'] = data.pop('source')
            if 'target' in data and 'to_class' not in data:
                data['to_class'] = data.pop('target')
            if 'name' in data and 'edge_name' not in data:
                data['edge_name'] = data.pop('name')
            if 'relation_name' in data and 'edge_name' not in data:
                data['edge_name'] = data['relation_name']
            if 'relation_alias' in data and 'edge_alias' not in data:
                data['edge_alias'] = data['relation_alias']
            if 'showName' in data and 'edge_alias' not in data:
                data['edge_alias'] = data['showName']
        return data

    edge_name: str
    edge_alias: Optional[str] = None
    from_class: str
    to_class: str
    description: Optional[str] = None
    relation_type: Optional[str] = None
    source_table: Optional[str] = None
    source_fields: List[str] = Field(default_factory=list)
    lineage: Optional[dict] = None
    ai_confidence: Optional[float] = None


class OntologyDomainPayload(BaseModel):
    """本体域输出负载"""
    model_config = {"extra": "allow"}
    id: Optional[Union[int, str]] = None
    name: str
    color: Optional[str] = "#6366f1"


class OntologyModelPayload(BaseModel):
    """本体模型正式输出负载"""
    model_config = {"extra": "allow"}
    classes: List[OntologyClassPayload] = Field(default_factory=list)
    relationships: List[OntologyRelationshipPayload] = Field(default_factory=list)
    domains: List[OntologyDomainPayload] = Field(default_factory=list)
    constraints: List[dict] = Field(default_factory=list)
    notes: List[dict] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def reject_retired_mapping_fields(cls, data: Any) -> Any:
        return _reject_retired_nested_mapping_fields(
            data,
            "mapping_definitions",
            "mappingDefinitions",
            "field_mappings",
            "fieldMappings",
        )


class OntologyCreate(OntologyBase):
    """创建本体"""
    project_id: int


class OntologyUpdate(BaseModel):
    """更新本体"""
    model_config = ConfigDict(protected_namespaces=())
    namespace: Optional[str] = None
    model_json: Optional["OntologyModelPayload"] = None


class OntologyResponse(OntologyBase):
    """本体响应"""
    id: int
    project_id: int
    version: str
    status: str
    confidence: Optional[int] = None
    created_at: datetime
    updated_at: datetime


class OntologyAssessRequest(BaseModel):
    """清单评估请求"""
    datasource_ids: List[int] = Field(..., description="数据源 ID 列表")


class OntologyAssessResponse(BaseModel):
    """清单评估响应"""
    score: int = Field(..., ge=0, le=100)
    checklist: List[dict]
    issues: List[dict]


class ModelingTaskResponse(BaseModel):
    """本体建模任务响应"""
    task_id: str
    status: str
    progress: int = Field(default=0, ge=0, le=100)
    current_step: Optional[str] = None
    result: Optional[dict] = None
    context_assembly: Optional[dict] = None
    error: Optional[str] = None
    error_message: Optional[str] = None
    created_at: datetime
    completed_at: Optional[datetime] = None


# ============ 数据同步 Schema ============


class SyncTaskResponse(BaseModel):
    """同步任务响应"""
    id: int
    project_id: int
    name: Optional[str] = None
    trigger_type: Optional[str] = None
    trigger_source: Optional[str] = None
    sync_scope: Optional[str] = None
    sync_mode: Optional[str] = None
    execution_engine: str
    datasource_ids: List[int] = Field(default_factory=list)
    execution_job_id: Optional[str] = None
    execution_job_status: Optional[str] = None
    execution_metadata: Dict[str, Any] = Field(default_factory=dict)
    runtime_summary: Dict[str, Any] = Field(default_factory=dict)
    status: str
    current_step: int
    progress: int
    total_records: Optional[int] = None
    pushed_records: int
    failed_records: int
    duration: float = 0.0
    error_message: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime


class ReleaseBatchCreate(BaseModel):
    """创建发布批次"""
    name: str = Field(..., min_length=1, max_length=200)
    trigger_type: str = Field(default="manual")
    source_type: str = Field(default="full_publish")
    scope_type: str = Field(default="full")
    scope_config: Dict[str, Any] = Field(default_factory=dict)
    namespace_id: Optional[int] = None
    target_ids: List[int] = Field(default_factory=list)


class ReleaseBatchRunRequest(BaseModel):
    """启动发布批次请求"""
    project_id: int


class ReleaseBatchRetryRequest(BaseModel):
    """重试发布批次请求"""
    project_id: int
    retry_mode: str = Field(default="failed_only")
    task_ids: List[int] = Field(default_factory=list)


class ReleaseBatchCancelRequest(BaseModel):
    """取消发布批次请求"""
    project_id: int
    reason: Optional[str] = None


class ReleaseTaskSummary(BaseSchema):
    """发布任务摘要"""
    id: int
    batch_id: int
    target_id: int
    task_code: str
    task_type: str
    target_name: Optional[str] = None
    target_type: Optional[str] = None
    scope_config: Dict[str, Any] = Field(default_factory=dict)
    trigger_context: Dict[str, Any] = Field(default_factory=dict)
    status: str
    step_index: int
    step_total: int
    progress_percent: int
    total_units: int
    processed_units: int
    failed_units: int
    eta_seconds: Optional[int] = None
    runtime_summary: Dict[str, Any] = Field(default_factory=dict)
    result_status: Optional[str] = None
    result_type: Optional[str] = None
    result_error_count: int = 0
    result_artifact_uri: Optional[str] = None
    error_message: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class ReleaseArtifactRefResponse(BaseSchema):
    """发布产物引用响应"""
    id: int
    batch_id: int
    artifact_type: str
    artifact_key: str
    artifact_version: str
    artifact_uri: str
    checksum: Optional[str] = None
    artifact_metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ReleaseResultResponse(BaseSchema):
    """发布结果响应"""
    id: int
    batch_id: int
    task_id: int
    target_id: int
    success: bool
    status: Optional[str] = None
    result_type: Optional[str] = None
    summary: Dict[str, Any] = Field(default_factory=dict)
    warning_summary: Dict[str, Any] = Field(default_factory=dict)
    error_summary: Dict[str, Any] = Field(default_factory=dict)
    verification_summary: Dict[str, Any] = Field(default_factory=dict)
    result_uri: Optional[str] = None
    artifact_uri: Optional[str] = None
    formal_outputs: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ReleaseLogResponse(BaseSchema):
    """发布日志响应"""
    id: int
    batch_id: int
    task_id: Optional[int] = None
    target_id: Optional[int] = None
    stage_key: Optional[str] = None
    level: str
    message: str
    payload: Optional[Dict[str, Any]] = None
    created_at: datetime


class ClassSyncProgressResponse(BaseSchema):
    """类级同步进度响应"""
    id: int
    release_batch_id: int
    release_task_id: Optional[int] = None
    class_name: str
    class_label: Optional[str] = None
    class_type: str  # "object" | "relation"
    source_table: Optional[str] = None
    total_rows: int = 0
    processed_rows: int = 0
    failed_rows: int = 0
    total_chunks: int = 1
    completed_chunks: int = 0
    current_chunk: Optional[int] = None
    status: str  # queued|running|completed|failed|paused
    error_message: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    eta_seconds: Optional[int] = None
    mapping_rule_count: int = 0
    throughput_rows_per_sec: Optional[int] = None
    affected_by_ddl: bool = False
    created_at: datetime
    updated_at: datetime


class BatchProgressResponse(BaseModel):
    """批次进度总览响应"""
    batch_id: int
    batch_status: str
    overall_progress_percent: int
    total_objects: int = 0
    completed_objects: int = 0
    running_objects: int = 0
    failed_objects: int = 0
    pending_objects: int = 0
    total_relations: int = 0
    completed_relations: int = 0
    running_relations: int = 0
    failed_relations: int = 0
    pending_relations: int = 0
    total_rows: int = 0
    processed_rows: int = 0
    eta_seconds: Optional[int] = None
    class_progresses: List[ClassSyncProgressResponse] = Field(default_factory=list)


class ReleaseTaskDetail(ReleaseTaskSummary):
    """发布任务详情"""
    target_name: Optional[str] = None
    target_type: Optional[str] = None
    result: Optional[ReleaseResultResponse] = None
    recent_logs: List[ReleaseLogResponse] = Field(default_factory=list)


class ReleaseBatchSummary(BaseSchema):
    """发布批次摘要"""
    id: int
    project_id: int
    batch_code: str
    name: str
    trigger_type: str
    source_type: str
    scope_type: str
    scope_config: Dict[str, Any] = Field(default_factory=dict)
    trigger_context: Dict[str, Any] = Field(default_factory=dict)
    status: str
    current_stage_key: Optional[str] = None
    current_stage_label: Optional[str] = None
    stage_index: int
    stage_total: int
    progress_percent: int
    eta_seconds: Optional[int] = None
    target_summary: List[Dict[str, Any]] = Field(default_factory=list)
    statistics: Dict[str, Any] = Field(default_factory=dict)
    impact_summary: Dict[str, Any] = Field(default_factory=dict)
    namespace_id: Optional[int] = None
    namespace_name: Optional[str] = None
    error_message: Optional[str] = None
    created_by: Optional[int] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class ReleaseBatchDetail(ReleaseBatchSummary):
    """发布批次详情"""
    batch_kind: Optional[str] = None
    effective_stage_steps: List[Dict[str, Any]] = Field(default_factory=list)
    summary_cards: Optional[Dict[str, Any]] = None
    tasks: List[ReleaseTaskSummary] = Field(default_factory=list)
    artifacts: List[ReleaseArtifactRefResponse] = Field(default_factory=list)
    results: List[ReleaseResultResponse] = Field(default_factory=list)
    recent_logs: List[ReleaseLogResponse] = Field(default_factory=list)
    target_status_cards: List[Dict[str, Any]] = Field(default_factory=list)
    metrics_summary: Dict[str, Any] = Field(default_factory=dict)
    object_write_rows: List[Dict[str, Any]] = Field(default_factory=list)
    class_progresses: List[ClassSyncProgressResponse] = Field(default_factory=list)
    relation_write_rows: List[Dict[str, Any]] = Field(default_factory=list)
    object_write_total: int = 0
    relation_write_total: int = 0
    type_view: Dict[str, Any] = Field(default_factory=dict)
    structure_summary: Dict[str, Any] = Field(default_factory=dict)
    formal_outputs: Dict[str, Any] = Field(default_factory=dict)


class ReleaseBatchRunResponse(BaseModel):
    """启动发布批次响应"""
    batch_id: int
    status: str
    current_stage_key: Optional[str] = None
    message: str


class ApplicationOverviewDTO(BaseModel):
    """数据同步概览聚合响应"""
    latest_batches: List[ReleaseBatchSummary] = Field(default_factory=list)
    republish_pending_count: int = 0
    latest_success_at: Optional[datetime] = None
    latest_failure_batch: Optional[ReleaseBatchSummary] = None


# ============ 通知 Schema ============

class NotificationResponse(BaseModel):
    """通知响应"""
    id: int
    user_id: int
    type: str
    title: str
    message: Optional[str] = None
    related_type: Optional[str] = None
    related_id: Optional[int] = None
    is_read: bool
    created_at: datetime


class NotificationUnreadCount(BaseModel):
    """未读通知数"""
    count: int


class NotificationInboxItemDTO(BaseModel):
    """通知中心聚合项。"""
    notification_id: str
    notification_type: str
    title: str
    message_summary: Optional[str] = None
    source_module: str
    project_id: Optional[int] = None
    project_name: Optional[str] = None
    is_read: bool
    related_resource_type: Optional[str] = None
    related_resource_id: Optional[str] = None
    jump_target: Optional[Dict[str, Any]] = None
    context_data: Optional[Dict[str, Any]] = None
    created_at: datetime


# ============ WebSocket Schema ============

class KnowledgeSearchRequest(BaseModel):
    """知识检索请求。

    除问题本身外，可选项用来让**召回可判定**：`keywords` 补字面线索、`min_score` /
    `relative_floor` 立相关性门限、`required_knowledge_types` 声明本次需要的类型
    （声明后只有每类都有命中才算依据充分）。
    """
    query: str
    search_type: str = Field(default="semantic", description="semantic, keyword")
    limit: int = Field(default=10, ge=1, le=100)
    keywords: Optional[List[str]] = None
    min_score: Optional[float] = Field(
        default=None,
        ge=0.0,
        description="相关性绝对下限。不传时默认丢弃 signal=none 的零信号命中；显式传 0 表示全量浏览。",
    )
    relative_floor: float = Field(default=0.0, ge=0.0, le=1.0)
    required_knowledge_types: Optional[List[str]] = None
    evidence_scope: Optional[Dict[str, Any]] = Field(
        default=None,
        description="证据域限定：source_ids / file_ids / document_ids / chunk_keys / chunk_indexes / chapter_titles",
    )
    expand_vocabulary: bool = Field(default=True, description="用项目本体与术语别名扩词")


class TaskUpdateMessage(BaseModel):
    """任务更新消息"""
    task_type: str  # mapping, sync
    task_id: int
    status: str
    progress: Optional[int] = None
    current_step: Optional[int] = None
    message: Optional[str] = None


# ============ 代码生成 Schema (软硬流程: 固化节点) ============

class ClassDefRequest(BaseModel):
    """类定义请求"""
    class_name: str = Field(..., description="类名 (PascalCase)")
    namespace: str = Field(..., description="命名空间")
    properties: List[dict] = Field(default_factory=list, description="属性列表")
    primary_key: Optional[str] = Field(None, description="主键属性名")
    comment: str = Field("", description="类描述")


class RelationDefRequest(BaseModel):
    """关系定义请求"""
    name: str = Field(..., description="关系名称 (camelCase)")
    from_class: str = Field(..., description="源类名")
    to_class: str = Field(..., description="目标类名")
    namespace: str = Field(..., description="命名空间")
    description: str = Field("", description="关系描述")
    cardinality: str = Field("1:N", description="基数: 1:1, 1:N, N:1, N:N")


class SqlGenerationRequest(BaseModel):
    """SQL/MQL 生成请求 - 固化节点，纯代码生成

    核心原则:
    - SQL 必须由脚本生成，禁止 LLM 直接生成 SQL
    - LLM 只负责语义理解和参数提取
    - 格式完全由代码保证
    """
    namespace: str = Field(..., description="命名空间 (小写字母开头)")
    operation_type: str = Field(..., description="操作类型: namespace, class, relation, objects, relations, batch")
    class_def: Optional[ClassDefRequest] = Field(None, description="类定义 (用于 class/relation 操作)")
    relation_def: Optional[RelationDefRequest] = Field(None, description="关系定义")
    objects: Optional[List[dict]] = Field(None, description="对象数据列表")
    ontology: Optional[dict] = Field(None, description="完整本体模型 (用于 batch 操作)")
    validate_format: bool = Field(True, description="是否验证格式")


class SqlGenerationResponse(BaseModel):
    """SQL/MQL 生成响应"""
    operation: str
    generated_sql: dict
    metadata: dict
    errors: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    generated_by: str = "code_generator"


class JsonRuleGenerationRequest(BaseModel):
    """JSONRule 生成请求 - 固化节点，纯代码生成

    核心原则:
    - JSONRule 必须由脚本生成，禁止 LLM 直接生成
    - LLM 只负责语义理解和参数提取
    - 格式完全由代码保证
    """
    namespace: str = Field(..., description="命名空间")
    generation_mode: str = Field("batch", description="生成模式: validation, quality, transformation, batch")
    rules: Optional[List[dict]] = Field(None, description="规则定义列表 (用于 batch 模式)")
    rule_id: Optional[str] = Field(None, description="规则 ID (用于单条生成)")
    name: Optional[str] = Field(None, description="规则名称")
    field: Optional[str] = Field(None, description="字段名")
    rule_type: Optional[str] = Field(None, description="验证类型: not_null, unique, pattern, range, reference")
    params: Optional[dict] = Field(None, description="规则参数")


class JsonRuleGenerationResponse(BaseModel):
    """JSONRule 生成响应"""
    rules: List[dict] = Field(default_factory=list)
    exported: Optional[str] = Field(None, description="导出的 JSON 字符串")
    metadata: dict = Field(default_factory=dict)
    errors: List[str] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    generated_by: str = "code_generator"


class OntologyValidationRequest(BaseModel):
    """本体验证请求 - 12 条核心原则校验"""
    ontology: dict = Field(..., description="本体模型 JSON")


class OntologyValidationResponse(BaseModel):
    """本体验证响应"""
    is_valid: bool
    score: int = Field(..., ge=0, le=100)
    quality_level: str
    total_principles: int
    scored_principles: int
    passed_principles: int
    failed_principles: int
    errors_by_level: dict
    errors: List[dict] = Field(default_factory=list)
    principles: List[dict] = Field(default_factory=list)


# ============ 本体类 CRUD Schema ============

def _normalize_governance_spec(value: Any) -> Dict[str, Any]:
    """Normalize optional V2.0 governance metadata while preserving unknown extension keys."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("governance_spec must be an object")
    out = dict(value)
    for key in ("synonyms", "capability_tags"):
        if key not in out:
            continue
        raw = out[key]
        if raw is None:
            out[key] = []
        elif isinstance(raw, str):
            out[key] = [item.strip() for item in raw.replace("，", ",").replace("；", ",").replace(";", ",").replace("\n", ",").split(",") if item.strip()]
        elif isinstance(raw, (list, tuple)):
            if any(not isinstance(item, str) for item in raw):
                raise ValueError(f"governance_spec.{key} must be a list of strings")
            out[key] = [item.strip() for item in raw if item.strip()]
        else:
            raise ValueError(f"governance_spec.{key} must be a string or list of strings")
    for key in ("owner", "exposure_rule", "retirement_condition"):
        if key in out and out[key] is not None and not isinstance(out[key], str):
            raise ValueError(f"governance_spec.{key} must be a string")
    if "model_tier" in out and out["model_tier"] not in (None, "", "core", "extended"):
        raise ValueError("governance_spec.model_tier must be core or extended")
    if "core_locked" in out and out["core_locked"] is not None and not isinstance(out["core_locked"], bool):
        raise ValueError("governance_spec.core_locked must be a boolean")
    if "lifecycle" in out and out["lifecycle"] is not None and not isinstance(out["lifecycle"], dict):
        raise ValueError("governance_spec.lifecycle must be an object")
    return out


class OntologyClassBase(BaseSchema):
    """本体类基础"""
    governance_spec: Dict[str, Any] = Field(
        default_factory=dict,
        description="V2.0 治理元数据：synonyms/owner/model_tier/core_locked/capability_tags/lifecycle/design_decisions/exposure_views 等",
    )

    @field_validator("governance_spec", mode="before")
    @classmethod
    def normalize_governance_spec(cls, value: Any) -> Dict[str, Any]:
        return _normalize_governance_spec(value)

    entity_type: str = Field(default="business_entity", validation_alias=AliasChoices("entity_type", "type"), description=_ONTOLOGY_ENTITY_TYPE_DESCRIPTION)
    class_name: str = Field(..., min_length=1, max_length=100, description="类名 (PascalCase)")
    class_alias: str = Field(..., min_length=1, max_length=200, description="类显示别名")
    domain: Optional[str] = Field(None, max_length=100, description="所属域")
    semantic_layer: Optional[str] = Field(None, max_length=50, description="语义层级，如 L0 L1")
    description: Optional[str] = Field(None, description="类描述")
    source_table: Optional[str] = Field(default=None, description="主源表")
    source_tables: List[str] = Field(default_factory=list, description="对象级来源表集合")
    source_fields: List[str] = Field(default_factory=list, description="对象级来源字段集合")
    source_doc: Optional[str] = Field(default=None, description="来源文档")
    lineage: Optional[dict] = Field(default=None, description="对象级血缘信息")
    source_refs: List[Any] = Field(default_factory=list, description="对象级来源引用")
    identity_rule: Optional[dict] = Field(default=None, description="对象主键/标识策略")
    primary_key: Optional[dict] = Field(default=None, description="对象主键定义")
    primary_key_fields: List[str] = Field(default_factory=list, description="对象主键字段集合")
    # AI 溯源字段（可选）
    source_type: Optional[str] = Field(default="manual", description="创建来源: ai_generated / manual / imported")
    ai_decision_reason: Optional[str] = Field(default=None, description="AI 决策理由")
    ai_principles: Optional[List[str]] = Field(default=None, description="遵循的原则列表")
    source_document_id: Optional[int] = Field(default=None, description="来源文档 ID")
    source_document_snippet: Optional[str] = Field(default=None, description="来源文档片段")
    parent_class: Optional[str] = Field(default=None, max_length=100, description="父类 class_name，null 表示顶层对象")

    @model_validator(mode="before")
    @classmethod
    def reject_retired_mapping_fields(cls, data: Any) -> Any:
        return _reject_retired_nested_mapping_fields(data, "field_mappings", "fieldMappings")


class OntologyClassCreate(OntologyClassBase):
    """创建本体类"""
    ontology_id: int

    _validate_entity_type = field_validator("entity_type")(_validate_ontology_entity_type)


class OntologyClassUpdate(BaseModel):
    """更新本体类"""
    governance_spec: Optional[Dict[str, Any]] = None

    @field_validator("governance_spec", mode="before")
    @classmethod
    def normalize_governance_spec(cls, value: Any) -> Optional[Dict[str, Any]]:
        return None if value is None else _normalize_governance_spec(value)

    identity_decision: Optional[str] = None
    identity_decision_ref: Optional[str] = None
    entity_type: Optional[str] = Field(default=None, validation_alias=AliasChoices("entity_type", "type"), description=_ONTOLOGY_ENTITY_TYPE_DESCRIPTION)
    class_alias: Optional[str] = None
    domain: Optional[str] = None
    semantic_layer: Optional[str] = None
    description: Optional[str] = None
    source_table: Optional[str] = None
    source_tables: Optional[List[str]] = None
    source_fields: Optional[List[str]] = None
    source_refs: Optional[List[Any]] = None
    identity_rule: Optional[dict] = None
    source_doc: Optional[str] = None
    lineage: Optional[dict] = None
    # AI 溯源字段（可选）
    source_type: Optional[str] = None
    ai_decision_reason: Optional[str] = None
    ai_principles: Optional[List[str]] = None
    source_document_id: Optional[int] = None
    source_document_snippet: Optional[str] = None
    parent_class: Optional[str] = None
    sort_order: Optional[int] = Field(default=None, description="域内排序序号")

    _validate_entity_type = field_validator("entity_type")(_validate_ontology_entity_type)

    @model_validator(mode="before")
    @classmethod
    def reject_retired_mapping_fields(cls, data: Any) -> Any:
        return _reject_retired_nested_mapping_fields(data, "field_mappings", "fieldMappings")


class OntologyClassResponse(OntologyClassBase):
    source_change_feedback: Optional[Dict[str, Any]] = None
    """本体类响应"""
    id: int
    ontology_id: int
    attributes: List[dict] = Field(default_factory=list)
    ai_confidence: Optional[float] = None
    # AI 溯源字段
    source_type: Optional[str] = Field(default=None, description="创建来源: ai_generated / manual / imported")
    ai_decision_reason: Optional[str] = Field(default=None, description="AI 决策理由")
    ai_principles: Optional[List[str]] = Field(default=None, description="遵循的原则列表")
    source_document_id: Optional[int] = Field(default=None, description="来源文档 ID")
    source_document_snippet: Optional[str] = Field(default=None, description="来源文档片段")
    sort_order: Optional[int] = Field(default=None, description="域内排序序号")
    created_at: datetime
    updated_at: datetime


# ============ 本体关系 CRUD Schema ============

class OntologyRelationBase(BaseSchema):
    """本体关系基础"""
    governance_spec: Dict[str, Any] = Field(default_factory=dict, description="V2.0 治理元数据（同义词、负责人、设计决策等）")

    @field_validator("governance_spec", mode="before")
    @classmethod
    def normalize_governance_spec(cls, value: Any) -> Dict[str, Any]:
        return _normalize_governance_spec(value)

    edge_name: str = Field(..., min_length=1, max_length=100, description="关系英文名称")
    edge_alias: str = Field(..., min_length=1, max_length=200, description="关系中文语义名称")
    from_class: str = Field(..., description="源类名")
    to_class: str = Field(..., description="目标类名")
    cardinality: Optional[str] = Field(default=None, description="关系基数，如 one_to_many；空值表示尚未声明")
    direction: Optional[str] = Field(default="forward", description="关系方向，如 forward/reverse/bidirectional")
    relationship_definition: Dict[str, Any] = Field(default_factory=dict, description="对象级关系定义，可独立于来源与映射存在")
    relationship_mapping: Dict[str, Any] = Field(default_factory=dict, description="独立物理关系绑定；空对象表示未绑定")
    relationship_rule: Dict[str, Any] = Field(default_factory=dict, description="编译后的关系执行规则；兼容已有来源规则")
    description: Optional[str] = Field(None, description="关系描述")
    source_table: Optional[str] = Field(default=None, description="关系来源主表")
    source_fields: List[Any] = Field(default_factory=list, description="关系来源字段集合")
    source_field_refs: List[Any] = Field(default_factory=list, description="带数据源/表/字段身份的关系来源引用")
    lineage: Optional[dict] = Field(default=None, description="关系级血缘信息")
    evidence_refs: List[Any] = Field(default_factory=list, description="关系成立依据")
    materialization_mode: str = Field(
        default="semantic_only",
        description="关系物化模式：semantic_only 或 source_backed",
    )
    materialization_status: Optional[str] = Field(
        default=None,
        description="关系数据状态：not_required/pending/validated/blocked/stale",
    )
    semantic_strength: str = Field(default="medium", description="关系语义强度；weak 仅用于候选评估，正式写入会被拒绝")
    decision_reason: Optional[str] = Field(default=None, description="关系成立或暂不物化的理由")
    source_scope_hash: Optional[str] = Field(default=None, description="来源范围依据哈希")
    schema_fingerprint: Optional[str] = Field(default=None, description="来源 Schema 指纹")

    @model_validator(mode="before")
    @classmethod
    def reject_retired_mapping_fields(cls, data: Any) -> Any:
        return _reject_retired_nested_mapping_fields(data, "field_mappings", "fieldMappings")


class OntologyRelationCreate(OntologyRelationBase):
    """创建本体关系"""
    ontology_id: int


class OntologyRelationUpdate(BaseModel):
    """更新本体关系"""
    governance_spec: Optional[Dict[str, Any]] = None

    @field_validator("governance_spec", mode="before")
    @classmethod
    def normalize_governance_spec(cls, value: Any) -> Optional[Dict[str, Any]]:
        return None if value is None else _normalize_governance_spec(value)

    edge_name: Optional[str] = None
    edge_alias: Optional[str] = None
    from_class: Optional[str] = None
    to_class: Optional[str] = None
    cardinality: Optional[str] = None
    direction: Optional[str] = None
    relationship_definition: Optional[Dict[str, Any]] = None
    relationship_mapping: Optional[Dict[str, Any]] = None
    relationship_rule: Optional[Dict[str, Any]] = None
    description: Optional[str] = None
    source_table: Optional[str] = None
    source_fields: Optional[List[Any]] = None
    source_field_refs: Optional[List[Any]] = None
    lineage: Optional[dict] = None
    evidence_refs: Optional[List[Any]] = None
    materialization_mode: Optional[str] = None
    materialization_status: Optional[str] = None
    semantic_strength: Optional[str] = None
    decision_reason: Optional[str] = None
    source_scope_hash: Optional[str] = None
    schema_fingerprint: Optional[str] = None

    @model_validator(mode="before")
    @classmethod
    def reject_retired_mapping_fields(cls, data: Any) -> Any:
        return _reject_retired_nested_mapping_fields(data, "field_mappings", "fieldMappings")


class OntologyRelationResponse(OntologyRelationBase):
    """本体关系响应"""
    binding_feedback: Optional[Dict[str, Any]] = None
    cardinality_assessment: Optional[Dict[str, Any]] = None
    id: int
    ontology_id: int
    relationship_key: Optional[str] = None
    created_at: datetime
    updated_at: datetime


# ============ 本体属性 CRUD Schema ============

class OntologyAttributeBase(BaseSchema):
    """本体属性基础"""
    governance_spec: Dict[str, Any] = Field(default_factory=dict, description="V2.0 治理元数据（同义词、负责人、暴露规则、清退条件等）")

    @field_validator("governance_spec", mode="before")
    @classmethod
    def normalize_governance_spec(cls, value: Any) -> Dict[str, Any]:
        return _normalize_governance_spec(value)

    name: str = Field(..., min_length=1, max_length=100, description="属性名称")
    alias: str = Field(..., min_length=1, max_length=200, description="属性显示别名")
    type: str = Field(default="string", description="数据类型: string, int, float, boolean, date, datetime, json")
    description: Optional[str] = Field(None, description="属性描述")
    nullable: bool = Field(default=True)
    enabled: bool = Field(default=True, description="是否对外发布")
    is_primary_key: bool = Field(default=False)
    is_foreign_key: bool = Field(default=False)
    source_table: Optional[str] = Field(default=None, description="属性对应源表")
    source_field: Optional[str] = Field(default=None, description="属性对应源字段")
    lineage: Optional[dict] = Field(default=None, description="属性级血缘信息")
    constraint_spec: dict = Field(default_factory=dict, description="属性合法性约束")
    generation_spec: dict = Field(default_factory=dict, description="样例数据生成策略")

    @model_validator(mode="before")
    @classmethod
    def reject_retired_mapping_fields(cls, data: Any) -> Any:
        if isinstance(data, dict) and "value_domain" in data:
            raise ValueError("value_domain 不受支持，请使用 constraint_spec.enum 或 constraint_spec.enum_dictionary")
        return _reject_retired_nested_mapping_fields(data, "mapped_from", "mappedFrom")


class OntologyAttributeCreate(OntologyAttributeBase):
    """创建本体属性"""
    class_id: int


class OntologyAttributeUpdate(BaseModel):
    """更新本体属性"""
    governance_spec: Optional[Dict[str, Any]] = None

    @field_validator("governance_spec", mode="before")
    @classmethod
    def normalize_governance_spec(cls, value: Any) -> Optional[Dict[str, Any]]:
        return None if value is None else _normalize_governance_spec(value)

    alias: Optional[str] = None
    type: Optional[str] = None
    description: Optional[str] = None
    nullable: Optional[bool] = None
    enabled: Optional[bool] = None
    source_table: Optional[str] = None
    source_field: Optional[str] = None
    lineage: Optional[dict] = None
    constraint_spec: Optional[dict] = None
    generation_spec: Optional[dict] = None
    # 只用于**显式报错**：属性删除必须走 DELETE /classes/{class}/attributes/{attr}。
    # 历史上前端曾用 PUT + `deleted: true` 表达删除，而 PUT 契约里没有这个字段、
    # Pydantic 默认忽略未知字段，于是"删除"变成原样更新一次（属性还在、却提示已删除）。
    # 这里把字段显式声明出来，由接口层返回明确的 400，避免同类静默假成功再次发生。
    deleted: Optional[bool] = None

    @model_validator(mode="before")
    @classmethod
    def reject_retired_mapping_fields(cls, data: Any) -> Any:
        if isinstance(data, dict) and "value_domain" in data:
            raise ValueError("value_domain 不受支持，请使用 constraint_spec.enum 或 constraint_spec.enum_dictionary")
        return _reject_retired_nested_mapping_fields(data, "mapped_from", "mappedFrom")


class OntologyAttributeResponse(OntologyAttributeBase):
    """本体属性响应"""
    id: int
    class_id: int
    created_at: datetime
    updated_at: datetime
    # 属性变更影响：告诉前端本次修改使多少条映射规则失效、自动生成/更新了多少条字段映射
    invalidated_rule_versions: int = 0
    auto_mapping_count: int = 0


# ============ 本体对象 Action / Function Schema ============

class OntologyActionBase(BaseSchema):
    """有副作用、可授权的本体业务操作声明。"""
    action_key: str = Field(..., min_length=1, max_length=200, description="稳定技术标识")
    name_zh: str = Field(..., min_length=1, max_length=200, description="中文名称")
    name_en: Optional[str] = Field(default=None, max_length=200, description="英文名称")
    description: Optional[str] = None
    input_schema: Dict[str, Any] = Field(default_factory=dict)
    preconditions: Dict[str, Any] = Field(default_factory=dict)
    effects: List[Any] = Field(default_factory=list)
    permission_policy: Dict[str, Any] = Field(default_factory=dict)
    execution_binding: Dict[str, Any] = Field(default_factory=dict)
    status: str = Field(default="draft", max_length=50)
    risk_level: str = Field(default="medium", max_length=20)
    requires_confirmation: bool = True
    capability_anchor: Dict[str, Any] = Field(default_factory=dict, description="能力需求、语义、实现与验证锚点")
    capability_evidence: List[Dict[str, Any]] = Field(default_factory=list, description="支撑能力的业务规则、字段、样本或 API 依据")
    runtime_feedback: Dict[str, Any] = Field(default_factory=dict, description="能力调用后的运行反馈摘要")
    sort_order: int = 0


class OntologyActionCreate(OntologyActionBase):
    pass


class OntologyActionUpdate(BaseModel):
    action_key: Optional[str] = Field(default=None, min_length=1, max_length=200)
    name_zh: Optional[str] = Field(default=None, min_length=1, max_length=200)
    name_en: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = None
    input_schema: Optional[Dict[str, Any]] = None
    preconditions: Optional[Dict[str, Any]] = None
    effects: Optional[List[Any]] = None
    permission_policy: Optional[Dict[str, Any]] = None
    execution_binding: Optional[Dict[str, Any]] = None
    status: Optional[str] = Field(default=None, max_length=50)
    risk_level: Optional[str] = Field(default=None, max_length=20)
    requires_confirmation: Optional[bool] = None
    capability_anchor: Optional[Dict[str, Any]] = None
    capability_evidence: Optional[List[Dict[str, Any]]] = None
    runtime_feedback: Optional[Dict[str, Any]] = None
    sort_order: Optional[int] = None


class OntologyActionResponse(OntologyActionBase):
    id: int
    ontology_id: int
    project_id: int
    entity_id: int
    name_en: str
    created_at: datetime
    updated_at: datetime


class OntologyFunctionBase(BaseSchema):
    """查询、计算和派生型本体能力声明。"""
    function_key: str = Field(..., min_length=1, max_length=200, description="稳定技术标识")
    name_zh: str = Field(..., min_length=1, max_length=200, description="中文名称")
    name_en: Optional[str] = Field(default=None, max_length=200, description="英文名称")
    description: Optional[str] = None
    input_schema: Dict[str, Any] = Field(default_factory=dict)
    output_schema: Dict[str, Any] = Field(default_factory=dict)
    expression: Optional[str] = None
    purity: str = Field(default="pure", max_length=30)
    data_scope: Dict[str, Any] = Field(default_factory=dict)
    permission_policy: Dict[str, Any] = Field(default_factory=dict)
    execution_binding: Dict[str, Any] = Field(default_factory=dict)
    execution_mode: str = Field(default="sandbox_code", max_length=32)
    capability_anchor: Dict[str, Any] = Field(default_factory=dict, description="能力需求、语义、实现与验证锚点")
    capability_evidence: List[Dict[str, Any]] = Field(default_factory=list, description="支撑能力的业务规则、字段、样本或 API 依据")
    runtime_feedback: Dict[str, Any] = Field(default_factory=dict, description="能力调用后的运行反馈摘要")
    status: str = Field(default="draft", max_length=50)
    sort_order: int = 0


class OntologyFunctionCreate(OntologyFunctionBase):
    pass


class OntologyFunctionUpdate(BaseModel):
    function_key: Optional[str] = Field(default=None, min_length=1, max_length=200)
    name_zh: Optional[str] = Field(default=None, min_length=1, max_length=200)
    name_en: Optional[str] = Field(default=None, max_length=200)
    description: Optional[str] = None
    input_schema: Optional[Dict[str, Any]] = None
    output_schema: Optional[Dict[str, Any]] = None
    expression: Optional[str] = None
    purity: Optional[str] = Field(default=None, max_length=30)
    data_scope: Optional[Dict[str, Any]] = None
    permission_policy: Optional[Dict[str, Any]] = None
    execution_binding: Optional[Dict[str, Any]] = None
    execution_mode: Optional[str] = Field(default=None, max_length=32)
    capability_anchor: Optional[Dict[str, Any]] = None
    capability_evidence: Optional[List[Dict[str, Any]]] = None
    runtime_feedback: Optional[Dict[str, Any]] = None
    status: Optional[str] = Field(default=None, max_length=50)
    sort_order: Optional[int] = None


class OntologyFunctionResponse(OntologyFunctionBase):
    id: int
    ontology_id: int
    project_id: int
    entity_id: int
    name_en: str
    created_at: datetime
    updated_at: datetime


# ============ 本体域 Schema ============

class OntologyDomainCreate(BaseModel):
    """创建本体域"""
    ontology_id: Optional[int] = None  # 从路径参数获取，body 中可选
    name: str = Field(..., min_length=1, max_length=100)
    domain_key: Optional[str] = Field(default=None, min_length=1, max_length=100)
    parent_domain_id: Optional[int] = Field(default=None)
    color: Optional[str] = Field(default="#6366f1")
    description: Optional[str] = Field(default=None)
    parent_domain_id: Optional[int | str] = Field(default=None)


class OntologyDomainUpdate(BaseModel):
    """更新本体域"""
    name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    parent_domain_id: Optional[int] = Field(default=None)
    color: Optional[str] = Field(default=None)
    description: Optional[str] = Field(default=None)
    parent_domain_id: Optional[int | str] = Field(default=None)


class OntologyDomainResponse(BaseSchema):
    """本体域响应"""
    id: int | str  # 支持整数 ID 或字符串 ID（如 domain_1747...）
    ontology_id: int
    domain_key: str
    name: str
    parent_domain_id: Optional[int] = None
    color: str
    description: Optional[str] = None
    parent_domain_id: Optional[int] = None
    parent_domain_key: Optional[str] = None
    created_at: datetime


# ── 字段映射 Schema ──

class FieldMappingSource(BaseModel):
    """映射源：源表字段"""
    datasource_id: int
    datasource_name: Optional[str] = None
    table_name: str
    field_name: str
    field_type: Optional[str] = None


class FieldMappingTarget(BaseModel):
    """映射目标：本体属性"""
    class_name: str
    attribute_name: str


class FieldMappingCreate(BaseModel):
    """创建字段映射"""
    source: FieldMappingSource
    target: FieldMappingTarget
    mapping_type: Optional[str] = "direct"  # direct, transform, composite


class FieldMappingUpdate(BaseModel):
    """更新字段映射"""
    target: Optional[FieldMappingTarget] = None
    mapping_type: Optional[str] = None


class FieldMappingResponse(BaseSchema):
    """字段映射响应"""
    id: str
    source: FieldMappingSource
    target: FieldMappingTarget
    mapping_type: str
    confidence: float = 1.0
    is_manual: bool = True
    created_by: Optional[str] = None
    created_at: Optional[datetime] = None


class FieldMappingSuggestRequest(BaseModel):
    """AI 建议映射请求"""
    datasource_ids: Optional[List[int]] = None  # 可选：只分析指定数据源


class FieldMappingSuggestResponse(BaseSchema):
    """AI 建议映射响应"""
    suggestions: List[FieldMappingResponse] = []


class TableBindRequest(BaseModel):
    """源表绑定请求"""
    datasource_id: int
    table_name: str
    class_name: str


class TableUnbindRequest(BaseModel):
    """源表解绑请求"""
    datasource_id: int
    table_name: str


# Forward reference resolution
LoginResponse.model_rebuild()
OntologyBase.model_rebuild()
OntologyUpdate.model_rebuild()
OntologyResponse.model_rebuild()


# ============ Schema 变更 Schema ============

class SchemaChangeBase(BaseSchema):
    """Schema 变更基础"""
    source_name: Optional[str] = None
    change_type: str
    table_name: Optional[str] = None
    column_name: Optional[str] = None
    description: Optional[str] = None
    risk_level: str = "low"


class SchemaChangeCreate(SchemaChangeBase):
    """创建 Schema 变更"""
    project_id: int
    data_source_id: Optional[int] = None


class SchemaChangeResponse(SchemaChangeBase):
    """Schema 变更响应"""
    id: int
    project_id: int
    data_source_id: Optional[int] = None
    status: str
    event_id: Optional[str] = None
    idempotency_key: Optional[str] = None
    old_value: Any = None
    new_value: Any = None
    snapshot_before_id: Optional[int] = None
    snapshot_after_id: Optional[int] = None
    fingerprint_before: Optional[str] = None
    fingerprint_after: Optional[str] = None
    compatibility_class: Optional[str] = None
    impact_status: Optional[str] = None
    impact_payload: Dict[str, Any] = Field(default_factory=dict)
    policy_revision: Optional[str] = None
    policy_decision: Optional[str] = None
    approval_payload: Dict[str, Any] = Field(default_factory=dict)
    applied_at: Optional[datetime] = None
    failed_at: Optional[datetime] = None
    failure_payload: Dict[str, Any] = Field(default_factory=dict)
    batch_id: Optional[str] = None
    ai_suggestion: Optional[str] = None
    detected_at: datetime
    processed_at: Optional[datetime] = None
    created_at: datetime

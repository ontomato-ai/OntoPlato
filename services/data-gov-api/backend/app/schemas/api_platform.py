"""API 数据访问引擎 - Pydantic Schema 定义"""
from datetime import datetime
from typing import Optional, List, Any, Dict
from pydantic import BaseModel, Field, ConfigDict


# ============ 通用 ============

class BaseSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PaginationMeta(BaseModel):
    next_cursor: Optional[str] = None
    has_more: bool = False
    total: Optional[int] = None


class QueryMeta(BaseModel):
    columns: List[str]
    types: Optional[List[str]] = None
    row_count: int
    execution_ms: int


# ============ 认证 & 客户管理 ============

class APIClientCreate(BaseSchema):
    tenant_name: str = Field(..., min_length=1, max_length=200)
    project_id: Optional[int] = Field(default=None, gt=0)
    contact_email: Optional[str] = None
    contact_phone: Optional[str] = None
    plan: str = Field(default="free", pattern="^(free|pro|enterprise)$")


class APIClientResponse(BaseSchema):
    id: int
    tenant_id: str
    tenant_name: str
    contact_email: Optional[str] = None
    plan: str
    is_active: bool
    schema_name: str
    project_id: Optional[int] = None
    query_quota_monthly: int
    query_usage: int
    rate_limit_rpm: int
    created_at: datetime


class APIClientUpdate(BaseSchema):
    tenant_name: Optional[str] = None
    project_id: Optional[int] = Field(default=None, gt=0)
    contact_email: Optional[str] = None
    contact_phone: Optional[str] = None
    plan: Optional[str] = None
    is_active: Optional[bool] = None
    query_quota_monthly: Optional[int] = None
    rate_limit_rpm: Optional[int] = None
    rate_limit_rpd: Optional[int] = None


class APIKeyCreate(BaseSchema):
    name: str = Field(..., min_length=1, max_length=200)
    scopes: List[str] = Field(..., min_length=1)
    expires_at: Optional[datetime] = None
    allowed_ips: Optional[List[str]] = None


class APIKeyResponse(BaseSchema):
    id: int
    client_id: int
    key_id: str
    name: str
    scopes: List[str]
    is_active: bool
    expires_at: Optional[datetime] = None
    total_calls: int
    last_called_at: Optional[datetime] = None
    created_at: datetime


class APIKeyCreateResponse(BaseSchema):
    """创建 Key 时的响应，包含 secret（仅此一次可见）"""
    key_id: str
    key_secret: str  # 仅创建时返回
    name: str
    scopes: List[str]
    message: str = "Store this secret securely. It will not be shown again."


class APIKeyUpdate(BaseSchema):
    name: Optional[str] = None
    scopes: Optional[List[str]] = None
    is_active: Optional[bool] = None
    expires_at: Optional[datetime] = None
    allowed_ips: Optional[List[str]] = None


# ============ Query Engine ============

class QuerySQLRequest(BaseSchema):
    sql: str = Field(..., description="SQL 查询语句")
    params: Optional[Dict[str, Any]] = Field(default_factory=dict)
    page_size: int = Field(default=100, ge=1, le=10000)
    cursor: Optional[str] = None
    timeout_seconds: int = Field(default=30, ge=1, le=300)


class QuerySQLResponse(BaseSchema):
    data: List[Dict[str, Any]]
    meta: QueryMeta
    pagination: PaginationMeta


class QueryOntologyRequest(BaseSchema):
    entity_type: str = Field(..., description="本体实体类型")
    filters: Optional[Dict[str, Any]] = Field(default_factory=dict, description="过滤条件")
    include_relations: Optional[List[str]] = Field(default=None, description="包含的关系名")
    depth: int = Field(default=1, ge=1, le=5)
    page_size: int = Field(default=50, ge=1, le=1000)
    cursor: Optional[str] = None


class EntityNode(BaseSchema):
    id: str
    type: str
    properties: Dict[str, Any]
    relations: Optional[Dict[str, List["EntityNode"]]] = None


class QueryOntologyResponse(BaseSchema):
    entities: List[EntityNode]
    meta: QueryMeta
    pagination: PaginationMeta


class QueryVectorRequest(BaseSchema):
    collection: str = Field(..., description="向量集合名")
    query_text: str = Field(..., description="查询文本")
    top_k: int = Field(default=10, ge=1, le=100)
    filter: Optional[Dict[str, Any]] = None


class QueryVectorResponse(BaseSchema):
    results: List[Dict[str, Any]]
    meta: QueryMeta


# ============ 用量 & 仪表盘 ============

class UsageStats(BaseSchema):
    period: str  # "2024-04"
    query_count: int
    total_rows_returned: int
    total_rows_affected: int
    avg_response_time_ms: float


class UsageResponse(BaseSchema):
    current_period: str
    query_usage: int
    query_quota: int
    daily_breakdown: List[Dict[str, Any]]


# ============ 可用实体（Schema Discovery）============

class EntityColumn(BaseSchema):
    name: str
    type: str
    nullable: bool
    is_primary_key: bool = False
    comment: Optional[str] = None


class EntitySchema(BaseSchema):
    name: str
    display_name: Optional[str] = None
    columns: List[EntityColumn]
    row_count: Optional[int] = None
    description: Optional[str] = None


class EntityListResponse(BaseSchema):
    entities: List[EntitySchema]
    total: int


# Forward reference
EntityNode.model_rebuild()

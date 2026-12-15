"""角色与权限 Pydantic Schema"""
from datetime import datetime
from typing import Any, Dict, Optional, List
from pydantic import BaseModel, Field, ConfigDict, field_validator

from app.api_time import LegacyLocalApiDatetime, UtcApiDatetime


# ============ Permission Schema ============

class PermissionBase(BaseModel):
    """权限基础"""
    code: str
    name: str
    description: Optional[str] = None
    module: str
    resource_type: Optional[str] = None
    action: str = "execute"
    scope_level: str = "system"


class PermissionCreate(PermissionBase):
    """创建权限"""
    pass


class PermissionUpdate(BaseModel):
    """更新权限"""
    name: Optional[str] = None
    description: Optional[str] = None
    module: Optional[str] = None
    resource_type: Optional[str] = None
    action: Optional[str] = None
    scope_level: Optional[str] = None
    is_active: Optional[bool] = None


class PermissionResponse(PermissionBase):
    """权限响应"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    is_active: bool
    created_at: datetime


# ============ Role Schema ============

class RoleBase(BaseModel):
    """角色基础"""
    code: str
    name: str
    description: Optional[str] = None
    level: str = "system"


class RoleCreate(RoleBase):
    """创建角色"""
    code: Optional[str] = None  # 不传则自动生成
    name: str
    description: Optional[str] = None
    level: str = "system"
    permission_ids: Optional[List[int]] = Field(default_factory=list)

    @field_validator("level")
    @classmethod
    def validate_supported_level(cls, value: str) -> str:
        if value not in {"system", "project"}:
            raise ValueError("只支持系统级和项目级角色")
        return value


class RoleUpdate(BaseModel):
    """更新角色"""
    name: Optional[str] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None
    permission_ids: Optional[List[int]] = None


class RoleResponse(RoleBase):
    """角色响应"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    is_active: bool
    is_system: bool
    is_builtin: bool = False
    created_at: datetime
    updated_at: datetime
    permissions: List[PermissionResponse] = Field(default_factory=list)


class RoleWithCount(RoleResponse):
    """带用户数量的角色"""
    user_count: int = 0


class UserListCountResponse(BaseModel):
    """用户列表计数响应"""
    total: int = 0


# ============ User Role Schema ============

class UserRoleAssign(BaseModel):
    """用户角色分配"""
    role_id: int
    scope_type: Optional[str] = None  # system, project, domain
    scope_id: Optional[int] = None
    granted_reason: Optional[str] = None
    expires_at: Optional[datetime] = None


class UserRoleBatchAssign(BaseModel):
    """批量分配用户角色"""
    role_ids: List[int]
    scope_type: Optional[str] = None
    scope_id: Optional[int] = None


class UserRoleResponse(BaseModel):
    """用户角色响应"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    user_id: int
    role_id: int
    role_name: Optional[str] = None
    role_code: Optional[str] = None
    scope_type: Optional[str] = None
    scope_id: Optional[int] = None
    granted_reason: Optional[str] = None
    expires_at: Optional[LegacyLocalApiDatetime] = None
    created_at: LegacyLocalApiDatetime


# 兼容旧格式：扁平化的角色名
class UserRoleFlat(BaseModel):
    """用户角色扁平响应（仅角色名）"""
    role: str
    scope_type: Optional[str] = None
    scope_id: Optional[int] = None


class UserWithRoles(BaseModel):
    """带角色的用户信息"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str
    email: Optional[str] = None
    full_name: Optional[str] = None
    is_active: bool
    status: str = "active"
    department_id: Optional[int] = None
    department_name: Optional[str] = None
    source_type: str = "manual"
    source_label: str = "手动添加"
    is_superuser: bool
    must_change_password: bool = False
    token_version: int = 1
    last_login_at: Optional[UtcApiDatetime] = None
    created_at: UtcApiDatetime
    roles: List[UserRoleResponse] = Field(default_factory=list)
    # 用户 2026-10-10：登录失败锁定的可见信息 —— 没有它，管理员只知道"已锁定"，
    # 不知道"锁到什么时候 / 错了几次"，也就无法判断该等还是该解（用户反馈"看不到被锁定的用户"）。
    locked_until: Optional[UtcApiDatetime] = None
    failed_login_attempts: int = 0


class ProjectRoleBindingCreate(BaseModel):
    """项目角色分配"""
    user_id: int
    role_id: int
    granted_reason: Optional[str] = None


class ProjectRoleBindingResponse(UserRoleResponse):
    """项目角色分配响应"""
    username: Optional[str] = None
    full_name: Optional[str] = None


class DomainBase(BaseModel):
    """域基础信息"""
    name: str
    code: str
    resource_type: Optional[str] = None
    resource_ref: Optional[str] = None
    description: Optional[str] = None


class DomainCreate(DomainBase):
    """创建域"""
    pass


class DomainUpdate(BaseModel):
    """更新域"""
    name: Optional[str] = None
    code: Optional[str] = None
    resource_type: Optional[str] = None
    resource_ref: Optional[str] = None
    description: Optional[str] = None
    is_active: Optional[bool] = None


class DomainResponse(DomainBase):
    """域响应"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    project_id: int
    status: str = "draft"
    is_active: bool
    created_at: datetime
    updated_at: datetime


class DomainRoleBindingCreate(BaseModel):
    """域级角色分配"""
    user_id: int
    role_id: int
    granted_reason: Optional[str] = None


class DomainRoleBindingResponse(UserRoleResponse):
    """域级角色分配响应"""
    username: Optional[str] = None
    full_name: Optional[str] = None
    domain_id: int
    domain_name: Optional[str] = None


# ============ Department Schema ============

class DepartmentBase(BaseModel):
    """部门基础"""
    name: str
    code: str
    parent_id: Optional[int] = None
    leader_user_id: Optional[int] = None
    description: Optional[str] = None
    sort_order: int = 0


class DepartmentCreate(BaseModel):
    """创建部门"""
    name: str
    code: Optional[str] = None  # 不传则自动生成
    parent_id: Optional[int] = None
    leader_user_id: Optional[int] = None
    description: Optional[str] = None
    sort_order: int = 0


class DepartmentUpdate(BaseModel):
    """更新部门"""
    name: Optional[str] = None
    code: Optional[str] = None  # 允许更新编码（需唯一）
    parent_id: Optional[int] = None
    leader_user_id: Optional[int] = None
    description: Optional[str] = None
    sort_order: Optional[int] = None
    is_active: Optional[bool] = None


class DepartmentResponse(DepartmentBase):
    """部门响应"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    is_active: bool
    leader_name: Optional[str] = None
    member_count: int = 0
    created_at: datetime
    updated_at: datetime


class DepartmentTreeNode(DepartmentResponse):
    """部门树节点"""
    children: List["DepartmentTreeNode"] = []


DepartmentTreeNode.model_rebuild()


class UserGroupBase(BaseModel):
    """用户组基础"""
    name: str
    code: Optional[str] = None
    description: Optional[str] = None
    scope_type: str = "system"
    scope_id: Optional[int] = None


class UserGroupCreate(UserGroupBase):
    """创建用户组"""
    member_user_ids: List[int] = Field(default_factory=list)


class UserGroupUpdate(BaseModel):
    """更新用户组"""
    name: Optional[str] = None
    code: Optional[str] = None
    description: Optional[str] = None
    scope_type: Optional[str] = None
    scope_id: Optional[int] = None
    is_active: Optional[bool] = None


class UserGroupResponse(UserGroupBase):
    """用户组响应"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    is_active: bool
    created_at: datetime
    updated_at: datetime
    member_count: int = 0


class UserGroupMemberCreate(BaseModel):
    """用户组成员添加"""
    user_ids: List[int] = Field(default_factory=list)


class UserGroupMemberResponse(BaseModel):
    """用户组成员响应"""
    id: int
    user_id: int
    username: Optional[str] = None
    full_name: Optional[str] = None
    email: Optional[str] = None
    created_at: datetime


# ============ System Setting Schema ============

class SystemSettingBase(BaseModel):
    """系统设置基础"""
    key: str
    value: Optional[str] = None
    value_type: str = "string"
    category: str = "general"
    label: Optional[str] = None
    description: Optional[str] = None
    is_secret: bool = False


class SystemSettingCreate(SystemSettingBase):
    """创建系统设置"""
    pass


class SystemSettingUpdate(BaseModel):
    """更新系统设置"""
    value: Optional[str] = None
    label: Optional[str] = None
    description: Optional[str] = None
    is_secret: Optional[bool] = None
    is_active: Optional[bool] = None


class SystemSettingResponse(SystemSettingBase):
    """系统设置响应"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    is_active: bool
    created_at: datetime
    updated_at: datetime


# ============ Prompt Config Schema ============

class PromptConfigBase(BaseModel):
    """Prompt 配置基础"""
    prompt_key: str
    name: str
    module: str
    scene: str
    node_name: Optional[str] = None
    stage: Optional[str] = None
    scope_type: str = "system"
    owner_type: str = "platform"
    status: str = "active"
    description: Optional[str] = None
    metadata_json: Dict[str, Any] = Field(default_factory=dict)


class PromptConfigCreate(PromptConfigBase):
    """创建 Prompt 配置"""
    system_prompt_template: str
    user_prompt_template: Optional[str] = None
    input_schema: Dict[str, Any] = Field(default_factory=dict)
    output_contract: Dict[str, Any] = Field(default_factory=dict)
    render_hints: Dict[str, Any] = Field(default_factory=dict)
    quality_hints: Dict[str, Any] = Field(default_factory=dict)
    initial_version_status: str = "active"


class PromptConfigUpdate(BaseModel):
    """更新 Prompt 配置"""
    name: Optional[str] = None
    module: Optional[str] = None
    scene: Optional[str] = None
    node_name: Optional[str] = None
    stage: Optional[str] = None
    scope_type: Optional[str] = None
    owner_type: Optional[str] = None
    status: Optional[str] = None
    description: Optional[str] = None
    metadata_json: Optional[Dict[str, Any]] = None


class PromptVersionBase(BaseModel):
    """Prompt 版本基础"""
    system_prompt_template: str
    user_prompt_template: Optional[str] = None
    input_schema: Dict[str, Any] = Field(default_factory=dict)
    output_contract: Dict[str, Any] = Field(default_factory=dict)
    render_hints: Dict[str, Any] = Field(default_factory=dict)
    quality_hints: Dict[str, Any] = Field(default_factory=dict)
    status: str = "draft"


class PromptVersionCreate(PromptVersionBase):
    """创建 Prompt 版本"""
    activate: bool = False


class PromptVersionResponse(PromptVersionBase):
    """Prompt 版本响应"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    prompt_config_id: int
    version: int
    is_active: bool
    published_by: Optional[int] = None
    published_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class PromptOverrideBase(BaseModel):
    """Prompt 覆盖基础"""
    project_id: Optional[int] = None
    scope_type: str = "project"
    scope_id: Optional[int] = None
    base_version: Optional[int] = None
    override_mode: str = "replace"
    override_payload: Dict[str, Any] = Field(default_factory=dict)
    status: str = "active"


class PromptOverrideCreate(PromptOverrideBase):
    """创建 Prompt 覆盖"""
    pass


class PromptOverrideResponse(PromptOverrideBase):
    """Prompt 覆盖响应"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    prompt_config_id: int
    created_by: Optional[int] = None
    created_at: datetime
    updated_at: datetime


class PromptConfigResponse(PromptConfigBase):
    """Prompt 配置响应"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_by: Optional[int] = None
    updated_by: Optional[int] = None
    created_at: datetime
    updated_at: datetime
    active_version: Optional[PromptVersionResponse] = None


class PromptConfigDetailResponse(PromptConfigResponse):
    """Prompt 配置详情响应"""
    versions: List[PromptVersionResponse] = Field(default_factory=list)
    overrides: List[PromptOverrideResponse] = Field(default_factory=list)
    updated_by: Optional[int] = None


# ============ Audit Log Schema ============

class AuditLogResponse(BaseModel):
    """审计日志响应"""
    model_config = ConfigDict(from_attributes=True)
    id: int
    user_id: Optional[int] = None
    action: str
    module: Optional[str] = None
    resource_type: Optional[str] = None
    resource_id: Optional[int] = None
    old_value: Optional[dict] = None
    new_value: Optional[dict] = None
    ip_address: Optional[str] = None
    user_agent: Optional[str] = None
    created_at: datetime
    user_username: Optional[str] = None
    user_full_name: Optional[str] = None


class AuditLogQuery(BaseModel):
    """审计日志查询"""
    user_id: Optional[int] = None
    action: Optional[str] = None
    module: Optional[str] = None
    resource_type: Optional[str] = None
    resource_id: Optional[int] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=200)


# ============ Permission Matrix Schema ============

class PermissionMatrixRow(BaseModel):
    """权限矩阵行"""
    permission_id: int
    permission_code: str
    permission_name: str
    module: str
    resource_type: Optional[str] = None
    action: str = "execute"
    scope_level: str = "system"
    role_ids: List[int] = Field(default_factory=list)


class RolePermissionMatrix(BaseModel):
    """角色权限矩阵"""
    roles: List[RoleWithCount]
    permissions: List[PermissionResponse]
    matrix: List[PermissionMatrixRow]

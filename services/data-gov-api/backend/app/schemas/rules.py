"""规则管理模块 Schema。"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class RuleCreateRequest(BaseModel):
    """创建规则请求体。
    
    规则采用自然语言描述，不再使用 DSL 条件/动作表达式。
    规则内容会被注入到 AI 的 System Prompt 中，由 AI 自行理解和执行。
    """

    name: str = Field(..., min_length=1, max_length=200, description="规则名称")
    rule_type: str = Field(
        ..., min_length=1, max_length=50,
        description="规则类型：hard（硬规则，强制执行）/ soft（软规则，建议遵循）/ gate（门禁规则，关键节点质量校验）"
    )
    content: str = Field(
        ..., min_length=1,
        description="规则的自然语言内容。描述规则要约束什么行为、在什么场景下生效、具体如何执行。会直接注入到 AI System Prompt 中。"
    )
    description: Optional[str] = Field(None, max_length=500, description="规则简短说明（可选）")
    dimension: str = Field(default="system", description="维度：system / project")
    project_id: Optional[int] = None
    priority: int = Field(default=0, ge=0, le=100, description="优先级，越大越优先")
    tags: Optional[List[str]] = None
    # 向后兼容：旧 DSL 字段
    condition: Optional[str] = None
    action: Optional[str] = None
    condition_schema: Optional[Dict[str, Any]] = None
    action_params: Optional[Dict[str, Any]] = None
    action_schema: Optional[Dict[str, Any]] = None

    model_config = ConfigDict(protected_namespaces=(), from_attributes=True)


class RuleUpdateRequest(BaseModel):
    """更新规则请求体。所有字段可选，仅传需要更新的字段。"""

    name: Optional[str] = Field(None, min_length=1, max_length=200)
    description: Optional[str] = Field(None, max_length=500)
    content: Optional[str] = Field(None, min_length=1, description="自然语言规则内容")
    priority: Optional[int] = Field(None, ge=0, le=100)
    tags: Optional[List[str]] = None
    is_active: Optional[bool] = None
    # 向后兼容：旧 DSL 字段
    condition: Optional[str] = None
    action: Optional[str] = None
    condition_schema: Optional[Dict[str, Any]] = None
    action_params: Optional[Dict[str, Any]] = None
    action_schema: Optional[Dict[str, Any]] = None

    model_config = ConfigDict(protected_namespaces=(), from_attributes=True)

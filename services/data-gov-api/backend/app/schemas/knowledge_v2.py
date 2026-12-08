"""知识提取 V2 Schema。"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class KnowledgeBaseSchema(BaseModel):
    """知识模块基础 Schema。"""

    model_config = ConfigDict(from_attributes=True, protected_namespaces=())


class KnowledgeExtractionJobCreate(BaseModel):
    """创建知识增强任务。"""

    project_id: int
    source_kind: str = Field(..., description="artifact_pack/document/manual/import")
    snapshot_id: Optional[int] = None
    source_name: Optional[str] = None
    source_uri: Optional[str] = None
    datasource_id: Optional[int] = None
    options: Dict[str, Any] = Field(default_factory=dict)


class KnowledgeSourceResponse(KnowledgeBaseSchema):
    """知识来源响应。"""

    id: int
    project_id: int
    source_kind: str
    source_name: str
    datasource_id: Optional[int] = None
    bundle_id: Optional[str] = None
    source_uri: Optional[str] = None
    created_by: Optional[int] = None
    created_at: datetime


class KnowledgeExtractionJobResponse(KnowledgeBaseSchema):
    """知识增强任务响应。"""

    id: int
    project_id: int
    source_id: Optional[int] = None
    source_kind: Optional[str] = None
    source_name: Optional[str] = None
    datasource_id: Optional[int] = None
    snapshot_id: Optional[int] = None
    job_type: str
    status: str
    progress: int
    current_step: Optional[str] = None
    review_required: bool = False
    options_json: Dict[str, Any] = Field(default_factory=dict)
    result_counts_json: Dict[str, Any] = Field(default_factory=dict)
    logs: List[Dict[str, Any]] = Field(default_factory=list)
    error_message: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_by: Optional[int] = None
    created_at: datetime
    updated_at: Optional[datetime] = None
    review_summary: Dict[str, Any] = Field(default_factory=dict)
    source_summary: Dict[str, Any] = Field(default_factory=dict)
    merge_result: Dict[str, Any] = Field(default_factory=dict)
    merged_count: int = 0
    updated_count: int = 0


class KnowledgeTermCreateRequest(BaseModel):
    """手动新增业务术语。"""

    name: str = Field(..., min_length=1, max_length=255)
    aliases: List[str] = Field(default_factory=list)
    english_name: Optional[str] = None
    definition: Optional[str] = None
    domain: Optional[str] = None
    related_object_id: Optional[int] = None
    field_mapping_hint: Optional[str] = None


class KnowledgeObjectAttributeInput(BaseModel):
    """手动维护的业务对象属性输入。"""

    name: Optional[str] = None
    display_name: Optional[str] = None
    data_type: Optional[str] = None
    definition: Optional[str] = None
    is_identifier: bool = False
    is_required: bool = False


class KnowledgeObjectCreateRequest(BaseModel):
    """手动新增业务对象。"""

    name: str = Field(..., min_length=1, max_length=255)
    definition: Optional[str] = None
    object_type: Optional[str] = None
    domain: Optional[str] = None
    # 可选：随对象一起创建的候选属性（含类型/主键/必填/备注），保证候选属性信息齐全
    attributes: Optional[List[KnowledgeObjectAttributeInput]] = None


class KnowledgeRuleCreateRequest(BaseModel):
    """手动新增业务规则。"""

    name: str = Field(..., min_length=1, max_length=255)
    rule_kind: Optional[str] = None
    description: Optional[str] = None
    applicable_scope: Optional[str] = None
    applicable_object_id: Optional[int] = None
    condition_expression: Optional[str] = None
    business_formula: Optional[str] = None
    severity: Optional[str] = None


class KnowledgeRelationCreateRequest(BaseModel):
    """手动新增业务关系。"""

    subject_object_id: int
    predicate: str = Field(..., min_length=1, max_length=128)
    object_object_id: int
    relation_type: Optional[str] = None
    description: Optional[str] = None


class KnowledgeFlowCreateRequest(BaseModel):
    """手动新增业务流程。"""

    name: str = Field(..., min_length=1, max_length=255)
    flow_type: Optional[str] = None
    description: Optional[str] = None
    participants: List[str] = Field(default_factory=list)


class KnowledgeChangeRecordResponse(KnowledgeBaseSchema):
    """知识增强记录响应。"""

    id: int
    project_id: int
    record_no: int
    summary_json: Dict[str, Any] = Field(default_factory=dict)
    change_type: Optional[str] = None
    change_ref_id: Optional[str] = None
    created_by: Optional[int] = None
    created_at: datetime
    source_name: Optional[str] = None
    source_kind: Optional[str] = None
    operator_id: Optional[int] = None
    review_summary: Dict[str, Any] = Field(default_factory=dict)
    knowledge_type_breakdown: Dict[str, Any] = Field(default_factory=dict)


class KnowledgeChangeDiffResponse(BaseModel):
    """知识增强记录差异响应。"""

    current_record: KnowledgeChangeRecordResponse
    base_record: Optional[KnowledgeChangeRecordResponse] = None
    current_summary: Dict[str, Any] = Field(default_factory=dict)
    base_summary: Dict[str, Any] = Field(default_factory=dict)
    delta_summary: Dict[str, int] = Field(default_factory=dict)

"""建模输入相关 Schema。"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class ModelingInputBase(BaseModel):
    """建模输入基础 Schema。"""

    model_config = ConfigDict(from_attributes=True, protected_namespaces=())


class ModelingInputSummary(ModelingInputBase):
    """建模输入列表项。"""

    id: int
    project_id: int
    datasource_id: int
    bundle_id: str
    analysis_run_id: str
    manifest_uri: str
    review_required: bool
    recommended_next_action: Optional[str] = None
    status: str
    quality_score: float = 0.0
    diagnosis_confidence: float = 0.0
    semantic_confidence: float = 0.0
    summary_json: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: Optional[datetime] = None


class ModelingInputDetail(ModelingInputSummary):
    """建模输入详情。"""

    source_analysis_uri: Optional[str] = None
    logical_tables_uri: Optional[str] = None
    semantic_hints_uri: Optional[str] = None
    profiling_report_uri: Optional[str] = None


class ConfirmedLogicalTableResponse(ModelingInputBase):
    """稳定逻辑表响应。"""

    id: int
    confirmed_table_id: str
    project_id: int
    datasource_id: int
    name: str
    display_name: Optional[str] = None
    source_object_ref: Dict[str, Any] = Field(default_factory=dict)
    columns: List[Dict[str, Any]] = Field(default_factory=list)
    primary_key_strategy: str
    primary_key_fields: List[str] = Field(default_factory=list)
    surrogate_key_enabled: bool = False
    profiling_summary: Optional[Dict[str, Any]] = None
    semantic_summary: Optional[Dict[str, Any]] = None
    status: str
    confirmed_at: Optional[datetime] = None


class SemanticHintResponse(ModelingInputBase):
    """语义提示响应。"""

    table_key: Optional[str] = None
    hint_type: str
    subject_name: Optional[str] = None
    payload: Dict[str, Any] = Field(default_factory=dict)
    confidence: float = 0.0
    status: str = "ready"


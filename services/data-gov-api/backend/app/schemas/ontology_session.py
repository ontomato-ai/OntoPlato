"""本体建模会话 Schema。"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class OntologyModelingSessionBase(BaseModel):
    """本体建模会话基础 Schema。"""

    model_config = ConfigDict(from_attributes=True, protected_namespaces=())


class CreateModelingSessionRequest(BaseModel):
    """创建建模会话请求。"""

    project_id: int
    snapshot_id: int
    datasource_id: int
    entry_mode: str = "direct_modeling"
    knowledge_overlay_enabled: bool = True
    auto_start_runtime: bool = True


class ModelingSessionResponse(OntologyModelingSessionBase):
    """建模会话响应。"""

    session_id: str
    project_id: int
    snapshot_id: int
    datasource_id: int
    ontology_id: Optional[int] = None
    entry_mode: str
    status: str
    knowledge_overlay_enabled: bool
    context_json: Dict[str, Any] = Field(default_factory=dict)
    created_by: Optional[int] = None
    created_at: datetime
    updated_at: Optional[datetime] = None
    snapshot_summary: Dict[str, Any] = Field(default_factory=dict)
    source_analysis_summary: Dict[str, Any] = Field(default_factory=dict)
    ontology_summary: Dict[str, Any] = Field(default_factory=dict)
    runtime_id: Optional[str] = None
    runtime_type: Optional[str] = None
    runtime_status: Optional[str] = None
    runtime_status_path: Optional[str] = None
    runtime_websocket_path: Optional[str] = None
    runtime_state: Optional[Dict[str, Any]] = None


class ModelingSidebarContextResponse(BaseModel):
    """建模侧边栏上下文。"""

    recommended_objects: List[Dict[str, Any]] = Field(default_factory=list)
    recommended_terms: List[Dict[str, Any]] = Field(default_factory=list)
    recommended_rules: List[Dict[str, Any]] = Field(default_factory=list)
    recommended_relations: List[Dict[str, Any]] = Field(default_factory=list)
    semantic_context_summary: Dict[str, Any] = Field(default_factory=dict)
    recently_used: List[Dict[str, Any]] = Field(default_factory=list)


class ModelingKnowledgeSearchRequest(BaseModel):
    """建模期知识检索请求。"""

    query: str
    top_k: int = Field(default=10, ge=1, le=50)
    types: List[str] = Field(default_factory=list)

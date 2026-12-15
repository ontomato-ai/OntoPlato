"""支持中心 Schema。"""

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.schemas_base import BaseSchema


class SupportIssueCreateRequest(BaseModel):
    """创建问题单请求。"""

    project_id: Optional[int] = None
    conversation_id: Optional[str] = None
    title: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None
    priority: str = Field(default="medium")
    category: str = Field(default="general")
    source: str = Field(default="ai_support")
    related_entity_type: Optional[str] = None
    related_entity_id: Optional[str] = None
    context_payload: Dict[str, Any] = Field(default_factory=dict)


class SupportIssueUpdateRequest(BaseModel):
    """更新问题单请求。"""

    status: Optional[str] = None
    priority: Optional[str] = None
    assignee_user_id: Optional[int] = None
    resolution_summary: Optional[str] = None


class SupportIssueEventCreateRequest(BaseModel):
    """追加问题单事件请求。"""

    event_type: str = Field(default="note")
    content: str = Field(..., min_length=1)
    payload_json: Dict[str, Any] = Field(default_factory=dict)


class SupportFeedbackCreateRequest(BaseModel):
    """提交支持反馈请求。"""

    project_id: Optional[int] = None
    conversation_id: Optional[str] = None
    issue_id: Optional[str] = None
    feedback_type: str = Field(default="answer_quality")
    rating: Optional[int] = Field(default=None, ge=1, le=5)
    status: str = Field(default="open")
    content: str = Field(..., min_length=1)
    context_payload: Dict[str, Any] = Field(default_factory=dict)


class SupportKnowledgeSourceCreateRequest(BaseModel):
    """创建知识源请求。"""

    project_id: Optional[int] = None
    conversation_id: Optional[str] = None
    name: str = Field(..., min_length=1, max_length=255)
    source_type: str = Field(default="external_docs")
    ingest_method: str = Field(default="manual")
    visibility: str = Field(default="project")
    source_uri: Optional[str] = None
    object_key: Optional[str] = None
    file_name: Optional[str] = None
    mime_type: Optional[str] = None
    status: str = Field(default="ready")
    summary: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    chunk_count: int = 0


class SupportKnowledgeLinkIngestRequest(BaseModel):
    """导入链接知识源请求。"""

    project_id: Optional[int] = None
    conversation_id: Optional[str] = None
    name: str = Field(..., min_length=1, max_length=255)
    source_uri: str = Field(..., min_length=1, max_length=1000)
    visibility: str = Field(default="project")
    summary: Optional[str] = None
    tags: List[str] = Field(default_factory=list)


class SupportIssueResponse(BaseSchema):
    """问题单响应。"""

    issue_id: str
    project_id: Optional[int] = None
    conversation_id: Optional[str] = None
    title: str
    description: Optional[str] = None
    status: str
    priority: str
    category: str
    source: str
    reporter_user_id: Optional[int] = None
    assignee_user_id: Optional[int] = None
    related_entity_type: Optional[str] = None
    related_entity_id: Optional[str] = None
    context_payload: Dict[str, Any] = Field(default_factory=dict)
    resolution_summary: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class SupportIssueEventResponse(BaseSchema):
    """问题单事件响应。"""

    event_id: str
    issue_pk_id: int
    event_type: str
    content: str
    payload_json: Dict[str, Any] = Field(default_factory=dict)
    created_by: Optional[int] = None
    created_at: datetime


class SupportIssueDetailResponse(BaseModel):
    """问题单详情响应。"""

    issue: SupportIssueResponse
    events: List[SupportIssueEventResponse] = Field(default_factory=list)


class SupportFeedbackResponse(BaseSchema):
    """反馈响应。"""

    feedback_id: str
    project_id: Optional[int] = None
    conversation_id: Optional[str] = None
    issue_pk_id: Optional[int] = None
    feedback_type: str
    rating: Optional[int] = None
    status: str
    content: str
    context_payload: Dict[str, Any] = Field(default_factory=dict)
    created_by: Optional[int] = None
    created_at: datetime


class SupportKnowledgeSourceResponse(BaseSchema):
    """知识源响应。"""

    knowledge_source_id: str
    project_id: Optional[int] = None
    conversation_id: Optional[str] = None
    name: str
    source_type: str
    ingest_method: str
    visibility: str
    source_uri: Optional[str] = None
    object_key: Optional[str] = None
    file_name: Optional[str] = None
    mime_type: Optional[str] = None
    status: str
    summary: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    chunk_count: int = 0
    created_by: Optional[int] = None
    last_indexed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

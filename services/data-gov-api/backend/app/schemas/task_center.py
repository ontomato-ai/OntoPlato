"""任务中心 DTO。"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import Field

from app.schemas_base import BaseSchema


class TaskCenterJumpTarget(BaseSchema):
    """前端跳转目标。"""

    route_name: str
    route_params: Dict[str, Any] = Field(default_factory=dict)
    route_query: Dict[str, Any] = Field(default_factory=dict)
    display_text: str = "查看详情"


class TaskCenterItemDTO(BaseSchema):
    """统一任务摘要。"""

    task_ref: str
    task_name: str
    source_module: str
    source_type: str
    source_id: str
    execution_ref: Optional[str] = None
    execution_engine: Optional[str] = None
    execution_engine_label: Optional[str] = None
    execution_object_label: Optional[str] = None
    task_type_label: Optional[str] = None
    project_id: int
    project_name: str
    status: str
    stage_key: Optional[str] = None
    stage_label: Optional[str] = None
    progress_percent: int = 0
    starter_id: Optional[int] = None
    starter_name: Optional[str] = None
    attention_required: bool = False
    context_summary: Optional[str] = None
    error_summary: Optional[str] = None
    result_summary: Optional[str] = None
    result_status: Optional[str] = None
    result_type: Optional[str] = None
    result_error_count: int = 0
    available_actions: List[str] = Field(default_factory=lambda: ["open_target"])
    jump_target: TaskCenterJumpTarget
    started_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class TaskCenterItemDetailDTO(TaskCenterItemDTO):
    """统一任务详情。"""

    runtime_summary: Dict[str, Any] = Field(default_factory=dict)
    recent_events: List[Dict[str, Any]] = Field(default_factory=list)
    latest_error: Optional[str] = None
    related_notifications: List[Dict[str, Any]] = Field(default_factory=list)
    available_actions: List[str] = Field(default_factory=lambda: ["open_target"])


class TaskCenterPanelDTO(BaseSchema):
    """顶栏任务面板。"""

    items: List[TaskCenterItemDTO] = Field(default_factory=list)
    in_progress_count: int = 0
    failed_count: int = 0
    attention_required_count: int = 0
    total_count: int = 0


class TaskCenterProjectOverviewDTO(BaseSchema):
    """项目概览任务区。"""

    project_id: int
    project_name: str
    items: List[TaskCenterItemDTO] = Field(default_factory=list)
    summary: Dict[str, int] = Field(default_factory=dict)


class TaskCenterStatsDTO(BaseSchema):
    """任务中心统计。"""

    total_count: int = 0
    in_progress_count: int = 0
    failed_count: int = 0
    attention_required_count: int = 0
    succeeded_count: int = 0

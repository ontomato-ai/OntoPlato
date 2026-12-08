"""API contracts for project-scoped scheduled AI tasks."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.api_time import UtcApiDatetime
from app.schemas_base import BaseSchema
from services.scheduled_tasks.schedule import ScheduleSpec, normalize_schedule
from services.scheduled_tasks.templates import (
    HIGH_RISK_CAPABILITIES,
    get_template,
)


ScheduleKind = Literal["once", "daily", "weekdays", "weekly", "monthly", "cron"]
PlanStatus = Literal["enabled", "paused", "blocked", "deleted"]
RunStatus = Literal[
    "scheduled",
    "dispatching",
    "queued",
    "running",
    "retrying",
    "succeeded",
    "failed",
    "cancelled",
    "missed",
    "blocked",
    "coalesced",
    "timed_out",
]
ResourceType = Literal[
    "project",
    "ontology",
    "datasource",
    "document",
    "knowledge_source",
    "business_question",
]


class ScheduledTaskResourceRef(BaseModel):
    resource_type: ResourceType
    resource_id: str
    label: str | None = None

    @field_validator("resource_id")
    @classmethod
    def validate_resource_id(cls, value: str) -> str:
        normalized = str(value or "").strip()
        if not normalized:
            raise ValueError("resource_id must not be empty")
        return normalized


class ScheduledTaskSchedule(BaseModel):
    kind: ScheduleKind
    timezone: str = "Asia/Shanghai"
    local_time: str | None = None
    run_at: str | datetime | None = None
    weekdays: list[int] = Field(default_factory=list)
    month_day: int | None = None
    cron_expression: str | None = None
    window_end: str | None = None

    @model_validator(mode="after")
    def normalize_domain_schedule(self) -> "ScheduledTaskSchedule":
        normalized = normalize_schedule(
            ScheduleSpec(
                kind=self.kind,
                timezone=self.timezone,
                local_time=self.local_time,
                run_at=self.run_at,
                weekdays=tuple(self.weekdays),
                month_day=self.month_day,
                cron_expression=self.cron_expression,
                window_end=self.window_end,
            )
        )
        self.kind = normalized.kind  # type: ignore[assignment]
        self.timezone = normalized.timezone
        self.local_time = normalized.local_time
        self.run_at = normalized.run_at
        self.weekdays = list(normalized.weekdays)
        self.month_day = normalized.month_day
        self.cron_expression = normalized.cron_expression
        self.window_end = normalized.window_end
        return self

    def to_domain(self) -> ScheduleSpec:
        return ScheduleSpec(
            kind=self.kind,
            timezone=self.timezone,
            local_time=self.local_time,
            run_at=self.run_at,
            weekdays=tuple(self.weekdays),
            month_day=self.month_day,
            cron_expression=self.cron_expression,
            window_end=self.window_end,
        )


class _PlanFields(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    owner_user_id: int = Field(gt=0)
    template_key: str
    instruction: str = Field(min_length=1, max_length=20_000)
    resource_refs: list[ScheduledTaskResourceRef] = Field(default_factory=list)
    schedule: ScheduledTaskSchedule
    authorized_capabilities: list[str] = Field(default_factory=list)
    max_retries: int = Field(default=1, ge=0, le=3)
    priority: int = Field(default=0, ge=-10, le=10)

    @field_validator("name", "instruction")
    @classmethod
    def validate_non_empty_text(cls, value: str) -> str:
        normalized = str(value or "").strip()
        if not normalized:
            raise ValueError("text must not be empty")
        return normalized

    @field_validator("template_key")
    @classmethod
    def validate_template_key(cls, value: str) -> str:
        normalized = str(value or "").strip()
        get_template(normalized)
        return normalized

    @field_validator("authorized_capabilities")
    @classmethod
    def validate_authorized_capabilities(cls, value: list[str]) -> list[str]:
        normalized = list(dict.fromkeys(str(item or "").strip() for item in value))
        invalid = [item for item in normalized if item not in HIGH_RISK_CAPABILITIES]
        if invalid:
            raise ValueError(
                f"authorized_capabilities contains unsupported values: {invalid}"
            )
        return normalized

    @model_validator(mode="after")
    def validate_template_resources(self) -> "_PlanFields":
        template = get_template(self.template_key)
        invalid = [
            item.resource_type
            for item in self.resource_refs
            if item.resource_type not in template.allowed_resource_types
        ]
        if invalid:
            raise ValueError(
                f"resource_refs are not allowed for template {self.template_key}: {invalid}"
            )
        return self


class ScheduledTaskPlanCreate(_PlanFields):
    enabled: bool = False
    authorization_reason: str | None = Field(default=None, max_length=1000)
    entry_context: dict[str, Any] = Field(default_factory=dict)


class ScheduledTaskPlanUpdate(BaseModel):
    version: int = Field(gt=0)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    owner_user_id: int | None = Field(default=None, gt=0)
    template_key: str | None = None
    instruction: str | None = Field(default=None, min_length=1, max_length=20_000)
    resource_refs: list[ScheduledTaskResourceRef] | None = None
    schedule: ScheduledTaskSchedule | None = None
    authorized_capabilities: list[str] | None = None
    max_retries: int | None = Field(default=None, ge=0, le=3)
    priority: int | None = Field(default=None, ge=-10, le=10)
    authorization_reason: str | None = Field(default=None, max_length=1000)
    entry_context: dict[str, Any] | None = None

    @field_validator("name", "instruction")
    @classmethod
    def validate_optional_non_empty_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = str(value).strip()
        if not normalized:
            raise ValueError("text must not be empty")
        return normalized

    @field_validator("template_key")
    @classmethod
    def validate_optional_template_key(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = str(value).strip()
        get_template(normalized)
        return normalized

    @field_validator("authorized_capabilities")
    @classmethod
    def validate_optional_capabilities(
        cls, value: list[str] | None
    ) -> list[str] | None:
        if value is None:
            return None
        normalized = list(dict.fromkeys(str(item or "").strip() for item in value))
        invalid = [item for item in normalized if item not in HIGH_RISK_CAPABILITIES]
        if invalid:
            raise ValueError(
                f"authorized_capabilities contains unsupported values: {invalid}"
            )
        return normalized

    @model_validator(mode="after")
    def require_patch_field(self) -> "ScheduledTaskPlanUpdate":
        changed = self.model_fields_set - {"version"}
        if not changed:
            raise ValueError("plan update must include at least one changed field")
        return self


class ScheduledTaskSchedulePreviewRequest(BaseModel):
    schedule: ScheduledTaskSchedule
    count: int = Field(default=5, ge=1, le=50)
    after_utc: datetime | None = None


class ScheduledTaskRunNowRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class ScheduledTaskRunCancelRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=1000)


class ScheduledTaskPlanResponse(BaseSchema):
    plan_id: str
    project_id: int
    name: str
    description: str | None = None
    owner_user_id: int | None
    owner_name: str | None = None
    status: PlanStatus
    blocked_code: str | None = None
    blocked_reason: str | None = None
    task_kind: str
    template_key: str
    template_revision: str
    instruction: str
    resource_refs: list[dict[str, Any]]
    entry_context: dict[str, Any]
    schedule_kind: ScheduleKind
    cron_expression: str | None = None
    timezone: str
    run_at: UtcApiDatetime | None = None
    local_time: str | None = None
    weekdays: list[int]
    month_day: int | None = None
    window_end_time: str
    next_run_at: UtcApiDatetime | None = None
    overlap_policy: str
    max_retries: int
    priority: int = 0
    authorization_revision_id: int | None = None
    authorized_capabilities: list[str]
    version: int
    last_run_id: str | None = None
    last_run_status: str | None = None
    last_started_at: UtcApiDatetime | None = None
    last_finished_at: UtcApiDatetime | None = None
    created_at: UtcApiDatetime
    updated_at: UtcApiDatetime
    paused_at: UtcApiDatetime | None = None


class ScheduledTaskRunResponse(BaseSchema):
    run_id: str
    plan_id: str
    project_id: int
    parent_run_id: str | None = None
    trigger_kind: str
    status: RunStatus
    scheduled_for: UtcApiDatetime
    window_opens_at: UtcApiDatetime
    start_deadline_at: UtcApiDatetime
    attempt_count: int
    max_attempts: int
    next_retry_at: UtcApiDatetime | None = None
    conversation_id: str | None = None
    source_message_id: str | None = None
    agent_run_id: str | None = None
    root_trace_id: str | None = None
    dedicated_job_id: str | None = None
    result_summary: str | None = None
    artifact_refs: list[dict[str, Any]]
    error_code: str | None = None
    error_summary: str | None = None
    retryable: bool
    cancel_requested_at: UtcApiDatetime | None = None
    started_at: UtcApiDatetime | None = None
    finished_at: UtcApiDatetime | None = None
    created_at: UtcApiDatetime
    updated_at: UtcApiDatetime


__all__ = [
    "ScheduledTaskPlanCreate",
    "ScheduledTaskPlanResponse",
    "ScheduledTaskPlanUpdate",
    "ScheduledTaskResourceRef",
    "ScheduledTaskRunCancelRequest",
    "ScheduledTaskRunNowRequest",
    "ScheduledTaskRunResponse",
    "ScheduledTaskSchedule",
    "ScheduledTaskSchedulePreviewRequest",
]

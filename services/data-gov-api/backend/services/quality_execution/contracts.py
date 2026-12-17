"""Contracts shared by quality planning, execution, and reporting."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


QUALITY_RUN_STATUSES = frozenset(
    {
        "queued",
        "running",
        "paused",
        "completed",
        "partial",
        "failed",
        "cancelled",
    }
)
CHECK_STATUSES = frozenset({"pass", "warn", "fail", "error", "not_checked"})
SCAN_SCOPES = frozenset({"full", "sample", "partial", "unknown"})


class QualityRunRequest(BaseModel):
    """Immutable scope needed to create or resume a quality run."""

    model_config = ConfigDict(extra="forbid")

    project_id: int = Field(..., ge=1)
    datasource_id: int = Field(..., ge=1)
    source_revision: str = Field(..., min_length=1, max_length=128)
    schema_revision: str = Field(..., min_length=1, max_length=128)
    scan_scope: Literal["full", "sample"] = "full"
    check_keys: list[str] = Field(default_factory=list)
    enable_ai_summary: bool = True


class QualityMetricPayload(BaseModel):
    """One deterministic metric result; missing evidence is not a zero score."""

    model_config = ConfigDict(extra="forbid")

    check_key: str = Field(..., min_length=1, max_length=128)
    dimension: str = Field(..., min_length=1, max_length=64)
    status: Literal["pass", "warn", "fail", "error", "not_checked"]
    scan_scope: Literal["full", "sample", "partial", "unknown"]
    evidence_basis: str = Field(..., min_length=1, max_length=128)
    actual_value: float | None = None
    expected_value: float | None = None
    denominator: int | None = Field(default=None, ge=0)
    affected_count: int | None = Field(default=None, ge=0)
    affected_percentage: float | None = Field(default=None, ge=0, le=100)
    score: float | None = Field(default=None, ge=0, le=100)
    execution_ref: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_evidence_score(self) -> "QualityMetricPayload":
        if self.status == "not_checked" and self.score is not None:
            raise ValueError("not_checked metrics cannot carry an authoritative score")
        return self


class QualityFailureLocatorPayload(BaseModel):
    """A bounded reference to a failed row, never a full source row copy."""

    model_config = ConfigDict(extra="forbid")

    source_revision: str = Field(..., min_length=1, max_length=128)
    table_name: str = Field(..., min_length=1, max_length=255)
    field_name: str | None = Field(default=None, max_length=255)
    row_locator: dict[str, Any] = Field(default_factory=dict)
    locator_kind: Literal[
        "primary_key",
        "business_key",
        "file_row",
        "physical_row",
        "sample_only",
    ]
    business_key: dict[str, Any] | None = None
    sample_value: Any = None

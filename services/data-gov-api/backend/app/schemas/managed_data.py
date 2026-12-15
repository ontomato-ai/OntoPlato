"""Contracts for PostgreSQL-backed managed file data."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ManagedRowCreateRequest(BaseModel):
    project_id: int = Field(gt=0)
    values: Dict[str, Any] = Field(default_factory=dict)
    expected_data_revision: int = Field(default=0, ge=0)
    idempotency_key: str = Field(min_length=1, max_length=128)


class ManagedRowPatchRequest(BaseModel):
    project_id: int = Field(gt=0)
    patch: Dict[str, Any] = Field(default_factory=dict)
    expected_row_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=128)


class ManagedRowDeleteRequest(BaseModel):
    project_id: int = Field(gt=0)
    expected_row_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=128)


class ManagedRowOperation(BaseModel):
    operation: str
    row_key: Optional[str] = None
    values: Dict[str, Any] = Field(default_factory=dict)
    patch: Dict[str, Any] = Field(default_factory=dict)
    expected_row_version: Optional[int] = Field(default=None, ge=1)


class ManagedBatchEditRequest(BaseModel):
    project_id: int = Field(gt=0)
    operations: List[ManagedRowOperation] = Field(min_length=1, max_length=10000)
    expected_data_revision: int = Field(default=0, ge=0)
    idempotency_key: str = Field(min_length=1, max_length=128)


class ManagedBatchRollbackRequest(BaseModel):
    project_id: int = Field(gt=0)
    expected_data_revision: int = Field(ge=0)
    idempotency_key: str = Field(min_length=1, max_length=128)


class ReimportPreviewRequest(BaseModel):
    project_id: int = Field(gt=0)
    raw_revision_id: int = Field(gt=0)
    source_rows: List[Dict[str, Any]] = Field(default_factory=list, max_length=10000)


class ReimportApplyRequest(ReimportPreviewRequest):
    preview_id: str = Field(min_length=1, max_length=128)
    conflict_choices: Dict[str, str] = Field(default_factory=dict)
    expected_data_revision: int = Field(default=0, ge=0)
    idempotency_key: str = Field(min_length=1, max_length=128)


class ManagedRowRevisionRepairRequest(BaseModel):
    expected_preview_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    idempotency_key: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=2000)


__all__ = [
    "ManagedRowRevisionRepairRequest",
    "ManagedRowCreateRequest",
    "ManagedRowPatchRequest",
    "ManagedRowDeleteRequest",
    "ManagedRowOperation",
    "ManagedBatchEditRequest",
    "ManagedBatchRollbackRequest",
    "ReimportPreviewRequest",
    "ReimportApplyRequest",
]

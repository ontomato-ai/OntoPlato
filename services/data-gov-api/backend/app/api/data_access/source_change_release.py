"""Internal release acknowledgement for source data change batches."""

from __future__ import annotations

import hmac
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.exceptions import ConflictException, ForbiddenException
from app.models import SourceDataChangeBatch
from app.schemas_base import BaseResponse
from services.source_change_release_ack import (
    SourceChangeReleaseAckConflict,
    apply_source_change_release_ack,
    source_change_batch_matches,
)


internal_router = APIRouter(prefix="/internal/source-data-change-batches")
# Keep the conventional module-level name for direct route tests/imports.
router = internal_router


class SourceChangeReleaseAckRequest(BaseModel):
    project_id: int = Field(gt=0)
    release_batch_id: int = Field(gt=0)
    batch_id: str | int | None = None
    source_data_batch_id: str | int | None = None
    source_change_batch_id: str | int | None = None
    change_set_id: str | None = Field(default=None, max_length=200)
    status: Literal["completed", "failed", "cancelled"]
    error: Any = None
    result: dict[str, Any] | None = Field(default_factory=dict)

    @model_validator(mode="after")
    def require_source_reference(self) -> "SourceChangeReleaseAckRequest":
        if not any(
            value not in (None, "")
            for value in (
                self.batch_id,
                self.source_data_batch_id,
                self.source_change_batch_id,
                self.change_set_id,
            )
        ):
            raise ValueError("batch_id、source_data_batch_id、source_change_batch_id 或 change_set_id 至少提供一个")
        return self


def _require_internal_token(token: str) -> None:
    expected = str(settings.DATA_SYNC_INTERNAL_TOKEN or "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="DATA_SYNC_INTERNAL_TOKEN 未配置")
    if not hmac.compare_digest(str(token or ""), expected):
        raise ForbiddenException("无效的数据同步内部令牌")


def _reference_values(payload: SourceChangeReleaseAckRequest) -> list[str | int]:
    values: list[str | int] = []
    for value in (
        payload.batch_id,
        payload.source_data_batch_id,
        payload.source_change_batch_id,
    ):
        if value not in (None, "") and str(value) not in {str(item) for item in values}:
            values.append(value)
    return values


async def _find_batch(
    db: AsyncSession,
    payload: SourceChangeReleaseAckRequest,
) -> SourceDataChangeBatch | None:
    """Resolve by every supplied immutable reference, retaining project scope."""

    references = _reference_values(payload)
    for reference in references:
        conditions = [SourceDataChangeBatch.batch_id == str(reference)]
        try:
            numeric_reference = int(reference)
        except (TypeError, ValueError):
            numeric_reference = None
        if numeric_reference is not None:
            conditions.append(SourceDataChangeBatch.id == numeric_reference)
        row = await db.scalar(
            select(SourceDataChangeBatch)
            .where(
                SourceDataChangeBatch.project_id == int(payload.project_id),
                or_(*conditions),
            )
            .with_for_update()
        )
        if row is None:
            continue
        if not all(
            source_change_batch_matches(
                row,
                project_id=payload.project_id,
                batch_id=value,
                change_set_id=payload.change_set_id,
            )
            for value in references
        ):
            continue
        return row

    if payload.change_set_id and not references:
        result = await db.execute(
            select(SourceDataChangeBatch)
            .where(SourceDataChangeBatch.project_id == int(payload.project_id))
            .with_for_update()
        )
        rows = result.scalars().all()
        for row in rows:
            if source_change_batch_matches(
                row,
                project_id=payload.project_id,
                batch_id=None,
                change_set_id=payload.change_set_id,
            ):
                return row
    return None


@internal_router.post("/release-ack", response_model=BaseResponse)
async def ack_source_change_release(
    payload: SourceChangeReleaseAckRequest,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
    db: AsyncSession = Depends(get_db),
):
    _require_internal_token(x_data_sync_token)
    batch = await _find_batch(db, payload)
    if batch is None:
        raise HTTPException(status_code=404, detail="数据变更批次不存在或引用不匹配")
    try:
        result = apply_source_change_release_ack(
            batch,
            project_id=payload.project_id,
            release_batch_id=payload.release_batch_id,
            batch_id=payload.batch_id
            or payload.source_data_batch_id
            or payload.source_change_batch_id,
            change_set_id=payload.change_set_id,
            status=payload.status,
            error=payload.error,
            result=payload.result or {},
        )
    except SourceChangeReleaseAckConflict as exc:
        raise ConflictException({"code": exc.code, "message": str(exc)}) from exc
    await db.commit()
    return BaseResponse.ok(
        message="数据变更批次发布回执已处理",
        data={
            "project_id": int(payload.project_id),
            "release_batch_id": int(payload.release_batch_id),
            "batch_id": batch.batch_id,
            "status": result["status"],
            "idempotent": bool(result.get("idempotent")),
        },
    )


__all__ = [
    "SourceChangeReleaseAckRequest",
    "ack_source_change_release",
    "internal_router",
    "router",
]

"""Project-scoped execution-chain and Agent activity API."""

from __future__ import annotations

import json
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_user
from app.exceptions import NotFoundException
from app.models import Project, ProjectMember, User
from app.schemas_base import BaseResponse
from services.ai_runtime.execution_chain_query import (
    ExecutionChainNotFound,
    get_execution_artifact_file,
    get_execution_chain,
    get_execution_span_detail,
    list_execution_chains,
)
from services.ai_runtime.observability.service import get_observability_service


router = APIRouter(prefix="/ai/execution-chains", tags=["AI 执行链"])


@router.get("")
async def list_execution_chain_items(
    project_id: int = Query(..., ge=1),
    conversation_id: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BaseResponse:
    await _ensure_project_member(db, project_id, current_user)
    data = await list_execution_chains(
        db,
        project_id=project_id,
        conversation_id=conversation_id,
        limit=limit,
    )
    return BaseResponse.ok(message="AI 执行链列表已返回", data=data)


@router.get("/{root_trace_id}")
async def get_execution_chain_detail(
    root_trace_id: str,
    project_id: int = Query(..., ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BaseResponse:
    await _ensure_project_member(db, project_id, current_user)
    try:
        data = await get_execution_chain(
            db,
            root_trace_id=root_trace_id,
            project_id=project_id,
            observability=get_observability_service(),
        )
    except ExecutionChainNotFound:
        raise NotFoundException("AITrace", root_trace_id)
    return BaseResponse.ok(message="AI 执行链已返回", data=data)


@router.get("/{root_trace_id}/export")
async def export_execution_chain(
    root_trace_id: str,
    project_id: int = Query(..., ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> JSONResponse:
    await _ensure_project_member(db, project_id, current_user)
    try:
        data = await get_execution_chain(
            db,
            root_trace_id=root_trace_id,
            project_id=project_id,
            observability=get_observability_service(),
        )
    except ExecutionChainNotFound:
        raise NotFoundException("AITrace", root_trace_id)
    return JSONResponse(
        content=json.loads(json.dumps(data, ensure_ascii=False, default=str)),
        headers={"Content-Disposition": f'attachment; filename="{root_trace_id}.json"'},
    )


@router.get("/{root_trace_id}/spans/{span_id}")
async def get_execution_span(
    root_trace_id: str,
    span_id: str,
    project_id: int = Query(..., ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BaseResponse:
    await _ensure_project_member(db, project_id, current_user)
    try:
        data = await get_execution_span_detail(
            db,
            root_trace_id=root_trace_id,
            span_id=span_id,
            project_id=project_id,
            observability=get_observability_service(),
        )
    except ExecutionChainNotFound:
        raise NotFoundException("AIExecutionSpan", f"{root_trace_id}:{span_id}")
    return BaseResponse.ok(message="AI 执行节点详情已返回", data=data)


@router.get("/{root_trace_id}/artifacts/{artifact_id}")
async def download_execution_artifact(
    root_trace_id: str,
    artifact_id: str,
    project_id: int = Query(..., ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    await _ensure_project_member(db, project_id, current_user)
    try:
        artifact = await get_execution_artifact_file(
            db,
            root_trace_id=root_trace_id,
            artifact_id=artifact_id,
            project_id=project_id,
        )
    except ExecutionChainNotFound:
        raise NotFoundException("AIExecutionArtifact", f"{root_trace_id}:{artifact_id}")
    ascii_name = artifact.filename.encode("ascii", "ignore").decode("ascii") or "artifact"
    ascii_name = ascii_name.replace('"', "")
    return StreamingResponse(
        _stream_file(artifact.path),
        media_type=artifact.media_type,
        headers={
            "Content-Disposition": (
                f'attachment; filename="{ascii_name}"; '
                f"filename*=UTF-8''{quote(artifact.filename)}"
            ),
            "Content-Length": str(artifact.size_bytes),
        },
    )


async def _stream_file(path):
    async with await anyio.open_file(path, "rb") as handle:
        while True:
            chunk = await handle.read(64 * 1024)
            if not chunk:
                return
            yield chunk


async def _ensure_project_member(
    db: AsyncSession,
    project_id: int,
    current_user: User,
) -> None:
    query = select(Project.id).where(Project.id == project_id)
    if not current_user.is_superuser:
        query = query.join(ProjectMember).where(ProjectMember.user_id == current_user.id)
    result = await db.execute(query)
    if result.scalar_one_or_none() is None:
        raise NotFoundException("Project", project_id)

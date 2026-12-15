"""Unified governed memory API for AI governance center and Harness runtime."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.deps import get_current_active_user
from app.models import User
from app.models.memory import MemoryModel
from app.schemas_base import BaseResponse
from services.memory.persistent_store import MemoryDimension, MemoryType, PersistentMemoryStore


router = APIRouter(prefix="/memory", tags=["AI 记忆治理"])


class StoreMemoryRequest(BaseModel):
    dimension: MemoryDimension = MemoryDimension.SESSION
    memory_type: MemoryType = MemoryType.EPISODIC
    content: str = Field(..., min_length=1)
    project_id: int | None = None
    user_id: int | None = None
    session_id: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    source_type: str = "harness_agent"
    source_id: str = ""
    confidence: float = 1.0


class UpdateMemoryRequest(BaseModel):
    content: str | None = None
    context: dict[str, Any] | None = None
    metadata: dict[str, Any] | None = None
    tags: list[str] | None = None
    is_pinned: bool | None = None
    is_active: bool | None = None


@router.post("/store", response_model=BaseResponse)
async def store_memory(
    payload: StoreMemoryRequest,
    current_user: User = Depends(get_current_active_user),
) -> BaseResponse:
    """Store a governed memory item."""

    user_id = payload.user_id if payload.user_id is not None else getattr(current_user, "id", None)
    memory_id = await PersistentMemoryStore().store(
        dimension=payload.dimension,
        memory_type=payload.memory_type,
        content=payload.content,
        user_id=user_id,
        project_id=payload.project_id,
        context={**payload.context, "session_id": payload.session_id} if payload.session_id else payload.context,
        metadata=payload.metadata,
        tags=payload.tags,
        source_type=payload.source_type,
        source_id=payload.source_id,
        session_id=payload.session_id,
        confidence=payload.confidence,
    )
    return BaseResponse.ok(data={"memory_id": memory_id})


@router.get("/list", response_model=BaseResponse)
async def list_memories(
    dimension: str | None = None,
    memory_type: str | None = None,
    project_id: int | None = None,
    user_id: int | None = None,
    source_type: str | None = None,
    query: str | None = None,
    include_archived: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> BaseResponse:
    """List governed memory assets."""

    conditions = []
    if not include_archived:
        conditions.extend([MemoryModel.is_active == True, MemoryModel.is_archived == False])  # noqa: E712
    if dimension:
        conditions.append(MemoryModel.dimension == dimension)
    if memory_type:
        conditions.append(MemoryModel.memory_type == memory_type)
    if project_id is not None:
        conditions.append(MemoryModel.project_id == project_id)
    if user_id is not None:
        conditions.append(MemoryModel.user_id == user_id)
    if source_type:
        conditions.append(MemoryModel.source_type == source_type)
    if query:
        conditions.append(MemoryModel.content.ilike(f"%{query}%"))
    where_clause = and_(*conditions) if conditions else True
    total = (
        await db.execute(select(func.count(MemoryModel.id)).where(where_clause))
    ).scalar_one()
    result = await db.execute(
        select(MemoryModel)
        .where(where_clause)
        .order_by(MemoryModel.is_pinned.desc(), MemoryModel.updated_at.desc(), MemoryModel.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = [_memory_payload(item) for item in result.scalars().all()]
    return BaseResponse.ok(data={"items": items, "total": int(total or 0), "page": page, "page_size": page_size})


@router.get("/retrieve", response_model=BaseResponse)
async def retrieve_memories(
    query: str = Query(default=""),
    dimension: str | None = None,
    project_id: int | None = None,
    user_id: int | None = None,
    session_id: str | None = None,
    limit: int = Query(default=10, ge=1, le=50),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> BaseResponse:
    """Retrieve memory using the same governed table used by Harness runtime."""

    from services.memory.multi_dimension_retriever import MemoryDimension as SearchDimension
    from services.memory.multi_dimension_retriever import MultiDimensionMemoryRetriever

    dimensions = None
    if dimension:
        dimensions = [SearchDimension(dimension)]
    result = await MultiDimensionMemoryRetriever(db).search(
        query_text=query,
        dimensions=dimensions,
        limit=limit,
        project_id=project_id,
        user_id=user_id if user_id is not None else getattr(current_user, "id", None),
        session_id=session_id,
    )
    return BaseResponse.ok(
        data={
            "items": [
                {
                    "id": item.id,
                    "memory_id": item.memory_id,
                    "dimension": item.dimension.value,
                    "memory_type": item.memory_type.value,
                    "domain": item.domain,
                    "content": item.content,
                    "metadata": item.metadata,
                    "created_at": item.created_at.isoformat() if item.created_at else None,
                    "updated_at": item.updated_at.isoformat() if item.updated_at else None,
                }
                for item in result.memories
            ],
            "total": result.total,
            "dimension_breakdown": result.dimension_breakdown,
        }
    )


@router.get("/stats", response_model=BaseResponse)
async def memory_stats(
    project_id: int | None = None,
    user_id: int | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> BaseResponse:
    """Return memory governance statistics."""

    conditions = [MemoryModel.is_active == True, MemoryModel.is_archived == False]  # noqa: E712
    if project_id is not None:
        conditions.append(MemoryModel.project_id == project_id)
    if user_id is not None:
        conditions.append(MemoryModel.user_id == user_id)
    where_clause = and_(*conditions)
    total = (await db.execute(select(func.count(MemoryModel.id)).where(where_clause))).scalar_one()
    pinned = (
        await db.execute(select(func.count(MemoryModel.id)).where(where_clause, MemoryModel.is_pinned == True))  # noqa: E712
    ).scalar_one()
    by_dimension = {
        row[0]: row[1]
        for row in (
            await db.execute(select(MemoryModel.dimension, func.count(MemoryModel.id)).where(where_clause).group_by(MemoryModel.dimension))
        ).all()
    }
    by_type = {
        row[0]: row[1]
        for row in (
            await db.execute(select(MemoryModel.memory_type, func.count(MemoryModel.id)).where(where_clause).group_by(MemoryModel.memory_type))
        ).all()
    }
    return BaseResponse.ok(
        data={
            "total": int(total or 0),
            "pinned": int(pinned or 0),
            "by_dimension": by_dimension,
            "by_type": by_type,
            "deepagents_memory_source": "/memory/AGENTS.md",
            "runtime_injection": "DeepAgents MemoryMiddleware",
        }
    )


@router.get("/dimensions", response_model=BaseResponse)
async def memory_dimensions() -> BaseResponse:
    return BaseResponse.ok(data=[item.value for item in MemoryDimension])


@router.get("/types", response_model=BaseResponse)
async def memory_types() -> BaseResponse:
    return BaseResponse.ok(data=[item.value for item in MemoryType])


@router.get("/{memory_id}", response_model=BaseResponse)
async def get_memory(memory_id: str) -> BaseResponse:
    item = await PersistentMemoryStore().get(memory_id)
    if item is None:
        raise HTTPException(status_code=404, detail="记忆不存在")
    return BaseResponse.ok(data=item)


@router.put("/{memory_id}", response_model=BaseResponse)
async def update_memory(
    memory_id: str,
    payload: UpdateMemoryRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> BaseResponse:
    values = payload.model_dump(exclude_unset=True)
    if not values:
        return BaseResponse.ok(data={"updated": False})
    if "is_active" in values and values["is_active"] is False:
        deleted = await PersistentMemoryStore().delete(memory_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="记忆不存在")
        return BaseResponse.ok(data={"updated": True})
    updated = await PersistentMemoryStore().update(
        memory_id,
        content=values.get("content"),
        context=values.get("context"),
        metadata=values.get("metadata"),
        tags=values.get("tags"),
        is_pinned=values.get("is_pinned"),
    )
    if not updated:
        raise HTTPException(status_code=404, detail="记忆不存在")
    return BaseResponse.ok(data={"updated": True})


@router.delete("/{memory_id}", response_model=BaseResponse)
async def delete_memory(memory_id: str) -> BaseResponse:
    deleted = await PersistentMemoryStore().delete(memory_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="记忆不存在")
    return BaseResponse.ok(data={"deleted": True})


@router.post("/batch-delete", response_model=BaseResponse)
async def batch_delete_memory(payload: dict[str, list[str]]) -> BaseResponse:
    ids = payload.get("ids") or []
    deleted = 0
    store = PersistentMemoryStore()
    for memory_id in ids:
        if await store.delete(str(memory_id)):
            deleted += 1
    return BaseResponse.ok(data={"deleted": deleted})


@router.post("/archive", response_model=BaseResponse)
async def archive_memory(
    days: int = Query(default=30, ge=0),
    dimension: str | None = None,
    memory_type: str | None = None,
) -> BaseResponse:
    archived = await PersistentMemoryStore().archive(
        days=days,
        dimension=MemoryDimension(dimension) if dimension else None,
        memory_type=MemoryType(memory_type) if memory_type else None,
    )
    return BaseResponse.ok(data={"archived": archived})

def _memory_payload(item: MemoryModel) -> dict[str, Any]:
    payload = item.to_dict()
    payload["deepagents_memory_source"] = "/memory/AGENTS.md"
    payload["runtime_injection"] = "DeepAgents MemoryMiddleware"
    return payload

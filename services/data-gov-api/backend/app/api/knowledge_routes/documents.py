"""文档抽取闭环：文档 → 分片 → 知识 → 本体 的下钻读取。

知识素材「文档资料」TAB 的逐层下钻与覆盖徽标都读这里。全部是确定性事实（分片数、
被引用分片数、逐分片产出的知识、以及经知识↔本体引用间接关联到的本体目标），
不触发任何模型调用，也不改变任何状态。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.deps import get_current_user
from app.models import DocumentChunk, User
from app.models.knowledge_v2 import ChunkEmbedding, KnowledgeSource
from app.services.authz.project_access import verify_project_access
from app.schemas_base import BaseResponse
from services.knowledge_index_policy import (
    VALID_INDEX_POLICIES,
    normalize_index_policy,
    resolve_source_index_policy,
)
from services.structured_document_parsers import parse_structured_document
from services.structured_fact_store import (
    count_facts,
    facts_summary,
    persist_parsed_facts,
    query_facts,
)
from services.knowledge_document_coverage import (
    DEFAULT_CHUNK_PAGE_SIZE,
    MAX_CHUNK_PAGE_SIZE,
    build_document_chunk_coverage,
    list_document_coverage,
)
from services.knowledge_retrieval_quality import retrieval_quality_summary
from services.knowledge_mining_ledger import mining_progress

router = APIRouter()


class IndexPolicyUpdateRequest(BaseModel):
    project_id: int = Field(..., description="项目 ID")
    index_policy: str = Field(..., description="full / selective / structured_only / none")
    reindex: bool = Field(
        False,
        description="是否清空该来源已有分片向量并标记待重建；默认只改策略，不销毁已有向量。",
    )


@router.get("/mining-ledger")
async def get_mining_ledger(
    project_id: int = Query(..., description="项目 ID"),
    document_limit: int = Query(200, ge=1, le=500, description="纳入统计的资料数量上限"),
    gap_chunk_limit: int = Query(50, ge=1, le=200, description="缺口清单里返回的分片数量上限"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """深挖账本 + 数据库权威覆盖 + 两者相减得到的缺口（页面只读展示「挖到哪了」）。

    账本是**工作产物**：分片/知识/依据的覆盖数字来自数据库，维度/判词/冲突/预算来自账本，
    `gap.unexplained_chunk_total` 是真正还差的。`gap.converged` 是事实，不是完成门禁。
    """
    await verify_project_access(project_id, current_user, db)
    return BaseResponse.ok(
        data=await mining_progress(
            db,
            project_id=project_id,
            document_limit=document_limit,
            gap_chunk_limit=gap_chunk_limit,
        )
    )


@router.get("/retrieval-quality")
async def get_retrieval_quality(
    project_id: int = Query(..., description="项目 ID"),
    days: int = Query(7, ge=1, le=90, description="统计最近多少天"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """检索质量：召回次数、零命中、被采纳率，以及两类漏法的样例。

    「采纳」是确定性事实（依据写入了某个分片，或按引用回读了它），不是模型自述。
    """
    await verify_project_access(project_id, current_user, db)
    return BaseResponse.ok(data=await retrieval_quality_summary(db, project_id=project_id, days=days))


@router.get("/documents")
async def list_knowledge_documents(
    project_id: int = Query(..., description="项目 ID"),
    limit: int = Query(100, ge=1, le=500, description="返回资料数量上限"),
    offset: int = Query(0, ge=0, description="资料分页起始偏移"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """文档级抽取覆盖总览：每份资料有多少分片、多少分片产出了知识。"""
    await verify_project_access(project_id, current_user, db)
    total = int(await db.scalar(
        select(func.count(KnowledgeSource.id)).where(KnowledgeSource.project_id == int(project_id))
    ) or 0)
    documents = await list_document_coverage(
        db,
        project_id=project_id,
        limit=limit,
        offset=offset,
    )
    returned = len(documents)
    return BaseResponse.ok(data={
        "documents": documents,
        "total": total,
        "offset": offset,
        "limit": limit,
        "truncated": offset + returned < total,
        "next_offset": offset + returned if offset + returned < total else None,
    })


@router.get("/documents/{source_id}/chunks")
async def get_knowledge_document_chunks(
    source_id: int,
    project_id: int = Query(..., description="项目 ID"),
    chunk_offset: int = Query(0, ge=0, description="分片起始偏移"),
    chunk_limit: int = Query(
        DEFAULT_CHUNK_PAGE_SIZE,
        ge=1,
        le=MAX_CHUNK_PAGE_SIZE,
        description="本页返回的分片数量",
    ),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """单份资料的分片级明细：每个分片产出了哪些知识、关联到哪些本体目标。"""
    await verify_project_access(project_id, current_user, db)
    payload = await build_document_chunk_coverage(
        db,
        project_id=project_id,
        source_id=source_id,
        chunk_offset=chunk_offset,
        chunk_limit=chunk_limit,
    )
    if not payload.get("found"):
        return BaseResponse.ok(
            data={"found": False, "source_id": source_id},
            message="未找到该资料",
        )
    return BaseResponse.ok(data=payload)


def _source_chunk_filter(source_id: int):
    return or_(
        DocumentChunk.document_id == f"knowledge-source-{int(source_id)}",
        DocumentChunk.source_ref["knowledge_source_id"].as_integer() == int(source_id),
    )


async def _load_source(db: AsyncSession, *, project_id: int, source_id: int) -> Optional[KnowledgeSource]:
    source = await db.get(KnowledgeSource, int(source_id))
    if source is None or int(getattr(source, "project_id", 0) or 0) != int(project_id):
        return None
    return source


@router.get("/documents/{source_id}/index-policy")
async def get_document_index_policy(
    source_id: int,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """读取来源的索引策略与当前向量覆盖量。"""
    await verify_project_access(project_id, current_user, db)
    source = await _load_source(db, project_id=project_id, source_id=source_id)
    if source is None:
        return BaseResponse.ok(data={"found": False, "source_id": source_id}, message="未找到该资料")
    chunk_filter = _source_chunk_filter(source_id)
    chunk_total = int(await db.scalar(
        select(func.count(DocumentChunk.id)).where(
            DocumentChunk.project_id == int(project_id), chunk_filter
        )
    ) or 0)
    vector_total = int(await db.scalar(
        select(func.count(ChunkEmbedding.id)).where(
            ChunkEmbedding.project_id == int(project_id),
            ChunkEmbedding.chunk_id.in_(
                select(DocumentChunk.id).where(
                    DocumentChunk.project_id == int(project_id), chunk_filter
                )
            ),
        )
    ) or 0)
    return BaseResponse.ok(data={
        "found": True,
        "source_id": int(source_id),
        "source_name": getattr(source, "source_name", None),
        "index_policy": resolve_source_index_policy(source),
        "valid_policies": sorted(VALID_INDEX_POLICIES),
        "chunk_total": chunk_total,
        "vector_total": vector_total,
    })


@router.put("/documents/{source_id}/index-policy")
async def update_document_index_policy(
    source_id: int,
    payload: IndexPolicyUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按来源设置索引策略；reindex=true 时清空该来源分片向量，等待后续重建。"""
    await verify_project_access(payload.project_id, current_user, db)
    source = await _load_source(db, project_id=payload.project_id, source_id=source_id)
    if source is None:
        return BaseResponse.ok(data={"found": False, "source_id": source_id}, message="未找到该资料")
    policy = normalize_index_policy(payload.index_policy, default="")
    if policy not in VALID_INDEX_POLICIES:
        return BaseResponse.fail(
            400,
            message=f"不支持的索引策略：{payload.index_policy}",
            error_code="invalid_index_policy",
        )
    metadata = dict(source.metadata_json or {})
    metadata["index_policy"] = policy
    source.metadata_json = metadata
    reindexed = 0
    if payload.reindex:
        chunk_ids = select(DocumentChunk.id).where(
            DocumentChunk.project_id == int(payload.project_id),
            _source_chunk_filter(source_id),
        )
        await db.execute(delete(ChunkEmbedding).where(
            ChunkEmbedding.project_id == int(payload.project_id),
            ChunkEmbedding.chunk_id.in_(chunk_ids),
        ))
        result = await db.execute(update(DocumentChunk).where(
            DocumentChunk.project_id == int(payload.project_id),
            _source_chunk_filter(source_id),
        ).values(embedding_id=None))
        reindexed = int(getattr(result, "rowcount", 0) or 0)
    await db.commit()
    return BaseResponse.ok(data={
        "found": True,
        "source_id": int(source_id),
        "index_policy": policy,
        "reindex": bool(payload.reindex),
        "reindexed_chunks": reindexed,
        "note": "策略已保存；已有向量不会自动生效，reindex=true 后需由后台索引补齐。",
    })


def _source_physical_path(source: KnowledgeSource, *, project_id: int) -> Path:
    metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
    file_path = str(metadata.get("file_path") or getattr(source, "source_uri", "") or "")
    if not file_path:
        raise ValueError("该来源没有可解析的文件路径")
    raw_path = Path(file_path)
    if raw_path.is_absolute():
        return raw_path
    storage_root = Path(settings.FILE_STORAGE_PATH or "./storage").resolve()
    for candidate in (
        storage_root / raw_path,
        storage_root / str(project_id) / "workspace" / raw_path,
        storage_root / str(project_id) / raw_path,
    ):
        if candidate.exists():
            return candidate
    return storage_root / raw_path


@router.post("/documents/{source_id}/structure/parse")
async def parse_document_structure(
    source_id: int,
    project_id: int = Query(..., description="项目 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """对机器结构化文件做确定性解析并持久化事实（不调用模型、不走向量）。"""
    await verify_project_access(project_id, current_user, db)
    source = await _load_source(db, project_id=project_id, source_id=source_id)
    if source is None:
        return BaseResponse.ok(data={"found": False, "source_id": source_id}, message="未找到该资料")
    try:
        physical = _source_physical_path(source, project_id=int(project_id))
        parsed = await asyncio.to_thread(
            parse_structured_document,
            physical,
            file_name=str(getattr(source, "source_name", "") or physical.name),
        )
        persisted = await persist_parsed_facts(
            db,
            project_id=int(project_id),
            source_id=int(source_id),
            parsed=parsed,
        )
        await db.commit()
    except Exception as exc:  # noqa: BLE001 - 显式回报解析失败
        return BaseResponse.fail(400, message=f"结构化解析失败：{exc}", error_code="structured_parse_failed")
    return BaseResponse.ok(data={
        "found": True,
        "source_id": int(source_id),
        "source_name": getattr(source, "source_name", None),
        "parser": persisted["parser"],
        "fact_total": persisted["fact_total"],
        "summary": persisted["summary"],
    })


@router.get("/documents/{source_id}/structure/facts")
async def list_document_structure_facts(
    source_id: int,
    project_id: int = Query(..., description="项目 ID"),
    fact_type: str = Query("all", description="事实类型；all 表示全部"),
    query: str = Query("", description="名称/路径模糊匹配"),
    limit: int = Query(20, ge=1, le=200, description="返回条数上限"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """读取已持久化的结构化事实；未解析时返回空并提示先解析。"""
    await verify_project_access(project_id, current_user, db)
    source = await _load_source(db, project_id=project_id, source_id=source_id)
    if source is None:
        return BaseResponse.ok(data={"found": False, "source_id": source_id}, message="未找到该资料")
    total = await count_facts(db, project_id=int(project_id), source_id=int(source_id))
    items = await query_facts(
        db,
        project_id=int(project_id),
        source_id=int(source_id),
        fact_type=fact_type,
        query=query,
        limit=limit,
    )
    return BaseResponse.ok(data={
        "found": True,
        "source_id": int(source_id),
        "source_name": getattr(source, "source_name", None),
        "fact_total": total,
        "counts": await facts_summary(db, project_id=int(project_id), source_id=int(source_id)),
        "items": items,
        "parsed": total > 0,
    })

"""Auto-split from adapters.py"""
from __future__ import annotations
import hashlib
import json
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import ArtifactBundle, DataSource, TableSchema
from services.knowledge_chunk_link import (
    LINK_SOURCE_EXPLICIT,
    LINK_SOURCE_EXPLICIT_UNVERIFIED,
    LINK_SOURCE_NONE,
    LINK_SOURCE_SNIPPET_REPAIRED,
    canonical_chunk_key,
    resolve_chunk_link,
)
from services.knowledge_semantic_indexer import KnowledgeSemanticIndexService, KnowledgeSemanticSearchService
from services.relationship_predicate_contract import (
    RelationshipPredicateContractError,
    normalize_relationship_predicate,
)
from services.ai_runtime.knowledge_scope import (
    normalize_knowledge_scope,
)

logger = logging.getLogger(__name__)

_LARGE_SCHEMA_TABLE_THRESHOLD = 20
_LARGE_SCHEMA_FIELD_THRESHOLD = 400


@dataclass(frozen=True, slots=True)
class KnowledgeEvidenceScope:
    project_id: int
    job_id: Optional[int]
    datasource_ids: tuple[int, ...]
    datasource_names: tuple[str, ...]
    file_ids: tuple[str, ...]
    knowledge_source_ids: tuple[int, ...]
    chunk_limit: int
    chunk_offset: int
    workspace_root: Optional[str]

    @property
    def has_explicit_file_scope(self) -> bool:
        return bool(self.file_ids)


def _knowledge_project_id(payload: Dict[str, Any], conversation: Any = None) -> int:
    return int(payload.get("project_id") or getattr(conversation, "project_id", 0) or 0)


def _knowledge_conversation_id(conversation: Any = None, session_id: str = "") -> str:
    return str(
        getattr(conversation, "conversation_id", None)
        or session_id
        or ""
    ).strip()


async def _resolve_existing_knowledge_extraction_job(
    db: AsyncSession,
    *,
    project_id: int,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[Any, Optional[str]]:
    from app.models.ai_runtime import ConversationSession
    from app.models.knowledge_v2 import KnowledgeExtractionJob

    explicit_job_id = _safe_int(payload.get("job_id"))
    related_job_id = None
    if (
        str(getattr(conversation, "related_entity_type", "") or "").strip().lower()
        == "knowledge_extraction_job"
    ):
        related_job_id = _safe_int(getattr(conversation, "related_entity_id", None))

    conversation_id = _knowledge_conversation_id(conversation, session_id)
    if not explicit_job_id and not related_job_id and conversation_id:
        conversation_row = (
            await db.execute(
                select(ConversationSession)
                .where(
                    ConversationSession.conversation_id == conversation_id,
                    ConversationSession.project_id == int(project_id),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if (
            conversation_row is not None
            and str(conversation_row.related_entity_type or "").strip().lower()
            == "knowledge_extraction_job"
        ):
            related_job_id = _safe_int(conversation_row.related_entity_id)

    job_id = explicit_job_id or related_job_id
    if job_id:
        job = await db.get(KnowledgeExtractionJob, int(job_id))
        if job is None:
            return None, "知识提取任务不存在"
        if int(job.project_id) != int(project_id):
            return None, "知识提取任务不属于当前项目"
        return job, None

    if conversation_id:
        job = (
            await db.execute(
                select(KnowledgeExtractionJob)
                .where(
                    KnowledgeExtractionJob.project_id == int(project_id),
                    KnowledgeExtractionJob.options_json["conversation_id"].as_string()
                    == conversation_id,
                )
                .order_by(KnowledgeExtractionJob.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if job is not None:
            return job, None
    return None, None


async def _conversation_knowledge_source_ids(
    db: AsyncSession,
    *,
    conversation: Any = None,
    session_id: str = "",
) -> List[int]:
    """从会话登记的范围取资料 id（知识提取入口把选择范围写进 related_entity）。"""
    conversation_id = str(
        getattr(conversation, "conversation_id", None) or session_id or ""
    ).strip()
    if not conversation_id:
        return []
    try:
        from app.models.ai_runtime import ConversationSession

        session = await db.scalar(
            select(ConversationSession).where(
                ConversationSession.conversation_id == conversation_id
            )
        )
    except Exception:
        return []
    if session is None or str(getattr(session, "related_entity_type", "") or "") != "knowledge_source":
        return []
    return _normalize_source_ids(
        [
            item
            for item in str(getattr(session, "related_entity_id", "") or "").split(",")
            if str(item).strip()
        ]
    )


async def _resolve_knowledge_evidence_scope(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[Optional[KnowledgeEvidenceScope], Optional[str]]:
    project_id = _knowledge_project_id(payload, conversation)
    if not project_id:
        return None, "缺少 project_id"

    job, job_error = await _resolve_existing_knowledge_extraction_job(
        db,
        project_id=int(project_id),
        payload=payload,
        conversation=conversation,
        session_id=session_id,
    )
    if job_error:
        return None, job_error
    job_id = int(job.id) if job is not None else None
    job_options: Dict[str, Any] = {}
    primary_source_id: Optional[int] = None
    if job is not None:
        job_options = dict(job.options_json or {})
        primary_source_id = _safe_int(job.source_id)

    explicit_tool_arg_keys = {
        str(item).strip()
        for item in (
            payload.get("_explicit_tool_arg_keys")
            if isinstance(payload.get("_explicit_tool_arg_keys"), list)
            else []
        )
        if str(item or "").strip()
    }
    model_scope_arg_keys = {
        "datasource_id",
        "datasource_ids",
        "selected_datasources",
        "knowledge_source_ids",
        "file_id",
        "file_ids",
        "attachment_id",
        "attachment_ids",
        "attachments",
        "files",
        "file_path",
        "object_key",
        "original_file_path",
        "workspace_path",
    }
    trusted_payload_scope = {
        key: value
        for key, value in payload.items()
        if key not in explicit_tool_arg_keys or key not in model_scope_arg_keys
    }
    file_ids = _unique_non_empty_strings([
        *_collect_file_ids(trusted_payload_scope),
        *_collect_file_ids(job_options),
    ])
    knowledge_source_ids = _normalize_source_ids([
        *_normalize_source_ids(trusted_payload_scope.get("knowledge_source_ids")),
        *_normalize_source_ids(job_options.get("knowledge_source_ids")),
        *([primary_source_id] if primary_source_id else []),
        # 会话登记的范围（知识提取入口创建会话时写入 related_entity）作为兜底：
        # Harness 工具调用不一定把 knowledge_source_ids 一路带回，不能因此丢来源。
        *await _conversation_knowledge_source_ids(db, conversation=conversation, session_id=session_id),
    ])
    requested_datasource_ids = _normalize_source_ids(
        [
            *_normalize_source_ids(trusted_payload_scope.get("datasource_id")),
            *_normalize_source_ids(trusted_payload_scope.get("datasource_ids")),
            *_normalize_source_ids(job_options.get("datasource_id")),
            *_normalize_source_ids(job_options.get("datasource_ids")),
            *[
                item.get("datasource_id")
                for item in (trusted_payload_scope.get("selected_datasources") or [])
                if isinstance(item, dict)
            ],
            *[
                item.get("datasource_id")
                for item in (job_options.get("selected_datasources") or [])
                if isinstance(item, dict)
            ],
        ]
    )
    requested_datasource_names = {
        str(item.get("name") or item.get("datasource_name") or "").strip().casefold()
        for item in [
            *(trusted_payload_scope.get("selected_datasources") or []),
            *(job_options.get("selected_datasources") or []),
        ]
        if isinstance(item, dict)
        and str(item.get("name") or item.get("datasource_name") or "").strip()
    }
    trusted_file_paths = _unique_non_empty_strings(
        [
            *_collect_file_paths(trusted_payload_scope),
            *_collect_file_paths(job_options),
        ]
    )
    has_explicit_source_scope = bool(
        file_ids
        or trusted_file_paths
        or knowledge_source_ids
        or requested_datasource_ids
        or requested_datasource_names
    )
    datasource_rows = list(
        (
            await db.execute(
                select(DataSource)
                .where(DataSource.project_id == int(project_id))
                .order_by(DataSource.id.asc())
            )
        ).scalars().all()
    )

    def config_selectors(datasource: Any) -> set[str]:
        config = datasource.config if isinstance(datasource.config, dict) else {}
        values = {
            config.get("file_id"),
            config.get("file_path"),
            config.get("object_key"),
            config.get("original_file_path"),
        }
        return {str(value).strip() for value in values if str(value or "").strip()}

    file_selector_values = set(file_ids)
    file_selector_values.update(trusted_file_paths)
    knowledge_source_datasource_ids: set[int] = set()
    if knowledge_source_ids:
        from app.models.knowledge_v2 import KnowledgeSource

        knowledge_source_rows = (
            await db.execute(
                select(KnowledgeSource).where(
                    KnowledgeSource.project_id == int(project_id),
                    KnowledgeSource.id.in_(knowledge_source_ids),
                )
            )
        ).scalars().all()
        for source in knowledge_source_rows:
            source_datasource_id = _safe_int(source.datasource_id)
            if source_datasource_id is not None:
                knowledge_source_datasource_ids.add(source_datasource_id)
            metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
            file_selector_values.update(_collect_file_paths(metadata))
            file_selector_values.update(_collect_file_ids(metadata))
    requested_datasource_ids = _normalize_source_ids(
        [*requested_datasource_ids, *knowledge_source_datasource_ids]
    )
    requested_datasource_id_set = set(requested_datasource_ids)
    resolved_datasources = [
        datasource
        for datasource in datasource_rows
        if int(datasource.id) in requested_datasource_id_set
        or str(datasource.name or "").strip().casefold() in requested_datasource_names
        or bool(config_selectors(datasource) & file_selector_values)
    ]
    if not has_explicit_source_scope:
        resolved_datasources = datasource_rows
    found_datasource_ids = {int(item.id) for item in resolved_datasources}
    missing_datasource_ids = sorted(set(requested_datasource_ids) - found_datasource_ids)
    if missing_datasource_ids:
        return None, "数据源不属于当前项目"
    datasource_ids = tuple(int(item.id) for item in resolved_datasources)
    datasource_names = tuple(
        str(item.name or "").strip()
        for item in resolved_datasources
        if str(item.name or "").strip()
    )
    requested_chunk_limit = _safe_int(payload.get("chunk_limit")) or 20
    requested_chunk_offset = max(0, _safe_int(payload.get("chunk_offset")) or 0)
    return KnowledgeEvidenceScope(
        project_id=int(project_id),
        job_id=job_id,
        datasource_ids=datasource_ids,
        datasource_names=datasource_names,
        file_ids=tuple(file_ids),
        knowledge_source_ids=tuple(knowledge_source_ids),
        chunk_limit=max(1, min(requested_chunk_limit, 100)),
        chunk_offset=requested_chunk_offset,
        workspace_root=str(payload.get("workspace_root") or "").strip() or None,
    ), None


async def _await_document_sources_ready(
    db: AsyncSession,
    *,
    project_id: int,
    source_ids: List[int],
    payload: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """知识提取读取前的就绪判定：以「分片是否存在」为准（2026-11-02 重写）。

    为什么改（真机证据 conv_84fe334ccf0f / project 651）：
    - 旧实现只等 `parse_status=parsing` 消失，并把「查不到的 id」也当成 parsing。
      模型把 datasource_id=759 当 source_id 传入 → 759 不是知识来源、状态永远查不到
      → `wait_for_document_sources_parsed` 一直等满 900s，最后报「文档仍在解析中」；
    - 而同一项目 `documents/summary` 已是 32 个分片、`document_chunks` 也有行，
      读取侧本来就能读到 32 片。状态回写与分片落库不同步，就出现了「已就绪却报解析中」。
    新口径与读取路径的归属判定一致（见 `_load_source_chunk_totals`）：
    1) id 先解析，查不到立即报错并列出本项目可用来源（不再空等）；
    2) 已有分片（document_chunks 有行 / metadata.chunks 非空）= 可读，不看 parse_status；
    3) 无分片且解析失败 → 如实报错并给替代动作；
    4) 无分片且仍在解析 → 等待；等待后仍以分片复核，超时错误同样给替代动作。
    """
    requested = _normalize_source_ids(list(source_ids))
    if not requested:
        return None
    from app.models.knowledge_v2 import KnowledgeSource
    from services.document_source_parse_service import (
        PARSE_STATUS_FAILED,
        source_parse_status,
        wait_for_document_sources_parsed,
    )

    rows = list(
        (
            await db.execute(
                select(KnowledgeSource)
                .where(
                    KnowledgeSource.project_id == int(project_id),
                    KnowledgeSource.id.in_(requested),
                )
                .execution_options(populate_existing=True)
            )
        ).scalars().all()
    )
    sources_by_id = {int(row.id): row for row in rows}
    missing = [source_id for source_id in requested if source_id not in sources_by_id]
    if missing:
        catalog = await _load_project_knowledge_source_catalog(
            db, project_id=int(project_id)
        )
        return _knowledge_sources_not_found_error(
            project_id=int(project_id), requested_ids=missing, catalog=catalog
        )

    chunk_totals = await _load_source_chunk_totals(
        db, project_id=int(project_id), sources=list(sources_by_id.values())
    )
    # 已有分片 = 可读：解析状态可能因后台任务回写滞后仍是 parsing，不能因此拦住读取。
    wait_ids = [
        source_id
        for source_id in requested
        if chunk_totals.get(source_id, 0) <= 0
        and source_parse_status(sources_by_id[source_id]) != PARSE_STATUS_FAILED
    ]
    wait_result: Optional[Dict[str, Any]] = None
    if wait_ids:
        callback = payload.get("runtime_progress_callback") if isinstance(payload, dict) else None
        wait_result = await wait_for_document_sources_parsed(
            db,
            project_id=int(project_id),
            source_ids=wait_ids,
            progress_callback=callback,
        )
        # 等待期间状态与分片可能不同步（worker 先写分片、后回写状态）：复核仍以分片为准。
        refreshed_rows = list(
            (
                await db.execute(
                    select(KnowledgeSource)
                    .where(
                        KnowledgeSource.project_id == int(project_id),
                        KnowledgeSource.id.in_(requested),
                    )
                    .execution_options(populate_existing=True)
                )
            ).scalars().all()
        )
        sources_by_id = {int(row.id): row for row in refreshed_rows}
        chunk_totals = await _load_source_chunk_totals(
            db, project_id=int(project_id), sources=list(sources_by_id.values())
        )
    unreadable = [
        source_id for source_id in requested if chunk_totals.get(source_id, 0) <= 0
    ]
    if not unreadable:
        return None
    return await _document_readiness_error(
        db,
        project_id=int(project_id),
        unreadable_ids=unreadable,
        sources_by_id=sources_by_id,
        chunk_totals=chunk_totals,
        wait_result=wait_result,
    )


async def adapter_load_knowledge_extraction_input(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """读取知识提取输入上下文。"""
    scope, scope_error = await _resolve_knowledge_evidence_scope(
        db,
        payload=payload,
        conversation=conversation,
        session_id=session_id,
    )
    if scope is None:
        return {"success": False, "error": scope_error}, "failed", False

    project_id = scope.project_id
    sources = []
    has_explicit_source_scope = bool(
        scope.file_ids or scope.knowledge_source_ids or scope.datasource_ids
    )
    knowledge_sources = []
    if has_explicit_source_scope:
        knowledge_sources = await _load_knowledge_source_evidence(
            db,
            project_id=int(project_id),
            datasource_ids=[],
            file_ids=list(scope.file_ids),
            source_ids=list(scope.knowledge_source_ids),
        )

    referenced_datasource_ids = _normalize_source_ids([
        item.get("datasource_id") for item in knowledge_sources
    ])
    requested_datasource_ids = _normalize_source_ids([
        *scope.datasource_ids,
        *referenced_datasource_ids,
    ])
    stmt = select(DataSource).where(DataSource.project_id == project_id)
    if requested_datasource_ids or has_explicit_source_scope:
        if requested_datasource_ids:
            stmt = stmt.where(DataSource.id.in_(requested_datasource_ids))
            datasources = list((await db.execute(stmt)).scalars().all())
        else:
            datasources = []
    else:
        datasources = list((await db.execute(stmt)).scalars().all())
    if requested_datasource_ids and not datasources:
        return {"success": False, "error": "数据源不属于当前项目"}, "failed", False
    datasource_ids = [int(item.id) for item in datasources]
    schemas_by_datasource = await _load_schema_evidence(db, datasource_ids)
    if not has_explicit_source_scope:
        knowledge_sources = await _load_knowledge_source_evidence(
            db,
            project_id=int(project_id),
            datasource_ids=datasource_ids,
            file_ids=[],
            source_ids=[],
        )
    resolved_source_ids = _normalize_source_ids([
        *scope.knowledge_source_ids,
        *[item.get("source_id") for item in knowledge_sources],
    ])
    readiness_error = await _await_document_sources_ready(
        db,
        project_id=int(project_id),
        source_ids=resolved_source_ids,
        payload=payload,
    )
    if readiness_error is not None:
        return readiness_error, "failed", False
    source_datasource_ids = _normalize_source_ids([
        item.get("datasource_id") for item in knowledge_sources
    ])
    chunk_datasource_ids = _normalize_source_ids([
        *source_datasource_ids,
        *scope.datasource_ids,
        *(
            datasource_ids
            if not scope.file_ids and not scope.knowledge_source_ids and not scope.datasource_ids
            else []
        ),
    ])
    source_file_ids = _unique_non_empty_strings([
        metadata.get("file_id") or (
            metadata.get("file", {}).get("file_id")
            if isinstance(metadata.get("file"), dict)
            else None
        )
        for item in knowledge_sources
        for metadata in [item.get("metadata") if isinstance(item.get("metadata"), dict) else {}]
    ])
    chunks, persisted_chunk_total = await _load_document_chunk_evidence(
        db,
        project_id=int(project_id),
        datasource_ids=chunk_datasource_ids,
        file_ids=_unique_non_empty_strings([*scope.file_ids, *source_file_ids]),
        knowledge_source_ids=resolved_source_ids,
        limit=scope.chunk_limit,
        offset=scope.chunk_offset,
    )
    files = await _load_file_evidence(
        db,
        project_id=int(project_id),
        file_ids=list(scope.file_ids),
        workspace_root=scope.workspace_root,
    )
    source_chunk_total = _knowledge_source_chunk_count(knowledge_sources)
    source_chunks = _knowledge_source_chunks(knowledge_sources, limit=scope.chunk_limit)
    if source_chunks:
        existing_chunk_identities = {
            identity
            for identity in (_document_chunk_identity(item) for item in chunks)
            if identity is not None
        }
        for chunk in source_chunks:
            if len(chunks) >= scope.chunk_limit:
                break
            identity = _document_chunk_identity(chunk)
            if identity is not None and identity in existing_chunk_identities:
                continue
            chunks.append(chunk)
            if identity is not None:
                existing_chunk_identities.add(identity)
    for datasource in datasources:
        schemas = schemas_by_datasource.get(int(datasource.id), [])
        sources.append({
            "datasource_id": datasource.id,
            "name": datasource.name,
            "type": datasource.type,
            "status": datasource.status,
            "config_summary": _safe_config_summary(datasource.config),
            "schema_count": len(schemas),
            "schemas": schemas,
        })
    explicit_attachments = _normalize_attachment_evidence(payload.get("attachments") or [])
    conversation_attachments = await _load_conversation_attachment_evidence(
            db,
            project_id=int(project_id),
            conversation=conversation,
            file_ids=list(scope.file_ids),
    )
    attachments = _merge_attachment_evidence(explicit_attachments, conversation_attachments)
    schema_inventory = _knowledge_input_schema_inventory(
        datasource_sources=sources,
        knowledge_sources=knowledge_sources,
    )
    public_knowledge_sources = [
        {
            **{
                key: value
                for key, value in source.items()
                if key != "content_preview"
            },
            "metadata": _compact_knowledge_source_metadata(source.get("metadata")),
        }
        for source in knowledge_sources
    ]
    datasource_evidence = [
        {
            key: source[key]
            for key in (
                "datasource_id",
                "name",
                "type",
                "status",
                "config_summary",
                "schema_count",
            )
            if source.get(key) not in (None, "", [], {})
        }
        for source in sources
    ]
    evidence = {
        "datasources": datasource_evidence,
        "knowledge_sources": public_knowledge_sources,
        "document_chunks": chunks,
        "files": files,
        "attachments": attachments,
    }
    # 状态/活动类字段的流程依据材料：结构化来源没有流程文档时，
    # 提取器据此生成「对象.状态」节点与流转候选（不推断、不编造）
    try:
        from services.flow_evidence import collect_flow_evidence

        flow_evidence = await collect_flow_evidence(
            db,
            project_id=int(project_id),
            datasource_ids=datasource_ids,
        )
        if flow_evidence:
            evidence["flow_evidence"] = flow_evidence
    except Exception as exc:
        logger.warning("knowledge input flow evidence collection failed: %s", exc)
    document_chunk_total = max(persisted_chunk_total, source_chunk_total, len(chunks))
    returned_source_ids = {
        int(item["source_id"])
        for item in knowledge_sources
        if _safe_int(item.get("source_id"))
    }
    requested_source_ids = list(scope.knowledge_source_ids)
    missing_source_ids = [
        source_id for source_id in requested_source_ids
        if source_id not in returned_source_ids
    ]
    truncated = document_chunk_total > len(chunks)
    evidence_coverage = {
        "complete": not missing_source_ids and not truncated,
        "requested_knowledge_source_ids": requested_source_ids,
        "missing_knowledge_source_ids": missing_source_ids,
        "knowledge_source_total": len(requested_source_ids) or len(knowledge_sources),
        "knowledge_source_returned": len(knowledge_sources),
        "document_chunk_total": document_chunk_total,
        "document_chunk_returned": len(chunks),
        "truncated": truncated,
    }
    input_source_count = len(sources) + len(knowledge_sources)
    corpus_and_existing = await _knowledge_corpus_and_existing_context(
        db,
        project_id=int(project_id),
        knowledge_source_ids=requested_source_ids or [
            int(source.id) for source in knowledge_sources if getattr(source, "id", None)
        ],
    )
    coverage_gap = corpus_and_existing["coverage_gap"]
    gap_fragment = (
        f"；本轮语料还有 {coverage_gap['uncited_chunk_total']} 个分片没被任何依据引用"
        if coverage_gap["uncited_chunk_total"]
        else "；本轮语料的分片都已被引用"
    )
    ledger_fragment = "已有账本" if corpus_and_existing["mining_ledger"]["exists"] else "还没有账本（第 0 遍要先建）"
    industry_fact = corpus_and_existing["industry_materials"]
    industry_fragment = (
        f"本项目已绑定 {industry_fact['project_bound_pack_total']} 个行业素材包"
        if industry_fact["project_bound_pack_total"]
        else (
            f"本项目还没绑定行业素材（平台 {industry_fact['platform_published_pack_total']} 个包可搜，"
            "第 0 遍先按行业/场景看一眼，有相关的问用户要不要引用）"
            if industry_fact["platform_published_pack_total"]
            else "平台当前没有已发布的行业素材包"
        )
    )
    return {
        "success": True,
        "project_id": project_id,
        "source_count": input_source_count,
        "evidence_scope": {
            "job_id": scope.job_id,
            "datasource_ids": datasource_ids,
            "datasource_names": list(scope.datasource_names),
            "file_ids": list(scope.file_ids),
            "knowledge_source_ids": requested_source_ids,
            "chunk_limit": scope.chunk_limit,
            "chunk_offset": scope.chunk_offset,
        },
        # 2026-10-28：大文档分片读取分页。Agent 按 next_offset 继续读，不要从头部反复读
        # 同一批（330kV 98k 片实测：只读头部 200 片导致覆盖率 0.01%）。
        "chunk_page": {
            "offset": scope.chunk_offset,
            "limit": scope.chunk_limit,
            "returned": len(chunks),
            "total": persisted_chunk_total,
            "next_offset": (
                scope.chunk_offset + len(chunks)
                if scope.chunk_offset + len(chunks) < persisted_chunk_total
                else None
            ),
        },
        "evidence": evidence,
        "evidence_coverage": evidence_coverage,
        "schema_inventory": schema_inventory,
        # 存量 ≠ 本轮：两者必须分开报，否则模型会把上一轮的成果当成本轮的提取结果
        "existing_knowledge": corpus_and_existing["existing_knowledge"],
        "corpus": corpus_and_existing["corpus"],
        "mining_ledger": corpus_and_existing["mining_ledger"],
        "coverage_gap": coverage_gap,
        "industry_materials": industry_fact,
        "response_projection": "compact",
        "summary": (
            f"已读取 {input_source_count} 个知识提取输入源、{len(chunks)} 个文档分块、"
            f"{len(files)} 个文件线索、{len(attachments)} 个附件线索"
            f"{gap_fragment}；{ledger_fragment}；{industry_fragment}。"
            "注意：existing_knowledge 是**项目存量**（往轮与其它入口的成果），不是本轮产出。"
        ),
        "display": {
            "title": "读取知识提取上下文",
            "summary": (
                f"已读取 {input_source_count} 个输入源、{len(chunks)} 个文档分块；"
                f"{coverage_gap['uncited_chunk_total']} 个分片待收口"
            ),
            "highlights": [
                f"{input_source_count} 个输入源",
                f"{len(chunks)} 个文档分块",
                f"未引用分片 {coverage_gap['uncited_chunk_total']}",
                "已有账本" if corpus_and_existing["mining_ledger"]["exists"] else "账本未建",
                (
                    f"已绑定 {industry_fact['project_bound_pack_total']} 个行业素材包"
                    if industry_fact["project_bound_pack_total"]
                    else f"行业素材未绑定（{industry_fact['platform_published_pack_total']} 个可搜）"
                ),
            ],
            "metrics": {
                "source_count": input_source_count,
                "chunk_count": len(chunks),
                "file_count": len(files),
                "attachment_count": len(attachments),
                "table_count": schema_inventory["table_count"],
                "field_count": schema_inventory["field_count"],
                "uncited_chunk_total": coverage_gap["uncited_chunk_total"],
                "ledger_exists": corpus_and_existing["mining_ledger"]["exists"],
                "industry_pack_total": industry_fact["platform_published_pack_total"],
                "industry_bound_total": industry_fact["project_bound_pack_total"],
            },
            "action_links": [],
        },
    }, "completed", True


async def _knowledge_corpus_and_existing_context(
    db: AsyncSession,
    *,
    project_id: int,
    knowledge_source_ids: list[int],
) -> Dict[str, Any]:
    """把「项目存量知识 / 本轮语料 / 账本有无 / 覆盖缺口」分开算清楚。

    为什么必须分开（2026-09-19 复盘教训）：上一轮的存量知识会被模型误当成本轮成果，
    于是它在"库里有 21 个对象"的前提下宣称"本轮完整提取"，却一条都没写；覆盖缺口也
    因为没有一个明确的待收口清单被一句"那是另一个层面"解释掉。
    """
    from services.knowledge_document_coverage import list_document_coverage
    from services.knowledge_mining_ledger import load_ledger
    from app.models.knowledge_v2 import (
        KnowledgeEvidence,
        KnowledgeFlow,
        KnowledgeObject,
        KnowledgeRelation,
        KnowledgeRule,
        KnowledgeTerm,
    )

    documents = await list_document_coverage(
        db,
        project_id=int(project_id),
        source_ids=knowledge_source_ids or None,
        limit=200,
        include_uncited_indexes=True,
        # 父块（章节）汇总与分片清单同源一次算出：账本按父块记账，抽取按分片落位
        include_parents=True,
    )
    corpus_documents: list[Dict[str, Any]] = []
    parents: list[Dict[str, Any]] = []
    coverage: Dict[str, Any] = {}
    for document in documents:
        source_id = int(document.get("source_id") or 0)
        corpus_documents.append(
            {
                "source_id": source_id,
                "source_name": document.get("source_name"),
                "chunk_total": int(document.get("chunk_total") or 0),
                "parent_total": int(document.get("parent_total") or 0),
                "cited_chunk_total": int((document.get("coverage") or {}).get("cited_chunk_total") or 0),
                "uncited_chunk_total": int((document.get("coverage") or {}).get("uncited_chunk_total") or 0),
                "uncited_chunk_indexes": list(document.get("uncited_chunk_indexes") or [])[:50],
                "knowledge_total": int((document.get("coverage") or {}).get("knowledge_total") or 0),
            }
        )
        for parent in document.get("parents") or []:
            parents.append({"source_id": source_id, **parent})
    for key in (
        "chunk_total",
        "cited_chunk_total",
        "uncited_chunk_total",
        "knowledge_total",
        "knowledge_linked_total",
        "evidence_total",
        "evidence_without_chunk_link",
    ):
        coverage[key] = sum(
            int((document.get("coverage") or {}).get(key) or 0) for document in documents
        )
    coverage["document_total"] = len(documents)
    coverage["parent_total"] = len(parents)

    counts = await _project_knowledge_counts(
        db,
        int(project_id),
        KnowledgeObject=KnowledgeObject,
        KnowledgeTerm=KnowledgeTerm,
        KnowledgeRule=KnowledgeRule,
        KnowledgeRelation=KnowledgeRelation,
        KnowledgeFlow=KnowledgeFlow,
    )
    latest_evidence = (
        await db.execute(
            select(func.max(KnowledgeEvidence.created_at)).where(
                KnowledgeEvidence.project_id == int(project_id)
            )
        )
    ).scalar()
    ledger = await load_ledger(db, project_id=int(project_id))
    ledger_counts = ledger.get("sections") if isinstance(ledger.get("sections"), dict) else {}
    uncited_total = int(coverage.get("uncited_chunk_total") or 0)
    explained = 0
    deferred = 0
    for note in ledger_counts.get("chunk_notes") or []:
        if not isinstance(note, dict):
            continue
        if str(note.get("verdict") or "") == "no_business_info":
            explained += 1
        elif str(note.get("verdict") or "") == "deferred":
            deferred += 1
    return {
        "existing_knowledge": {
            "scope": "项目存量（往轮与其它入口的结果），不是本轮产出",
            "counts": counts,
            "latest_evidence_at": latest_evidence.isoformat() if latest_evidence else None,
            "note": (
                "这些条目在本轮开始前就存在。**不要把它们当成本轮的提取成果**；"
                "本轮只报你实际提交并保存的内容（工具结果里的 created/merged 计数）。"
            ),
        },
        "corpus": {
            "scope": "本轮待处理的语料（逐文档的分片与引用情况）",
            "document_total": len(corpus_documents),
            "documents": corpus_documents,
            "parents": parents,
            "note": (
                "`parents` 是父块（章节）级记账单元：收敛按父块收口，逐块抽取仍用分片；"
                "`uncited_chunk_indexes` 是尚未被任何依据引用的分片。"
            ),
        },
        "mining_ledger": {
            "exists": bool(ledger.get("exists")),
            "revision": int(ledger.get("revision") or 0),
            "updated_at": ledger.get("updated_at"),
            "sections": {
                key: (
                    len(ledger_counts.get(key) or [])
                    if isinstance(ledger_counts.get(key), list)
                    else bool(ledger_counts.get(key))
                )
                for key in ("dimensions", "matrix", "chunk_notes", "conflicts", "gaps", "budget")
            },
            "note": (
                "账本是跨会话的深挖工作稿：第 0 遍先读回，没有就先建（维度 + 收敛判据 + 预算）；"
                "每遍收尾按段写回。"
            ),
        },
        "coverage_gap": {
            "uncited_chunk_total": uncited_total,
            "explained_absent_chunk_total": explained,
            "deferred_chunk_total": deferred,
            "unexplained_chunk_total": max(0, uncited_total - explained - deferred),
            "parent_total": int(coverage.get("parent_total") or 0),
            "coverage": coverage,
            "note": (
                "这是**只暴露不设门禁**的缺口事实：收敛前每个分片要么被引用、要么在账本里"
                "判为无业务信息并写明理由。数字来自数据库，解释由你给。"
            ),
        },
        "industry_materials": await _industry_materials_fact(
            db, project_id=int(project_id)
        ),
    }


async def _industry_materials_fact(
    db: AsyncSession, *, project_id: int
) -> Dict[str, Any]:
    """行业素材的事实面：平台有多少包、本项目绑了几个（只报事实，不替用户决定）。

    为什么放在输入面：实测（会话 `conv_db8d55c12f4e`）提取轮 36 次工具调用里一次都没看
    行业素材包，直到用户自己开口问。Skill 已要求"第 0 遍先看一眼"，这里把"有没有得看"
    这个事实摆在同一次输入里——但它只是事实，**引用与否仍由用户决定**。
    """
    from app.models.industry_knowledge import (
        IndustryKnowledgePack,
        ProjectIndustryPackBinding,
    )

    platform_pack_total = int(
        await db.scalar(
            select(func.count(IndustryKnowledgePack.id)).where(
                IndustryKnowledgePack.status == "published"
            )
        )
        or 0
    )
    bindings = (
        await db.execute(
            select(ProjectIndustryPackBinding).where(
                ProjectIndustryPackBinding.project_id == int(project_id)
            )
        )
    ).scalars().all()
    bound = [
        {
            "pack_id": int(item.pack_id),
            "enabled": bool(item.enabled),
            "priority": int(getattr(item, "priority", 0) or 0),
        }
        for item in bindings
    ]
    if bindings:
        note = (
            "本项目已绑定行业素材：先读一眼它的候选语义（校准维度族与命名口径），"
            "它是候选参考、不是项目事实，冲突时以项目依据为准并记录冲突。"
        )
    elif platform_pack_total:
        note = (
            "本项目还没绑定任何行业素材，平台上还有 "
            f"{platform_pack_total} 个已发布素材包可搜。**第 0 遍应按项目行业/场景浏览一次**"
            "（覆盖范围与样例判断相关性，别只看包名）；有相关且未绑定的，用提问工具把"
            "「相关在哪、能补什么、要不要引用」问给用户——**引用与否由用户决定**，"
            "用户没表态就不引用。确实没有相关的就不用问。"
        )
    else:
        note = "平台上当前没有已发布的行业素材包，本轮不必在这上面花时间。"
    return {
        "platform_published_pack_total": platform_pack_total,
        "project_bound_pack_total": len(bound),
        "project_bound_packs": bound,
        "note": note,
    }


async def _industry_materials_compact_fact(
    db: AsyncSession, *, project_id: int
) -> Dict[str, Any]:
    """盘点项目语义资产时要一并看到的行业素材事实（绑定数 + 包名 + 下一步契约）。

    `_industry_materials_fact` 是提取输入面的完整事实；这里给「读项目知识资产」
    这类盘点入口一份紧凑版：只多一行事实 + 一句"引用与否问用户"，不诱导绑定。
    """

    fact = await _industry_materials_fact(db, project_id=project_id)
    bound_pack_ids = [
        int(item.get("pack_id") or 0)
        for item in (fact.get("project_bound_packs") or [])
        if int(item.get("pack_id") or 0)
    ]
    bound_packs: list[Dict[str, Any]] = []
    if bound_pack_ids:
        from app.models.industry_knowledge import IndustryKnowledgePack

        rows = (
            await db.execute(
                select(IndustryKnowledgePack).where(
                    IndustryKnowledgePack.id.in_(bound_pack_ids)
                )
            )
        ).scalars().all()
        bound_packs = [
            {
                "pack_id": int(row.id),
                "name": str(row.name or ""),
                "industry_id": str(getattr(row, "industry_id", "") or ""),
                "status": str(row.status or ""),
            }
            for row in rows
        ]
    return {
        "platform_published_pack_total": int(fact.get("platform_published_pack_total") or 0),
        "project_bound_pack_total": int(fact.get("project_bound_pack_total") or 0),
        "project_bound_packs": bound_packs,
        "note": str(fact.get("note") or ""),
        "next_step_contract": (
            "有相关行业素材时，用提问能力把「相关在哪、能补什么、要不要引用」问给用户；"
            "用户没表态就不引用，也不要因为看起来相关就自行绑定或采纳。"
        ),
    }


async def _record_read_progress(
    db: AsyncSession,
    *,
    project_id: int,
    conversation: Any,
    session_id: str,
    chunks: List[Dict[str, Any]],
) -> None:
    """把 read_knowledge 实际返回的分片窗口写进账本 budget（只记读取事实）。"""
    grouped: Dict[int, List[int]] = {}
    for chunk in chunks:
        source_ref = chunk.get("source_ref") if isinstance(chunk.get("source_ref"), dict) else {}
        source_id = _safe_int(chunk.get("source_id") or source_ref.get("knowledge_source_id"))
        chunk_index = _safe_int(chunk.get("chunk_index"))
        if source_id is None or chunk_index is None:
            continue
        grouped.setdefault(int(source_id), []).append(int(chunk_index))
    if not grouped:
        return
    from services.knowledge_mining_ledger import record_read_range

    owner = _knowledge_conversation_id(conversation, session_id)
    for source_id, indexes in grouped.items():
        try:
            await record_read_range(
                db,
                project_id=int(project_id),
                source_id=int(source_id),
                chunk_indexes=indexes,
                owner=owner,
            )
        except Exception:  # 读取进度是旁路，不得影响读取结果
            logger.warning("record read progress failed source_id=%s", source_id, exc_info=True)


async def adapter_read_knowledge(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """读取已抽取知识素材，支持清单、详情和依据片段三层上下文。"""
    project_id = _knowledge_project_id(payload, conversation)
    if not project_id:
        return {"success": False, "error": "缺少 project_id"}, "failed", False
    mode = str(payload.get("mode") or "inventory").strip().lower()
    if mode == "duplicates":
        # 知识重复体检统一从读知识入口进入，不再单独暴露 inspect_knowledge_duplicates。
        return await adapter_inspect_knowledge_duplicates(
            db,
            payload={**payload, "project_id": int(project_id)},
            conversation=conversation,
            session_id=session_id,
        )
    if mode == "search":
        return await _search_project_knowledge(
            db,
            payload={**payload, "project_id": int(project_id)},
            conversation=conversation,
            session_id=session_id,
        )
    if mode not in {"inventory", "detail", "evidence"}:
        mode = "inventory"
    requested_types = _normalize_knowledge_types(payload.get("knowledge_types"))
    requested_ids = _normalize_knowledge_id_filter(payload.get("knowledge_ids") or payload.get("ids"))
    source_chunk_refs = _normalize_source_chunk_refs(payload.get("source_chunk_refs"))
    # 2026-11-02：先把模型给的数字按语义解析成知识来源 ID（真机 conv_84fe334ccf0f：
    # 模型把 datasource_id=759 当 source_id 传，旧实现把它当不存在的来源 → 空等 900s）。
    direct_requested_ids = _normalize_source_ids(payload.get("source_ids"))
    single_requested_ids = _normalize_source_ids(payload.get("source_id"))
    scope_requested_ids = _normalize_source_ids(payload.get("knowledge_source_ids"))
    source_id_resolution: List[Dict[str, Any]] = []
    resolution_map: Dict[int, int] = {}
    if direct_requested_ids or single_requested_ids or scope_requested_ids:
        resolution_notes, unresolved_ids, catalog = await _resolve_requested_knowledge_source_ids(
            db,
            project_id=int(project_id),
            requested_ids=[
                *direct_requested_ids,
                *single_requested_ids,
                *scope_requested_ids,
            ],
        )
        if unresolved_ids:
            # 解析不到就立即报错并附可用来源清单，不再让模型自己猜 id。
            return _knowledge_sources_not_found_error(
                project_id=int(project_id),
                requested_ids=unresolved_ids,
                catalog=catalog,
            ), "failed", False
        source_id_resolution = resolution_notes
        resolution_map = {
            int(item["requested_id"]): int(item["resolved_source_id"])
            for item in resolution_notes
        }

    def _resolved_ids(values: List[int]) -> List[int]:
        resolved_values: List[int] = []
        for value in values:
            resolved_value = resolution_map.get(int(value), int(value))
            if resolved_value not in resolved_values:
                resolved_values.append(resolved_value)
        return resolved_values

    direct_source_ids = _resolved_ids([*direct_requested_ids, *single_requested_ids])
    scope_source_ids = _resolved_ids(scope_requested_ids)
    direct_source_only = bool(source_chunk_refs or direct_source_ids) and not requested_types and not requested_ids
    limit = max(1, min(int(payload.get("limit") or 50), 200))
    include_attributes = mode in {"detail", "evidence"}
    include_evidence_refs = mode == "evidence"
    include_source_chunks = mode == "evidence"
    chunk_limit = max(1, min(int(payload.get("chunk_limit") or 20), 100))
    chunk_offset = max(0, int(payload.get("chunk_offset") or 0))

    readiness_error = await _await_document_sources_ready(
        db,
        project_id=int(project_id),
        source_ids=_normalize_source_ids([*direct_source_ids, *scope_source_ids]),
        payload=payload,
    )
    if readiness_error is not None:
        return readiness_error, "failed", False

    try:
        from app.models.knowledge_v2 import (
            KnowledgeEvidence,
            KnowledgeFlow,
            KnowledgeObject,
            KnowledgeObjectAttribute,
            KnowledgeRelation,
            KnowledgeRule,
            KnowledgeSource,
            KnowledgeTerm,
        )

        counts = await _read_knowledge_counts(
            db,
            project_id=int(project_id),
            models={
                "objects": KnowledgeObject,
                "relations": KnowledgeRelation,
                "rules": KnowledgeRule,
                "terms": KnowledgeTerm,
                "flows": KnowledgeFlow,
            },
        )
        if direct_source_only:
            object_rows, relation_rows, term_rows, rule_rows, flow_rows = [], [], [], [], []
        else:
            object_rows = await _read_knowledge_rows(
                db,
                model=KnowledgeObject,
                project_id=int(project_id),
                kind="object",
                requested_types=requested_types,
                requested_ids=requested_ids,
                limit=limit,
            )
            relation_rows = await _read_knowledge_rows(
                db,
                model=KnowledgeRelation,
                project_id=int(project_id),
                kind="relation",
                requested_types=requested_types,
                requested_ids=requested_ids,
                limit=limit,
            )
            term_rows = await _read_knowledge_rows(
                db,
                model=KnowledgeTerm,
                project_id=int(project_id),
                kind="term",
                requested_types=requested_types,
                requested_ids=requested_ids,
                limit=limit,
            )
            rule_rows = await _read_knowledge_rows(
                db,
                model=KnowledgeRule,
                project_id=int(project_id),
                kind="rule",
                requested_types=requested_types,
                requested_ids=requested_ids,
                limit=limit,
            )
            flow_rows = await _read_knowledge_rows(
                db,
                model=KnowledgeFlow,
                project_id=int(project_id),
                kind="flow",
                requested_types=requested_types,
                requested_ids=requested_ids,
                limit=limit,
            )
        object_ids = [int(item.id) for item in object_rows]
        object_name_by_id = {
            int(item.id): str(item.display_name or item.canonical_name or "")
            for item in object_rows
        }
        relation_object_ids = {
            int(row.subject_object_id)
            for row in relation_rows
            if row.subject_object_id is not None
        } | {
            int(row.object_object_id)
            for row in relation_rows
            if row.object_object_id is not None
        }
        missing_relation_object_ids = sorted(relation_object_ids - set(object_name_by_id))
        if missing_relation_object_ids:
            related_objects = (
                await db.execute(
                    select(KnowledgeObject).where(KnowledgeObject.id.in_(missing_relation_object_ids))
                )
            ).scalars().all()
            object_name_by_id.update({
                int(item.id): str(item.display_name or item.canonical_name or "")
                for item in related_objects
            })
        attributes_by_object: dict[int, list[list[Any]]] = {}
        attribute_ids_by_object: dict[int, list[int]] = {}
        attribute_counts_by_object: dict[int, int] = {}
        if object_ids:
            attribute_count_rows = (
                await db.execute(
                    select(KnowledgeObjectAttribute.object_id, func.count(KnowledgeObjectAttribute.id))
                    .where(KnowledgeObjectAttribute.object_id.in_(object_ids))
                    .group_by(KnowledgeObjectAttribute.object_id)
                )
            ).all()
            attribute_counts_by_object = {
                int(object_id): int(count or 0)
                for object_id, count in attribute_count_rows
            }
        if include_attributes and object_ids:
            attributes = (
                await db.execute(
                    select(KnowledgeObjectAttribute)
                    .where(KnowledgeObjectAttribute.object_id.in_(object_ids))
                    .order_by(KnowledgeObjectAttribute.id.asc())
                )
            ).scalars().all()
            for attr in attributes:
                attributes_by_object.setdefault(int(attr.object_id), []).append(_serialize_knowledge_attribute(attr))
                attribute_ids_by_object.setdefault(int(attr.object_id), []).append(int(attr.id))
        evidence_by_ref: dict[tuple[str, int], list[dict[str, Any]]] = {}
        source_ids: set[int] = set()
        if include_evidence_refs or include_source_chunks:
            ref_pairs = _knowledge_ref_pairs(
                objects=object_rows,
                relations=relation_rows,
                terms=term_rows,
                rules=rule_rows,
                flows=flow_rows,
            )
            if ref_pairs:
                evidence_rows = (
                    await db.execute(
                        select(KnowledgeEvidence)
                        .where(
                            KnowledgeEvidence.project_id == int(project_id),
                            KnowledgeEvidence.knowledge_type.in_(sorted({kind for kind, _id in ref_pairs})),
                        )
                        .order_by(KnowledgeEvidence.id.asc())
                    )
                ).scalars().all()
                ref_pair_set = set(ref_pairs)
                for evidence in evidence_rows:
                    key = (str(evidence.knowledge_type), int(evidence.knowledge_id))
                    if key not in ref_pair_set:
                        continue
                    serialized = _serialize_knowledge_evidence(evidence)
                    evidence_by_ref.setdefault(key, []).append(serialized)
                    if evidence.source_id:
                        source_ids.add(int(evidence.source_id))
        source_chunks: list[dict[str, Any]] = []
        if include_source_chunks and source_ids:
            source_rows = (
                await db.execute(
                    select(KnowledgeSource)
                    .where(KnowledgeSource.project_id == int(project_id), KnowledgeSource.id.in_(sorted(source_ids)))
                    .order_by(KnowledgeSource.id.asc())
                )
            ).scalars().all()
            source_chunks = _knowledge_source_rows_to_chunks(source_rows, limit=chunk_limit)
        direct_source_chunks, unresolved_source_refs = await _load_direct_document_chunk_refs(
            db,
            project_id=int(project_id),
            source_chunk_refs=source_chunk_refs,
            limit=chunk_limit,
        )
        (
            direct_material_chunks,
            unresolved_source_ids,
            direct_material_chunk_total,
        ) = await _load_direct_knowledge_source_chunks(
            db,
            project_id=int(project_id),
            source_ids=direct_source_ids,
            limit=chunk_limit,
            offset=chunk_offset,
        )
        unresolved_source_refs.extend(unresolved_source_ids)
        # 「按引用回读」= 采纳的确定性信号：之前返回过这些分片的召回算被采用
        try:
            from services.knowledge_retrieval_quality import mark_adopted_by_chunk_refs

            adopted_refs = [*source_chunk_refs]
            if direct_source_ids:
                adopted_refs.extend(f"knowledge_source:{value}" for value in direct_source_ids)
            if adopted_refs:
                await mark_adopted_by_chunk_refs(
                    db,
                    project_id=int(project_id),
                    chunk_refs=adopted_refs,
                )
        except Exception as exc:
            logger.warning("mark retrieval adoption by chunk refs failed: %s", exc)
        source_chunks = _deduplicate_source_chunks([
            *direct_source_chunks,
            *direct_material_chunks,
            *source_chunks,
        ])[:chunk_limit]
        if mode == "evidence" and source_chunks:
            await _record_read_progress(
                db,
                project_id=int(project_id),
                conversation=conversation,
                session_id=session_id,
                chunks=source_chunks,
            )
        objects = [
            _serialize_knowledge_object(
                row,
                mode=mode,
                attributes=attributes_by_object.get(int(row.id), []),
                attribute_ids=attribute_ids_by_object.get(int(row.id), []),
                attribute_count=attribute_counts_by_object.get(int(row.id), 0),
                evidence_refs=evidence_by_ref.get(("object", int(row.id)), []),
            )
            for row in object_rows
        ]
        relations = [
            _serialize_knowledge_relation(
                row,
                object_name_by_id=object_name_by_id,
                mode=mode,
                evidence_refs=evidence_by_ref.get(("relation", int(row.id)), []),
            )
            for row in relation_rows
        ]
        terms = [
            _serialize_knowledge_term(
                row,
                mode=mode,
                evidence_refs=evidence_by_ref.get(("term", int(row.id)), []),
            )
            for row in term_rows
        ]
        rules = [
            _serialize_knowledge_rule(
                row,
                mode=mode,
                evidence_refs=evidence_by_ref.get(("rule", int(row.id)), []),
            )
            for row in rule_rows
        ]
        flows = [
            _serialize_knowledge_flow(
                row,
                mode=mode,
                evidence_refs=evidence_by_ref.get(("flow", int(row.id)), []),
            )
            for row in flow_rows
        ]
    except Exception:
        logger.exception("read_knowledge failed")
        counts = {"objects": 0, "relations": 0, "rules": 0, "terms": 0, "flows": 0}
        objects, relations, terms, rules, flows, source_chunks = [], [], [], [], [], []
        unresolved_source_refs = [
            *source_chunk_refs,
            *(f"knowledge_source:{source_id}" for source_id in direct_source_ids),
        ]
        direct_material_chunks = []
        direct_material_chunk_total = 0
    result = {
        "success": True,
        "project_id": project_id,
        "mode": mode,
        "counts": counts,
        "objects": objects,
        "relations": relations,
        "terms": terms,
        "rules": rules,
        "flows": flows,
        "source_chunks": source_chunks,
        "unresolved_source_refs": unresolved_source_refs,
        "summary": f"已读取项目知识素材：对象 {counts.get('objects', 0)}、关系 {counts.get('relations', 0)}、术语 {counts.get('terms', 0)}、规则 {counts.get('rules', 0)}、流程 {counts.get('flows', 0)}。",
    }
    if mode == "inventory":
        rows_by_type = {
            "objects": objects,
            "relations": relations,
            "terms": terms,
            "rules": rules,
            "flows": flows,
        }
        singular_by_type = {
            "objects": "object",
            "relations": "relation",
            "terms": "term",
            "rules": "rule",
            "flows": "flow",
        }
        result["type_pages"] = {
            key: {
                "returned": len(rows),
                "total": int(counts.get(key, 0)),
                "truncated": len(rows) < int(counts.get(key, 0)),
            }
            for key, rows in rows_by_type.items()
            if not requested_types or singular_by_type[key] in requested_types
        }
        # 项目级语义资产不只知识层：行业素材的绑定事实也要在这里出现。
        # 设计取舍（2026-09-19 真机验证）：行业素材原来只在「知识提取输入面」工具的
        # 返回值里，模型盘点存量时读的是本工具，于是整轮都不知道项目绑了行业包、
        # 更不会问用户要不要引用。事实放进"读项目语义资产"这个天然入口，
        # 由工具契约承载，而不是往系统提示词里塞提醒。
        industry = await _industry_materials_compact_fact(db, project_id=int(project_id))
        result["industry_materials"] = industry
        if industry.get("project_bound_pack_total") or industry.get("platform_published_pack_total"):
            result["summary"] = (
                f"{result['summary']}"
                f"行业素材：本项目已绑定 {industry.get('project_bound_pack_total', 0)} 个包，"
                f"平台共 {industry.get('platform_published_pack_total', 0)} 个已发布包；"
                "有相关的先用提问能力问用户是否引用（用户没表态就不引用）。"
            )
    # 2026-11-02：id 宽容解析结果必须回给模型，否则它不知道自己传的 datasource_id
    # 已被换成哪个知识来源（真机 conv_84fe334ccf0f 的失败点就在这类语义混淆）。
    if source_id_resolution:
        result["source_id_resolution"] = source_id_resolution
        result["resolved_source_ids"] = [
            int(item["resolved_source_id"]) for item in source_id_resolution
        ]
        first_resolution = source_id_resolution[0]
        result["resolved_from"] = first_resolution["resolved_from"]
        result["resolved_source_id"] = int(first_resolution["resolved_source_id"])
        if first_resolution["resolved_from"] != KNOWLEDGE_RESOLVED_FROM_SOURCE_ID:
            result["summary"] = (
                f"{result['summary']}"
                f"（请求的 source_id={first_resolution['requested_id']} 已按 "
                f"{first_resolution['resolved_from']} 解析为 "
                f"resolved_source_id={first_resolution['resolved_source_id']}）"
            )
    if direct_source_ids:
        next_offset = chunk_offset + len(direct_material_chunks)
        result["source_chunk_page"] = {
            "offset": chunk_offset,
            "limit": chunk_limit,
            "returned": len(direct_material_chunks),
            "total": direct_material_chunk_total,
            "truncated": next_offset < direct_material_chunk_total,
            "next_offset": next_offset if next_offset < direct_material_chunk_total else None,
        }
    return result, "completed", True


async def adapter_inspect_document_extraction_coverage(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """文档抽取覆盖事实：分片级覆盖、未引用分片清单与逐分片产出。

    数字来自项目数据库（分片表 × 依据表 × 知识↔本体引用），**不调用模型、不改状态**。
    存在的意义是让"漏没漏"变成可收敛的差集，而不是靠模型自述"我读完了"。
    """
    from services.knowledge_document_coverage import (
        DEFAULT_CHUNK_PAGE_SIZE,
        MAX_CHUNK_PAGE_SIZE,
        build_closure_hint,
        build_document_chunk_coverage,
        list_document_coverage,
    )

    project_id = _knowledge_project_id(payload, conversation)
    if not project_id:
        return {"success": False, "error": "缺少 project_id"}, "failed", False

    try:
        source_id = int(payload.get("source_id")) if payload.get("source_id") not in (None, "") else None
    except (TypeError, ValueError):
        source_id = None
    resolution_note: Optional[Dict[str, Any]] = None
    if source_id is not None:
        # 2026-11-02：source_id 可能是 datasource_id / file_id —— 真机 conv_84fe334ccf0f 里
        # inspect_document_structure(source_id=759) 就是把数据源 ID 当资料 ID，旧实现直接
        # 回「没有 id=759 的资料」，模型无法自我纠正。这里先按语义解析再读。
        resolution_notes, unresolved_ids, catalog = await _resolve_requested_knowledge_source_ids(
            db, project_id=int(project_id), requested_ids=[source_id]
        )
        if unresolved_ids:
            return {
                "found": False,
                "mode": "chunks",
                "project_id": int(project_id),
                "source_id": source_id,
                **_knowledge_sources_not_found_error(
                    project_id=int(project_id),
                    requested_ids=unresolved_ids,
                    catalog=catalog,
                ),
            }, "failed", False
        resolution_note = resolution_notes[0]
        source_id = int(resolution_note["resolved_source_id"])
    if source_id is None:
        documents = await list_document_coverage(
            db,
            project_id=int(project_id),
            limit=int(payload.get("limit") or 100),
        )
        closure = build_closure_hint(documents, scope="project")
        return (
            {
                "success": True,
                "mode": "overview",
                "project_id": int(project_id),
                "document_total": len(documents),
                "documents": documents,
                # 收尾提示：把"能不能说挖完了"折算成差集与必做动作（只暴露不设门禁）
                "closure": closure,
                "hint": (
                    "需要逐分片明细时，带 source_id 再调用一次；"
                    "需要回原文抽检的候选清单也在 source_id 下钻模式里。"
                ),
            },
            "completed",
            True,
        )

    coverage = await build_document_chunk_coverage(
        db,
        project_id=int(project_id),
        source_id=source_id,
        chunk_offset=int(payload.get("chunk_offset") or 0),
        chunk_limit=min(
            int(payload.get("chunk_limit") or DEFAULT_CHUNK_PAGE_SIZE),
            MAX_CHUNK_PAGE_SIZE,
        ),
    )
    if not coverage.get("found"):
        catalog = await _load_project_knowledge_source_catalog(
            db, project_id=int(project_id)
        )
        return {
            "found": False,
            "mode": "chunks",
            "project_id": int(project_id),
            "source_id": source_id,
            **_knowledge_sources_not_found_error(
                project_id=int(project_id),
                requested_ids=[source_id],
                catalog=catalog,
            ),
        }, "failed", False
    coverage["mode"] = "chunks"
    if resolution_note is not None:
        coverage["requested_source_id"] = int(resolution_note["requested_id"])
        coverage["resolved_source_id"] = int(resolution_note["resolved_source_id"])
        coverage["resolved_from"] = resolution_note["resolved_from"]
    coverage["closure"] = build_closure_hint([coverage], scope="source")
    # 抽检清单：本页里已落位到分片的知识，逐条带分片序号与依据原文，供回读核对。
    # 只取本页（已加载的数据），不额外查库；排序稳定，便于跨轮次对照。
    coverage["audit_samples"] = _knowledge_audit_samples(
        coverage.get("chunks") or [],
        limit=int(payload.get("audit_limit") or 6),
    )
    return coverage, "completed", True


def _knowledge_audit_samples(
    chunks: list[dict[str, Any]],
    *,
    limit: int = 6,
) -> list[dict[str, Any]]:
    """从已加载的分片页里挑出可回原文抽检的知识条目（确定性、不查库）。

    收尾要求"抽检已保存候选 5–10 条"，但模型自己挑容易只挑确定的、跳过薄弱的；
    这里按分片顺序给一份固定样本，模型要么照单核对，要么明确说明换了样本。
    """
    samples: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for chunk in chunks:
        if not isinstance(chunk, dict):
            continue
        for item in chunk.get("knowledge") or []:
            if not isinstance(item, dict):
                continue
            identity = (
                str(item.get("knowledge_type") or ""),
                int(item.get("knowledge_id") or 0),
            )
            if identity in seen:
                continue
            seen.add(identity)
            samples.append(
                {
                    "knowledge_type": identity[0],
                    "knowledge_id": identity[1],
                    "name": item.get("name"),
                    "chunk_index": chunk.get("chunk_index"),
                    "chunk_key": chunk.get("chunk_key"),
                    "chapter_title": chunk.get("chapter_title"),
                    "snippet": item.get("snippet"),
                    "link_source": item.get("link_source"),
                }
            )
            if len(samples) >= max(1, int(limit or 6)):
                return samples
    return samples


def _mining_ledger_display(progress: Dict[str, Any], *, action: str, changes: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """账本工具的运行卡片：把"挖到哪了"讲成人话，数字全部来自返回值。"""
    gap = progress.get("gap") or {}
    counts = progress.get("ledger_counts") or {}
    ledger = progress.get("ledger") or {}
    dimensions = counts.get("dimensions") or {}
    if action == "update":
        summary = (
            f"账本已更新（第 {ledger.get('revision')} 版）："
            + "；".join(
                f"{name} 新增 {detail.get('added', 0)}、更新 {detail.get('updated', 0)}"
                for name, detail in (changes or {}).items()
            )
            + f"。{gap.get('summary', '')}"
        )
    else:
        summary = str(gap.get("summary") or "")
    return {
        "title": "文档深挖账本",
        "summary": summary,
        "highlights": [
            f"维度 {dimensions.get('total', 0)} 个",
            f"未解释分片 {gap.get('unexplained_chunk_total', 0)} 个",
            f"未裁决冲突 {gap.get('unresolved_conflicts', 0)} 条",
            "已收敛" if gap.get("converged") else "未收敛",
        ],
        "metrics": {
            "revision": ledger.get("revision"),
            "dimension_total": dimensions.get("total", 0),
            "unexplained_chunk_total": gap.get("unexplained_chunk_total", 0),
            "converged": bool(gap.get("converged")),
        },
        "action_links": [],
    }


async def adapter_manage_mining_ledger(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """项目级深挖账本：读回进度，或按段写入工作稿。

    账本是**工作产物**（不是业务实体、不引入审批、也不做完成门禁）：它承载模型给的解释
    （维度、文档×维度矩阵、逐分片判词、冲突裁决、预算），而分片/知识/依据的覆盖数字由
    数据库权威计算，两者相减得出"真正还差什么"。写入被拒时如实报错，不静默丢弃。
    """
    from services.knowledge_mining_ledger import (
        LedgerValidationError,
        mining_progress,
        update_ledger,
    )

    project_id = _knowledge_project_id(payload, conversation)
    if not project_id:
        return {"success": False, "error": "缺少 project_id"}, "failed", False

    action = str(payload.get("action") or "read").strip().lower()
    if action not in {"read", "update"}:
        return {
            "success": False,
            "error": {"code": "invalid_action", "message": "action 必须是 read 或 update。"},
            "summary": "账本未读取也未写入：action 取值不合法。",
        }, "failed", False

    try:
        if action == "read":
            progress = await mining_progress(db, project_id=int(project_id))
            progress["success"] = True
            progress["action"] = "read"
            progress["display"] = _mining_ledger_display(progress, action="read")
            return progress, "completed", True

        written = await update_ledger(
            db,
            project_id=int(project_id),
            sections=payload.get("sections"),
            replace_sections=payload.get("replace_sections") or (),
            session_id=_knowledge_conversation_id(conversation, session_id),
        )
        progress = await mining_progress(db, project_id=int(project_id))
        result = {
            **progress,
            "success": True,
            "action": "update",
            "revision": written["revision"],
            "created": written["created"],
            "changes": written["changes"],
        }
        result["display"] = _mining_ledger_display(
            progress, action="update", changes=written["changes"]
        )
        return result, "completed", True
    except LedgerValidationError as exc:
        # 校验口径必须回给模型：它要能照着改，而不是以为写进去了
        return {
            "success": False,
            "error": {"code": "invalid_ledger_payload", "message": str(exc)},
            "summary": f"账本未写入：{exc}",
        }, "failed", False
    except Exception as exc:  # noqa: BLE001 - 账本是工作产物，异常要如实回给模型
        logger.error("manage_mining_ledger failed: %s", exc)
        return {
            "success": False,
            "error": {"code": "ledger_failed", "message": str(exc)},
            "summary": "账本读写异常。",
        }, "failed", False


def _document_structure_display(profiles: list[Dict[str, Any]], *, source_id: Optional[int]) -> Dict[str, Any]:
    """结构画像的运行卡片：规模与"哪些事实没记录"都说清楚。"""
    if source_id is not None:
        profile = profiles[0] if profiles else {}
        title = f"结构画像: {profile.get('file_name') or profile.get('source_name') or source_id}"
        summary = (
            f"{profile.get('chunk_total', 0)} 个分片 / {profile.get('chapter_total', 0)} 章 / "
            f"{profile.get('char_count', 0)} 字"
            + (f" / {profile.get('page_count')} 页" if profile.get("page_count") else "")
            + ("；识别为扫描件（走 OCR）" if profile.get("is_probably_scanned") else "")
            + (
                f"；未记录：{'、'.join(profile.get('unknown_fields') or [])}"
                if profile.get("unknown_fields")
                else ""
            )
        )
        metrics = {
            "chunk_total": profile.get("chunk_total", 0),
            "chapter_total": profile.get("chapter_total", 0),
            "char_count": profile.get("char_count", 0),
        }
        highlights = [f"分片 {profile.get('chunk_total', 0)}", f"章节 {profile.get('chapter_total', 0)}"]
    else:
        title = "语料结构总览"
        chunk_total = sum(int(item.get("chunk_total") or 0) for item in profiles)
        summary = f"{len(profiles)} 份资料、{chunk_total} 个分片"
        scanned = [item for item in profiles if item.get("is_probably_scanned")]
        if scanned:
            summary += f"；其中 {len(scanned)} 份走 OCR（扫描件）"
        metrics = {"document_total": len(profiles), "chunk_total": chunk_total}
        highlights = [f"{len(profiles)} 份资料", f"{chunk_total} 个分片"]
    return {
        "title": title,
        "summary": summary,
        "highlights": highlights,
        "metrics": metrics,
        "action_links": [],
    }


async def adapter_inspect_document_structure(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """文档结构画像：分片/章节/页/锚点/编码/扫描件等**确定性事实**（只读，不改状态）。

    第 0/1 遍的共同输入：先知道语料长什么样，再决定挖哪份、哪一章；数字由平台给，
    模型不要自己估。缺记录的字段如实列进 `unknown_fields` / `not_applicable_fields`。
    """
    from services.document_structure_profile import (
        list_document_structure_profiles,
        load_document_structure_profile,
    )

    project_id = _knowledge_project_id(payload, conversation)
    if not project_id:
        return {"success": False, "error": "缺少 project_id"}, "failed", False

    source_id = payload.get("source_id")
    try:
        source_id = int(source_id) if source_id not in (None, "") else None
    except (TypeError, ValueError):
        source_id = None
    resolution_note: Optional[Dict[str, Any]] = None
    if source_id is not None:
        # 2026-11-02 真机证据（conv_84fe334ccf0f / project 651）：模型传
        # inspect_document_structure(source_id=759)，759 是 datasource_id 而非
        # knowledge source id；旧实现直接回「没有 id=759 的资料」，模型随后在
        # list_available_tools 与读知识之间空转。这里先解析再读，并在结果里注明来源。
        resolution_notes, unresolved_ids, catalog = await _resolve_requested_knowledge_source_ids(
            db, project_id=int(project_id), requested_ids=[source_id]
        )
        if unresolved_ids:
            return {
                "found": False,
                "mode": "document",
                "project_id": int(project_id),
                "source_id": source_id,
                **_knowledge_sources_not_found_error(
                    project_id=int(project_id),
                    requested_ids=unresolved_ids,
                    catalog=catalog,
                ),
            }, "failed", False
        resolution_note = resolution_notes[0]
        source_id = int(resolution_note["resolved_source_id"])

    if source_id is None:
        profiles = await list_document_structure_profiles(
            db,
            project_id=int(project_id),
            limit=int(payload.get("limit") or 200),
        )
        return {
            "success": True,
            "mode": "overview",
            "project_id": int(project_id),
            "document_total": len(profiles),
            "profiles": profiles,
            "display": _document_structure_display(profiles, source_id=None),
        }, "completed", True

    profile = await load_document_structure_profile(
        db, project_id=int(project_id), source_id=source_id
    )
    if profile is None:
        catalog = await _load_project_knowledge_source_catalog(
            db, project_id=int(project_id)
        )
        return {
            "found": False,
            "mode": "document",
            "project_id": int(project_id),
            "source_id": source_id,
            **_knowledge_sources_not_found_error(
                project_id=int(project_id),
                requested_ids=[source_id],
                catalog=catalog,
            ),
        }, "failed", False
    profile["success"] = True
    profile["found"] = True
    profile["mode"] = "document"
    if resolution_note is not None:
        profile["requested_source_id"] = int(resolution_note["requested_id"])
        profile["resolved_source_id"] = int(resolution_note["resolved_source_id"])
        profile["resolved_from"] = resolution_note["resolved_from"]
    profile["display"] = _document_structure_display([profile], source_id=source_id)
    return profile, "completed", True


def _candidate_enumeration_display(result: Dict[str, Any]) -> Dict[str, Any]:
    counts = result.get("counts") or {}
    pattern_counts = counts.get("patterns") if isinstance(counts.get("patterns"), dict) else {}
    truncated = sorted(name for name, flag in (result.get("truncated") or {}).items() if flag)
    highlights = [
        f"章节 {counts.get('sections', 0)}",
        f"段落 {counts.get('paragraphs', 0)}",
        f"术语候选 {counts.get('terms', 0)}",
        f"定义句 {counts.get('definitions', 0)}",
        f"模式命中 {sum(int(value) for key, value in pattern_counts.items() if not str(key).startswith('_') and isinstance(value, int))}",
        f"表格块 {counts.get('tables', 0)}",
    ]
    if counts.get("vocabulary_absent"):
        highlights.append(f"词表未命中 {counts['vocabulary_absent']}")
    return {
        "title": f"候选枚举: {result.get('file_name') or result.get('source_name') or ''}".strip(),
        "summary": (
            f"{result.get('line_total', 0)} 行 / {result.get('char_total', 0)} 字的候选枚举"
            + (f"；已截断：{'、'.join(truncated)}" if truncated else "")
            + (
                ""
                if result.get("anchors_available")
                else "；该资料分片没有行锚点，请按行号回读原文核对"
            )
        ),
        "highlights": highlights,
        "metrics": {
            "line_total": result.get("line_total", 0),
            "term_candidates": counts.get("terms", 0),
            "truncated_kinds": len(truncated),
        },
        "action_links": [],
    }


async def adapter_enumerate_document_candidates(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """文档候选枚举：章节/段落坐标、术语候选、定义句、模式命中、表格块（只读、带位置）。

    只给候选不给结论——是不是业务实体、要不要建对象由模型裁决（方案 §9.3）。
    词典默认取项目本体/术语（对象名 + 别名）用于标注与"词表未命中"统计。
    """
    from services.document_candidate_enumeration import enumerate_document_candidates
    from services.knowledge_query_service import load_project_vocabulary

    project_id = _knowledge_project_id(payload, conversation)
    if not project_id:
        return {"success": False, "error": "缺少 project_id"}, "failed", False

    source_id = payload.get("source_id")
    try:
        source_id = int(source_id) if source_id not in (None, "") else None
    except (TypeError, ValueError):
        source_id = None
    resolution_note: Optional[Dict[str, Any]] = None
    if source_id is not None:
        # 2026-11-02：与 read_knowledge / inspect_document_structure 同一宽容口径：
        # 模型若把 datasource_id / file_id 塞进 source_id，先解析成知识来源再枚举。
        resolution_notes, unresolved_ids, catalog = await _resolve_requested_knowledge_source_ids(
            db, project_id=int(project_id), requested_ids=[source_id]
        )
        if unresolved_ids:
            return {
                "found": False,
                "project_id": int(project_id),
                "source_id": source_id,
                **_knowledge_sources_not_found_error(
                    project_id=int(project_id),
                    requested_ids=unresolved_ids,
                    catalog=catalog,
                ),
            }, "failed", False
        resolution_note = resolution_notes[0]
        source_id = int(resolution_note["resolved_source_id"])
    if source_id is None:
        return {
            "success": False,
            "error": {"code": "missing_source_id", "message": "需要 source_id：候选枚举一次只针对一份资料。"},
            "summary": "候选枚举未执行：缺少 source_id。",
        }, "failed", False

    try:
        vocabulary = await load_project_vocabulary(db, int(project_id))
    except Exception as exc:  # 扩词是增强项：读不到词表也要能枚举
        logger.warning("load project vocabulary for candidate enumeration failed: %s", exc)
        vocabulary = []

    try:
        result = await enumerate_document_candidates(
            db,
            project_id=int(project_id),
            source_id=source_id,
            kinds=payload.get("kinds"),
            pattern_groups=payload.get("pattern_groups"),
            limit_per_kind=int(payload.get("limit_per_kind") or 120),
            min_term_frequency=int(payload.get("min_term_frequency") or 2),
            vocabulary=vocabulary,
            extra_patterns=payload.get("extra_patterns"),
        )
    except Exception as exc:  # noqa: BLE001 - 枚举失败要如实回给模型
        logger.error("enumerate_document_candidates failed: %s", exc)
        return {
            "success": False,
            "error": {"code": "enumeration_failed", "message": str(exc)},
            "summary": "候选枚举异常。",
        }, "failed", False

    if not result.get("found"):
        catalog = await _load_project_knowledge_source_catalog(
            db, project_id=int(project_id)
        )
        result = {
            **result,
            **_knowledge_sources_not_found_error(
                project_id=int(project_id),
                requested_ids=[int(source_id)],
                catalog=catalog,
            ),
        }
        return result, "failed", False
    if resolution_note is not None:
        result["requested_source_id"] = int(resolution_note["requested_id"])
        result["resolved_source_id"] = int(resolution_note["resolved_source_id"])
        result["resolved_from"] = resolution_note["resolved_from"]
    result["display"] = _candidate_enumeration_display(result)
    return result, "completed", True


def _knowledge_duplicates_display(result: Dict[str, Any]) -> Dict[str, Any]:
    counts = result.get("counts") or {}
    scanned = result.get("scanned") or {}
    labels = {
        "objects": "业务对象",
        "terms": "业务术语",
        "rules": "业务规则",
        "relations": "业务关系",
    }
    total = sum(int(value or 0) for value in counts.values())
    return {
        "title": "知识重复体检",
        "summary": (
            f"扫描 {sum(int(value or 0) for value in scanned.values())} 条知识，"
            f"发现 {total} 组疑似重复（只是候选，是否同一个业务实体由你裁决）"
        ),
        "highlights": [
            f"{labels.get(kind, kind)} {int(counts.get(kind) or 0)} 组"
            for kind in labels
            if int(counts.get(kind) or 0)
        ]
        or ["没有发现疑似重复"],
        "metrics": {
            "scanned_total": sum(int(value or 0) for value in scanned.values()),
            "duplicate_total": total,
        },
        "action_links": [],
    }


async def adapter_inspect_knowledge_duplicates(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """项目知识的疑似重复体检：同键之外的"异名同实体 / 近义谓词 / 上下位"候选清单。

    只给候选不给结论：是不是同一个业务实体由模型裁决（同键写入本来就会幂等合并，
    这些候选是键级去重覆盖不到的部分）。纯确定性，不调用模型、不修改数据。
    """
    from services.knowledge_duplicate_guard import (
        DEFAULT_LIMIT_PER_KIND,
        DEFAULT_SIMILARITY_THRESHOLD,
        inspect_knowledge_duplicates,
    )

    project_id = _knowledge_project_id(payload, conversation)
    if not project_id:
        return {"success": False, "error": "缺少 project_id"}, "failed", False

    kinds = payload.get("kinds")
    if isinstance(kinds, str):
        kinds = [kinds]
    try:
        similarity_threshold = float(payload.get("similarity_threshold") or DEFAULT_SIMILARITY_THRESHOLD)
    except (TypeError, ValueError):
        similarity_threshold = DEFAULT_SIMILARITY_THRESHOLD
    try:
        limit_per_kind = int(payload.get("limit_per_kind") or DEFAULT_LIMIT_PER_KIND)
    except (TypeError, ValueError):
        limit_per_kind = DEFAULT_LIMIT_PER_KIND

    try:
        result = await inspect_knowledge_duplicates(
            db,
            project_id=int(project_id),
            kinds=kinds,
            similarity_threshold=similarity_threshold,
            limit_per_kind=limit_per_kind,
        )
    except Exception as exc:  # noqa: BLE001 - 体检失败要如实回给模型
        logger.error("inspect_knowledge_duplicates failed: %s", exc)
        return {
            "success": False,
            "error": {"code": "duplicate_inspection_failed", "message": str(exc)},
            "summary": "知识重复体检异常。",
        }, "failed", False
    result["display"] = _knowledge_duplicates_display(result)
    return result, "completed", True


def _normalize_knowledge_types(value: Any) -> set[str]:
    if value is None:
        return set()
    values = value if isinstance(value, list) else [value]
    aliases = {
        "objects": "object",
        "business_objects": "object",
        "concept": "object",
        "concepts": "object",
        "relations": "relation",
        "relationships": "relation",
        "business_relations": "relation",
        "terms": "term",
        "business_terms": "term",
        "rules": "rule",
        "business_rules": "rule",
        "flows": "flow",
        "processes": "flow",
        "business_flows": "flow",
    }
    result = set()
    for item in values:
        normalized = str(item or "").strip().lower()
        if not normalized:
            continue
        result.add(aliases.get(normalized, normalized))
    return result


def _normalize_knowledge_id_filter(value: Any) -> dict[str, set[int]]:
    result: dict[str, set[int]] = {}
    if value is None:
        return result
    values = value if isinstance(value, list) else [value]
    for item in values:
        if isinstance(item, dict):
            kind = _normalize_knowledge_types(item.get("type") or item.get("knowledge_type"))
            raw_id = item.get("id") or item.get("knowledge_id")
            parsed = _safe_int(raw_id)
            if parsed and kind:
                result.setdefault(next(iter(kind)), set()).add(parsed)
            continue
        parsed = _safe_int(item)
        if parsed:
            result.setdefault("*", set()).add(parsed)
    return result


def _normalize_source_chunk_refs(value: Any) -> list[str]:
    values = value if isinstance(value, list) else [value] if value is not None else []
    result: list[str] = []
    for item in values:
        ref = str(item or "").strip()
        if ref and ref not in result:
            result.append(ref)
    return result[:100]


def _normalize_source_ids(value: Any) -> list[int]:
    values = value if isinstance(value, list) else [value] if value is not None else []
    result: list[int] = []
    for item in values:
        source_id = _safe_int(item)
        if source_id and source_id not in result:
            result.append(source_id)
    return result[:100]


# ---------------------------------------------------------------------------
# 2026-11-02：读工具的「数字 id」语义宽容解析
# ---------------------------------------------------------------------------
# 真机证据（会话 conv_84fe334ccf0f，project 651，18 分钟 559 工具步 / 0 写入）：
# 模型手里只有数据源 ID（759），于是把它当知识来源 ID 传进读工具：
# - inspect_document_structure(source_id=759) → 「项目 651 内没有 id=759 的资料」；
# - read_knowledge(mode=evidence, source_ids=[759]) → 一直等到 900s，报「文档仍在解析中」。
# 两处错误都没告诉模型「本项目可用 source_id 有哪些」，它只能在 list_available_tools
# 和读知识之间打转。这里统一按语义解析，并把可用来源清单放进错误体：
#   1) 命中 KnowledgeSource.id → 直接使用（resolved_from=source_id）；
#   2) 命中知识来源的 datasource_id → 取该数据源下的知识来源，分片最多者优先
#      （同一 datasource 可能对应多条 source）；
#   3) 命中 File 主键 / file_id → 按 file_id 或 source_uri 反查知识来源；
#   4) 都解析不到 → 错误里列出 source_id / source_kind / datasource_id / chunk_total。
# ---------------------------------------------------------------------------

KNOWLEDGE_RESOLVED_FROM_SOURCE_ID = "source_id"
KNOWLEDGE_RESOLVED_FROM_DATASOURCE_ID = "datasource_id"
KNOWLEDGE_RESOLVED_FROM_FILE_ID = "file_id"


def _metadata_chunk_total(source: Any) -> int:
    """来源内联分片数：document_source 资料把 chunks 写在 metadata_json 里。"""
    metadata = getattr(source, "metadata_json", None)
    metadata = metadata if isinstance(metadata, dict) else {}
    chunks = metadata.get("chunks")
    total = len(chunks) if isinstance(chunks, list) else 0
    document_metadata = metadata.get("document_metadata")
    if isinstance(document_metadata, dict):
        total = max(total, _safe_int(document_metadata.get("chunk_count")) or 0)
    return total


async def _load_source_chunk_totals(
    db: AsyncSession,
    *,
    project_id: int,
    sources: List[Any],
) -> Dict[int, int]:
    """每份知识来源的可读分片数（与读取路径同一归属口径）。

    读取侧 `KnowledgeSemanticIndexService.fetch_document_chunks_for_source` 的归属规则是：
    document_id=knowledge-source-<id> OR source_ref.knowledge_source_id=<id>
    OR datasource_id=<source.datasource_id> OR file_id∈source 的 file_id。
    就绪判定必须用同一口径，否则会出现「工具说还在解析、读取侧其实读得到」的分裂
    （真机 651：source 192 的 32 个分片按 datasource_id=759 归属，documents/summary=32）。
    这里用分组 count 拿数字；内联 metadata.chunks 也算可读（读取侧会回退到它）。
    """
    from app.models import DocumentChunk

    rows = [source for source in sources if getattr(source, "id", None) is not None]
    if not rows:
        return {}
    source_ids = [int(source.id) for source in rows]
    counts: Dict[int, int] = {
        int(source.id): _metadata_chunk_total(source) for source in rows
    }

    def _merge(source_id: int, total: Any) -> None:
        if source_id in counts:
            counts[source_id] = max(counts[source_id], int(total or 0))

    doc_rows = (
        await db.execute(
            select(DocumentChunk.document_id, func.count(DocumentChunk.id))
            .where(
                DocumentChunk.project_id == int(project_id),
                DocumentChunk.document_id.in_(
                    [f"knowledge-source-{source_id}" for source_id in source_ids]
                ),
            )
            .group_by(DocumentChunk.document_id)
        )
    ).all()
    for document_id, total in doc_rows:
        text = str(document_id or "")
        if text.startswith("knowledge-source-"):
            resolved_id = _safe_int(text.removeprefix("knowledge-source-"))
            if resolved_id:
                _merge(int(resolved_id), total)

    source_ref_id = DocumentChunk.source_ref["knowledge_source_id"].as_integer()
    ref_rows = (
        await db.execute(
            select(source_ref_id, func.count(DocumentChunk.id))
            .where(
                DocumentChunk.project_id == int(project_id),
                source_ref_id.in_(source_ids),
            )
            .group_by(source_ref_id)
        )
    ).all()
    for source_id, total in ref_rows:
        resolved_id = _safe_int(source_id)
        if resolved_id:
            _merge(int(resolved_id), total)

    datasource_ids = sorted(
        {
            _safe_int(getattr(source, "datasource_id", None)) or 0
            for source in rows
        }
        - {0}
    )
    if datasource_ids:
        datasource_rows = (
            await db.execute(
                select(DocumentChunk.datasource_id, func.count(DocumentChunk.id))
                .where(
                    DocumentChunk.project_id == int(project_id),
                    DocumentChunk.datasource_id.in_(datasource_ids),
                )
                .group_by(DocumentChunk.datasource_id)
            )
        ).all()
        datasource_counts = {
            int(datasource_id): int(total or 0)
            for datasource_id, total in datasource_rows
            if datasource_id is not None
        }
        for source in rows:
            datasource_id = _safe_int(getattr(source, "datasource_id", None))
            if datasource_id and datasource_id in datasource_counts:
                _merge(int(source.id), datasource_counts[datasource_id])

    file_ids = sorted(
        {file_id for source in rows for file_id in _knowledge_source_file_ids(source)}
    )
    if file_ids:
        file_rows = (
            await db.execute(
                select(DocumentChunk.file_id, func.count(DocumentChunk.id))
                .where(
                    DocumentChunk.project_id == int(project_id),
                    DocumentChunk.file_id.in_(file_ids),
                )
                .group_by(DocumentChunk.file_id)
            )
        ).all()
        file_counts = {
            str(file_id): int(total or 0)
            for file_id, total in file_rows
            if str(file_id or "").strip()
        }
        for source in rows:
            total = sum(
                file_counts.get(file_id, 0)
                for file_id in _knowledge_source_file_ids(source)
            )
            if total:
                _merge(int(source.id), total)
    return counts


async def _load_project_knowledge_source_catalog(
    db: AsyncSession,
    *,
    project_id: int,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """本项目可用知识来源清单（含分片段数），id 解析失败时回给模型自我纠正。

    旧文案只说「没有 id=x 的资料」，模型无法判断该换哪个 id；这里把
    source_id / source_kind / datasource_id / chunk_total 一次列全。
    """
    from app.models.knowledge_v2 import KnowledgeSource

    rows = list(
        (
            await db.execute(
                select(KnowledgeSource)
                .where(KnowledgeSource.project_id == int(project_id))
                .order_by(KnowledgeSource.id.asc())
                .limit(max(1, int(limit)))
            )
        ).scalars().all()
    )
    if not rows:
        return []
    totals = await _load_source_chunk_totals(
        db, project_id=int(project_id), sources=rows
    )
    return [
        {
            "source_id": int(row.id),
            "source_kind": str(row.source_kind or "") or None,
            "datasource_id": _safe_int(getattr(row, "datasource_id", None)),
            "chunk_total": int(totals.get(int(row.id), 0)),
            "source_name": str(row.source_name or "") or None,
        }
        for row in rows
    ]


def _knowledge_source_catalog_lines(catalog: List[Dict[str, Any]]) -> List[str]:
    return [
        "- source_id={source_id}（source_kind={source_kind}，datasource_id={datasource_id}，"
        "chunk_total={chunk_total}）".format(
            source_id=item.get("source_id"),
            source_kind=item.get("source_kind") or "未知",
            datasource_id=item.get("datasource_id"),
            chunk_total=item.get("chunk_total", 0),
        )
        for item in catalog
    ]


def _knowledge_sources_not_found_error(
    *,
    project_id: int,
    requested_ids: List[int],
    catalog: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """解析不到来源时的错误体：必须列出本项目可用来源清单。

    「没有 id=x 的资料」这种文案在真机上直接把模型卡死（conv_84fe334ccf0f）：
    它不知道自己拿到的是 datasource_id，也看不到可用的 source_id。
    """
    ids_text = "、".join(str(item) for item in requested_ids)
    lines = [
        f"项目 {project_id} 内没有 id={ids_text} 的知识来源。",
        "读工具的 source_id 要传「知识来源 ID」，不是 datasource_id（数据源 ID）。"
        "若你手上是数据源 ID，直接把它传给 source_id 即可，平台会自动解析成对应知识来源；"
        "文件 file_id 同理。",
    ]
    if catalog:
        lines.append("本项目可用的知识来源：")
        lines.extend(_knowledge_source_catalog_lines(catalog))
    else:
        lines.append("本项目当前没有任何知识来源（资料库为空）。")
    message = "\n".join(lines)
    return {
        "success": False,
        "error": {"code": "knowledge_source_not_found", "message": message},
        "summary": lines[0] + ("（已附本项目可用来源清单）" if catalog else ""),
        "requested_ids": list(requested_ids),
        "available_sources": catalog,
    }


async def _resolve_requested_knowledge_source_ids(
    db: AsyncSession,
    *,
    project_id: int,
    requested_ids: Any,
) -> tuple[List[Dict[str, Any]], List[int], List[Dict[str, Any]]]:
    """把请求里的数字按「知识来源 / 数据源 / 文件」三条语义解析成 source_id。

    返回 (解析结果, 未解析 id, 可用来源清单)。解析结果每项含
    requested_id / resolved_source_id / resolved_from，调用方据此在返回体注明来源。
    规则与注释见本节开头。`db is None` 只出现在无库的契约测试替身里：没有库就无法
    判语义，按知识来源 ID 直接透传。
    """
    from app.models import File
    from app.models.knowledge_v2 import KnowledgeSource

    ids = _normalize_source_ids(requested_ids)
    if not ids:
        return [], [], []
    if db is None:
        return (
            [
                {
                    "requested_id": source_id,
                    "resolved_source_id": source_id,
                    "resolved_from": KNOWLEDGE_RESOLVED_FROM_SOURCE_ID,
                }
                for source_id in ids
            ],
            [],
            [],
        )

    rows = list(
        (
            await db.execute(
                select(KnowledgeSource).where(
                    KnowledgeSource.project_id == int(project_id),
                    KnowledgeSource.id.in_(ids),
                )
            )
        ).scalars().all()
    )
    resolved: Dict[int, int] = {int(row.id): int(row.id) for row in rows}
    resolved_from: Dict[int, str] = {
        int(row.id): KNOWLEDGE_RESOLVED_FROM_SOURCE_ID for row in rows
    }
    remaining = [source_id for source_id in ids if source_id not in resolved]

    # 数据源 ID：取该 datasource 下的知识来源，分片最多者优先（同分取较新的 id）。
    if remaining:
        datasource_sources = list(
            (
                await db.execute(
                    select(KnowledgeSource).where(
                        KnowledgeSource.project_id == int(project_id),
                        KnowledgeSource.datasource_id.in_(remaining),
                    )
                )
            ).scalars().all()
        )
        if datasource_sources:
            totals = await _load_source_chunk_totals(
                db, project_id=int(project_id), sources=datasource_sources
            )
            best_by_datasource: Dict[int, Any] = {}
            for source in datasource_sources:
                datasource_id = _safe_int(getattr(source, "datasource_id", None))
                if not datasource_id:
                    continue
                current = best_by_datasource.get(datasource_id)
                if current is None or (
                    totals.get(int(source.id), 0),
                    int(source.id),
                ) > (
                    totals.get(int(current.id), 0),
                    int(current.id),
                ):
                    best_by_datasource[datasource_id] = source
            for datasource_id, source in best_by_datasource.items():
                if datasource_id in remaining:
                    resolved[datasource_id] = int(source.id)
                    resolved_from[datasource_id] = KNOWLEDGE_RESOLVED_FROM_DATASOURCE_ID
        remaining = [source_id for source_id in ids if source_id not in resolved]

    # 文件 ID：File 主键是自增 int、业务键是字符串 file_id，模型可能把两者之一传进来。
    if remaining:
        file_rows = list(
            (
                await db.execute(
                    select(File).where(
                        File.project_id == int(project_id),
                        File.is_active.is_(True),
                        File.deleted_at.is_(None),
                        or_(
                            File.id.in_(remaining),
                            File.file_id.in_([str(item) for item in remaining]),
                        ),
                    )
                )
            ).scalars().all()
        )
        if file_rows:
            matched_file_ids: Dict[int, set[str]] = {}
            for file_row in file_rows:
                values = {
                    value
                    for value in (str(file_row.file_id or ""), str(file_row.id))
                    if value.strip()
                }
                for requested_id in remaining:
                    if (
                        int(file_row.id) == requested_id
                        or str(file_row.file_id) == str(requested_id)
                    ):
                        matched_file_ids.setdefault(requested_id, set()).update(values)
            candidate_file_ids = sorted(
                {value for values in matched_file_ids.values() for value in values}
            )
            source_rows = list(
                (
                    await db.execute(
                        select(KnowledgeSource).where(
                            KnowledgeSource.project_id == int(project_id),
                            or_(
                                KnowledgeSource.metadata_json["file_id"]
                                .as_string()
                                .in_(candidate_file_ids),
                                *[
                                    KnowledgeSource.source_uri.ilike(f"%{file_id}%")
                                    for file_id in candidate_file_ids
                                ],
                            ),
                        )
                    )
                ).scalars().all()
            )
            if source_rows:
                totals = await _load_source_chunk_totals(
                    db, project_id=int(project_id), sources=source_rows
                )
                for requested_id, file_id_values in matched_file_ids.items():
                    candidates = [
                        source
                        for source in source_rows
                        if _knowledge_source_file_ids(source) & file_id_values
                        or any(
                            file_id in str(source.source_uri or "")
                            for file_id in file_id_values
                        )
                    ]
                    if not candidates:
                        continue
                    best = max(
                        candidates,
                        key=lambda item: (totals.get(int(item.id), 0), int(item.id)),
                    )
                    resolved[requested_id] = int(best.id)
                    resolved_from[requested_id] = KNOWLEDGE_RESOLVED_FROM_FILE_ID
        remaining = [source_id for source_id in ids if source_id not in resolved]

    notes = [
        {
            "requested_id": source_id,
            "resolved_source_id": resolved[source_id],
            "resolved_from": resolved_from[source_id],
        }
        for source_id in ids
        if source_id in resolved
    ]
    catalog = (
        await _load_project_knowledge_source_catalog(db, project_id=int(project_id))
        if remaining
        else []
    )
    return notes, remaining, catalog


async def _document_readiness_error(
    db: AsyncSession,
    *,
    project_id: int,
    unreadable_ids: List[int],
    sources_by_id: Dict[int, Any],
    chunk_totals: Dict[int, int],
    wait_result: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """分片确实没就绪时的错误体：如实说清 + 给替代动作（不再只说「解析中」）。"""
    from services.document_source_parse_service import (
        PARSE_STATUS_FAILED,
        source_parse_error,
        source_parse_status,
    )

    failed_ids = [
        source_id
        for source_id in unreadable_ids
        if source_id in sources_by_id
        and source_parse_status(sources_by_id[source_id]) == PARSE_STATUS_FAILED
    ]
    pending_ids = [source_id for source_id in unreadable_ids if source_id not in failed_ids]
    alternatives: List[Dict[str, Any]] = [
        {
            "action": "read_knowledge(mode=search, query=...)",
            "reason": "语义检索走项目索引，可先召回候选；命中只是线索，需再核对原文。",
        },
        {
            "action": "inspect_uploaded_file(file_id=...)",
            "reason": "按附件 file_id 直接解析原文（PDF/Word 等），不依赖文档分片是否已生成。",
        },
        {
            "action": "read_file(file_path=...)",
            "reason": "工作区/存储路径下的原文可直接读；路径可从来源的 source_uri 或 metadata.file_path 取。",
        },
    ]
    for source_id in unreadable_ids:
        source = sources_by_id.get(source_id)
        if source is None:
            continue
        for file_id in sorted(_knowledge_source_file_ids(source))[:3]:
            alternatives.append(
                {
                    "action": f"inspect_uploaded_file(file_id={file_id})",
                    "reason": f"source_id={source_id} 对应的原始文件，可绕过分片直接读正文。",
                }
            )
        source_uri = str(getattr(source, "source_uri", "") or "").strip()
        if source_uri:
            alternatives.append(
                {
                    "action": f"read_file(file_path={source_uri})",
                    "reason": f"source_id={source_id} 的原始文件路径，可直接读正文。",
                }
            )
    alternatives = alternatives[:6]
    alternatives_text = "；".join(
        f"{item['action']}（{item['reason']}）" for item in alternatives[:3]
    )
    if failed_ids:
        detail = "；".join(
            "source_id={source_id}（{error}）".format(
                source_id=source_id,
                error=source_parse_error(sources_by_id.get(source_id)) or "解析失败",
            )
            for source_id in failed_ids
        )
        code = "document_parse_failed"
        message = (
            f"文档解析失败，无法读取资料：{detail}。"
            f"可改用：{alternatives_text}。"
        )
    else:
        statuses = "；".join(
            "source_id={source_id}（parse_status={status}，已可读分片={chunks}）".format(
                source_id=source_id,
                status=source_parse_status(sources_by_id.get(source_id)),
                chunks=int(chunk_totals.get(source_id, 0)),
            )
            for source_id in pending_ids
        )
        code = "document_not_ready"
        message = (
            f"这些资料还没有可用分片，暂不能按分片读取：{statuses}。"
            f"可改用：{alternatives_text}。"
        )
    catalog = await _load_project_knowledge_source_catalog(
        db, project_id=int(project_id)
    )
    return {
        "success": False,
        "error": {"code": code, "message": message},
        "summary": message,
        "unreadable_source_ids": list(unreadable_ids),
        "failed_source_ids": failed_ids,
        "pending_source_ids": pending_ids,
        "chunk_totals": {str(key): int(value) for key, value in chunk_totals.items()},
        "alternatives": alternatives,
        "available_sources": catalog,
        "source_parse": wait_result or {},
    }


async def _load_direct_document_chunk_refs(
    db: AsyncSession,
    *,
    project_id: int,
    source_chunk_refs: list[str],
    limit: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    if not source_chunk_refs:
        return [], []
    from app.models import DocumentChunk
    from app.models.knowledge_v2 import KnowledgeSource

    ref_by_chunk_id: dict[int, str] = {}
    ref_by_source_chunk: dict[tuple[int, int], str] = {}
    unresolved = []
    for ref in source_chunk_refs:
        parts = ref.split(":")
        chunk_id = _safe_int(parts[1]) if len(parts) == 2 and parts[0] == "document_chunk" else None
        if chunk_id:
            ref_by_chunk_id.setdefault(chunk_id, ref)
            continue
        source_id = _safe_int(parts[1]) if len(parts) == 4 and parts[0] == "knowledge_source" else None
        chunk_index = _safe_int(parts[3]) if len(parts) == 4 and parts[2] == "chunk" else None
        if source_id and chunk_index is not None:
            ref_by_source_chunk.setdefault((source_id, chunk_index), ref)
            continue
        unresolved.append(ref)
    if not ref_by_chunk_id and not ref_by_source_chunk:
        return [], unresolved

    rows = []
    if ref_by_chunk_id:
        rows = (
            await db.execute(
                select(DocumentChunk)
                .where(
                    DocumentChunk.project_id == int(project_id),
                    DocumentChunk.id.in_(sorted(ref_by_chunk_id)),
                )
                .order_by(DocumentChunk.id.asc())
            )
        ).scalars().all()
    row_by_id = {int(row.id): row for row in rows}
    unresolved.extend(
        ref for chunk_id, ref in ref_by_chunk_id.items()
        if chunk_id not in row_by_id
    )

    source_ids = {source_id for source_id, _chunk_index in ref_by_source_chunk}
    datasource_ids = {
        int(row.datasource_id)
        for row in rows
        if row.datasource_id is not None
    }
    for row in rows:
        source_ref = row.source_ref if isinstance(row.source_ref, dict) else {}
        source_id = _safe_int(source_ref.get("knowledge_source_id"))
        if not source_id and str(row.document_id or "").startswith("knowledge-source-"):
            source_id = _safe_int(str(row.document_id).removeprefix("knowledge-source-"))
        if source_id:
            source_ids.add(source_id)
    source_rows = []
    source_filters = []
    if source_ids:
        source_filters.append(KnowledgeSource.id.in_(sorted(source_ids)))
    if datasource_ids:
        source_filters.append(KnowledgeSource.datasource_id.in_(sorted(datasource_ids)))
    if source_filters:
        source_rows = (
            await db.execute(
                select(KnowledgeSource)
                .where(KnowledgeSource.project_id == int(project_id), or_(*source_filters))
                .order_by(KnowledgeSource.id.asc())
            )
        ).scalars().all()
    source_by_id = {int(source.id): source for source in source_rows}
    source_by_datasource = {
        int(source.datasource_id): source
        for source in source_rows
        if source.datasource_id is not None
    }

    chunks = []
    for chunk_id, ref in ref_by_chunk_id.items():
        row = row_by_id.get(chunk_id)
        if row is None or len(chunks) >= limit:
            continue
        source_ref = row.source_ref if isinstance(row.source_ref, dict) else {}
        source_id = _safe_int(source_ref.get("knowledge_source_id"))
        if not source_id and str(row.document_id or "").startswith("knowledge-source-"):
            source_id = _safe_int(str(row.document_id).removeprefix("knowledge-source-"))
        source = source_by_id.get(int(source_id)) if source_id else None
        if source is None and row.datasource_id is not None:
            source = source_by_datasource.get(int(row.datasource_id))
        chunks.append(_serialize_direct_document_chunk(row, source=source, evidence_ref=ref))
    for (source_id, chunk_index), ref in ref_by_source_chunk.items():
        if len(chunks) >= limit:
            break
        source = source_by_id.get(source_id)
        if source is None:
            unresolved.append(ref)
            continue
        chunk = next(
            (
                item for item in _serialize_legacy_knowledge_source_chunks(source)
                if int(item.get("chunk_index") or 0) == chunk_index
            ),
            None,
        )
        if chunk is None:
            unresolved.append(ref)
            continue
        chunks.append({**chunk, "evidence_ref": ref})
    return chunks, unresolved


async def _load_direct_knowledge_source_chunks(
    db: AsyncSession,
    *,
    project_id: int,
    source_ids: list[int],
    limit: int,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], list[str], int]:
    if not source_ids:
        return [], [], 0
    from app.models import DocumentChunk
    from app.models.knowledge_v2 import KnowledgeSource

    source_rows = (
        await db.execute(
            select(KnowledgeSource)
            .where(
                KnowledgeSource.project_id == int(project_id),
                KnowledgeSource.id.in_(source_ids),
            )
            .order_by(KnowledgeSource.id.asc())
        )
    ).scalars().all()
    source_by_id = {int(source.id): source for source in source_rows}
    unresolved = [
        f"knowledge_source:{source_id}"
        for source_id in source_ids
        if source_id not in source_by_id
    ]
    if not source_rows:
        return [], unresolved, 0

    document_ids = [f"knowledge-source-{source.id}" for source in source_rows]
    datasource_ids = [int(source.datasource_id) for source in source_rows if source.datasource_id is not None]
    file_ids = sorted({
        file_id
        for source in source_rows
        for file_id in _knowledge_source_file_ids(source)
    })
    filters = [
        DocumentChunk.document_id.in_(document_ids),
        DocumentChunk.source_ref["knowledge_source_id"].as_integer().in_(sorted(source_by_id)),
    ]
    if datasource_ids:
        filters.append(DocumentChunk.datasource_id.in_(datasource_ids))
    if file_ids:
        filters.append(DocumentChunk.file_id.in_(file_ids))
    chunk_rows = (
        await db.execute(
            select(DocumentChunk)
            .where(DocumentChunk.project_id == int(project_id), or_(*filters))
            .order_by(DocumentChunk.document_id.asc(), DocumentChunk.chunk_index.asc())
        )
    ).scalars().all()

    chunks_by_source_id: dict[int, list[Any]] = {source_id: [] for source_id in source_by_id}
    source_id_by_datasource = {
        int(source.datasource_id): int(source.id)
        for source in source_rows
        if source.datasource_id is not None
    }
    source_id_by_file = {
        file_id: int(source.id)
        for source in source_rows
        for file_id in _knowledge_source_file_ids(source)
    }
    for row in chunk_rows:
        source_ref = row.source_ref if isinstance(row.source_ref, dict) else {}
        source_id = _safe_int(source_ref.get("knowledge_source_id"))
        if not source_id and str(row.document_id or "").startswith("knowledge-source-"):
            source_id = _safe_int(str(row.document_id).removeprefix("knowledge-source-"))
        if not source_id and row.datasource_id is not None:
            source_id = source_id_by_datasource.get(int(row.datasource_id))
        if not source_id and row.file_id:
            source_id = source_id_by_file.get(str(row.file_id))
        if source_id in chunks_by_source_id:
            chunks_by_source_id[source_id].append(row)

    chunks: list[dict[str, Any]] = []
    for source_id in source_ids:
        source = source_by_id.get(source_id)
        if source is None:
            continue
        persisted_chunks = chunks_by_source_id.get(source_id) or []
        if persisted_chunks:
            for row in persisted_chunks:
                chunks.append(_serialize_direct_document_chunk(row, source=source))
            continue
        for item in _serialize_legacy_knowledge_source_chunks(source):
            chunks.append(item)
    normalized_offset = max(0, int(offset or 0))
    return (
        chunks[normalized_offset : normalized_offset + limit],
        unresolved,
        len(chunks),
    )


def _knowledge_source_file_ids(source: Any) -> set[str]:
    metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
    nested_file = metadata.get("file") if isinstance(metadata.get("file"), dict) else {}
    return {
        str(value)
        for value in (metadata.get("file_id"), nested_file.get("file_id"))
        if str(value or "").strip()
    }


def _serialize_direct_document_chunk(row: Any, *, source: Any = None, evidence_ref: str | None = None) -> dict[str, Any]:
    source_ref = row.source_ref if isinstance(row.source_ref, dict) else {}
    source_id = int(source.id) if source is not None else _safe_int(source_ref.get("knowledge_source_id"))
    content = str(row.content or "")
    return {
        "source_id": source_id,
        "source_name": source.source_name if source is not None else str(row.document_id or ""),
        "source_kind": source.source_kind if source is not None else "document_chunk",
        "document_chunk_id": int(row.id),
        "document_id": row.document_id,
        "datasource_id": row.datasource_id,
        "file_id": row.file_id,
        "chapter_no": row.chapter_no,
        "chapter_title": row.chapter_title,
        "chunk_id": row.chunk_key,
        "chunk_index": int(row.chunk_index),
        "summary": row.summary or content[:160],
        "content": content,
        "content_preview": content[:2000],
        "source_ref": source_ref,
        "evidence_ref": evidence_ref or f"document_chunk:{int(row.id)}",
    }


def _serialize_legacy_knowledge_source_chunks(source: Any) -> list[dict[str, Any]]:
    metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
    raw_chunks = metadata.get("chunks") if isinstance(metadata.get("chunks"), list) else []
    if not raw_chunks and source.content:
        raw_chunks = [{"chunk_index": 0, "content": source.content, "summary": source.source_name}]
    chunks = []
    for index, item in enumerate(raw_chunks):
        if not isinstance(item, dict):
            continue
        content = str(item.get("content") or item.get("text") or "").strip()
        if not content:
            continue
        chunk_index = int(item.get("chunk_index") if item.get("chunk_index") is not None else index)
        chunks.append({
            "source_id": int(source.id),
            "source_name": source.source_name,
            "source_kind": source.source_kind,
            "document_id": f"knowledge-source-{int(source.id)}",
            "datasource_id": source.datasource_id,
            "file_id": next(iter(_knowledge_source_file_ids(source)), None),
            "chapter_no": item.get("chapter_no"),
            "chapter_title": item.get("chapter_title"),
            "chunk_id": item.get("chunk_id") or f"knowledge-source-{int(source.id)}:chunk:{chunk_index}",
            "chunk_index": chunk_index,
            "summary": item.get("summary") or content[:160],
            "content": content,
            "content_preview": content[:2000],
            "source_ref": {"knowledge_source_id": int(source.id)},
            "evidence_ref": f"knowledge_source:{int(source.id)}:chunk:{chunk_index}",
        })
    return chunks


def _deduplicate_source_chunks(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result = []
    seen = set()
    for chunk in chunks:
        key = str(chunk.get("evidence_ref") or chunk.get("chunk_id") or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(chunk)
    return result


async def _read_knowledge_counts(db: AsyncSession, *, project_id: int, models: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for key, model in models.items():
        counts[key] = int(await db.scalar(select(func.count(model.id)).where(model.project_id == project_id)) or 0)
    return counts


async def _read_knowledge_rows(
    db: AsyncSession,
    *,
    model: Any,
    project_id: int,
    kind: str,
    requested_types: set[str],
    requested_ids: dict[str, set[int]],
    limit: int,
) -> list[Any]:
    if requested_types and kind not in requested_types:
        return []
    if requested_ids and kind not in requested_ids and "*" not in requested_ids:
        return []
    stmt = select(model).where(model.project_id == project_id).order_by(model.id.asc()).limit(limit)
    ids = set(requested_ids.get(kind) or set()) | set(requested_ids.get("*") or set())
    if ids:
        stmt = select(model).where(model.project_id == project_id, model.id.in_(sorted(ids))).order_by(model.id.asc()).limit(limit)
    return list((await db.execute(stmt)).scalars().all())


def _knowledge_ref_pairs(
    *,
    objects: list[Any],
    relations: list[Any],
    terms: list[Any],
    rules: list[Any],
    flows: list[Any],
) -> list[tuple[str, int]]:
    pairs: list[tuple[str, int]] = []
    for kind, rows in (
        ("object", objects),
        ("relation", relations),
        ("term", terms),
        ("rule", rules),
        ("flow", flows),
    ):
        pairs.extend((kind, int(row.id)) for row in rows)
    return pairs


def _serialize_knowledge_attribute(row: Any) -> list[Any]:
    source_fields = _knowledge_attribute_source_fields(row.source_field_hint)
    flags: list[str] = []
    if row.is_identifier:
        flags.append("identifier")
    if row.is_required:
        flags.append("required")
    return [
        row.name,
        row.display_name or row.name,
        row.data_type or "",
        source_fields,
        flags,
    ]


def _serialize_knowledge_evidence(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "knowledge_type": row.knowledge_type,
        "knowledge_id": row.knowledge_id,
        "evidence_type": row.evidence_type,
        "source_id": row.source_id,
        "artifact_uri": row.artifact_uri,
        "locator": dict(row.locator_json or {}),
        "snippet": row.snippet,
        "structured_payload": dict(row.structured_payload_json or {}),
        "confidence": float(row.confidence or 0),
    }


def _serialize_knowledge_object(
    row: Any,
    *,
    mode: str,
    attributes: list[list[Any]],
    attribute_ids: list[int],
    attribute_count: int,
    evidence_refs: list[dict[str, Any]],
) -> dict[str, Any]:
    if mode == "inventory":
        return {
            "id": row.id,
            "name": row.display_name or row.canonical_name,
            "canonical_name": row.canonical_name,
            "domain": row.domain,
            "object_type": row.object_type,
            "attribute_count": max(int(attribute_count or 0), len(attributes)),
            "has_risk": bool(row.has_risk),
        }
    payload = {
        "id": row.id,
        "name": row.display_name or row.canonical_name,
        "canonical_name": row.canonical_name,
        "display_name": row.display_name,
        "english_name": row.english_name,
        "domain": row.domain,
        "object_type": row.object_type,
        "definition": str(row.definition or ""),
        "confidence": float(row.confidence or 0),
        "has_risk": bool(row.has_risk),
        "risk_reasons": list(row.risk_reasons or []),
        "is_core": bool(row.is_core),
        "attribute_count": max(int(attribute_count or 0), len(attributes)),
    }
    if mode in {"detail", "evidence"}:
        payload["attribute_columns"] = [
            "name",
            "label",
            "type",
            "sources",
            "flags",
        ]
        payload["attributes"] = attributes
        payload["attribute_ids"] = attribute_ids
    if mode == "evidence" and row.source_summary:
        payload["source_summary"] = dict(row.source_summary or {})
    if mode == "evidence" and evidence_refs:
        payload["evidence_refs"] = evidence_refs
    return payload


def _serialize_knowledge_relation(row: Any, *, object_name_by_id: dict[int, str], mode: str, evidence_refs: list[dict[str, Any]]) -> dict[str, Any]:
    if mode == "inventory":
        return {
            "id": row.id,
            "subject_object_id": row.subject_object_id,
            "subject_name": object_name_by_id.get(int(row.subject_object_id), ""),
            "predicate": row.predicate,
            "object_object_id": row.object_object_id,
            "object_name": object_name_by_id.get(int(row.object_object_id), ""),
            "relation_type": row.relation_type,
            "has_risk": bool(row.has_risk),
        }
    payload = {
        "id": row.id,
        "subject_object_id": row.subject_object_id,
        "subject_name": object_name_by_id.get(int(row.subject_object_id), ""),
        "predicate": row.predicate,
        "object_object_id": row.object_object_id,
        "object_name": object_name_by_id.get(int(row.object_object_id), ""),
        "relation_type": row.relation_type,
        "description": str(row.description or ""),
        "evidence_type": row.evidence_type,
        "confidence": float(row.confidence or 0),
        "has_risk": bool(row.has_risk),
        "risk_reasons": list(row.risk_reasons or []),
    }
    if mode == "evidence" and evidence_refs:
        payload["evidence_refs"] = evidence_refs
    return payload


def _serialize_knowledge_term(row: Any, *, mode: str, evidence_refs: list[dict[str, Any]]) -> dict[str, Any]:
    if mode == "inventory":
        return {
            "id": row.id,
            "term": row.term,
            "name": row.term,
            "domain": row.domain,
            "related_object_id": row.related_object_id,
            "has_risk": bool(row.has_risk),
        }
    payload = {
        "id": row.id,
        "term": row.term,
        "name": row.term,
        "aliases": list(row.aliases_json or []),
        "english_name": row.english_name,
        "definition": str(row.definition or ""),
        "domain": row.domain,
        "related_object_id": row.related_object_id,
        "field_mapping_hint": row.field_mapping_hint,
        "confidence": float(row.confidence or 0),
        "has_risk": bool(row.has_risk),
        "risk_reasons": list(row.risk_reasons or []),
    }
    if mode == "evidence" and evidence_refs:
        payload["evidence_refs"] = evidence_refs
    return payload


def _serialize_knowledge_rule(row: Any, *, mode: str, evidence_refs: list[dict[str, Any]]) -> dict[str, Any]:
    if mode == "inventory":
        return {
            "id": row.id,
            "name": row.name,
            "rule_kind": row.rule_kind,
            "applicable_object_id": row.applicable_object_id,
            "severity": row.severity,
            "has_risk": bool(row.has_risk),
        }
    payload = {
        "id": row.id,
        "name": row.name,
        "rule_kind": row.rule_kind,
        "description": str(row.description or ""),
        "applicable_scope": row.applicable_scope,
        "applicable_object_id": row.applicable_object_id,
        "condition_expression": row.condition_expression,
        "business_formula": row.business_formula,
        "severity": row.severity,
        "confidence": float(row.confidence or 0),
        "has_risk": bool(row.has_risk),
        "risk_reasons": list(row.risk_reasons or []),
    }
    if mode == "evidence" and evidence_refs:
        payload["evidence_refs"] = evidence_refs
    return payload


# 流程详情回读的分页上限：大流程一次只回读部分节点/流转，避免撑爆上下文；
# 其余内容用 manage_business_flow 工具的 page/limit 参数按页读取
FLOW_DETAIL_NODE_LIMIT = 40
FLOW_DETAIL_EDGE_LIMIT = 60


def _serialize_knowledge_flow(row: Any, *, mode: str, evidence_refs: list[dict[str, Any]]) -> dict[str, Any]:
    if mode == "inventory":
        return {
            "id": row.id,
            "name": row.name,
            "flow_type": row.flow_type,
            "participant_count": len(row.participants_json or []),
            "node_count": len(row.nodes_json or []),
            "has_risk": bool(row.has_risk),
        }
    nodes = list(row.nodes_json or [])
    edges = list(row.edges_json or [])
    node_count = len(nodes)
    edge_count = len(edges)
    payload = {
        "id": row.id,
        "name": row.name,
        "flow_type": row.flow_type,
        "description": str(row.description or ""),
        "participants": list(row.participants_json or []),
        "node_count": node_count,
        "edge_count": edge_count,
        # 大流程有界回读：超出上限的节点/流转用 manage_business_flow(operation=get, mode=detail, page/limit) 分页读取
        "nodes": nodes[:FLOW_DETAIL_NODE_LIMIT],
        "edges": edges[:FLOW_DETAIL_EDGE_LIMIT],
        "nodes_truncated": node_count > FLOW_DETAIL_NODE_LIMIT,
        "edges_truncated": edge_count > FLOW_DETAIL_EDGE_LIMIT,
        "confidence": float(row.confidence or 0),
        "has_risk": bool(row.has_risk),
        "risk_reasons": list(row.risk_reasons or []),
    }
    if payload["nodes_truncated"] or payload["edges_truncated"]:
        payload["truncation_hint"] = (
            "该流程较大，本次只回读部分节点/流转。需要其余内容时请使用 manage_business_flow"
            "(operation=get, mode=detail, node_page/edge_page 与 limit) 分页读取，"
            "或用 operation=update 只提交要修改的部分（未提交的字段保持不变）。"
        )
    if mode == "evidence" and evidence_refs:
        payload["evidence_refs"] = evidence_refs
    return payload


def _knowledge_source_rows_to_chunks(rows: list[Any], *, limit: int) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    for source in rows:
        raw_chunks = []
        metadata = dict(source.metadata_json or {})
        if isinstance(metadata.get("chunks"), list):
            raw_chunks = metadata["chunks"]
        if not raw_chunks and source.content:
            raw_chunks = [{"chunk_index": 0, "content": source.content, "summary": source.source_name}]
        for index, item in enumerate(raw_chunks):
            if len(chunks) >= limit:
                return chunks
            if not isinstance(item, dict):
                continue
            content = str(item.get("content") or item.get("text") or item.get("content_preview") or "")
            if not content:
                continue
            chunks.append({
                "source_id": source.id,
                "source_name": source.source_name,
                "source_kind": source.source_kind,
                "content_type": source.content_type,
                "chunk_id": item.get("chunk_id") or f"knowledge_source:{source.id}:chunk:{item.get('chunk_index', index)}",
                "chunk_index": item.get("chunk_index", index),
                "summary": item.get("summary") or content[:160],
                "content_preview": content[:2000],
                "evidence_ref": f"knowledge_source:{source.id}:chunk:{item.get('chunk_index', index)}",
            })
    return chunks


async def _persist_knowledge_candidates(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """持久化 Agent 产出的知识草案。"""
    import uuid
    from app.models.knowledge_v2 import (
        KnowledgeEvidence,
        KnowledgeExtractionJob,
        KnowledgeFlow,
        KnowledgeObject,
        KnowledgeObjectAction,
        KnowledgeObjectAttribute,
        KnowledgeRelation,
        KnowledgeRule,
        KnowledgeTerm,
    )

    batch_id = payload.get("batch_id") or f"knowledge_batch_{uuid.uuid4().hex[:12]}"
    project_id = _knowledge_project_id(payload, conversation)
    if not project_id:
        return {"success": False, "error": "缺少 project_id"}, "failed", False

    # 依据锚点：一次调用内按来源缓存「引文 → 分片」索引，并累计锚定结果，
    # 让模型在同一轮就看到"有多少条依据真的锚到了分片"，不必等收尾看覆盖才发现。
    anchor_index_cache: Dict[int, Any] = {}
    source_cache: Dict[str, Optional[int]] = {}
    anchor_stats: Dict[str, Any] = {"verdicts": {}, "repaired": 0, "unanchored": 0, "examples": []}
    evidence_user_id = getattr(conversation, "owner_user_id", None)

    job, job_error = await _resolve_existing_knowledge_extraction_job(
        db,
        project_id=int(project_id),
        payload=payload,
        conversation=conversation,
        session_id=session_id,
    )
    if job_error:
        return {
            "success": False,
            "error": {
                "code": "invalid_knowledge_job",
                "message": job_error,
            },
            "summary": f"知识提取批次未保存：{job_error}。",
        }, "failed", False

    job_id = int(job.id) if job is not None else None
    default_source_id = _safe_int(payload.get("source_id") or payload.get("knowledge_source_id"))
    current_execution_id = str(payload.get("execution_id") or "").strip()
    job_status = str(getattr(job, "status", "") or "").strip().lower()
    job_options = (
        dict(job.options_json or {})
        if job is not None and isinstance(job.options_json, dict)
        else {}
    )
    terminal_execution_id = str(
        job_options.get("terminal_execution_id") or ""
    ).strip()
    resumes_previous_execution = bool(
        job is not None and job_status not in {"", "pending", "running"}
    )
    if job is None:
        initial_options = {
            "source": "harness_agent",
            "conversation_id": getattr(conversation, "conversation_id", None) or session_id or None,
            "batch_id": batch_id,
        }
        if "knowledge_scope" in payload:
            initial_options.update(
                {
                    "knowledge_scope": normalize_knowledge_scope(payload.get("knowledge_scope")),
                    "knowledge_scope_authorized": payload.get("knowledge_scope_authorized") is True,
                    "curation_reason": str(payload.get("curation_reason") or "").strip() or None,
                }
            )
        job = KnowledgeExtractionJob(
            project_id=int(project_id),
            source_id=default_source_id,
            job_type=str(payload.get("job_type") or "agent_extraction")[:32],
            status="running",
            progress=10,
            current_step="Harness Agent 正在保存知识提取结果",
            review_required=False,
            options_json=initial_options,
            created_by=_safe_int(getattr(conversation, "owner_user_id", None)),
            started_at=datetime.now(),
        )
        db.add(job)
        await db.flush()
        job_id = int(job.id)
    else:
        default_source_id = _safe_int(job.source_id) or default_source_id
    job_options = (
        dict(job.options_json or {})
        if job is not None and isinstance(job.options_json, dict)
        else {}
    )
    evidence_scope, evidence_scope_error = await _resolve_knowledge_evidence_scope(
        db,
        payload=payload,
        conversation=conversation,
        session_id=session_id,
    )
    if evidence_scope_error:
        return {
            "success": False,
            "error": {
                "code": "invalid_knowledge_scope",
                "message": evidence_scope_error,
            },
            "summary": f"知识提取范围未保存：{evidence_scope_error}。",
        }, "validation_failed", False
    if evidence_scope is not None:
        job_options.update(
            {
                "datasource_ids": list(evidence_scope.datasource_ids),
                "datasource_names": list(evidence_scope.datasource_names),
                "file_ids": list(evidence_scope.file_ids),
                "knowledge_source_ids": list(evidence_scope.knowledge_source_ids),
            }
        )
        if evidence_scope.datasource_ids:
            job_options["selected_datasources"] = [
                {
                    "datasource_id": datasource_id,
                    "name": datasource_name,
                }
                for datasource_id, datasource_name in zip(
                    evidence_scope.datasource_ids,
                    evidence_scope.datasource_names,
                )
            ]
        else:
            job_options.pop("selected_datasources", None)
        if len(evidence_scope.datasource_ids) == 1:
            job_options["datasource_id"] = evidence_scope.datasource_ids[0]
        else:
            job_options.pop("datasource_id", None)
        # 资料型提取：把来源落到 job.source_id，finalize 的索引刷新才能按来源取原文分片。
        if getattr(job, "source_id", None) is None and evidence_scope.knowledge_source_ids:
            job.source_id = int(evidence_scope.knowledge_source_ids[0])
        job.options_json = job_options
        await db.flush()
    knowledge_scope, scope_authorized, curation_reason = (
        _knowledge_scope_context(payload=payload, job_options=job_options)
    )
    raw_draft = payload.get("extracted_knowledge")
    if not isinstance(raw_draft, dict):
        return {
            "success": False,
            "error": {
                "code": "invalid_knowledge_draft_json",
                "message": "extracted_knowledge 必须是 JSON 对象。",
            },
            "summary": "知识草案格式错误：extracted_knowledge 必须是 JSON 对象。",
            "display": {
                "title": "保存知识提取结果",
                "summary": "知识草案不是合法 JSON 对象。",
            },
        }, "failed", False
    draft = _normalize_knowledge_draft(raw_draft)
    if not any(draft.values()):
        return {
            "success": False,
            "error": {
                "code": "empty_knowledge_batch",
                "message": "知识候选为空；确实没有新增内容时应直接完成 no_change。",
            },
            "summary": "知识批次为空，未执行保存。",
        }, "validation_failed", False
    # 写前疑似重复候选（只给候选、不阻断）：键级合并之外的"异名同实体/近义谓词/上下位"
    # 平台此前不给清单，只能靠模型自觉回读；这份清单进工具结果，要求模型逐条裁决。
    suspected_duplicates: Dict[str, Any] = {}
    try:
        from services.knowledge_duplicate_guard import find_write_time_duplicates

        suspected_duplicates = await find_write_time_duplicates(
            db,
            project_id=int(project_id),
            draft=draft,
        )
    except Exception as exc:  # 判重是增强项：算不出来也不能挡住保存
        logger.warning("knowledge duplicate guard failed: %s", exc)
        suspected_duplicates = {}
    source_ids = {
        int(value)
        for value in (
            (list(evidence_scope.knowledge_source_ids) if evidence_scope is not None else [])
            + _normalize_source_ids(job_options.get("knowledge_source_ids"))
        )
    }
    datasource_ids = set(
        evidence_scope.datasource_ids if evidence_scope is not None else ()
    )
    datasource_ids.update(
        _normalize_source_ids(job_options.get("datasource_id"))
        + _normalize_source_ids(job_options.get("datasource_ids"))
    )
    datasource_names = {
        str(value).strip().casefold()
        for value in (
            list(evidence_scope.datasource_names) if evidence_scope is not None else []
        )
        if str(value or "").strip()
    }
    file_ids = set(_unique_non_empty_strings(
        [
            *_collect_file_ids(job_options),
            *(list(evidence_scope.file_ids) if evidence_scope is not None else []),
            *_collect_file_paths(job_options),
        ]
    ))
    historical_mutation_count = sum(
        1
        for _kind, item, _operation in _knowledge_scope_mutation_items(draft)
        if not _evidence_matches_knowledge_scope(
            item,
            source_ids=source_ids,
            datasource_ids=datasource_ids,
            datasource_names=datasource_names,
            file_ids=file_ids,
        )
    )
    structured_source_schemas = await _knowledge_job_source_schemas(
        db,
        project_id=int(project_id),
        job=job,
    )
    counts = {
        "objects": 0,
        "attributes": 0,
        "actions": 0,
        "terms": 0,
        "rules": 0,
        "relations": 0,
        "flows": 0,
        "evidences": 0,
    }
    created_counts = {key: 0 for key in counts if key != "evidences"}
    updated_counts = {key: 0 for key in counts if key != "evidences"}
    removed_counts = {
        "objects": 0,
        "attributes": 0,
        "actions": 0,
        "terms": 0,
        "rules": 0,
        "relations": 0,
        "flows": 0,
        "evidences": 0,
    }
    rejected_counts = {
        "objects": 0,
        "attributes": 0,
        "actions": 0,
        "terms": 0,
        "rules": 0,
        "relations": 0,
        "flows": 0,
    }
    validation_issues: List[Dict[str, Any]] = []
    before_counts = await _project_knowledge_counts(
        db,
        int(project_id),
        KnowledgeObject=KnowledgeObject,
        KnowledgeTerm=KnowledgeTerm,
        KnowledgeRule=KnowledgeRule,
        KnowledgeRelation=KnowledgeRelation,
        KnowledgeFlow=KnowledgeFlow,
    )
    evidence_refs: List[Any] = []
    object_id_map: Dict[str, int] = await _load_project_object_id_map(db, int(project_id), KnowledgeObject)
    deleted_relation_ids: set[int] = set()
    for item in draft["objects"]:
        operation = str(item.get("operation") or "").strip().casefold()
        requested_knowledge_id = _safe_int(item.get("knowledge_id"))
        if operation:
            mutation_issue = _mutation_validation_issue(
                "objects",
                item,
                operation=operation,
                knowledge_id=requested_knowledge_id,
            )
            if mutation_issue is not None:
                rejected_counts["objects"] += 1
                validation_issues.append(mutation_issue)
                continue
            requested_attribute_mode = str(item.get("attribute_mode") or "").strip().casefold()
            if requested_attribute_mode not in {"", "replace"}:
                rejected_counts["objects"] += 1
                validation_issues.append({
                    "kind": "objects",
                    "name": f"object:{requested_knowledge_id}",
                    "reasons": ["attribute_mode 只允许 replace；不传时按增量合并"],
                })
                continue
            if requested_attribute_mode == "replace" and not _valid_object_attributes(item):
                rejected_counts["objects"] += 1
                validation_issues.append({
                    "kind": "objects",
                    "name": f"object:{requested_knowledge_id}",
                    "reasons": ["attribute_mode=replace 不能提交空 attributes；删除对象请使用 operation=delete"],
                })
                continue
            existing_obj = (
                await db.execute(
                    select(KnowledgeObject).where(
                        KnowledgeObject.project_id == int(project_id),
                        KnowledgeObject.id == int(requested_knowledge_id),
                    ).limit(1)
                )
            ).scalar_one_or_none()
            if existing_obj is None:
                rejected_counts["objects"] += 1
                validation_issues.append({
                    "kind": "objects",
                    "name": f"object:{requested_knowledge_id}",
                    "reasons": ["knowledge_id 不属于当前项目中的业务对象，未执行编辑或删除"],
                })
                continue
            if operation == "delete":
                relation_ids = list((await db.execute(
                    select(KnowledgeRelation.id).where(
                        KnowledgeRelation.project_id == int(project_id),
                        or_(
                            KnowledgeRelation.subject_object_id == int(existing_obj.id),
                            KnowledgeRelation.object_object_id == int(existing_obj.id),
                        ),
                    )
                )).scalars().all())
                relation_ids = [
                    int(relation_id)
                    for relation_id in relation_ids
                    if int(relation_id) not in deleted_relation_ids
                ]
                for relation_id in relation_ids:
                    removed_counts["evidences"] += await _delete_knowledge_evidence(
                        db,
                        project_id=int(project_id),
                        knowledge_type="relation",
                        knowledge_id=int(relation_id),
                        KnowledgeEvidence=KnowledgeEvidence,
                    )
                removed_counts["relations"] += len(relation_ids)
                deleted_relation_ids.update(int(relation_id) for relation_id in relation_ids)
                removed_counts["evidences"] += await _delete_knowledge_evidence(
                    db,
                    project_id=int(project_id),
                    knowledge_type="object",
                    knowledge_id=int(existing_obj.id),
                    KnowledgeEvidence=KnowledgeEvidence,
                )
                attribute_count = await db.scalar(
                    select(func.count(KnowledgeObjectAttribute.id)).where(
                        KnowledgeObjectAttribute.object_id == int(existing_obj.id)
                    )
                )
                removed_counts["attributes"] += int(attribute_count or 0)
                await db.delete(existing_obj)
                removed_counts["objects"] += 1
                object_id_map = {
                    key: value for key, value in object_id_map.items()
                    if int(value) != int(existing_obj.id)
                }
                evidence_refs.extend(_evidence_refs(item))
                continue
            # update is intentionally ID-based; omitted fields retain their current values.
            object_name = _first_text(
                item,
                "object_name", "entity_name", "business_object_name", "name",
                "display_name", "canonical_name",
            )
            if object_name:
                existing_obj.display_name = object_name
                existing_obj.canonical_name = _canonical_name(object_name)
            for field, keys in (
                ("english_name", ("object_name_en", "entity_name_en", "english_name", "name_en")),
                ("domain", ("domain", "category")),
                ("object_type", ("object_type",)),
                ("definition", ("definition", "description")),
            ):
                value = _first_text(item, *keys)
                if value:
                    setattr(existing_obj, field, value)
            if "confidence" in item:
                existing_obj.confidence = _confidence(item)
            existing_obj.updated_at = datetime.now()
            _register_object_id_aliases(
                object_id_map,
                int(existing_obj.id),
                item,
                existing_obj.display_name,
                existing_obj.canonical_name,
                existing_obj.display_name,
                existing_obj.english_name,
            )
            # Continue through the attribute updater below so an object edit can also
            # add, replace, or delete individual attributes in the same operation.
            item = dict(item)
            item["name"] = existing_obj.display_name
            item["knowledge_id"] = existing_obj.id
            item["operation"] = ""
        name = _first_text(
            item,
            "object_name",
            "entity_name",
            "business_object_name",
            "name",
            "display_name",
            "canonical_name",
        )
        if not name:
            continue
        object_issue = _knowledge_item_validation_issue("objects", item, name=name)
        if operation == "update" and not _valid_object_attributes(item):
            object_issue = None
        if object_issue is not None:
            rejected_counts["objects"] += 1
            validation_issues.append(object_issue)
            continue
        attribute_mode = str(item.get("attribute_mode") or "").strip().casefold()
        if attribute_mode not in {"", "replace"}:
            rejected_counts["objects"] += 1
            validation_issues.append(
                {
                    "kind": "objects",
                    "name": name,
                    "reasons": ["attribute_mode 只允许 replace；不传时按增量合并"],
                }
            )
            continue
        replace_attributes = attribute_mode == "replace"
        requested_knowledge_id = _safe_int(item.get("knowledge_id"))
        if replace_attributes and requested_knowledge_id is None:
            rejected_counts["objects"] += 1
            validation_issues.append(
                {
                    "kind": "objects",
                    "name": name,
                    "reasons": [
                        "attribute_mode=replace 必须提供由 read_knowledge(detail) 回读的 knowledge_id"
                    ],
                }
            )
            continue
        canonical = _canonical_name(name)
        if replace_attributes or operation == "update":
            existing = await db.execute(
                select(KnowledgeObject).where(
                    KnowledgeObject.project_id == int(project_id),
                    KnowledgeObject.id == int(requested_knowledge_id),
                ).limit(1)
            )
        else:
            existing = await db.execute(
                select(KnowledgeObject).where(
                    KnowledgeObject.project_id == int(project_id),
                    KnowledgeObject.canonical_name == canonical,
                ).order_by(KnowledgeObject.id.asc()).limit(1)
            )
        obj = existing.scalar_one_or_none()
        # 中文名逐批措辞可能略有差异（如「服务订单」vs「售后主单」），
        # 但英文标识稳定：带 english_name 的新对象先按英文标识（含去 af_/dim_ 等
        # 短前缀的归一化形式）回查同源对象，避免同一英文表名因中文措辞不同产生重复对象
        incoming_english = _first_text(item, "object_name_en", "entity_name_en", "english_name", "name_en")
        if obj is None and incoming_english:
            normalized = _normalize_english_identifier(str(incoming_english))
            english_candidates = (
                await db.execute(
                    select(KnowledgeObject)
                    .where(KnowledgeObject.project_id == int(project_id))
                    .order_by(KnowledgeObject.id.asc())
                )
            ).scalars().all()
            for candidate_obj in english_candidates:
                candidate_english = str(candidate_obj.english_name or "").strip()
                if not candidate_english:
                    continue
                if (
                    _normalize_english_identifier(candidate_english) == normalized
                    or candidate_english.casefold() == str(incoming_english).casefold()
                ):
                    obj = candidate_obj
                    break
        if replace_attributes and (
            obj is None or str(obj.canonical_name or "") != canonical
        ):
            rejected_counts["objects"] += 1
            validation_issues.append(
                {
                    "kind": "objects",
                    "name": name,
                    "reasons": [
                        "knowledge_id 不属于当前项目中的同名业务对象，未执行属性替换"
                    ],
                }
            )
            continue
        source_summary = _knowledge_object_source_summary(
            item,
        )
        if obj is None:
            english_name = _first_text(item, "object_name_en", "entity_name_en", "english_name", "name_en")
            obj = KnowledgeObject(
                project_id=int(project_id),
                created_from_job_id=job_id,
                canonical_name=canonical,
                display_name=name,
                english_name=english_name,
                domain=_first_text(item, "domain", "category"),
                object_type=_first_text(item, "object_type", default="core"),
                definition=_first_text(item, "definition", "description"),
                source_summary=source_summary,
                confidence=_confidence(item),
                is_core=_first_text(item, "object_type", default="core") == "core",
                has_risk=False,
                risk_reasons=[],
            )
            db.add(obj)
            await db.flush()
            created_counts["objects"] += 1
        else:
            obj.display_name = obj.display_name or name
            if operation != "update":
                obj.definition = _longer_text(obj.definition, _first_text(item, "definition", "description"))
                obj.confidence = max(float(obj.confidence or 0), _confidence(item))
                obj.source_summary = _knowledge_object_source_summary(
                    item,
                    existing=obj.source_summary,
                )
            obj.updated_at = datetime.now()
            updated_counts["objects"] += 1
        counts["objects"] += 1
        if not obj.english_name:
            incoming_english_name = _first_text(item, "object_name_en", "entity_name_en", "english_name", "name_en")
            if incoming_english_name:
                obj.english_name = incoming_english_name
        _register_object_id_aliases(object_id_map, int(obj.id), item, name, canonical, obj.display_name, obj.english_name)
        existing_attributes = await _load_and_dedupe_knowledge_object_attributes(
            db,
            object_id=int(obj.id),
            KnowledgeObjectAttribute=KnowledgeObjectAttribute,
        )
        attribute_index = _knowledge_attribute_index(existing_attributes)
        retained_attribute_objects: set[int] = set()
        deleted_attribute_objects: set[int] = set()

        for attr in _valid_object_attributes(item):
            attr_operation = str(attr.get("operation") or "").strip().casefold()
            if attr_operation:
                attr_evidence_item = attr
                if not _evidence_refs(attr) and _evidence_refs(item):
                    attr_evidence_item = dict(attr)
                    attr_evidence_item["evidence_refs"] = item.get("evidence_refs")
                attr_id = _safe_int(attr.get("knowledge_id") or attr.get("attribute_id") or attr.get("id"))
                attr_issue = _mutation_validation_issue(
                    "attributes",
                    attr_evidence_item,
                    operation=attr_operation,
                    knowledge_id=attr_id,
                )
                if attr_issue is not None:
                    rejected_counts["attributes"] += 1
                    validation_issues.append(attr_issue)
                    continue
                existing_attr = next(
                    (row for row in existing_attributes if int(row.id) == int(attr_id)),
                    None,
                )
                if existing_attr is None:
                    rejected_counts["attributes"] += 1
                    validation_issues.append({
                        "kind": "attributes",
                        "name": f"attribute:{attr_id}",
                        "reasons": ["attribute knowledge_id 不属于当前业务对象，未执行编辑或删除"],
                    })
                    continue
                if attr_operation == "delete":
                    await db.delete(existing_attr)
                    removed_counts["attributes"] += 1
                    deleted_attribute_objects.add(id(existing_attr))
                    evidence_refs.extend(_evidence_refs(attr_evidence_item))
                    continue
                changed = False
                invalid_attribute_name = False
                for field, keys in (
                    ("name", ("name", "name_en")),
                    ("display_name", ("display_name", "name_zh")),
                    ("data_type", ("type", "data_type")),
                    ("definition", ("description", "definition")),
                ):
                    if any(key in attr for key in keys):
                        value = _first_text(attr, *keys)
                        if field == "name" and not value:
                            rejected_counts["attributes"] += 1
                            validation_issues.append({
                                "kind": "attributes",
                                "name": f"attribute:{attr_id}",
                                "reasons": ["属性名称不能为空"],
                            })
                            invalid_attribute_name = True
                            break
                        setattr(existing_attr, field, value or None)
                        changed = True
                if invalid_attribute_name:
                    continue
                if "nullable" in attr:
                    existing_attr.nullable = bool(attr.get("nullable"))
                    changed = True
                if "is_required" in attr or "required" in attr:
                    existing_attr.is_required = bool(attr.get("is_required") or attr.get("required"))
                    existing_attr.nullable = not existing_attr.is_required
                    changed = True
                if "is_identifier" in attr or "is_pk" in attr:
                    existing_attr.is_identifier = bool(attr.get("is_identifier") or attr.get("is_pk"))
                    changed = True
                if any(key in attr for key in ("field", "source_field", "field_name")):
                    existing_attr.source_field_hint = _knowledge_attribute_source_hint(
                        item,
                        source_field=_first_text(attr, "field", "source_field", "field_name"),
                        schemas=structured_source_schemas,
                        job_id=job_id,
                    )
                    changed = True
                if "confidence" in attr:
                    existing_attr.confidence = _confidence(attr)
                    changed = True
                if not changed:
                    rejected_counts["attributes"] += 1
                    validation_issues.append({
                        "kind": "attributes",
                        "name": f"attribute:{attr_id}",
                        "reasons": ["属性 update 未提供任何可编辑字段"],
                    })
                    continue
                updated_counts["attributes"] += 1
                counts["attributes"] += 1
                retained_attribute_objects.add(id(existing_attr))
                evidence_refs.extend(_evidence_refs(attr_evidence_item))
                continue
            attr_name = _first_text(attr, "name", "display_name", "field", "name_zh", "name_en", "field_name")
            if not attr_name:
                continue
            display_name = _first_text(attr, "display_name", "name_zh", default=attr_name)
            source_field = _first_text(attr, "field", "source_field", "field_name")
            incoming_source_hint = _knowledge_attribute_source_hint(
                item,
                source_field=source_field,
                schemas=structured_source_schemas,
                job_id=job_id,
            )
            existing_attribute = _match_knowledge_attribute(
                attribute_index,
                name=attr_name,
                display_name=display_name,
                source_field=source_field,
            )
            if existing_attribute is None:
                existing_attribute = KnowledgeObjectAttribute(
                    object_id=obj.id,
                    name=attr_name,
                    display_name=display_name,
                    data_type=_first_text(attr, "type", "data_type"),
                    definition=_first_text(attr, "description", "definition"),
                    nullable=not bool(attr.get("is_required") or attr.get("required")),
                    is_identifier=bool(attr.get("is_pk") or attr.get("is_identifier")),
                    is_required=bool(attr.get("is_required") or attr.get("required")),
                    source_field_hint=incoming_source_hint,
                    confidence=_confidence(attr, default=_confidence(item)),
                )
                db.add(existing_attribute)
                existing_attributes.append(existing_attribute)
                _index_knowledge_attribute(attribute_index, existing_attribute)
                created_counts["attributes"] += 1
            else:
                _update_knowledge_object_attribute(
                    existing_attribute,
                    attr,
                    name=attr_name,
                    display_name=display_name,
                    source_field_hint=incoming_source_hint,
                    default_confidence=_confidence(item),
                )
                _index_knowledge_attribute(attribute_index, existing_attribute)
                updated_counts["attributes"] += 1
            retained_attribute_objects.add(id(existing_attribute))
            counts["attributes"] += 1
        if replace_attributes:
            for existing_attribute in existing_attributes:
                if (
                    id(existing_attribute) in retained_attribute_objects
                    or id(existing_attribute) in deleted_attribute_objects
                ):
                    continue
                await db.delete(existing_attribute)
                removed_counts["attributes"] += 1
        # 动作/函数候选（业务流程活动/事件节点沉淀）：按名称幂等合并，支持 knowledge_id+operation=update/delete
        action_items = [a for a in (item.get("actions") or []) if isinstance(a, dict)]
        if action_items:
            existing_actions = (
                await db.execute(
                    select(KnowledgeObjectAction).where(KnowledgeObjectAction.object_id == int(obj.id))
                )
            ).scalars().all()
            action_by_name = {str(a.name or ""): a for a in existing_actions}
            for action_item in action_items:
                action_operation = str(action_item.get("operation") or "").strip().casefold()
                action_name = _first_text(action_item, "name", "display_name")
                if not action_name:
                    continue
                if action_operation == "delete":
                    target = action_by_name.pop(str(action_name), None)
                    if target is None:
                        action_id = _safe_int(action_item.get("knowledge_id"))
                        target = next((a for a in existing_actions if action_id is not None and int(a.id) == int(action_id)), None)
                    if target is not None:
                        await db.delete(target)
                        removed_counts["actions"] += 1
                    continue
                existing_action = action_by_name.get(str(action_name))
                if existing_action is None:
                    existing_action = KnowledgeObjectAction(
                        object_id=int(obj.id),
                        name=action_name,
                        display_name=action_name,
                        kind=_first_text(action_item, "kind", default="function"),
                        definition=_first_text(action_item, "definition", "description"),
                        source_summary=_knowledge_object_source_summary(item),
                        confidence=_confidence(action_item, default=_confidence(item)),
                    )
                    db.add(existing_action)
                    action_by_name[str(action_name)] = existing_action
                    created_counts["actions"] += 1
                else:
                    if "kind" in action_item:
                        existing_action.kind = _first_text(action_item, "kind", default=existing_action.kind or "function")
                    existing_action.definition = _longer_text(
                        existing_action.definition,
                        _first_text(action_item, "definition", "description"),
                    )
                    existing_action.source_summary = _knowledge_object_source_summary(
                        item, existing=existing_action.source_summary
                    )
                    existing_action.confidence = max(
                        float(existing_action.confidence or 0),
                        _confidence(action_item, default=_confidence(item)),
                    )
                    updated_counts["actions"] += 1
                counts["actions"] += 1
        counts["evidences"] += await _persist_evidence(
            db,
            project_id=int(project_id),
            source_id=default_source_id,
            anchor_index_cache=anchor_index_cache,
            anchor_stats=anchor_stats,
            source_cache=source_cache,
            user_id=evidence_user_id,
            knowledge_type="object",
            knowledge_id=obj.id,
            item=item,
        )
        evidence_refs.extend(_evidence_refs(item))

    for item in draft["terms"]:
        operation = str(item.get("operation") or "").strip().casefold()
        requested_knowledge_id = _safe_int(item.get("knowledge_id"))
        if operation:
            mutation_issue = _mutation_validation_issue(
                "terms", item, operation=operation, knowledge_id=requested_knowledge_id
            )
            if mutation_issue is not None:
                rejected_counts["terms"] += 1
                validation_issues.append(mutation_issue)
                continue
            term = (
                await db.execute(
                    select(KnowledgeTerm).where(
                        KnowledgeTerm.project_id == int(project_id),
                        KnowledgeTerm.id == int(requested_knowledge_id),
                    ).limit(1)
                )
            ).scalar_one_or_none()
            if term is None:
                rejected_counts["terms"] += 1
                validation_issues.append({
                    "kind": "terms",
                    "name": f"term:{requested_knowledge_id}",
                    "reasons": ["knowledge_id 不属于当前项目中的业务术语，未执行编辑或删除"],
                })
                continue
            if operation == "delete":
                removed_counts["evidences"] += await _delete_knowledge_evidence(
                    db, project_id=int(project_id), knowledge_type="term",
                    knowledge_id=int(term.id), KnowledgeEvidence=KnowledgeEvidence,
                )
                await db.delete(term)
                removed_counts["terms"] += 1
            else:
                related_object_ref = _first_text(
                    item, "related_object", "related_entity", "object_name"
                )
                if any(key in item for key in ("related_object", "related_entity", "object_name")) and related_object_ref:
                    related_object_id = _resolve_object_id(object_id_map, related_object_ref)
                    if related_object_id is None:
                        rejected_counts["terms"] += 1
                        validation_issues.append({
                            "kind": "terms",
                            "name": f"term:{requested_knowledge_id}",
                            "reasons": ["related_object 必须解析到当前项目中的业务对象；未修改术语"],
                        })
                        continue
                if "term" in item or "term_name" in item or "name" in item or "display_name" in item:
                    new_term_name = _first_text(item, "term", "term_name", "business_term", "name", "display_name")[:255]
                    if not new_term_name:
                        rejected_counts["terms"] += 1
                        validation_issues.append({
                            "kind": "terms",
                            "name": f"term:{requested_knowledge_id}",
                            "reasons": ["术语名称不能为空"],
                        })
                        continue
                    term.term = new_term_name
                if "aliases" in item:
                    term.aliases_json = _string_list(item.get("aliases"))
                if "term_en" in item or "english_name" in item:
                    term.english_name = _first_text(item, "term_en", "english_name") or None
                if "definition" in item or "description" in item:
                    term.definition = _first_text(item, "definition", "description") or None
                if "domain" in item or "category" in item:
                    term.domain = _first_text(item, "domain", "category") or None
                if related_object_ref:
                    term.related_object_id = related_object_id
                if any(key in item for key in ("source_field", "field_mapping_hint", "field")):
                    term.field_mapping_hint = _first_text(item, "source_field", "field_mapping_hint", "field") or None
                if "confidence" in item:
                    term.confidence = _confidence(item)
                term.updated_at = datetime.now()
                updated_counts["terms"] += 1
                counts["evidences"] += await _persist_evidence(
                    db,
                    project_id=int(project_id),
                    source_id=default_source_id,
                    knowledge_type="term",
                    knowledge_id=int(term.id),
                    item=item,
                    anchor_index_cache=anchor_index_cache,
                    anchor_stats=anchor_stats,
                    source_cache=source_cache,
                    user_id=evidence_user_id,
                )
            evidence_refs.extend(_evidence_refs(item))
            await db.flush()
            continue
        term_name = _first_text(item, "term", "term_name", "business_term", "name", "display_name")
        if not term_name:
            continue
        term_issue = _knowledge_item_validation_issue("terms", item, name=term_name)
        if term_issue is not None:
            rejected_counts["terms"] += 1
            validation_issues.append(term_issue)
            continue
        existing = await db.execute(
            select(KnowledgeTerm)
            .where(
                KnowledgeTerm.project_id == int(project_id),
                func.lower(KnowledgeTerm.term) == term_name.lower(),
            )
            .order_by(KnowledgeTerm.id.asc())
            .limit(1)
        )
        term = existing.scalar_one_or_none()
        if term is None:
            term = KnowledgeTerm(
                project_id=int(project_id),
                created_from_job_id=job_id,
                term=term_name,
                aliases_json=_string_list(item.get("aliases")),
                english_name=_first_text(item, "term_en", "english_name"),
                definition=_first_text(item, "definition", "description"),
                domain=_first_text(item, "domain", "category"),
                related_object_id=_resolve_object_id(object_id_map, _first_text(item, "related_object", "related_entity", "object_name")),
                field_mapping_hint=_first_text(item, "source_field", "field_mapping_hint", "field"),
                confidence=_confidence(item),
                has_risk=False,
                risk_reasons=[],
            )
            db.add(term)
            created_counts["terms"] += 1
        else:
            term.aliases_json = _merge_string_lists(term.aliases_json, _string_list(item.get("aliases")))
            term.english_name = term.english_name or _first_text(item, "term_en", "english_name")
            term.definition = _longer_text(term.definition, _first_text(item, "definition", "description"))
            term.domain = term.domain or _first_text(item, "domain", "category")
            term.related_object_id = term.related_object_id or _resolve_object_id(object_id_map, _first_text(item, "related_object", "related_entity", "object_name"))
            term.field_mapping_hint = term.field_mapping_hint or _first_text(item, "source_field", "field_mapping_hint", "field")
            term.confidence = max(float(term.confidence or 0), _confidence(item))
            term.updated_at = datetime.now()
            updated_counts["terms"] += 1
        await db.flush()
        counts["terms"] += 1
        counts["evidences"] += await _persist_evidence(
            db,
            project_id=int(project_id),
            source_id=default_source_id,
            anchor_index_cache=anchor_index_cache,
            anchor_stats=anchor_stats,
            source_cache=source_cache,
            user_id=evidence_user_id,
            knowledge_type="term",
            knowledge_id=term.id,
            item=item,
        )
        evidence_refs.extend(_evidence_refs(item))

    for item in draft["rules"]:
        operation = str(item.get("operation") or "").strip().casefold()
        requested_knowledge_id = _safe_int(item.get("knowledge_id"))
        if operation:
            mutation_issue = _mutation_validation_issue(
                "rules", item, operation=operation, knowledge_id=requested_knowledge_id
            )
            if mutation_issue is not None:
                rejected_counts["rules"] += 1
                validation_issues.append(mutation_issue)
                continue
            rule = (
                await db.execute(
                    select(KnowledgeRule).where(
                        KnowledgeRule.project_id == int(project_id),
                        KnowledgeRule.id == int(requested_knowledge_id),
                    ).limit(1)
                )
            ).scalar_one_or_none()
            if rule is None:
                rejected_counts["rules"] += 1
                validation_issues.append({
                    "kind": "rules",
                    "name": f"rule:{requested_knowledge_id}",
                    "reasons": ["knowledge_id 不属于当前项目中的业务规则，未执行编辑或删除"],
                })
                continue
            if operation == "delete":
                removed_counts["evidences"] += await _delete_knowledge_evidence(
                    db, project_id=int(project_id), knowledge_type="rule",
                    knowledge_id=int(rule.id), KnowledgeEvidence=KnowledgeEvidence,
                )
                await db.delete(rule)
                removed_counts["rules"] += 1
            else:
                applicable_object_ref = _first_text(
                    item, "applicable_object", "object_name", "entity_name"
                )
                if any(key in item for key in ("applicable_object", "object_name", "entity_name")) and applicable_object_ref:
                    applicable_object_id = _resolve_object_id(object_id_map, applicable_object_ref)
                    if applicable_object_id is None:
                        rejected_counts["rules"] += 1
                        validation_issues.append({
                            "kind": "rules",
                            "name": f"rule:{requested_knowledge_id}",
                            "reasons": ["applicable_object 必须解析到当前项目中的业务对象；未修改规则"],
                        })
                        continue
                if any(key in item for key in ("name", "rule_name", "business_rule_name", "title")):
                    new_rule_name = _first_text(item, "name", "rule_name", "business_rule_name", "title")[:255]
                    if not new_rule_name:
                        rejected_counts["rules"] += 1
                        validation_issues.append({
                            "kind": "rules",
                            "name": f"rule:{requested_knowledge_id}",
                            "reasons": ["规则名称不能为空"],
                        })
                        continue
                    rule.name = new_rule_name
                for field, keys in (
                    ("rule_kind", ("rule_type", "rule_kind")),
                    ("description", ("description", "business_constraint", "constraint", "semantic_description", "rule_description")),
                    ("applicable_scope", ("applicable_scene", "applicable_scope", "scope")),
                    ("condition_expression", ("condition_expression", "condition", "condition_or_formula", "expression")),
                    ("business_formula", ("formula", "business_formula")),
                    ("severity", ("severity",)),
                ):
                    if any(key in item for key in keys):
                        setattr(rule, field, _first_text(item, *keys) or None)
                if applicable_object_ref:
                    rule.applicable_object_id = applicable_object_id
                if "confidence" in item:
                    rule.confidence = _confidence(item)
                rule.updated_at = datetime.now()
                updated_counts["rules"] += 1
                counts["evidences"] += await _persist_evidence(
                    db,
                    project_id=int(project_id),
                    source_id=default_source_id,
                    knowledge_type="rule",
                    knowledge_id=int(rule.id),
                    item=item,
                    anchor_index_cache=anchor_index_cache,
                    anchor_stats=anchor_stats,
                    source_cache=source_cache,
                    user_id=evidence_user_id,
                )
            evidence_refs.extend(_evidence_refs(item))
            await db.flush()
            continue
        rule_name = _first_text(item, "name", "rule_name", "business_rule_name", "title", "description")[:255]
        if not rule_name:
            continue
        rule_issue = _knowledge_item_validation_issue("rules", item, name=rule_name)
        if rule_issue is not None:
            rejected_counts["rules"] += 1
            validation_issues.append(rule_issue)
            continue
        description = _first_text(
            item,
            "description",
            "business_constraint",
            "constraint",
            "semantic_description",
            "rule_description",
        )
        existing = await db.execute(
            select(KnowledgeRule)
            .where(
                KnowledgeRule.project_id == int(project_id),
                func.lower(KnowledgeRule.name) == rule_name.lower(),
            )
            .order_by(KnowledgeRule.id.asc())
            .limit(1)
        )
        rule = existing.scalar_one_or_none()
        if rule is None:
            rule = KnowledgeRule(
                project_id=int(project_id),
                created_from_job_id=job_id,
                name=rule_name,
                rule_kind=_first_text(item, "rule_type", "rule_kind", default="business_rule"),
                description=description,
                applicable_scope=_first_text(item, "applicable_scene", "applicable_scope", "scope"),
                applicable_object_id=_resolve_object_id(object_id_map, _first_text(item, "applicable_object", "object_name", "entity_name")),
                condition_expression=_first_text(item, "condition_expression", "condition", "condition_or_formula", "expression"),
                business_formula=_first_text(item, "formula", "business_formula"),
                severity=_first_text(item, "severity", default="medium"),
                confidence=_confidence(item),
                has_risk=False,
                risk_reasons=[],
            )
            db.add(rule)
            created_counts["rules"] += 1
        else:
            rule.rule_kind = rule.rule_kind or _first_text(item, "rule_type", "rule_kind", default="business_rule")
            rule.description = _longer_text(rule.description, description)
            rule.applicable_scope = rule.applicable_scope or _first_text(item, "applicable_scene", "applicable_scope", "scope")
            rule.applicable_object_id = rule.applicable_object_id or _resolve_object_id(object_id_map, _first_text(item, "applicable_object", "object_name", "entity_name"))
            rule.condition_expression = rule.condition_expression or _first_text(item, "condition_expression", "condition", "condition_or_formula", "expression")
            rule.business_formula = rule.business_formula or _first_text(item, "formula", "business_formula")
            rule.severity = rule.severity or _first_text(item, "severity", default="medium")
            rule.confidence = max(float(rule.confidence or 0), _confidence(item))
            rule.updated_at = datetime.now()
            updated_counts["rules"] += 1
        await db.flush()
        counts["rules"] += 1
        counts["evidences"] += await _persist_evidence(
            db,
            project_id=int(project_id),
            source_id=default_source_id,
            anchor_index_cache=anchor_index_cache,
            anchor_stats=anchor_stats,
            source_cache=source_cache,
            user_id=evidence_user_id,
            knowledge_type="rule",
            knowledge_id=rule.id,
            item=item,
        )
        evidence_refs.extend(_evidence_refs(item))

    # 本批涉及的流程（创建/更新后统一做候选沉淀，见设计文档 §17）
    touched_flows: list = []
    for item in draft["flows"]:
        operation = str(item.get("operation") or "").strip().casefold()
        requested_knowledge_id = _safe_int(item.get("knowledge_id"))
        if operation:
            mutation_issue = _mutation_validation_issue(
                "flows", item, operation=operation, knowledge_id=requested_knowledge_id
            )
            if mutation_issue is not None:
                rejected_counts["flows"] += 1
                validation_issues.append(mutation_issue)
                continue
            flow = (
                await db.execute(
                    select(KnowledgeFlow).where(
                        KnowledgeFlow.project_id == int(project_id),
                        KnowledgeFlow.id == int(requested_knowledge_id),
                    ).limit(1)
                )
            ).scalar_one_or_none()
            if flow is None:
                rejected_counts["flows"] += 1
                validation_issues.append({
                    "kind": "flows",
                    "name": f"flow:{requested_knowledge_id}",
                    "reasons": ["knowledge_id 不属于当前项目中的业务流程，未执行编辑或删除"],
                })
                continue
            if operation == "delete":
                removed_counts["evidences"] += await _delete_knowledge_evidence(
                    db, project_id=int(project_id), knowledge_type="flow",
                    knowledge_id=int(flow.id), KnowledgeEvidence=KnowledgeEvidence,
                )
                await db.delete(flow)
                removed_counts["flows"] += 1
            else:
                updated_flow_nodes: Optional[List[Any]] = None
                updated_flow_edges: Optional[List[Any]] = None
                if any(key in item for key in ("nodes", "steps", "process_steps")):
                    updated_flow_nodes = _valid_flow_nodes(item)
                    if len(updated_flow_nodes) < 2:
                        rejected_counts["flows"] += 1
                        validation_issues.append({
                            "kind": "flows",
                            "name": f"flow:{requested_knowledge_id}",
                            "reasons": ["流程编辑至少需要两个可识别的结构化步骤"],
                        })
                        continue
                if any(key in item for key in ("edges", "transitions")):
                    raw_edges = item.get("edges") if "edges" in item else item.get("transitions")
                    if raw_edges is not None and not isinstance(raw_edges, list):
                        rejected_counts["flows"] += 1
                        validation_issues.append({
                            "kind": "flows",
                            "name": f"flow:{requested_knowledge_id}",
                            "reasons": ["流程 edges/transitions 必须是数组"],
                        })
                        continue
                    updated_flow_edges = _list(raw_edges)
                if any(key in item for key in ("name", "flow_name", "process_name", "business_process_name", "title")):
                    new_flow_name = _first_text(item, "name", "flow_name", "process_name", "business_process_name", "title")[:255]
                    if not new_flow_name:
                        rejected_counts["flows"] += 1
                        validation_issues.append({
                            "kind": "flows",
                            "name": f"flow:{requested_knowledge_id}",
                            "reasons": ["流程名称不能为空"],
                        })
                        continue
                    flow.name = new_flow_name
                for field, keys in (
                    ("flow_type", ("flow_type", "type")),
                    ("description", ("description",)),
                ):
                    if any(key in item for key in keys):
                        setattr(flow, field, _first_text(item, *keys) or None)
                if any(key in item for key in ("participants", "roles", "actors")):
                    flow.participants_json = _string_list(item.get("participants") or item.get("roles") or item.get("actors"))
                if updated_flow_nodes is not None:
                    # 提取来源的节点集合同步补齐流程边界（start/end 缺失时确定性补齐），
                    # 画布手工编辑走 manage_business_flow，不经过本路径，用户边界不受影响
                    resolved_edges = (
                        updated_flow_edges
                        if updated_flow_edges is not None
                        else _normalized_flow_edges(item, updated_flow_nodes)
                    )
                    updated_flow_nodes, resolved_edges = _ensure_flow_boundaries(
                        updated_flow_nodes, resolved_edges
                    )
                    flow.nodes_json = updated_flow_nodes
                    flow.edges_json = resolved_edges
                elif updated_flow_edges is not None:
                    flow.edges_json = updated_flow_edges
                # 更新后按最终 nodes/edges/participants 重算：参与者补全节点 actor、语义风险写入风险标记（幂等）
                flow.participants_json = _merge_flow_participants(
                    flow.participants_json or [],
                    flow.nodes_json or [],
                )
                flow_risks = _flow_semantic_issues(
                    flow.nodes_json or [],
                    flow.edges_json or [],
                    flow.participants_json or [],
                )
                flow.has_risk = bool(flow_risks)
                flow.risk_reasons = flow_risks
                if "confidence" in item:
                    flow.confidence = _confidence(item)
                flow.updated_at = datetime.now()
                updated_counts["flows"] += 1
                counts["evidences"] += await _persist_evidence(
                    db,
                    project_id=int(project_id),
                    source_id=default_source_id,
                    knowledge_type="flow",
                    knowledge_id=int(flow.id),
                    item=item,
                    anchor_index_cache=anchor_index_cache,
                    anchor_stats=anchor_stats,
                    source_cache=source_cache,
                    user_id=evidence_user_id,
                )
            evidence_refs.extend(_evidence_refs(item))
            await db.flush()
            continue
        flow_name = _first_text(item, "name", "flow_name", "process_name", "business_process_name", "title", "description")[:255]
        if not flow_name:
            continue
        flow_nodes = _valid_flow_nodes(item)
        flow_edges = _normalized_flow_edges(item, flow_nodes)
        flow_nodes, flow_edges = _ensure_flow_boundaries(flow_nodes, flow_edges)
        flow_issue = _knowledge_item_validation_issue("flows", item, name=flow_name)
        if flow_issue is not None:
            rejected_counts["flows"] += 1
            validation_issues.append(flow_issue)
            continue
        # 参与者（泳道）与节点 actor 同口径：节点 actor 漏列的补进 participants，避免泳道漂移
        flow_participants = _merge_flow_participants(
            _string_list(item.get("participants") or item.get("roles") or item.get("actors")),
            flow_nodes,
        )
        # 流程语义质检（非阻断）：明显违反画布契约的问题写入风险标记，供 AI 回读与用户排查
        flow_risks = _flow_semantic_issues(flow_nodes, flow_edges, flow_participants)
        existing = await db.execute(
            select(KnowledgeFlow)
            .where(
                KnowledgeFlow.project_id == int(project_id),
                func.lower(KnowledgeFlow.name) == flow_name.lower(),
            )
            .order_by(KnowledgeFlow.id.asc())
            .limit(1)
        )
        flow = existing.scalar_one_or_none()
        if flow is None:
            flow = KnowledgeFlow(
                project_id=int(project_id),
                created_from_job_id=job_id,
                name=flow_name,
                flow_type=_first_text(item, "flow_type", "type", default="business_flow"),
                description=_first_text(item, "description"),
                participants_json=flow_participants,
                nodes_json=flow_nodes,
                edges_json=flow_edges,
                confidence=_confidence(item),
                has_risk=bool(flow_risks),
                risk_reasons=flow_risks,
            )
            db.add(flow)
            created_counts["flows"] += 1
        else:
            flow.flow_type = flow.flow_type or _first_text(item, "flow_type", "type", default="business_flow")
            flow.description = _longer_text(flow.description, _first_text(item, "description"))
            flow.participants_json = _merge_flow_participants(
                _merge_string_lists(flow.participants_json, _string_list(item.get("participants") or item.get("roles") or item.get("actors"))),
                flow_nodes,
            )
            if len(flow_nodes) > len(flow.nodes_json or []):
                flow.nodes_json = flow_nodes
                flow.edges_json = flow_edges
            elif not flow.edges_json and flow_edges:
                flow.edges_json = flow_edges
            flow.confidence = max(float(flow.confidence or 0), _confidence(item))
            flow.has_risk = bool(flow_risks)
            flow.risk_reasons = flow_risks
            flow.updated_at = datetime.now()
            updated_counts["flows"] += 1
        await db.flush()
        counts["flows"] += 1
        counts["evidences"] += await _persist_evidence(
            db,
            project_id=int(project_id),
            source_id=default_source_id,
            anchor_index_cache=anchor_index_cache,
            anchor_stats=anchor_stats,
            source_cache=source_cache,
            user_id=evidence_user_id,
            knowledge_type="flow",
            knowledge_id=flow.id,
            item=item,
        )
        evidence_refs.extend(_evidence_refs(item))
        # 画布保存即沉淀：AI 写入的流程同样按设计文档 §17 同步知识素材候选
        touched_flows.append(flow)

    await db.flush()

    for item in draft["relations"]:
        operation = str(item.get("operation") or "").strip().casefold()
        if operation:
            relation_id = _safe_int(item.get("knowledge_id"))
            mutation_issue = _mutation_validation_issue(
                "relations", item, operation=operation, knowledge_id=relation_id
            )
            if mutation_issue is not None:
                rejected_counts["relations"] += 1
                validation_issues.append(mutation_issue)
                continue
            existing_relation = (
                await db.execute(
                    select(KnowledgeRelation)
                    .where(
                        KnowledgeRelation.project_id == int(project_id),
                        KnowledgeRelation.id == int(relation_id),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if existing_relation is None:
                if operation == "delete" and int(relation_id) in deleted_relation_ids:
                    evidence_refs.extend(_evidence_refs(item))
                    continue
                rejected_counts["relations"] += 1
                validation_issues.append(
                    {
                        "kind": "relations",
                        "name": f"relation:{relation_id}",
                        "reasons": [
                            "knowledge_id 不属于当前项目中的业务关系，未执行删除"
                        ],
                    }
                )
                continue
            if operation == "delete":
                removed_counts["evidences"] += await _delete_knowledge_evidence(
                    db,
                    project_id=int(project_id),
                    knowledge_type="relation",
                    knowledge_id=int(relation_id),
                    KnowledgeEvidence=KnowledgeEvidence,
                )
                await db.delete(existing_relation)
                removed_counts["relations"] += 1
            else:
                subject = _first_text(
                    item, "subject", "subject_name", "source", "source_name",
                    "source_object", "source_object_name", "from", "from_name",
                )
                target = _first_text(
                    item, "object", "object_name", "target", "target_name",
                    "target_object", "target_object_name", "to", "to_name",
                )
                new_subject_id = int(existing_relation.subject_object_id)
                new_target_id = int(existing_relation.object_object_id)
                if subject or target:
                    if not subject or not target:
                        rejected_counts["relations"] += 1
                        validation_issues.append({
                            "kind": "relations",
                            "name": f"relation:{relation_id}",
                            "reasons": ["关系编辑如修改端点，必须同时提供 subject 和 object"],
                        })
                        continue
                    subject_id = _resolve_object_id(object_id_map, subject)
                    target_id = _resolve_object_id(object_id_map, target)
                    if not subject_id or not target_id:
                        rejected_counts["relations"] += 1
                        validation_issues.append({
                            "kind": "relations",
                            "name": f"relation:{relation_id}",
                            "reasons": ["关系编辑的端点无法解析到当前项目对象"],
                        })
                        continue
                    new_subject_id = int(subject_id)
                    new_target_id = int(target_id)
                new_predicate = str(existing_relation.predicate or "")
                if any(key in item for key in ("predicate", "predicate_zh", "relation", "relation_name", "name_zh", "name")):
                    candidate_predicate = _first_text(
                        item, "predicate", "predicate_zh", "relation", "relation_name", "name_zh", "name",
                    )[:128]
                    try:
                        new_predicate = normalize_relationship_predicate(
                            candidate_predicate,
                            endpoint_names=_object_aliases_for_ids(
                                object_id_map,
                                new_subject_id,
                                new_target_id,
                            ),
                        )
                    except RelationshipPredicateContractError as exc:
                        rejected_counts["relations"] += 1
                        validation_issues.append({
                            "kind": "relations",
                            "name": f"relation:{relation_id}",
                            "reasons": [str(exc)],
                        })
                        continue
                existing_relation.subject_object_id = new_subject_id
                existing_relation.object_object_id = new_target_id
                existing_relation.predicate = new_predicate
                for field, keys in (
                    ("relation_type", ("relation_type", "type")),
                    ("description", ("description", "semantic_note", "semantic_description")),
                ):
                    if any(key in item for key in keys):
                        setattr(existing_relation, field, _first_text(item, *keys) or None)
                if "confidence" in item:
                    existing_relation.confidence = _confidence(item)
                existing_relation.updated_at = datetime.now()
                updated_counts["relations"] += 1
                counts["evidences"] += await _persist_evidence(
                    db,
                    project_id=int(project_id),
                    source_id=default_source_id,
                    knowledge_type="relation",
                    knowledge_id=int(existing_relation.id),
                    item=item,
                    anchor_index_cache=anchor_index_cache,
                    anchor_stats=anchor_stats,
                    source_cache=source_cache,
                    user_id=evidence_user_id,
                )
            evidence_refs.extend(_evidence_refs(item))
            continue

        subject = _first_text(
            item,
            "subject",
            "subject_name",
            "subject_entity_ref",
            "source",
            "source_name",
            "source_ref",
            "source_object",
            "source_object_name",
            "source_entity",
            "source_entity_ref",
            "source_entity_name",
            "subject_entity",
            "subject_entity_name",
            "from",
            "from_name",
            "from_object",
            "from_object_name",
            "from_entity",
            "from_entity_ref",
            "from_entity_name",
        )
        target = _first_text(
            item,
            "object",
            "object_name",
            "object_entity_ref",
            "target",
            "target_name",
            "target_ref",
            "target_object",
            "target_object_name",
            "target_entity",
            "target_entity_ref",
            "target_entity_name",
            "object_entity",
            "object_entity_name",
            "to",
            "to_name",
            "to_object",
            "to_object_name",
            "to_entity",
            "to_entity_ref",
            "to_entity_name",
        )
        subject_id = _resolve_object_id(object_id_map, subject)
        target_id = _resolve_object_id(object_id_map, target)
        if not subject_id or not target_id:
            rejected_counts["relations"] += 1
            reasons = []
            if not subject_id:
                reasons.append(f"无法解析关系起点对象：{subject or '<空>'}")
            if not target_id:
                reasons.append(f"无法解析关系终点对象：{target or '<空>'}")
            validation_issues.append(
                {
                    "kind": "relations",
                    "name": _first_text(item, "name", "name_zh", "predicate", default=f"{subject}-{target}"),
                    "reasons": reasons,
                }
            )
            continue
        predicate = _first_text(
            item,
            "predicate",
            "predicate_zh",
            "relation",
            "relation_name",
            "name_zh",
            "name",
            "predicate_en",
            "name_en",
        )[:128]
        relation_issue = _knowledge_item_validation_issue("relations", item, name=f"{subject}-{predicate}-{target}")
        try:
            predicate = normalize_relationship_predicate(
                predicate,
                endpoint_names=_object_aliases_for_ids(
                    object_id_map,
                    int(subject_id),
                    int(target_id),
                ),
            )
        except RelationshipPredicateContractError as exc:
            if relation_issue is None:
                relation_issue = {
                    "kind": "relations",
                    "name": f"{subject}-{predicate or '<空>'}-{target}",
                    "reasons": [],
                }
            relation_issue["reasons"].append(str(exc))
        if relation_issue is not None:
            rejected_counts["relations"] += 1
            validation_issues.append(relation_issue)
            continue
        existing = await db.execute(
            select(KnowledgeRelation)
            .where(
                KnowledgeRelation.project_id == int(project_id),
                KnowledgeRelation.subject_object_id == int(subject_id),
                func.lower(KnowledgeRelation.predicate) == predicate.lower(),
                KnowledgeRelation.object_object_id == int(target_id),
            )
            .order_by(KnowledgeRelation.id.asc())
            .limit(1)
        )
        relation = existing.scalar_one_or_none()
        if relation is None:
            relation = KnowledgeRelation(
                project_id=int(project_id),
                created_from_job_id=job_id,
                subject_object_id=subject_id,
                predicate=predicate,
                object_object_id=target_id,
                relation_type=_first_text(item, "relation_type", "type", default="semantic")[:32],
                description=_first_text(item, "description", "semantic_note", "semantic_description"),
                evidence_type="agent_evidence",
                confidence=_confidence(item),
                has_risk=False,
                risk_reasons=[],
            )
            db.add(relation)
            created_counts["relations"] += 1
        else:
            relation.relation_type = relation.relation_type or _first_text(item, "relation_type", "type", default="semantic")[:32]
            relation.description = _longer_text(relation.description, _first_text(item, "description", "semantic_note", "semantic_description"))
            relation.evidence_type = relation.evidence_type or "agent_evidence"
            relation.confidence = max(float(relation.confidence or 0), _confidence(item))
            relation.updated_at = datetime.now()
            updated_counts["relations"] += 1
        await db.flush()
        counts["relations"] += 1
        counts["evidences"] += await _persist_evidence(
            db,
            project_id=int(project_id),
            source_id=default_source_id,
            anchor_index_cache=anchor_index_cache,
            anchor_stats=anchor_stats,
            source_cache=source_cache,
            user_id=evidence_user_id,
            knowledge_type="relation",
            knowledge_id=relation.id,
            item=item,
        )
        evidence_refs.extend(_evidence_refs(item))

    await db.flush()
    after_counts = await _project_knowledge_counts(
        db,
        int(project_id),
        KnowledgeObject=KnowledgeObject,
        KnowledgeTerm=KnowledgeTerm,
        KnowledgeRule=KnowledgeRule,
        KnowledgeRelation=KnowledgeRelation,
        KnowledgeFlow=KnowledgeFlow,
    )
    persistence_summary = _build_persistence_summary(
        before_counts=before_counts,
        submitted_counts=counts,
        created_counts=created_counts,
        updated_counts=updated_counts,
        after_counts=after_counts,
    )
    batch_diff = {
        key: {
            "created": int(created_counts.get(key) or 0),
            "updated": int(updated_counts.get(key) or 0),
            "removed": int(removed_counts.get(key) or 0),
        }
        for key in ("objects", "attributes", "terms", "rules", "relations", "flows", "evidences")
    }

    previous_counts = (
        dict(job.result_counts_json)
        if isinstance(job.result_counts_json, dict)
        else {}
    )
    job.result_counts_json = {
        key: int(previous_counts.get(key) or 0) + int(value or 0)
        for key, value in {
            **counts,
            **{f"removed_{key}": value for key, value in removed_counts.items()},
        }.items()
    }
    now = datetime.now()
    options = dict(job.options_json or {})
    options.update(
        {
            "completion_kind": "in_progress",
            "last_batch_id": batch_id,
            "last_batch_persisted_at": now.isoformat(),
            "conversation_id": _knowledge_conversation_id(conversation, session_id)
            or options.get("conversation_id"),
            "knowledge_scope": knowledge_scope,
            "knowledge_scope_authorized": scope_authorized,
            "curation_reason": curation_reason or None,
            "historical_mutation_count": historical_mutation_count,
            "last_batch_summary": {
                "before_counts": before_counts,
                "after_counts": after_counts,
                "submitted_counts": counts,
            },
            "last_batch_diff": batch_diff,
        }
    )
    options.pop("terminal_execution_id", None)
    logs = list(job.logs or [])
    if resumes_previous_execution:
        logs.append(
            {
                "at": now.isoformat(),
                "event": "harness_execution_resumed",
                "execution_id": current_execution_id,
                "previous_status": job_status,
                "previous_execution_id": terminal_execution_id or None,
            }
        )
    if historical_mutation_count:
        logs.append(
            {
                "at": now.isoformat(),
                "event": "historical_knowledge_mutation",
                "scope": knowledge_scope,
                "count": historical_mutation_count,
                "reason": curation_reason or "已通过精确 ID 和依据引用确认的项目知识修复",
            }
        )
    logs.append(
        {
            "at": now.isoformat(),
            "event": "batch_persisted",
            "batch_id": batch_id,
            "counts": dict(counts),
            "removed_counts": dict(removed_counts),
        }
    )
    job.status = "running"
    job.progress = max(10, min(int(job.progress or 0), 95))
    job.current_step = "知识提取结果分批保存中"
    job.options_json = options
    job.logs = logs
    job.error_message = None
    job.started_at = job.started_at or now
    job.completed_at = None
    job.updated_at = now
    await db.flush()

    # 画布保存即沉淀：本批创建/更新的流程同步为知识素材候选（对象含动作/状态属性、决策规则、候选关系）
    if touched_flows:
        try:
            from services.flow_candidate_sync_service import sync_flow_candidates

            for touched_flow in touched_flows:
                await sync_flow_candidates(db, touched_flow)
            await db.flush()
        except Exception:
            logger.warning("flow candidate sync failed in save_knowledge_candidates", exc_info=True)

    display_highlights = _knowledge_count_highlights(
        counts,
        removed_counts=removed_counts,
    )
    summary_text = _knowledge_persistence_summary_text(persistence_summary)
    if any(removed_counts.values()):
        removed_fragments = []
        labels = {
            "objects": "个业务对象",
            "attributes": "个对象属性",
            "terms": "个业务术语",
            "rules": "条业务规则",
            "relations": "条业务关系",
            "flows": "条业务流程",
            "evidences": "条依据",
        }
        for key, label in labels.items():
            if removed_counts[key]:
                removed_fragments.append(f"{removed_counts[key]} {label}")
        summary_text = f"{summary_text} 本次另删除 {'、'.join(removed_fragments)}。"
    duplicate_counts = suspected_duplicates.get("counts") if isinstance(suspected_duplicates, dict) else None
    if isinstance(duplicate_counts, dict) and any(int(value or 0) for value in duplicate_counts.values()):
        labels = {
            "objects": "组疑似重复的业务对象",
            "terms": "组疑似重复的业务术语",
            "rules": "组疑似重复的业务规则",
            "relations": "组疑似重复的业务关系",
        }
        fragments = [
            f"{int(duplicate_counts[key])} {labels[key]}"
            for key in labels
            if int(duplicate_counts.get(key) or 0)
        ]
        summary_text = (
            f"{summary_text} 另发现 {'、'.join(fragments)}（见 suspected_duplicates，"
            "逐条确认是合并还是两个实体，并写明依据）。"
        )
    anchor_summary = _evidence_anchor_summary(anchor_stats)
    if anchor_summary["auto_registered_sources"]:
        summary_text = (
            f"{summary_text} 本轮有 {anchor_summary['auto_registered_sources']} 份附件型资料"
            "由平台自动登记为知识来源（含分片），依据已按分片锚定。"
        )
    if anchor_summary["repaired"] or anchor_summary["unanchored"]:
        fragments = []
        if anchor_summary["repaired"]:
            fragments.append(
                f"按逐字引文纠正了 {anchor_summary['repaired']} 条依据的分片锚点"
            )
        if anchor_summary["unanchored"]:
            fragments.append(
                f"{anchor_summary['unanchored']} 条依据没能锚到分片"
                "（引文与分片正文不逐字一致，或命中了多个分片）"
            )
        summary_text = (
            f"{summary_text} {'；'.join(fragments)}。"
            "锚点是平台按引文确定性定位的，不需要你记分片号；"
            "若上表数量偏多，把这几条的 snippet 换成分片里的原文逐字片段（12–120 字）重发即可，"
            "不要为此重跑整轮提取。"
        )
    if anchor_summary["rejected"]:
        summary_text = (
            f"{summary_text} 有 {anchor_summary['rejected']} 条依据**未写入**：它们没有可唯一锚定的分片"
            "（引文不是该分片原文逐字片段，或没有给真实 chunk_index）。"
            "请回读对应来源分片，补 chunk_index 或把 snippet 换成原文逐字片段（12–120 字）后重发这几条；"
            "不要重跑整轮提取。"
        )
    return {
        "success": True,
        "batch_id": batch_id,
        "job_id": job_id,
        "knowledge_scope": knowledge_scope,
        "scope_authorized": scope_authorized,
        "curation_reason": curation_reason or None,
        "historical_mutation_count": historical_mutation_count,
        "last_batch_summary": options["last_batch_summary"],
        "last_batch_diff": batch_diff,
        "persisted_counts": counts,
        "submitted_counts": counts,
        "created_counts": created_counts,
        "updated_counts": updated_counts,
        "removed_counts": removed_counts,
        "merged_counts": updated_counts,
        "rejected_counts": rejected_counts,
        "rejected_evidence_total": anchor_summary["rejected"],
        "validation_issues": validation_issues,
        "suspected_duplicates": suspected_duplicates,
        "before_counts": before_counts,
        "after_counts": after_counts,
        "persistence_summary": persistence_summary,
        "completion_guidance": (
            "本次工具调用按提交的知识草稿分批保存；未提交的类型不代表失败。"
            "最终回复应基于 persistence_summary 与 removed_counts 说明原有、新增、更新、删除和当前总量。"
        ),
        "evidence_refs": _dedupe_evidence_refs(evidence_refs),
        "evidence_anchor_summary": anchor_summary,
        "summary": summary_text,
        "display": {
            "title": "保存知识提取结果",
            "summary": summary_text,
            "highlights": display_highlights,
            "metrics": {
                "objects": counts["objects"],
                "relations": counts["relations"],
                "terms": counts["terms"],
                "rules": counts["rules"],
                "flows": counts["flows"],
                "evidences": counts["evidences"],
                "created_total": persistence_summary["total"]["created"],
                "merged_total": persistence_summary["total"]["merged"],
                **{f"removed_{key}": value for key, value in removed_counts.items()},
                "after_total": persistence_summary["total"]["after"],
                "rejected_total": sum(rejected_counts.values()),
                "suspected_duplicate_pairs": sum(
                    int(value or 0)
                    for value in (suspected_duplicates.get("counts") or {}).values()
                )
                if isinstance(suspected_duplicates, dict)
                else 0,
            },
            "action_links": [],
        },
    }, "completed", True


def _enqueue_knowledge_index_backfill(*, project_id: int, job_id: Optional[int]) -> bool:
    """把 deferred 分片交给后台任务补齐；broker 不可用时降级为 false（不阻断完成）。"""
    from services.knowledge_index_backfill import enqueue_pending_knowledge_index

    return enqueue_pending_knowledge_index(project_id=project_id, job_id=job_id)


async def _refresh_project_knowledge_index(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """索引项目知识，返回索引摘要。"""
    project_id = _knowledge_project_id(payload, conversation)
    if not project_id:
        return {"success": False, "error": "缺少 project_id"}, "failed", False
    job_id = _safe_int(payload.get("job_id"))
    from app.config import settings as _settings

    # finalize 是同步路径：只允许在这里索引有限数量的原文分片。大文档的剩余分片标记
    # deferred，由后续增量索引补齐，避免收尾重新变成长时间阻塞（历史 76MB/9.8 万片 196s）。
    try:
        sync_max_chunks = int(getattr(_settings, "KNOWLEDGE_INDEX_SYNC_MAX_CHUNKS", 500) or 0)
    except (TypeError, ValueError):
        sync_max_chunks = 500
    result = await KnowledgeSemanticIndexService().index_project_knowledge(
        db,
        project_id=int(project_id),
        job_id=job_id,
        max_document_chunks=sync_max_chunks if sync_max_chunks > 0 else None,
    )
    indexed_count = int(result.get("indexed") or result.get("indexed_count") or 0)
    success = bool(result.get("success", True))
    deferred_chunks = int(result.get("deferred_document_chunks") or 0)
    backfill_queued = False
    if deferred_chunks:
        import asyncio

        backfill_queued = await asyncio.to_thread(
            _enqueue_knowledge_index_backfill,
            project_id=int(project_id),
            job_id=job_id,
        )
    index_status = "completed" if success and not deferred_chunks else ("partial" if success else "failed")
    summary = result.get("message") or f"项目知识索引完成，索引 {indexed_count} 条"
    if deferred_chunks:
        follow_up = "已排队后台补齐" if backfill_queued else "等待后续增量索引"
        if "deferred" not in summary:
            summary = f"{summary}；另有 {deferred_chunks} 个原文分片{follow_up}"
    return {
        "success": success,
        "indexed_count": indexed_count,
        "index_status": index_status,
        "deferred_document_chunks": deferred_chunks,
        "index_backfill_queued": backfill_queued,
        "counts": result.get("counts") or {},
        "errors": result.get("errors") or [],
        "summary": summary,
        "display": {
            "title": "索引项目知识",
            "summary": summary,
            "highlights": [f"{indexed_count} 条索引"],
            "metrics": {"indexed_count": indexed_count},
            "action_links": [],
        },
    }, ("completed" if success else "failed"), success


async def _load_schema_evidence(db: AsyncSession, datasource_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    if not datasource_ids:
        return {}
    from app.models import TableSchema

    result = await db.execute(
        select(TableSchema)
        .where(TableSchema.data_source_id.in_(datasource_ids))
        .order_by(TableSchema.data_source_id.asc(), TableSchema.schema_name.asc().nullsfirst(), TableSchema.table_name.asc())
    )
    grouped: Dict[int, List[Dict[str, Any]]] = {}
    for schema in result.scalars().all():
        grouped.setdefault(int(schema.data_source_id), []).append({
            "table_schema_id": schema.id,
            "schema_name": schema.schema_name,
            "table_name": schema.table_name,
            "table_ref": schema.table_ref,
            "table_comment": schema.table_comment,
            "columns": list(schema.columns or []),
            "foreign_keys": list(schema.foreign_keys or []),
            "row_count": schema.row_count,
            "evidence_ref": f"datasource:{schema.data_source_id}:table:{schema.table_name}",
        })
    return grouped


async def _load_document_chunk_evidence(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: List[int],
    file_ids: List[str],
    knowledge_source_ids: List[int],
    limit: int,
    offset: int = 0,
) -> tuple[List[Dict[str, Any]], int]:
    from app.models import DocumentChunk

    stmt = select(DocumentChunk).where(DocumentChunk.project_id == int(project_id))
    normalized_file_ids = _unique_non_empty_strings(file_ids)
    normalized_source_ids = _normalize_source_ids(knowledge_source_ids)
    scope_filters = []
    if normalized_file_ids:
        scope_filters.append(DocumentChunk.file_id.in_(normalized_file_ids))
    if normalized_source_ids:
        scope_filters.extend([
            DocumentChunk.document_id.in_([
                f"knowledge-source-{source_id}" for source_id in normalized_source_ids
            ]),
            DocumentChunk.source_ref["knowledge_source_id"].as_integer().in_(normalized_source_ids),
        ])
    if datasource_ids:
        scope_filters.append(DocumentChunk.datasource_id.in_(datasource_ids))
    if scope_filters:
        stmt = stmt.where(or_(*scope_filters))
    total = int(await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    stmt = stmt.order_by(DocumentChunk.document_id.asc(), DocumentChunk.chunk_index.asc())
    stmt = stmt.offset(max(0, int(offset or 0))).limit(max(1, min(limit, 100)))
    result = await db.execute(stmt)
    chunks = []
    for chunk in result.scalars().all():
        evidence_ref = f"document_chunk:{chunk.id}"
        content = str(chunk.content or "")
        chunks.append({
            "chunk_id": chunk.id,
            "document_id": chunk.document_id,
            "datasource_id": chunk.datasource_id,
            "file_id": chunk.file_id,
            "chapter_title": chunk.chapter_title,
            "chunk_index": chunk.chunk_index,
            "content": content,
            "summary": chunk.summary or content[:160],
            "keywords": list(chunk.keywords or []),
            "source_ref": dict(chunk.source_ref or {}),
            "evidence_ref": evidence_ref,
            **_knowledge_chunk_read_contract(evidence_ref),
        })
    return chunks, total


async def _load_knowledge_source_evidence(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: List[int],
    file_ids: List[str],
    source_ids: List[int],
) -> List[Dict[str, Any]]:
    from app.models.knowledge_v2 import KnowledgeSource

    source_ids = _normalize_source_ids(source_ids)
    stmt = select(KnowledgeSource).where(KnowledgeSource.project_id == int(project_id))
    normalized_file_ids = _unique_non_empty_strings(file_ids)
    source_filters = []
    if source_ids:
        source_filters.append(KnowledgeSource.id.in_(source_ids))
    if normalized_file_ids:
        source_filters.append(KnowledgeSource.metadata_json["file_id"].as_string().in_(normalized_file_ids))
    if source_filters:
        stmt = stmt.where(or_(*source_filters))
    elif datasource_ids:
        # 未显式点名来源时，按数据源召回；「项目级来源（datasource_id 为空）」仍然算数，
        # 但**排除已标记「来源已删」的**（2026-10-09 用户口径：保留素材、默认不引用）。
        stmt = stmt.where(or_(
            KnowledgeSource.datasource_id.in_(datasource_ids),
            and_(
                KnowledgeSource.datasource_id.is_(None),
                KnowledgeSource.metadata_json["source_removed"].as_string().is_(None),
            ),
        ))
    stmt = stmt.order_by(KnowledgeSource.created_at.desc()).limit(20)
    result = await db.execute(stmt)
    sources = []
    for source in result.scalars().all():
        sources.append({
            "source_id": source.id,
            "source_kind": source.source_kind,
            "source_name": source.source_name,
            "datasource_id": source.datasource_id,
            "bundle_id": source.bundle_id,
            "source_uri": source.source_uri,
            "content_type": source.content_type,
            "content_preview": str(source.content or "")[:1000],
            "metadata": dict(source.metadata_json or {}),
            "evidence_ref": f"knowledge_source:{source.id}",
        })
    return sources


def _compact_metadata_value(value: Any, *, depth: int = 0, string_limit: int = 500) -> Any:
    if depth >= 4:
        if isinstance(value, (dict, list)):
            return None
    if isinstance(value, str):
        return value[:string_limit]
    if isinstance(value, dict):
        return {
            str(key): compacted
            for key, item in value.items()
            if (compacted := _compact_metadata_value(
                item,
                depth=depth + 1,
                string_limit=string_limit,
            )) is not None
        }
    if isinstance(value, list):
        return [
            compacted
            for item in value[:20]
            if (compacted := _compact_metadata_value(
                item,
                depth=depth + 1,
                string_limit=string_limit,
            )) is not None
        ]
    return value


def _compact_knowledge_source_metadata(value: Any) -> Dict[str, Any]:
    metadata = dict(value or {}) if isinstance(value, dict) else {}
    compact: Dict[str, Any] = {}
    for key, item in metadata.items():
        if key == "chunks":
            continue
        if key == "tables" and isinstance(item, list):
            tables = []
            for raw_table in item[:100]:
                if not isinstance(raw_table, dict):
                    continue
                columns = (
                    raw_table.get("columns")
                    if isinstance(raw_table.get("columns"), list)
                    else []
                )
                table = {
                    "table_name": _first_text(
                        raw_table,
                        "table_name",
                        "sheet_name",
                        "name",
                    ),
                    "row_count": _safe_int(raw_table.get("row_count")),
                    "column_count": _safe_int(raw_table.get("column_count"))
                    or len(columns),
                }
                evidence_ref = _first_text(raw_table, "evidence_ref")
                if evidence_ref:
                    table["evidence_ref"] = evidence_ref
                table = {
                    table_key: table_value
                    for table_key, table_value in table.items()
                    if table_value not in (None, "")
                }
                tables.append(table)
            compact[key] = tables
            continue
        compacted = _compact_metadata_value(item, depth=0, string_limit=500)
        if compacted is not None:
            compact[key] = compacted
    compact["projection"] = "compact"
    compact["omitted_payloads"] = [
        "chunks",
        "tables.columns",
        "tables.sample_rows",
    ]
    return compact


def _knowledge_schema_column_payload(value: Any) -> Optional[Dict[str, Any]]:
    if isinstance(value, str):
        name = value.strip()
        return {"name": name} if name else None
    if not isinstance(value, dict):
        return None
    name = _first_text(value, "name", "column_name", "field_name")
    if not name:
        return None
    result = {"name": name}
    data_type = _first_text(value, "data_type", "type")
    if data_type:
        result["data_type"] = data_type[:80]
    display_name = _first_text(value, "display_name", "semantic_name", "label")
    if display_name and display_name.casefold() != name.casefold():
        result["display_name"] = display_name[:120]
    semantic_type = _first_text(value, "semantic_type")
    if semantic_type:
        result["semantic_type"] = semantic_type[:80]
    if value.get("primary_key") is True:
        result["primary_key"] = True
    if value.get("nullable") is False:
        result["nullable"] = False
    comment = _first_text(value, "comment", "description")
    if comment and comment.casefold() != str(display_name or "").casefold():
        result["comment"] = comment[:240]
    return result


def _knowledge_schema_foreign_key_payload(value: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    source_column = _first_text(value, "source_column", "column")
    target_table = _first_text(value, "target_table", "referenced_table")
    target_column = _first_text(value, "target_column", "referenced_column")
    if not source_column or not target_table:
        return None
    result = {
        "source_column": source_column,
        "target_table": target_table,
    }
    if target_column:
        result["target_column"] = target_column
    for source_key, target_key in (
        ("source_label", "source_label"),
        ("target_label", "target_label"),
        ("relation_type", "relation_type"),
    ):
        item = _first_text(value, source_key)
        if item:
            result[target_key] = item[:120]
    return result


def _knowledge_input_schema_inventory(
    *,
    datasource_sources: List[Dict[str, Any]],
    knowledge_sources: List[Dict[str, Any]],
) -> Dict[str, Any]:
    collected_tables: List[Dict[str, Any]] = []
    source_catalog: Dict[str, Dict[str, Any]] = {}
    seen: set[str] = set()

    def add_table(
        *,
        source_kind: str,
        source_id: Any,
        source_name: Any,
        datasource_id: Any,
        table: Dict[str, Any],
    ) -> None:
        table_name = _first_text(table, "table_name", "sheet_name", "name")
        if not table_name:
            return
        raw_columns = table.get("columns")
        if not isinstance(raw_columns, list):
            raw_columns = []
        columns = [
            column
            for raw_column in raw_columns
            if (column := _knowledge_schema_column_payload(raw_column)) is not None
        ]
        raw_foreign_keys = table.get("foreign_keys")
        if not isinstance(raw_foreign_keys, list):
            raw_foreign_keys = []
        foreign_keys = [
            foreign_key
            for raw_foreign_key in raw_foreign_keys
            if (
                foreign_key := _knowledge_schema_foreign_key_payload(raw_foreign_key)
            ) is not None
        ]
        normalized_datasource_id = _safe_int(datasource_id)
        marker = (
            f"datasource:{normalized_datasource_id}:{table_name.casefold()}"
            if normalized_datasource_id
            else f"{source_kind}:{source_id}:{table_name.casefold()}"
        )
        if marker in seen:
            return
        seen.add(marker)
        source_ref = (
            f"datasource:{normalized_datasource_id}"
            if normalized_datasource_id
            else f"{source_kind}:{source_id}"
        )
        if source_ref not in source_catalog:
            source_catalog[source_ref] = {
                "source_ref": source_ref,
                "source_kind": source_kind,
                "source_id": source_id,
                "source_name": str(source_name or ""),
                "datasource_id": normalized_datasource_id,
            }
        compact_table = {
            "source_kind": source_kind,
            "source_id": source_id,
            "source_name": str(source_name or ""),
            "datasource_id": normalized_datasource_id,
            "source_ref": source_ref,
            "table_name": table_name,
            "row_count": _safe_int(table.get("row_count")),
            "column_count": len(columns),
            "columns": columns,
        }
        table_comment = _first_text(table, "table_comment", "comment", "table_ref")
        if table_comment and table_comment.casefold() != table_name.casefold():
            compact_table["table_comment"] = table_comment[:240]
        evidence_ref = _first_text(table, "evidence_ref")
        if evidence_ref:
            compact_table["evidence_ref"] = evidence_ref
        if foreign_keys:
            compact_table["foreign_keys"] = foreign_keys
        collected_tables.append(compact_table)

    for source in datasource_sources:
        for schema in source.get("schemas") or []:
            if isinstance(schema, dict):
                add_table(
                    source_kind="datasource",
                    source_id=source.get("datasource_id"),
                    source_name=source.get("name"),
                    datasource_id=source.get("datasource_id"),
                    table=schema,
                )
    for source in knowledge_sources:
        metadata = source.get("metadata") if isinstance(source.get("metadata"), dict) else {}
        for table in metadata.get("tables") or []:
            if isinstance(table, dict):
                add_table(
                    source_kind="knowledge_source",
                    source_id=source.get("source_id"),
                    source_name=source.get("source_name"),
                    datasource_id=source.get("datasource_id"),
                    table=table,
                )
    table_count = len(collected_tables)
    field_count = sum(int(table["column_count"]) for table in collected_tables)
    schema_detail = (
        "summary"
        if table_count > _LARGE_SCHEMA_TABLE_THRESHOLD
        or field_count > _LARGE_SCHEMA_FIELD_THRESHOLD
        else "full"
    )
    tables = (
        [_knowledge_schema_summary_table(table) for table in collected_tables]
        if schema_detail == "summary"
        else collected_tables
    )
    return {
        "table_count": table_count,
        "field_count": field_count,
        "schema_detail": schema_detail,
        "full_schema_available": True,
        "detail_hint": (
            "大型 Schema 已返回完整表名和字段名总览。需要字段类型、注释、样本或物理来源依据时，"
            "按业务对象、关系两端或异常字段调用 fetch_schemas(detail=full, table_names=[...]) 分批精读。"
            if schema_detail == "summary"
            else None
        ),
        "source_catalog": list(source_catalog.values()),
        "tables": tables,
    }


def _knowledge_schema_summary_table(table: Dict[str, Any]) -> Dict[str, Any]:
    columns = table.get("columns") if isinstance(table.get("columns"), list) else []
    summary = {
        key: table.get(key)
        for key in (
            "source_ref",
            "table_name",
            "row_count",
            "column_count",
        )
        if table.get(key) not in (None, "", [], {})
    }
    if table.get("source_kind") != "datasource" and table.get("evidence_ref"):
        summary["evidence_ref"] = table.get("evidence_ref")
    summary["column_names"] = [
        str(column.get("name") or "").strip()
        for column in columns
        if isinstance(column, dict) and str(column.get("name") or "").strip()
    ]
    primary_key_fields = [
        str(column.get("name") or "").strip()
        for column in columns
        if isinstance(column, dict)
        and bool(column.get("primary_key"))
        and str(column.get("name") or "").strip()
    ]
    if primary_key_fields:
        summary["primary_key_fields"] = primary_key_fields
    if table.get("foreign_keys"):
        summary["foreign_keys"] = table.get("foreign_keys")
    return summary


async def _load_file_evidence(
    db: AsyncSession,
    *,
    project_id: int,
    file_ids: List[str],
    workspace_root: Optional[str],
) -> List[Dict[str, Any]]:
    from app.models import File
    unique_file_ids = _unique_non_empty_strings(file_ids)
    if not unique_file_ids:
        return []

    result = await db.execute(
        select(File)
        .where(
            File.project_id == int(project_id),
            File.file_id.in_(unique_file_ids),
            File.is_active.is_(True),
            File.deleted_at.is_(None),
        )
        .order_by(File.uploaded_at.desc(), File.id.desc())
    )
    files = []
    for item in result.scalars().all():
        file_payload = {
            "file_id": item.file_id,
            "file_name": item.file_name,
            "file_path": item.file_path,
            "file_type": item.file_type,
            "file_size": item.file_size,
            "module": item.module,
            "entity_type": item.entity_type,
            "entity_id": item.entity_id,
            "metadata": dict(item.extra_data or {}),
            "evidence_ref": f"file:{item.file_id}",
        }
        file_payload.update(_workspace_file_reference(
            file_payload,
            project_id=project_id,
            workspace_root=workspace_root,
        ))
        files.append(file_payload)
    return files


def _workspace_file_reference(
    file_payload: Dict[str, Any],
    *,
    project_id: int,
    workspace_root: Optional[str],
) -> Dict[str, Any]:
    workspace_root_raw = str(workspace_root or "").strip()
    if not workspace_root_raw:
        return {}
    source_path = _resolve_source_file_path(file_payload.get("file_path"))
    if source_path is None:
        return {}
    workspace_root = Path(workspace_root_raw).resolve()
    try:
        source_path.relative_to(workspace_root)
        workspace_path = source_path.relative_to(workspace_root).as_posix()
        return {
            "original_file_path": file_payload.get("file_path"),
            "file_path": workspace_path,
            "workspace_path": workspace_path,
            "read_path": f"/{workspace_path}",
            "read_via_workspace": True,
        }
    except ValueError:
        pass

    uploads_dir = workspace_root / "uploads"
    target_name = _safe_workspace_filename(
        file_payload.get("file_name") or source_path.name,
        fallback_prefix=str(file_payload.get("file_id") or project_id),
    )
    target_path = (uploads_dir / target_name).resolve()
    try:
        uploads_dir.mkdir(parents=True, exist_ok=True)
        if target_path.exists() and target_path.stat().st_size != source_path.stat().st_size:
            target_path = (uploads_dir / f"{file_payload.get('file_id') or project_id}_{target_name}").resolve()
        if not target_path.exists() or target_path.stat().st_size != source_path.stat().st_size:
            shutil.copy2(source_path, target_path)
        workspace_path = target_path.relative_to(workspace_root).as_posix()
        return {
            "original_file_path": file_payload.get("file_path"),
            "file_path": workspace_path,
            "workspace_path": workspace_path,
            "read_path": f"/{workspace_path}",
            "read_via_workspace": True,
        }
    except (OSError, ValueError):
        return {}


def _resolve_source_file_path(value: Any) -> Path | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    source_path = Path(raw)
    if not source_path.is_absolute():
        source_path = Path(os.getenv("STORAGE_ROOT", "storage")).resolve() / raw
    try:
        resolved = source_path.resolve()
        if resolved.exists() and resolved.is_file():
            return resolved
    except OSError:
        return None
    return None


def _safe_workspace_filename(value: Any, *, fallback_prefix: str) -> str:
    raw = Path(str(value or "")).name
    safe = "".join(ch if ch.isalnum() or ch in {".", "_", "-"} else "_" for ch in raw).strip("._")
    return safe or f"{fallback_prefix}_file"


def _collect_file_ids(raw: Any) -> List[str]:
    values: List[str] = []

    def visit(item: Any) -> None:
        if isinstance(item, dict):
            for key in ("file_id", "attachment_id"):
                value = item.get(key)
                if isinstance(value, str) and value.strip():
                    values.append(value.strip())
            for key in ("file_ids", "attachment_ids"):
                nested = item.get(key)
                if isinstance(nested, list):
                    values.extend(str(value).strip() for value in nested if str(value).strip())
            for key in ("params", "execution_context", "options", "attachments", "files"):
                if key in item:
                    visit(item.get(key))
        elif isinstance(item, list):
            for entry in item:
                visit(entry)

    visit(raw)
    return values


def _collect_file_paths(raw: Any) -> List[str]:
    """Collect trusted file selectors from structured execution context."""

    values: List[str] = []
    selector_keys = {
        "file_path",
        "object_key",
        "original_file_path",
        "workspace_path",
        "read_path",
    }
    nested_context_keys = {
        "params",
        "execution_context",
        "options",
        "attachments",
        "files",
        "selected_datasources",
        "file",
        "metadata",
    }

    def visit(item: Any) -> None:
        if isinstance(item, dict):
            for key in selector_keys:
                value = item.get(key)
                if isinstance(value, str) and value.strip():
                    values.append(value.strip())
            for key in nested_context_keys:
                if key in item:
                    visit(item.get(key))
        elif isinstance(item, list):
            for entry in item:
                visit(entry)

    visit(raw)
    return _unique_non_empty_strings(values)


def _unique_non_empty_strings(values: Any) -> List[str]:
    unique: List[str] = []
    seen: set[str] = set()
    candidates = values if isinstance(values, list) else [values]
    for value in candidates:
        text = str(value or "").strip()
        if not text or text in seen:
            continue
        unique.append(text)
        seen.add(text)
    return unique


def _knowledge_source_chunks(
    knowledge_sources: List[Dict[str, Any]],
    *,
    limit: int,
) -> List[Dict[str, Any]]:
    """把 AI 工作台附件登记的 KnowledgeSource 文档分块提升为标准 evidence。"""
    max_items = max(1, min(int(limit or 20), 100))
    chunks: List[Dict[str, Any]] = []
    for source in knowledge_sources:
        metadata = source.get("metadata") if isinstance(source.get("metadata"), dict) else {}
        raw_chunks = metadata.get("chunks")
        if not isinstance(raw_chunks, list):
            raw_chunks = []
        if not raw_chunks and source.get("content_preview"):
            raw_chunks = [{
                "chunk_index": 0,
                "summary": source.get("source_name") or "文档内容",
                "content": source.get("content_preview"),
            }]
        for index, item in enumerate(raw_chunks):
            if len(chunks) >= max_items:
                return chunks
            if not isinstance(item, dict):
                continue
            content = str(item.get("content") or item.get("text") or item.get("content_preview") or "").strip()
            if not content:
                continue
            chunk_index = item.get("chunk_index")
            try:
                chunk_index = int(chunk_index if chunk_index is not None else index)
            except (TypeError, ValueError):
                chunk_index = index
            source_id = source.get("source_id")
            evidence_ref = f"knowledge_source:{source_id}:chunk:{chunk_index}"
            chunks.append({
                "chunk_id": item.get("chunk_id") or evidence_ref,
                "document_id": f"knowledge_source:{source_id}",
                "datasource_id": source.get("datasource_id"),
                "file_id": metadata.get("file_id"),
                "chapter_title": item.get("chapter_title") or item.get("section_title"),
                "chunk_index": chunk_index,
                "summary": item.get("summary") or content[:160],
                "keywords": item.get("keywords") if isinstance(item.get("keywords"), list) else [],
                "source_ref": {
                    "source_id": source_id,
                    "source_name": source.get("source_name"),
                    "attachment_id": metadata.get("attachment_id"),
                    "file_id": metadata.get("file_id"),
                    "chunk_index": chunk_index,
                },
                "evidence_ref": evidence_ref,
                **_knowledge_chunk_read_contract(evidence_ref),
            })
    return chunks


def _knowledge_source_chunk_count(knowledge_sources: List[Dict[str, Any]]) -> int:
    count = 0
    for source in knowledge_sources:
        metadata = source.get("metadata") if isinstance(source.get("metadata"), dict) else {}
        raw_chunks = metadata.get("chunks")
        if isinstance(raw_chunks, list):
            count += sum(
                1
                for item in raw_chunks
                if isinstance(item, dict)
                and str(item.get("content") or item.get("text") or item.get("content_preview") or "").strip()
            )
        elif source.get("content_preview"):
            count += 1
    return count


def _knowledge_chunk_read_contract(evidence_ref: str) -> Dict[str, Any]:
    return {
        "read_ref": evidence_ref,
        "read_tool": "read_knowledge",
        "is_file_path": False,
    }


def _document_chunk_identity(chunk: Dict[str, Any]) -> tuple[str, str, int] | None:
    source_ref = chunk.get("source_ref") if isinstance(chunk.get("source_ref"), dict) else {}
    file_id = str(chunk.get("file_id") or source_ref.get("file_id") or "").strip()
    source_id = str(
        source_ref.get("knowledge_source_id")
        or source_ref.get("source_id")
        or ""
    ).strip()
    raw_index = chunk.get("chunk_index")
    if raw_index is None:
        raw_index = source_ref.get("chunk_index")
    try:
        chunk_index = int(raw_index)
    except (TypeError, ValueError):
        return None
    if file_id:
        return ("file", file_id, chunk_index)
    if source_id:
        return ("knowledge_source", source_id, chunk_index)
    return None


def _normalize_attachment_evidence(raw: Any) -> List[Dict[str, Any]]:
    attachments = raw if isinstance(raw, list) else [raw] if isinstance(raw, dict) else []
    normalized = []
    for item in attachments:
        if not isinstance(item, dict):
            continue
        normalized.append({
            "file_id": item.get("file_id") or item.get("attachment_id"),
            "attachment_id": item.get("attachment_id"),
            "file_name": item.get("file_name") or item.get("name"),
            "object_key": item.get("object_key") or item.get("path"),
            "mime_type": item.get("mime_type") or item.get("content_type"),
            "size": item.get("size"),
            "parse_result": item.get("parse_result"),
            "evidence_ref": item.get("file_id") or item.get("attachment_id") or item.get("object_key"),
        })
    return normalized


async def _load_conversation_attachment_evidence(
    db: AsyncSession,
    *,
    project_id: int,
    conversation: Any = None,
    file_ids: List[str] | None = None,
) -> List[Dict[str, Any]]:
    conversation_pk_id = getattr(conversation, "id", None)
    if not conversation_pk_id:
        return []
    from app.models.ai_runtime import ConversationAttachment

    conditions = [
        ConversationAttachment.conversation_pk_id == int(conversation_pk_id),
        ConversationAttachment.project_id == int(project_id),
        ConversationAttachment.is_included_in_context.is_(True),
    ]
    normalized_file_ids = _unique_non_empty_strings(file_ids or [])
    if normalized_file_ids:
        conditions.append(ConversationAttachment.file_id.in_(normalized_file_ids))
    result = await db.execute(
        select(ConversationAttachment)
        .where(*conditions)
        .order_by(ConversationAttachment.created_at.desc(), ConversationAttachment.id.desc())
        .limit(20)
    )
    return _normalize_attachment_evidence([
        {
            "file_id": item.file_id,
            "attachment_id": item.attachment_id,
            "file_name": item.file_name,
            "object_key": item.object_key,
            "mime_type": item.file_type,
            "summary": item.summary,
        }
        for item in result.scalars().all()
    ])


def _merge_attachment_evidence(*groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    merged: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for group in groups:
        for item in group:
            key = str(item.get("attachment_id") or item.get("file_id") or item.get("object_key") or "").strip()
            if not key or key in seen:
                continue
            merged.append(item)
            seen.add(key)
    return merged


def _safe_config_summary(config: Any) -> Dict[str, Any]:
    if not isinstance(config, dict):
        return {}
    allowed_keys = {"storage_mode", "file_name", "database", "host", "port", "schema", "object_key"}
    return {key: value for key, value in config.items() if key in allowed_keys}


def _normalize_knowledge_draft(raw: Any) -> Dict[str, Any]:
    draft = raw if isinstance(raw, dict) else {}
    return {
        "objects": _list(draft.get("candidate_entities")),
        "relations": _list(draft.get("candidate_relations")),
        "terms": _list(draft.get("candidate_terms")),
        "rules": _list(draft.get("candidate_rules")),
        "flows": _list(draft.get("candidate_flows")),
    }


def _knowledge_scope_context(
    *,
    payload: Dict[str, Any],
    job_options: Dict[str, Any],
) -> tuple[str, bool, str]:
    """Resolve persisted audit metadata for this extraction batch.

    Direct adapter callers from older integrations may omit the field; they
    retain the default incremental label. Scope never controls mutation
    authorization, which is enforced by the precise-ID persistence checks.
    """

    scope = normalize_knowledge_scope(
        payload.get("knowledge_scope")
        if "knowledge_scope" in payload
        else job_options.get("knowledge_scope")
    )
    authorized = bool(
        payload.get("knowledge_scope_authorized") is True
        or job_options.get("knowledge_scope_authorized") is True
    )
    reason = str(
        payload.get("curation_reason")
        or job_options.get("curation_reason")
        or ""
    ).strip()
    return scope, authorized, reason


def _evidence_matches_knowledge_scope(
    item: Dict[str, Any],
    *,
    source_ids: set[int],
    datasource_ids: set[int],
    datasource_names: set[str],
    file_ids: set[str],
) -> bool:
    """Return whether a mutation has evidence from the active source scope."""

    normalized_datasource_names = {
        str(value).strip().casefold()
        for value in datasource_names
        if str(value or "").strip()
    }
    if not source_ids and not datasource_ids and not normalized_datasource_names and not file_ids:
        return False
    for ref in _evidence_refs(item):
        if isinstance(ref, str):
            if ref.strip().casefold() in normalized_datasource_names:
                return True
            continue
        if not isinstance(ref, dict):
            continue
        for key in ("source_id", "knowledge_source_id"):
            value = _safe_int(ref.get(key))
            if value is not None and value in source_ids:
                return True
        value = _safe_int(ref.get("datasource_id"))
        if value is not None and value in datasource_ids:
            return True
        for key in ("source_name", "datasource_name", "data_source_name"):
            value = str(ref.get(key) or "").strip().casefold()
            if value and value in normalized_datasource_names:
                return True
        for key in ("file_id", "attachment_id", "object_key"):
            value = str(ref.get(key) or "").strip()
            if value and value in file_ids:
                return True
        locator = ref.get("locator")
        if isinstance(locator, dict):
            value = _safe_int(locator.get("source_id") or locator.get("knowledge_source_id"))
            if value is not None and value in source_ids:
                return True
            value = _safe_int(locator.get("datasource_id"))
            if value is not None and value in datasource_ids:
                return True
            for key in ("source_name", "datasource_name", "data_source_name"):
                text = str(locator.get(key) or "").strip().casefold()
                if text and text in normalized_datasource_names:
                    return True
            for key in ("file_id", "attachment_id", "object_key"):
                text = str(locator.get(key) or "").strip()
                if text and text in file_ids:
                    return True
    return False


def _knowledge_scope_mutation_items(
    draft: Dict[str, List[Dict[str, Any]]],
) -> List[tuple[str, Dict[str, Any], str]]:
    items: List[tuple[str, Dict[str, Any], str]] = []
    for kind, candidates in draft.items():
        for item in candidates:
            operation = str(item.get("operation") or "").strip().casefold()
            attribute_mode = str(item.get("attribute_mode") or "").strip().casefold()
            if operation in {"update", "delete"} or attribute_mode == "replace":
                items.append((kind, item, operation or attribute_mode))
            for attribute in _valid_object_attributes(item) if kind == "objects" else []:
                attr_operation = str(attribute.get("operation") or "").strip().casefold()
                if attr_operation in {"update", "delete"}:
                    items.append(("attributes", attribute, attr_operation))
    return items


async def _delete_knowledge_evidence(
    db: AsyncSession,
    *,
    project_id: int,
    knowledge_type: str,
    knowledge_id: int,
    KnowledgeEvidence: Any,
) -> int:
    """删除知识实体的溯源记录；KnowledgeEvidence 没有实体外键，必须显式清理。"""
    result = await db.execute(
        delete(KnowledgeEvidence).where(
            KnowledgeEvidence.project_id == int(project_id),
            KnowledgeEvidence.knowledge_type == str(knowledge_type),
            KnowledgeEvidence.knowledge_id == int(knowledge_id),
        )
    )
    return int(result.rowcount or 0)


def _mutation_validation_issue(
    kind: str,
    item: Dict[str, Any],
    *,
    operation: str,
    knowledge_id: Optional[int],
) -> Optional[Dict[str, Any]]:
    reasons: List[str] = []
    if operation not in {"update", "delete"}:
        reasons.append("operation 只允许 update 或 delete")
    if knowledge_id is None:
        reasons.append("编辑或删除必须提供由 read_knowledge(detail) 回读的 knowledge_id")
    if not _evidence_refs(item):
        reasons.append("编辑或删除必须提供可定位的 evidence_refs")
    if not reasons:
        return None
    return {
        "kind": kind,
        "name": f"{kind}:{knowledge_id or '<空>'}",
        "reasons": reasons,
    }


async def _load_and_dedupe_knowledge_object_attributes(
    db: AsyncSession,
    *,
    object_id: int,
    KnowledgeObjectAttribute: Any,
) -> List[Any]:
    result = await db.execute(
        select(KnowledgeObjectAttribute)
        .where(KnowledgeObjectAttribute.object_id == int(object_id))
        .order_by(KnowledgeObjectAttribute.id.asc())
    )
    attributes = list(result.scalars().all())
    canonical_attributes: List[Any] = []
    index: Dict[str, Any] = {}
    for attribute in attributes:
        duplicate = _match_knowledge_attribute(
            index,
            name=str(attribute.name or ""),
            display_name=str(attribute.display_name or ""),
            source_field="",
            source_field_hint=attribute.source_field_hint,
        )
        if duplicate is None:
            canonical_attributes.append(attribute)
            _index_knowledge_attribute(index, attribute)
            continue
        _merge_knowledge_attribute_rows(duplicate, attribute)
        _index_knowledge_attribute(index, duplicate)
        await db.delete(attribute)
    return canonical_attributes


def _knowledge_attribute_index(attributes: List[Any]) -> Dict[str, Any]:
    index: Dict[str, Any] = {}
    for attribute in attributes:
        _index_knowledge_attribute(index, attribute)
    return index


def _index_knowledge_attribute(index: Dict[str, Any], attribute: Any) -> None:
    for key in _knowledge_attribute_lookup_keys(
        name=str(attribute.name or ""),
        display_name=str(attribute.display_name or ""),
        source_field_hint=attribute.source_field_hint,
    ):
        index.setdefault(key, attribute)


def _match_knowledge_attribute(
    index: Dict[str, Any],
    *,
    name: str,
    display_name: str,
    source_field: str,
    source_field_hint: Any = None,
) -> Any:
    for key in _knowledge_attribute_lookup_keys(
        name=name,
        display_name=display_name,
        source_field=source_field,
        source_field_hint=source_field_hint,
    ):
        if key in index:
            return index[key]
    return None


def _knowledge_attribute_lookup_keys(
    *,
    name: str,
    display_name: str,
    source_field: str = "",
    source_field_hint: Any = None,
) -> List[str]:
    keys: List[str] = []
    for field in _knowledge_attribute_source_fields(source_field_hint, source_field):
        normalized = field.strip().casefold()
        if not normalized:
            continue
        keys.append(f"field:{normalized}")
        keys.append(f"field_tail:{normalized.rsplit('.', 1)[-1]}")
    for prefix, value in (("name", name), ("display", display_name)):
        normalized = str(value or "").strip().casefold()
        if normalized:
            keys.append(f"{prefix}:{normalized}")
    return _unique_strings(keys)


def _knowledge_attribute_source_fields(source_field_hint: Any, source_field: str = "") -> List[str]:
    fields: List[Any] = [source_field]
    table_name = ""
    if isinstance(source_field_hint, dict):
        table_name = str(
            source_field_hint.get("table_name")
            or source_field_hint.get("table")
            or source_field_hint.get("source_table")
            or ""
        ).strip()
        fields.extend(
            [
                source_field_hint.get("field"),
                source_field_hint.get("field_name"),
                source_field_hint.get("source_field"),
                *(_string_list(source_field_hint.get("fields"))),
                *(_string_list(source_field_hint.get("source_fields"))),
            ]
        )
    normalized = _unique_strings([str(field or "").strip() for field in fields])
    if table_name:
        normalized = _unique_strings([
            *(f"{table_name}.{field}" for field in normalized if "." not in field),
            *normalized,
        ])
    qualified_names = {
        field.rsplit(".", 1)[-1]
        for field in normalized
        if "." in field
    }
    return [
        field
        for field in normalized
        if "." in field or field not in qualified_names
    ]


def _knowledge_attribute_source_bindings(source_field_hint: Any) -> List[Dict[str, Any]]:
    if not isinstance(source_field_hint, dict):
        return []
    bindings: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for raw_binding in _list(source_field_hint.get("source_bindings")):
        if not isinstance(raw_binding, dict):
            continue
        binding = {
            "source_kind": str(raw_binding.get("source_kind") or "datasource_schema").strip(),
            "table_name": str(raw_binding.get("table_name") or "").strip(),
            "field": str(raw_binding.get("field") or "").strip(),
            "datasource_ids": _normalize_source_ids(raw_binding.get("datasource_ids")),
            "knowledge_source_ids": _normalize_source_ids(
                raw_binding.get("knowledge_source_ids")
            ),
            "job_id": _safe_int(raw_binding.get("job_id")),
        }
        if not binding["table_name"] and not binding["field"]:
            continue
        identity = json.dumps(binding, ensure_ascii=False, sort_keys=True)
        if identity in seen:
            continue
        seen.add(identity)
        bindings.append(binding)
    return bindings


def _knowledge_schema_table_matches(left: Any, right: Any) -> bool:
    left_key = str(left or "").strip().casefold()
    right_key = str(right or "").strip().casefold()
    if not left_key or not right_key:
        return False
    return (
        left_key == right_key
        or left_key.endswith(f".{right_key}")
        or right_key.endswith(f".{left_key}")
    )


def _knowledge_binding_schema_keys(
    binding: Dict[str, Any],
    schemas: Dict[str, Dict[str, Any]],
) -> set[str]:
    binding_datasource_ids = set(_normalize_source_ids(binding.get("datasource_ids")))
    binding_source_ids = set(_normalize_source_ids(binding.get("knowledge_source_ids")))
    table_name = str(binding.get("table_name") or "").strip()
    if not table_name:
        raw_field = str(binding.get("field") or "").strip()
        table_name = raw_field.rsplit(".", 1)[0] if "." in raw_field else ""
    matches: set[str] = set()
    for table_key, schema in schemas.items():
        if table_name and not _knowledge_schema_table_matches(table_name, table_key):
            continue
        schema_datasource_ids = set(_normalize_source_ids(schema.get("datasource_ids")))
        schema_source_ids = set(_normalize_source_ids(schema.get("source_ids")))
        if (
            binding_datasource_ids
            and schema_datasource_ids
            and binding_datasource_ids.isdisjoint(schema_datasource_ids)
        ):
            continue
        if (
            binding_source_ids
            and schema_source_ids
            and binding_source_ids.isdisjoint(schema_source_ids)
        ):
            continue
        matches.add(table_key)
    return matches


def _knowledge_attribute_source_hint(
    item: Dict[str, Any],
    *,
    source_field: str,
    schemas: Dict[str, Dict[str, Any]],
    job_id: Optional[int],
) -> Dict[str, Any]:
    normalized_field = str(source_field or "").strip()
    hint: Dict[str, Any] = {"field": normalized_field} if normalized_field else {}
    if not normalized_field or not schemas:
        return hint

    field_key = normalized_field.rsplit(".", 1)[-1].casefold()
    explicit_table = (
        normalized_field.rsplit(".", 1)[0].casefold()
        if "." in normalized_field
        else ""
    )
    declared_tables = _unique_non_empty_strings(
        [
            item.get("source_table"),
            item.get("table_name"),
            *(_string_list(item.get("source_tables"))),
        ]
    )
    declared_schema_keys = {
        table_key
        for table_key in schemas
        if any(
            _knowledge_schema_table_matches(declared_table, table_key)
            for declared_table in declared_tables
        )
    }
    if explicit_table:
        candidate_schema_keys = {
            table_key
            for table_key in schemas
            if _knowledge_schema_table_matches(explicit_table, table_key)
        }
    else:
        search_keys = declared_schema_keys or set(schemas)
        valid_keys = {
            table_key
            for table_key in search_keys
            if field_key in schemas[table_key]["columns"]
        }
        if len(valid_keys) == 1:
            candidate_schema_keys = valid_keys
        elif not valid_keys and len(declared_schema_keys) == 1:
            candidate_schema_keys = declared_schema_keys
        else:
            candidate_schema_keys = set()

    bindings = []
    for table_key in sorted(candidate_schema_keys):
        schema = schemas[table_key]
        bindings.append(
            {
                "source_kind": "datasource_schema",
                "table_name": str(schema.get("table_name") or table_key),
                "field": normalized_field,
                "datasource_ids": _normalize_source_ids(schema.get("datasource_ids")),
                "knowledge_source_ids": _normalize_source_ids(schema.get("source_ids")),
                "job_id": int(job_id) if job_id is not None else None,
            }
        )
    if bindings:
        hint["source_bindings"] = bindings
    return hint


def _knowledge_legacy_field_schema_keys(
    source_field_hint: Any,
    schemas: Dict[str, Dict[str, Any]],
) -> set[str]:
    matches: set[str] = set()
    for raw_field in _knowledge_attribute_source_fields(source_field_hint):
        normalized = str(raw_field or "").strip()
        if not normalized:
            continue
        field_key = normalized.rsplit(".", 1)[-1].casefold()
        explicit_table = normalized.rsplit(".", 1)[0] if "." in normalized else ""
        for table_key, schema in schemas.items():
            if explicit_table and not _knowledge_schema_table_matches(
                explicit_table, table_key
            ):
                continue
            if field_key in schema["columns"]:
                matches.add(table_key)
    return matches


def _merge_knowledge_attribute_rows(target: Any, incoming: Any) -> None:
    target.name = target.name or incoming.name
    target.display_name = target.display_name or incoming.display_name
    target.data_type = target.data_type or incoming.data_type
    target.definition = _longer_text(target.definition, incoming.definition or "")
    target.nullable = bool(target.nullable and incoming.nullable)
    target.is_identifier = bool(target.is_identifier or incoming.is_identifier)
    target.is_required = bool(target.is_required or incoming.is_required)
    target.source_field_hint = _merge_knowledge_attribute_source_hints(
        target.source_field_hint,
        incoming.source_field_hint,
    )
    target.confidence = max(float(target.confidence or 0), float(incoming.confidence or 0))


def _update_knowledge_object_attribute(
    target: Any,
    attr: Dict[str, Any],
    *,
    name: str,
    display_name: str,
    source_field_hint: Dict[str, Any],
    default_confidence: float,
) -> None:
    target.name = target.name or name
    target.display_name = target.display_name or display_name
    target.data_type = target.data_type or _first_text(attr, "type", "data_type")
    target.definition = _longer_text(
        target.definition,
        _first_text(attr, "description", "definition"),
    )
    is_required = bool(attr.get("is_required") or attr.get("required"))
    target.nullable = bool(target.nullable and not is_required)
    target.is_identifier = bool(
        target.is_identifier or attr.get("is_pk") or attr.get("is_identifier")
    )
    target.is_required = bool(target.is_required or is_required)
    target.source_field_hint = _merge_knowledge_attribute_source_hints(
        target.source_field_hint,
        source_field_hint,
    )
    target.confidence = max(
        float(target.confidence or 0),
        _confidence(attr, default=default_confidence),
    )


def _merge_knowledge_attribute_source_hints(current: Any, incoming: Any) -> Dict[str, Any]:
    current_hint = dict(current or {}) if isinstance(current, dict) else {}
    incoming_hint = dict(incoming or {}) if isinstance(incoming, dict) else {}
    fields = _knowledge_attribute_source_fields(current_hint)
    fields.extend(_knowledge_attribute_source_fields(incoming_hint))
    fields = _unique_strings(fields)
    merged = {**current_hint, **incoming_hint}
    bindings = _knowledge_attribute_source_bindings(
        {
            "source_bindings": [
                *_list(current_hint.get("source_bindings")),
                *_list(incoming_hint.get("source_bindings")),
            ]
        }
    )
    if fields:
        merged["field"] = fields[0]
    if len(fields) > 1:
        merged["fields"] = fields
    elif "fields" in merged:
        merged.pop("fields", None)
    if bindings:
        merged["source_bindings"] = bindings
    else:
        merged.pop("source_bindings", None)
    return merged


def _knowledge_object_source_summary(
    item: Dict[str, Any],
    *,
    existing: Any = None,
) -> Dict[str, Any]:
    summary = dict(existing or {}) if isinstance(existing, dict) else {}
    summary["evidence_refs"] = _dedupe_evidence_refs([
        *_evidence_value_list(summary.get("evidence_refs")),
        *_evidence_refs(item),
    ])
    for key in (
        "source_table",
        "source_tables",
        "identity_strategy",
        "identity_rule",
        "identity_source_fields",
        "risk_notes",
    ):
        value = item.get(key)
        if value not in (None, "", [], {}):
            summary[key] = value
    return summary


def _list(value: Any) -> List[Dict[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, dict):
        return [value]
    return []


def _string_list(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if value in (None, ""):
        return []
    return [str(value).strip()]


def _merge_string_lists(current: Any, incoming: List[str]) -> List[str]:
    values = _string_list(current)
    seen = {item for item in values}
    for item in incoming:
        if item in seen:
            continue
        values.append(item)
        seen.add(item)
    return values


def _first_text(item: Dict[str, Any], *keys: str, default: str = "") -> str:
    for key in keys:
        value = item.get(key)
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return default


def _canonical_name(value: str) -> str:
    # 归一口径的唯一实现在判重服务里（同一把键既要用于写入合并，也要用于疑似重复候选）
    from services.knowledge_duplicate_guard import canonical_knowledge_name

    return canonical_knowledge_name(value)


def _normalize_english_identifier(value: str) -> str:
    """归一化英文标识用于同源对象回查：去 af_/dim_/fact_ 等短前缀并小写。

    结构化来源的表名常带仓库前缀（af_service_order vs service_order），
    去除前缀后两者指向同一业务对象。
    """
    from services.knowledge_duplicate_guard import normalize_english_identifier

    return normalize_english_identifier(value)


async def _load_project_object_id_map(db: AsyncSession, project_id: int, model_cls: Any) -> Dict[str, int]:
    result = await db.execute(
        select(model_cls.id, model_cls.canonical_name, model_cls.display_name, model_cls.english_name)
        .where(model_cls.project_id == int(project_id))
        .order_by(model_cls.id.asc())
    )
    object_id_map: Dict[str, int] = {}
    for object_id, canonical_name, display_name, english_name in result.all():
        _register_object_id_aliases(object_id_map, int(object_id), {}, canonical_name, display_name, english_name)
    return object_id_map


def _register_object_id_aliases(
    object_id_map: Dict[str, int],
    object_id: int,
    item: Dict[str, Any],
    *names: Any,
) -> None:
    alias_values = [
        str(object_id),
        *names,
        _first_text(item, "name"),
        _first_text(item, "name_zh"),
        _first_text(item, "name_en"),
        _first_text(item, "object_name"),
        _first_text(item, "object_name_en"),
        _first_text(item, "entity_name"),
        _first_text(item, "entity_name_en"),
        _first_text(item, "business_object_name"),
        _first_text(item, "entity_key"),
        _first_text(item, "object_key"),
        _first_text(item, "english_name"),
    ]
    for name in alias_values:
        text = str(name or "").strip()
        if not text:
            continue
        object_id_map.setdefault(text, int(object_id))
        object_id_map.setdefault(_canonical_name(text), int(object_id))


def _resolve_object_id(object_id_map: Dict[str, int], name: str) -> Optional[int]:
    text = str(name or "").strip()
    if not text:
        return None
    return object_id_map.get(text) or object_id_map.get(_canonical_name(text))


def _object_aliases_for_ids(
    object_id_map: Dict[str, int],
    *object_ids: int,
) -> tuple[str, ...]:
    selected_ids = {int(object_id) for object_id in object_ids}
    aliases: List[str] = []
    seen: set[str] = set()
    for raw_name, object_id in object_id_map.items():
        name = str(raw_name or "").strip()
        if int(object_id) not in selected_ids or not name or name.isdigit():
            continue
        folded = name.casefold()
        if folded in seen:
            continue
        seen.add(folded)
        aliases.append(name)
    return tuple(aliases)


def _confidence(item: Dict[str, Any], *, default: float = 0.8) -> float:
    try:
        return float(item.get("confidence", default))
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _unique_strings(values: List[str]) -> List[str]:
    result: List[str] = []
    seen = set()
    for value in values:
        item = str(value or "").strip()
        key = item.lower()
        if not item or key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _longer_text(current: Optional[str], candidate: str) -> str:
    current_text = current or ""
    candidate_text = candidate or ""
    return candidate_text if len(candidate_text) > len(current_text) else current_text


def _evidence_refs(item: Dict[str, Any]) -> List[Any]:
    refs: List[Any] = []
    for key in (
        "evidence_refs",
        "evidence",
        "source_evidence",
        "sources",
        "source_refs",
        "source_ref",
        "source",
        "provenance",
        "provenance_refs",
        "citations",
        "references",
    ):
        value = item.get(key)
        if not value:
            continue
        refs.extend(_evidence_value_list(value))
    return _dedupe_evidence_refs(refs)


def _evidence_value_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return [item for item in value if _is_usable_evidence_ref(item)]
    if isinstance(value, dict):
        return [value] if _is_usable_evidence_ref(value) else []
    if _is_usable_evidence_ref(value):
        return [str(value).strip()]
    return []


def _knowledge_item_validation_issue(kind: str, item: Dict[str, Any], *, name: str) -> Optional[Dict[str, Any]]:
    reasons: List[str] = []
    if not _evidence_refs(item):
        reasons.append("缺少 evidence_refs 或等价来源字段")
    if kind == "objects" and not _valid_object_attributes(item):
        reasons.append("业务对象缺少有效 attributes")
    if kind == "flows" and len(_valid_flow_nodes(item)) < 2:
        reasons.append("至少两个可识别的结构化步骤")
    if not reasons:
        return None
    return {
        "kind": kind,
        "name": str(name or "").strip(),
        "reasons": reasons,
    }


def _valid_object_attributes(item: Dict[str, Any]) -> List[Dict[str, Any]]:
    attributes: List[Dict[str, Any]] = []
    for raw_attr in _list(item.get("attributes")):
        if isinstance(raw_attr, str):
            text = raw_attr.strip()
            if text:
                attributes.append({"name": text, "display_name": text})
            continue
        if not isinstance(raw_attr, dict):
            continue
        attr = dict(raw_attr)
        if str(attr.get("operation") or "").strip().casefold() in {"update", "delete"} and _safe_int(
            attr.get("knowledge_id") or attr.get("attribute_id") or attr.get("id")
        ) is not None:
            attributes.append(attr)
            continue
        attr_name = _first_text(attr, "name", "display_name", "field", "name_zh", "name_en", "field_name")
        if not attr_name:
            continue
        attr["name"] = attr_name
        if not _first_text(attr, "display_name"):
            display_name = _first_text(attr, "name_zh", "name", default=attr_name)
            if display_name:
                attr["display_name"] = display_name
        attributes.append(attr)
    return attributes


def _valid_flow_nodes(item: Dict[str, Any]) -> List[Any]:
    nodes: List[Any] = []
    raw_nodes = item.get("nodes") or item.get("steps") or item.get("process_steps")
    if isinstance(raw_nodes, dict):
        raw_nodes = [raw_nodes]
    if not isinstance(raw_nodes, list):
        raw_nodes = []
    for raw_node in raw_nodes:
        if isinstance(raw_node, str):
            if raw_node.strip():
                nodes.append(raw_node.strip())
            continue
        if not isinstance(raw_node, dict):
            continue
        label = _first_text(
            raw_node,
            "name",
            "action",
            "label",
            "title",
            "step_name",
        )
        if not label and isinstance(raw_node.get("step"), str):
            label = str(raw_node.get("step") or "").strip()
        if label:
            # 布局是画布确定性算法（或用户在画布上的拖拽）的职责：AI 提取路径一律剥离
            # 节点坐标等布局字段，避免 AI 猜的坐标把流程图叠在一起（画布保存走 curation
            # 接口，不经过本函数，用户布局不受影响）
            nodes.append({
                key: value
                for key, value in dict(raw_node).items()
                if key not in _FLOW_LAYOUT_ONLY_NODE_KEYS
            })
    return nodes


# AI 提取节点时剥离的布局字段：坐标只由画布算法/用户拖拽产生
_FLOW_LAYOUT_ONLY_NODE_KEYS = frozenset({"position", "x", "y"})


_FLOW_EDGE_TYPE_ALIASES = {
    "branch": "decision",
    "condition": "decision",
    "judge": "decision",
    "event": "trigger",
    "message": "trigger",
    "flow": "sequence",
    "default": "sequence",
    "": "sequence",
}


def _normalize_flow_edge_dict(raw_edge: Dict[str, Any], nodes: List[Any]) -> Optional[Dict[str, Any]]:
    """把 AI 提取的流转归一化成画布契约 {source,target,label,type}。

    - source/target 兼容 from/to/from_node/to_node 等别名；
    - 名称型端点（旧数据 from/to 填节点名）解析成节点 id；
    - type 兼容 branch/condition/event 等历史写法；
    - 保留 color 等画布字段（额外键透传，不做白名单裁剪）。
    """
    edge = dict(raw_edge)
    source = _first_text(edge, "source", "from", "from_node", "source_id", "source_node")
    target = _first_text(edge, "target", "to", "to_node", "target_id", "target_node")
    source = _resolve_flow_endpoint_id(source, nodes)
    target = _resolve_flow_endpoint_id(target, nodes)
    if not source or not target:
        return None
    edge["source"] = source
    edge["target"] = target
    for alias in ("from", "to", "from_node", "to_node", "source_id", "target_id", "source_node", "target_node"):
        edge.pop(alias, None)
    label = _first_text(edge, "label", "condition", "action", "name", "description")
    if label:
        edge["label"] = label
    raw_type = str(_first_text(edge, "type", "edge_type") or "sequence").strip().lower()
    edge["type"] = _FLOW_EDGE_TYPE_ALIASES.get(raw_type, raw_type or "sequence")
    edge.pop("edge_type", None)
    return edge


def _resolve_flow_endpoint_id(value: Any, nodes: List[Any]) -> str:
    """端点值优先按节点 id 解析；历史数据可能填节点名，按名称回退解析。"""
    text = str(value or "").strip()
    if not text:
        return ""
    node_ids = set()
    for index, node in enumerate(nodes):
        node_ids.add(_flow_node_id(node, index))
    if text in node_ids:
        return text
    for index, node in enumerate(nodes):
        if isinstance(node, str):
            if str(node).strip() == text:
                return _flow_node_id(node, index)
            continue
        if not isinstance(node, dict):
            continue
        name = _first_text(node, "name", "action", "label", "title", "step_name")
        if name and str(name).strip() == text:
            return _flow_node_id(node, index)
    return text


def _normalized_flow_edges(item: Dict[str, Any], nodes: List[Any]) -> List[Any]:
    explicit_edges = _list(item.get("edges") or item.get("transitions"))
    if explicit_edges:
        normalized: List[Any] = []
        for raw_edge in explicit_edges:
            if isinstance(raw_edge, dict):
                edge = _normalize_flow_edge_dict(raw_edge, nodes)
                if edge is not None:
                    normalized.append(edge)
            elif isinstance(raw_edge, (list, tuple)) and len(raw_edge) >= 2:
                normalized.append(
                    {
                        "source": _resolve_flow_endpoint_id(raw_edge[0], nodes),
                        "target": _resolve_flow_endpoint_id(raw_edge[1], nodes),
                        "type": "sequence",
                    }
                )
        return normalized
    return [
        {
            "source": _flow_node_id(nodes[index], index),
            "target": _flow_node_id(nodes[index + 1], index + 1),
            "type": "sequence",
        }
        for index in range(max(0, len(nodes) - 1))
    ]


def _flow_node_id(node: Any, index: int) -> str:
    if isinstance(node, dict):
        explicit = _first_text(node, "id", "node_id", "key")
        if explicit:
            return explicit
    return f"step_{index + 1}"


# 判断/分支节点的名称与描述语义线索：用于确定性回填 gateway（与多出口依据联合判定）
_FLOW_GATEWAY_NAME_HINTS = (
    "判断", "审核", "审批", "校验", "验证", "复核", "是否",
    "分流", "分类", "检查", "确认", "决策", "鉴别", "核对",
)


def _ensure_flow_boundaries(
    nodes: List[Any],
    edges: List[Any],
) -> tuple[List[Any], List[Any]]:
    """确定性归一化提取出的流程：补齐 start/end、剥离边界泳道归属、推断 gateway。

    - 旧数据用字符串「开始/结束」表示流程边界，按名称识别为边界节点；
    - 边界节点（start/end）不属于任何参与者泳道，剥离其 actor/owner；
    - 缺 start 在最前面补、缺 end 在最后面补，并连到首/尾业务节点（按提取顺序）；
    - 出边为 decision（判断分支）的节点确定性回填 kind=gateway——AI 常只写分支边
      而漏标节点 kind，判断节点据此不再被当作普通任务渲染；
    - 幂等：重复执行不产生重复边界/重复回填。
    """
    # 旧数据用字符串「开始/结束」表示流程边界，按名称识别为边界节点
    _BOUNDARY_BY_NAME = {
        "开始": "start",
        "开始节点": "start",
        "start": "start",
        "结束": "end",
        "结束节点": "end",
        "end": "end",
    }

    normalized_nodes: List[Dict[str, Any]] = []
    for index, node in enumerate(nodes):
        next_node = dict(node) if isinstance(node, dict) else {"name": str(node)}
        if not str(next_node.get("id") or "").strip():
            next_node["id"] = f"step_{index + 1}"
        if not isinstance(node, dict):
            boundary_kind = _BOUNDARY_BY_NAME.get(str(node).strip())
            if boundary_kind:
                next_node["kind"] = boundary_kind
        normalized_nodes.append(next_node)
    normalized_edges = [dict(edge) for edge in edges if isinstance(edge, dict)]

    def kind_of(node: Dict[str, Any]) -> str:
        raw_kind = str(
            node.get("kind") or node.get("node_type") or node.get("type") or node.get("role") or ""
        ).strip().lower()
        if raw_kind:
            return raw_kind
        return _BOUNDARY_BY_NAME.get(str(node.get("name") or "").strip(), "")

    # 边界节点不属于任何泳道
    for node in normalized_nodes:
        if kind_of(node) in {"start", "end"}:
            node.pop("actor", None)
            node.pop("owner", None)

    # 确定性回填 gateway：出边为 decision/branch/condition/judge 的节点是判断节点
    decision_source_ids = {
        str(edge.get("source") or "").strip()
        for edge in normalized_edges
        if str(edge.get("type") or "").strip().lower() in {"decision", "branch", "condition", "judge"}
    }
    for node in normalized_nodes:
        if kind_of(node) in {"start", "end", "gateway"}:
            continue
        if str(node.get("id") or "").strip() in decision_source_ids:
            node["kind"] = "gateway"

    # 名称/描述含判断语义且是多出口（≥2 条出边）的节点，确定性回填为 gateway：
    # AI 有时把「是否…」「审批通过/不通过」这类判断写成普通任务名却画了多条分支边。
    # 多出口是硬依据（真实分支），名称/描述只是辅助，两者同时成立才回填，避免误伤普通多出边任务。
    outgoing_counts: Dict[str, int] = {}
    for edge in normalized_edges:
        source = str(edge.get("source") or "").strip()
        if source:
            outgoing_counts[source] = outgoing_counts.get(source, 0) + 1
    for node in normalized_nodes:
        if kind_of(node) in {"start", "end", "gateway"}:
            continue
        node_id = str(node.get("id") or "").strip()
        if outgoing_counts.get(node_id, 0) < 2:
            continue
        text = f"{node.get('name') or ''} {node.get('description') or ''}"
        if any(hint in text for hint in _FLOW_GATEWAY_NAME_HINTS):
            node["kind"] = "gateway"

    has_start = any(kind_of(node) == "start" for node in normalized_nodes)
    has_end = any(kind_of(node) == "end" for node in normalized_nodes)
    business_nodes = [node for node in normalized_nodes if kind_of(node) not in {"start", "end"}]
    if not business_nodes:
        return normalized_nodes, normalized_edges

    used_ids = {str(node.get("id") or "").strip() for node in normalized_nodes}
    start_id = "start" if "start" not in used_ids else "flow_start"
    end_id = "end" if "end" not in used_ids else "flow_end"

    if not has_start:
        normalized_nodes.insert(0, {
            "id": start_id,
            "name": "开始",
            "kind": "start",
            "description": "流程边界起点",
        })
        entry = business_nodes[0]
        normalized_edges.insert(0, {
            "source": start_id,
            "target": str(entry.get("id") or ""),
            "label": "",
            "type": "sequence",
        })

    if not has_end:
        normalized_nodes.append({
            "id": end_id,
            "name": "结束",
            "kind": "end",
            "description": "流程边界终点",
        })
        exit_node = business_nodes[-1]
        normalized_edges.append({
            "source": str(exit_node.get("id") or ""),
            "target": end_id,
            "label": "",
            "type": "sequence",
        })

    return normalized_nodes, normalized_edges


def _merge_flow_participants(participants: List[Any], nodes: List[Any]) -> List[str]:
    """把节点 actor 合并进 participants（泳道），保证「每个执行者都有泳道」。

    泳道与节点 actor 同口径：AI 有时只在节点上写 actor 却漏列 participants，
    导致该 actor 在画布上由节点 actor 冒出一条泳道，却不进入 participants_json
    （后续重命名共享泳道、跨流程复用、沉淀候选对象都会漏掉它）。
    按 participants 原顺序 + 节点 actor 出现顺序确定性补全，幂等。
    """
    merged: List[str] = []
    for value in participants or []:
        text = str(value or "").strip()
        if text and text not in merged:
            merged.append(text)
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        actor = str(node.get("actor") or "").strip()
        if actor and actor not in merged:
            merged.append(actor)
    return merged


# 活动/事件节点名以这些对象名词收尾时，视为「对象名而非动作」（如「退货单」「收货记录」）
_FLOW_OBJECT_NAME_SUFFIX = ("单", "记录", "表", "信息", "档案", "凭证", "台账", "合同", "工单", "清单", "订单")
# 以这些动作动词开头的节点名是动作短语（如「提交退货单」），不作为「对象名而非动作」提示
_FLOW_ACTION_VERB_PREFIX = (
    "提交", "创建", "生成", "发起", "登记", "录入", "发送", "接收", "归档",
    "上传", "下载", "执行", "完成", "确认", "受理", "处理",
)
# 判断语义线索（窄口径，只用于「疑似误标 activity」的质检提示，不做回填）：
# 审核/审批 是常见动作名，不在此列，避免把「审核订单」这类动作误报成判断节点
_FLOW_GATEWAY_HINT_ONLY = ("判断", "是否", "分流", "分类", "决策", "鉴别")


def _flow_semantic_issues(
    nodes: List[Any],
    edges: List[Any],
    participants: List[Any],
) -> List[str]:
    """流程语义质检（确定性、非阻断）：找出提取流程里明显违反画布契约的问题，供 risk_reasons 展示。

    - state 节点名必须是「对象.状态」格式；纯对象名（如「售后主单」）说明 AI 把「对象出场」标成了状态；
    - gateway 判断节点必须有多条出边；只有一条出边说明分支被压平成顺序链；
    - decision 流转的起点必须是 gateway；
    - activity/event 节点名是对象名而非动作（如「退货单」而非「提交退货申请」）；
    - activity/event 节点名含判断语义却标成任务（如「售后语义判断」）；
    - 节点 actor 不在 participants 里（泳道/参与者不一致）。
    只提示不阻断：这些是语义质量信号，供 AI 回读流程时自我修正、供用户在流程列表看到风险标记。
    """
    issues: List[str] = []

    def _kind_of(node: Dict[str, Any]) -> str:
        return str(node.get("kind") or "activity").strip().lower()

    by_id = {str(n.get("id") or "").strip(): n for n in nodes if isinstance(n, dict)}

    # 1) state 命名：必须「对象.状态」
    for node in nodes:
        if not isinstance(node, dict) or _kind_of(node) != "state":
            continue
        name = str(node.get("name") or "").strip()
        if not name or "." not in name:
            issues.append(f"状态节点「{name}」未按“对象.状态”命名，可能是把对象出场误标为状态")

    # 2) gateway 分支出口 + 3) decision 边起点
    outdegree: Dict[str, int] = {}
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        source = str(edge.get("source") or "").strip()
        if source:
            outdegree[source] = outdegree.get(source, 0) + 1
    for node in nodes:
        if not isinstance(node, dict) or _kind_of(node) != "gateway":
            continue
        node_id = str(node.get("id") or "").strip()
        if outdegree.get(node_id, 0) < 2:
            issues.append(f"判断节点「{node.get('name')}」只有一个出口，分支可能被压平，请补充 decision 分支与条件")
    for edge in edges:
        if not isinstance(edge, dict):
            continue
        if str(edge.get("type") or "").strip().lower() != "decision":
            continue
        source = str(edge.get("source") or "").strip()
        src_node = by_id.get(source)
        if src_node is not None and _kind_of(src_node) != "gateway":
            issues.append(f"decision 流转「{edge.get('label') or ''}」的起点「{src_node.get('name')}」不是判断节点")

    # 4) activity/event 名是对象名而非动作
    for node in nodes:
        if not isinstance(node, dict) or _kind_of(node) not in ("activity", "event"):
            continue
        name = str(node.get("name") or "").strip()
        if not name:
            continue
        if name.endswith(_FLOW_OBJECT_NAME_SUFFIX) and not name.startswith(_FLOW_ACTION_VERB_PREFIX):
            issues.append(f"任务节点「{name}」像是对象名而非动作，建议改为动词短语")

    # 5) activity/event 名含判断语义却标成任务
    for node in nodes:
        if not isinstance(node, dict) or _kind_of(node) not in ("activity", "event"):
            continue
        name = str(node.get("name") or "").strip()
        if name and any(hint in name for hint in _FLOW_GATEWAY_HINT_ONLY):
            issues.append(f"节点「{name}」含判断语义但标为任务，若是分支请改用 gateway + decision 流转")

    # 6) actor 不在 participants
    participant_set = {str(p or "").strip() for p in (participants or [])}
    participant_set.discard("")
    for node in nodes:
        if not isinstance(node, dict):
            continue
        actor = str(node.get("actor") or "").strip()
        if actor and actor not in participant_set:
            issues.append(f"节点 actor「{actor}」不在参与者泳道列表里")

    # 7) 空泳道：participants 里的参与者没有任何节点通过 actor 归属它
    node_actors = {str(node.get("actor") or "").strip() for node in nodes if isinstance(node, dict)}
    node_actors.discard("")
    for participant in participants or []:
        name = str(participant or "").strip()
        if name and name not in node_actors:
            issues.append(f"泳道「{name}」没有任何归属节点，空泳道没有业务意义，请补充该泳道的任务/状态/事件或移除该泳道")

    return issues


def _dedupe_evidence_refs(refs: List[Any]) -> List[Any]:
    deduped: List[Any] = []
    seen: set[str] = set()
    for ref in refs:
        if not _is_usable_evidence_ref(ref):
            continue
        marker = str(ref)
        if marker in seen:
            continue
        seen.add(marker)
        deduped.append(ref)
    return deduped


_INVALID_EVIDENCE_SCALAR_TOKENS = {"none", "null", "undefined", "n/a", "na", "-", "--"}


def _is_usable_evidence_ref(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        token = value.strip().lower()
        return bool(token) and token not in _INVALID_EVIDENCE_SCALAR_TOKENS
    if isinstance(value, dict):
        return bool(value)
    return bool(str(value).strip())


def _knowledge_count_highlights(
    counts: Dict[str, int],
    *,
    removed_counts: Optional[Dict[str, int]] = None,
) -> List[str]:
    labels = [
        ("objects", "个对象"),
        ("relations", "条关系"),
        ("terms", "个术语"),
        ("rules", "条规则"),
        ("flows", "个流程"),
    ]
    highlights = [f"{int(counts.get(key) or 0)} {label}" for key, label in labels if int(counts.get(key) or 0) > 0]
    removed = removed_counts or {}
    removed_labels = {
        "objects": "个业务对象",
        "attributes": "个对象属性",
        "terms": "个业务术语",
        "rules": "条业务规则",
        "relations": "条业务关系",
        "flows": "条业务流程",
        "evidences": "条依据",
    }
    for key, label in removed_labels.items():
        if int(removed.get(key) or 0) > 0:
            highlights.append(f"删除 {int(removed[key])} {label}")
    return highlights or ["知识结果已保存"]


async def _project_knowledge_counts(
    db: AsyncSession,
    project_id: int,
    *,
    KnowledgeObject: Any,
    KnowledgeTerm: Any,
    KnowledgeRule: Any,
    KnowledgeRelation: Any,
    KnowledgeFlow: Any,
) -> Dict[str, int]:
    models = [
        ("objects", KnowledgeObject),
        ("terms", KnowledgeTerm),
        ("rules", KnowledgeRule),
        ("relations", KnowledgeRelation),
        ("flows", KnowledgeFlow),
    ]
    counts: Dict[str, int] = {}
    for key, model in models:
        result = await db.execute(select(func.count()).select_from(model).where(model.project_id == int(project_id)))
        counts[key] = int(result.scalar_one() or 0)
    return counts


async def _knowledge_job_asset_counts(
    db: AsyncSession,
    *,
    project_id: int,
    job_id: int,
    KnowledgeObject: Any,
    KnowledgeObjectAttribute: Any,
    KnowledgeTerm: Any,
    KnowledgeRule: Any,
    KnowledgeRelation: Any,
    KnowledgeFlow: Any,
    KnowledgeEvidence: Any,
) -> Dict[str, int]:
    models = [
        ("objects", "object", KnowledgeObject),
        ("terms", "term", KnowledgeTerm),
        ("rules", "rule", KnowledgeRule),
        ("relations", "relation", KnowledgeRelation),
        ("flows", "flow", KnowledgeFlow),
    ]
    counts: Dict[str, int] = {}
    ids_by_type: Dict[str, List[int]] = {}
    for key, knowledge_type, model in models:
        result = await db.execute(
            select(model.id).where(
                model.project_id == int(project_id),
                model.created_from_job_id == int(job_id),
            )
        )
        ids = [int(value) for value in result.scalars().all()]
        ids_by_type[knowledge_type] = ids
        counts[key] = len(ids)

    attributes = await db.execute(
        select(func.count())
        .select_from(KnowledgeObjectAttribute)
        .join(KnowledgeObject, KnowledgeObject.id == KnowledgeObjectAttribute.object_id)
        .where(
            KnowledgeObject.project_id == int(project_id),
            KnowledgeObject.created_from_job_id == int(job_id),
        )
    )
    counts["attributes"] = int(attributes.scalar_one() or 0)

    evidence_scopes = [
        (KnowledgeEvidence.knowledge_type == knowledge_type)
        & (KnowledgeEvidence.knowledge_id.in_(knowledge_ids))
        for knowledge_type, knowledge_ids in ids_by_type.items()
        if knowledge_ids
    ]
    if evidence_scopes:
        evidences = await db.execute(
            select(func.count())
            .select_from(KnowledgeEvidence)
            .where(
                KnowledgeEvidence.project_id == int(project_id),
                or_(*evidence_scopes),
            )
        )
        counts["evidences"] = int(evidences.scalar_one() or 0)
    else:
        counts["evidences"] = 0
    for key in (
        "removed_objects",
        "removed_attributes",
        "removed_terms",
        "removed_rules",
        "removed_relations",
        "removed_flows",
        "removed_evidences",
    ):
        counts[key] = 0
    return counts


def _build_persistence_summary(
    *,
    before_counts: Dict[str, int],
    submitted_counts: Dict[str, int],
    created_counts: Dict[str, int],
    updated_counts: Dict[str, int],
    after_counts: Dict[str, int],
) -> Dict[str, Any]:
    business_keys = ["objects", "relations", "terms", "rules", "flows"]
    summary = {
        "before_counts": {key: int(before_counts.get(key) or 0) for key in business_keys},
        "submitted_counts": {key: int(submitted_counts.get(key) or 0) for key in business_keys},
        "created_counts": {key: int(created_counts.get(key) or 0) for key in business_keys},
        "merged_counts": {key: int(updated_counts.get(key) or 0) for key in business_keys},
        "after_counts": {key: int(after_counts.get(key) or 0) for key in business_keys},
    }
    summary["total"] = {
        "before": sum(summary["before_counts"].values()),
        "submitted": sum(summary["submitted_counts"].values()),
        "created": sum(summary["created_counts"].values()),
        "merged": sum(summary["merged_counts"].values()),
        "after": sum(summary["after_counts"].values()),
    }
    return summary


def _knowledge_persistence_summary_text(summary: Dict[str, Any]) -> str:
    total = summary.get("total") if isinstance(summary.get("total"), dict) else {}
    return (
        f"知识提取结果已保存：原有 {int(total.get('before') or 0)} 项，"
        f"本次提交 {int(total.get('submitted') or 0)} 项，"
        f"本次新增 {int(total.get('created') or 0)} 项，"
        f"合并 {int(total.get('merged') or 0)} 项，"
        f"当前共 {int(total.get('after') or 0)} 项。"
    )


def _normalized_evidence_identity_value(value: Any, *, parent_key: str = "") -> Any:
    if isinstance(value, dict):
        return {
            str(key): _normalized_evidence_identity_value(item, parent_key=str(key))
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, list):
        normalized = [
            _normalized_evidence_identity_value(item, parent_key=parent_key)
            for item in value
        ]
        if parent_key in {
            "field_names",
            "column_names",
            "sample_row_ids",
            "source_fields",
        }:
            return sorted(
                normalized,
                key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True, default=str),
            )
        return normalized
    if isinstance(value, str):
        return value.strip()
    return value


def _knowledge_evidence_identity(
    *,
    locator: Dict[str, Any],
    payload: Dict[str, Any],
    snippet: str,
) -> str:
    identity_payload: Any
    if locator:
        identity_payload = {"locator": locator}
    else:
        identity_payload = {
            "payload": payload,
            "snippet": snippet,
        }
    return json.dumps(
        _normalized_evidence_identity_value(identity_payload),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _knowledge_evidence_lock_key(identity: str) -> int:
    digest = hashlib.blake2b(identity.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, byteorder="big", signed=True)


def _evidence_anchor_summary(stats: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """锚定结果的可读汇总：让模型在同一轮判断"依据有没有真的落到分片上"。"""

    data = stats if isinstance(stats, dict) else {}
    verdicts = data.get("verdicts") if isinstance(data.get("verdicts"), dict) else {}
    return {
        "verdicts": {str(key): int(value) for key, value in verdicts.items()},
        "repaired": int(data.get("repaired") or 0),
        "unanchored": int(data.get("unanchored") or 0),
        "rejected": int(data.get("rejected") or 0),
        "rejected_examples": list(data.get("rejected_examples") or [])[:5],
        "examples": list(data.get("examples") or [])[:3],
        "no_source": int(verdicts.get("no_source") or 0),
        "auto_registered_sources": int(data.get("auto_registered_sources") or 0),
        "contract": (
            "依据只需要给 snippet（分片里的原文逐字片段，12–120 字）与 source_id；"
            "分片锚点由平台按引文确定性定位。chunk_index/chunk_key 仍可作提示，"
            "与引文冲突时以引文为准；无法定位时这条依据会如实记为“没有分片定位”，"
            "不要用 0 或猜一个分片号来占位。"
            "`no_source` 表示这条依据没带来源——文档型依据必须先有知识来源（走知识提取任务登记），"
            "否则平台没有任何分片可锚，追溯与覆盖都无从谈起。"
        ),
    }


async def _source_chunk_index(
    db: AsyncSession,
    *,
    project_id: int,
    source_id: int,
    cache: Dict[int, Any],
) -> Any:
    """按 (project, source) 缓存一份「引文 → 分片」索引（同一次写入内只建一次）。

    分片归属只认平台既有入口 `KnowledgeSemanticIndexService.fetch_document_chunks_for_source`
    ——「同一份资料有几个分片」不能有两个答案。非文档来源（数据源/附件）拿不到分片，
    索引为空，调用方自然跳过自动锚定。
    """

    from services.knowledge_chunk_link import SourceChunkIndex
    from services.knowledge_semantic_indexer import KnowledgeSemanticIndexService
    from app.models.knowledge_v2 import KnowledgeSource

    if source_id in cache:
        return cache[source_id]
    source = (
        await db.execute(
            select(KnowledgeSource).where(
                KnowledgeSource.id == int(source_id),
                KnowledgeSource.project_id == int(project_id),
            )
        )
    ).scalar_one_or_none()
    if source is None:
        cache[source_id] = SourceChunkIndex({})
        return cache[source_id]
    rows = await KnowledgeSemanticIndexService().fetch_document_chunks_for_source(
        db,
        project_id=int(project_id),
        source=source,
    )
    cache[source_id] = SourceChunkIndex({
        int(getattr(row, "chunk_index", 0) or 0): str(getattr(row, "content", "") or "")
        for row in rows
    })
    return cache[source_id]


async def _persist_evidence(
    db: AsyncSession,
    *,
    project_id: int,
    source_id: Optional[int],
    knowledge_type: str,
    knowledge_id: int,
    item: Dict[str, Any],
    anchor_index_cache: Optional[Dict[int, Any]] = None,
    anchor_stats: Optional[Dict[str, Any]] = None,
    source_cache: Optional[Dict[str, Optional[int]]] = None,
    user_id: Optional[int] = None,
) -> int:
    from app.models.knowledge_v2 import KnowledgeEvidence

    count = 0
    for evidence in _evidence_refs(item):
        payload = dict(evidence) if isinstance(evidence, dict) else {}
        resolved_source_id = await _resolve_knowledge_evidence_source_id(
            db,
            project_id=project_id,
            evidence=payload,
            default_source_id=source_id,
            source_cache=source_cache,
            user_id=user_id,
            anchor_stats=anchor_stats,
        )
        locator = payload.get("locator") if isinstance(payload.get("locator"), dict) else {}
        if not locator:
            # 模型常把 locator 写成人类可读的章节/页码字符串（"第一回"、"第 5.4 节"）；
            # 以前会被整条丢掉，现在如实收进 section，追溯时还能用
            raw_locator = payload.get("locator")
            if isinstance(raw_locator, str) and raw_locator.strip():
                locator = {"section": raw_locator.strip()[:200]}
        if not locator:
            locator = {
                key: payload.get(key)
                for key in (
                    "datasource_id",
                    "table_name",
                    "table_ref",
                    "field_name",
                    "field_names",
                    "column_name",
                    "column_names",
                    "chunk_id",
                    "chunk_index",
                    "section",
                    "page",
                    "sample_row_ids",
                    "schema_path",
                )
                if payload.get(key) not in (None, "", [])
            }
        source_kind = str(payload.get("source_kind") or payload.get("source_type") or "").strip().lower()
        evidence_type = str(payload.get("evidence_type") or "").strip()
        if not evidence_type:
            evidence_type = "document_chunk" if source_kind in {"document", "file"} else "datasource_evidence" if source_kind == "datasource" else "agent_evidence"
        snippet = _first_text(
            payload,
            "snippet",
            "quote",
            "content_preview",
            "evidence_summary",
            "supporting_fact",
            "support_explanation",
            "summary",
        ) if payload else str(evidence).strip()
        artifact_uri = _first_text(
            payload,
            "artifact_uri",
            "source_uri",
            "document_uri",
        ) or None
        evidence_identity = _knowledge_evidence_identity(
            locator=locator,
            payload=payload,
            snippet=snippet,
        )
        chunk_link = resolve_chunk_link(
            locator=locator,
            payload=payload,
            source_id=resolved_source_id,
        )
        # 引文优先的自动锚定（2026-09-20）：模型不可能为每条依据记分片号，实测会出现
        # "全部填 chunk 0"的绕路。这里用逐字引文在**分片索引**里做确定性定位：
        #   · 引文唯一命中 → 以它为准（与模型给的锚点不同即纠正）；
        #   · 引文够长却在自己声称的分片里找不到 → 声称与引文矛盾，不写锚点（诚实降级）；
        #   · 引文太短无法校验但模型给了锚点 → 保留并标注"未校验"。
        # 索引按 (project, source) 缓存在一次调用内，与分片数无关，长文本下也是每条一次 str.find。
        if (
            anchor_stats is not None
            and resolved_source_id is None
            and str(snippet or "").strip()
        ):
            # 依据连来源都没有：附件型提取常见（会话附件不是 KnowledgeSource，没有分片可锚）。
            # 如实报出来，让模型知道要补 source_id，而不是让它以为"锚点没问题"。
            anchor_stats["verdicts"]["no_source"] = anchor_stats["verdicts"].get("no_source", 0) + 1
            anchor_stats["unanchored"] += 1
            if len(anchor_stats["examples"]) < 3:
                anchor_stats["examples"].append({
                    "knowledge_type": knowledge_type,
                    "knowledge_id": int(knowledge_id),
                    "source_id": None,
                    "claimed_chunk_index": None,
                    "reason": "no_source",
                    "snippet_head": _first_text({"snippet": snippet}, "snippet")[:60],
                })
        chunk_index_service = None
        if resolved_source_id is not None and anchor_index_cache is not None:
            chunk_index_service = await _source_chunk_index(
                db,
                project_id=project_id,
                source_id=int(resolved_source_id),
                cache=anchor_index_cache,
            )
            if chunk_index_service:
                decision = chunk_index_service.locate(
                    snippet,
                    claimed_index=chunk_link["chunk_index"],
                )
                verdict = str(decision.get("verdict") or "")
                claimed = chunk_link["chunk_index"]
                located = decision.get("chunk_index")
                if verdict == "snippet_unique":
                    chunk_link = {
                        "chunk_index": located,
                        "chunk_key": canonical_chunk_key(resolved_source_id, located),
                        "link_source": (
                            LINK_SOURCE_EXPLICIT
                            if claimed is not None and claimed == located
                            else LINK_SOURCE_SNIPPET_REPAIRED
                        ),
                    }
                elif verdict == "snippet_ambiguous_claimed":
                    chunk_link = {
                        "chunk_index": located,
                        "chunk_key": canonical_chunk_key(resolved_source_id, located),
                        "link_source": LINK_SOURCE_EXPLICIT,
                    }
                elif verdict == "explicit_unverified":
                    chunk_link = {**chunk_link, "link_source": LINK_SOURCE_EXPLICIT_UNVERIFIED}
                else:
                    # quote_conflict / snippet_ambiguous / unanchored：不写锚点，如实计入未定位
                    chunk_link = {
                        "chunk_index": None,
                        "chunk_key": None,
                        "link_source": LINK_SOURCE_NONE,
                    }
                if anchor_stats is not None:
                    anchor_stats["verdicts"][verdict] = (
                        anchor_stats["verdicts"].get(verdict, 0) + 1
                    )
                    if verdict in {"quote_conflict", "snippet_unique", "snippet_ambiguous", "unanchored"}:
                        if verdict == "snippet_unique" and claimed is not None and claimed != located:
                            anchor_stats["repaired"] += 1
                        if verdict in {"quote_conflict", "unanchored", "snippet_ambiguous"}:
                            anchor_stats["unanchored"] += 1
                            if len(anchor_stats["examples"]) < 3:
                                anchor_stats["examples"].append({
                                    "knowledge_type": knowledge_type,
                                    "knowledge_id": int(knowledge_id),
                                    "source_id": int(resolved_source_id),
                                    "claimed_chunk_index": claimed,
                                    "reason": verdict,
                                    "snippet_head": _first_text({"snippet": snippet}, "snippet")[:60],
                                })
        # 2026-10-28：有文档分片、却锚不到任何分片的“长引文依据”直接拒收，不再静默落一条
        # 无法计入覆盖的证据。模型必须回读原文，补 chunk_index 或逐字 snippet 后重发。
        if (
            anchor_stats is not None
            and resolved_source_id is not None
            and chunk_index_service is not None
            and chunk_link["chunk_index"] is None
            and len(str(snippet or "").strip()) >= 12
        ):
            anchor_stats["rejected"] = int(anchor_stats.get("rejected") or 0) + 1
            rejected_examples = anchor_stats.setdefault("rejected_examples", [])
            if len(rejected_examples) < 5:
                rejected_examples.append({
                    "knowledge_type": knowledge_type,
                    "knowledge_id": int(knowledge_id),
                    "source_id": int(resolved_source_id),
                    "snippet_head": _first_text({"snippet": snippet}, "snippet")[:80],
                    "reason": "no_unique_chunk_anchor",
                    "required": "补真实 chunk_index，或把 snippet 换成该分片原文逐字片段（12–120 字）",
                })
            continue
        # 「依据写入了这个分片」= 采纳的确定性信号（best-effort，不影响写入）
        if chunk_link["chunk_index"] is not None or chunk_link["chunk_key"]:
            try:
                from services.knowledge_retrieval_quality import mark_adopted_by_evidence

                await mark_adopted_by_evidence(
                    db,
                    project_id=int(project_id),
                    source_id=resolved_source_id,
                    chunk_index=chunk_link["chunk_index"],
                    chunk_key=chunk_link["chunk_key"],
                )
            except Exception as exc:
                logger.warning("mark retrieval adoption by evidence failed: %s", exc)
        lock_identity = json.dumps(
            {
                "project_id": int(project_id),
                "knowledge_type": knowledge_type,
                "knowledge_id": int(knowledge_id),
                "evidence_type": evidence_type[:64],
                "source_id": resolved_source_id,
                "artifact_uri": artifact_uri,
                "identity": evidence_identity,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        await db.execute(
            select(func.pg_advisory_xact_lock(_knowledge_evidence_lock_key(lock_identity)))
        )
        source_condition = (
            KnowledgeEvidence.source_id == int(resolved_source_id)
            if resolved_source_id is not None
            else KnowledgeEvidence.source_id.is_(None)
        )
        artifact_condition = (
            KnowledgeEvidence.artifact_uri == artifact_uri
            if artifact_uri is not None
            else KnowledgeEvidence.artifact_uri.is_(None)
        )
        existing_rows = (
            await db.execute(
                select(KnowledgeEvidence).where(
                    KnowledgeEvidence.project_id == int(project_id),
                    KnowledgeEvidence.knowledge_type == knowledge_type,
                    KnowledgeEvidence.knowledge_id == int(knowledge_id),
                    KnowledgeEvidence.evidence_type == evidence_type[:64],
                    source_condition,
                    artifact_condition,
                )
            )
        ).scalars().all()
        duplicate = next(
            (
                row
                for row in existing_rows
                if _knowledge_evidence_identity(
                    locator=(
                        dict(row.locator_json or {})
                        if isinstance(row.locator_json, dict)
                        else {}
                    ),
                    payload=(
                        dict(row.structured_payload_json or {})
                        if isinstance(row.structured_payload_json, dict)
                        else {}
                    ),
                    snippet=str(row.snippet or ""),
                )
                == evidence_identity
            ),
            None,
        )
        if duplicate is not None:
            if len(snippet) > len(str(duplicate.snippet or "")):
                duplicate.snippet = snippet[:2000]
            existing_payload = (
                dict(duplicate.structured_payload_json or {})
                if isinstance(duplicate.structured_payload_json, dict)
                else {}
            )
            if len(payload) > len(existing_payload):
                duplicate.structured_payload_json = payload
            duplicate.confidence = max(
                float(duplicate.confidence or 0),
                _confidence(item),
            )
            # 同一条依据被重新保存时，把仍然为空的规范化分片链接补上：这不是猜测回填，
            # 而是同一条依据这次带上了权威定位；旧档案靠"重新保存一次"即可自愈。
            if duplicate.source_chunk_index is None and chunk_link["chunk_index"] is not None:
                duplicate.source_chunk_index = chunk_link["chunk_index"]
            if not str(duplicate.source_chunk_key or "").strip() and chunk_link["chunk_key"]:
                duplicate.source_chunk_key = chunk_link["chunk_key"]
            continue
        db.add(
            KnowledgeEvidence(
                project_id=project_id,
                knowledge_type=knowledge_type,
                knowledge_id=knowledge_id,
                evidence_type=evidence_type[:64],
                source_id=resolved_source_id,
                # 分片链接落成真实列（下钻与覆盖统计都要按它查询）；解析口径与读取侧
                # 共用 services/knowledge_chunk_link.resolve_chunk_link，避免两个入口不一致。
                source_chunk_index=chunk_link["chunk_index"],
                source_chunk_key=chunk_link["chunk_key"],
                artifact_uri=artifact_uri,
                locator_json=locator,
                snippet=snippet[:2000],
                structured_payload_json=payload,
                confidence=_confidence(item),
            )
        )
        await db.flush()
        count += 1
    return count


_FILE_ID_PATTERN = re.compile(r"file_[0-9a-f]{6,}", re.IGNORECASE)


def _evidence_file_id(evidence: Mapping[str, Any], locator: Mapping[str, Any]) -> str:
    """从依据里挖出候选 file_id。

    实测（2026-09-20 项目 218）：模型会把 file_id 直接写进 `source_id`（"file_xxx"），
    写入侧只认整数 knowledge_source_id，于是整批依据的 source_id 落成 NULL——
    既没有分片可锚，覆盖统计里也看不到这份资料。
    """

    candidates = [
        evidence.get("file_id"),
        evidence.get("source_id"),
        evidence.get("knowledge_source_id"),
        evidence.get("artifact_uri"),
        evidence.get("source_uri"),
        evidence.get("object_key"),
        locator.get("file_id"),
        locator.get("object_key"),
    ]
    for value in candidates:
        if not isinstance(value, (str, int)):
            continue
        text = str(value or "").strip()
        if not text:
            continue
        if _FILE_ID_PATTERN.fullmatch(text):
            return text
        found = _FILE_ID_PATTERN.search(text)
        if found:
            return found.group(0)
    return ""


async def _ensure_knowledge_source_for_file(
    db: AsyncSession,
    *,
    project_id: int,
    file_id: str,
    user_id: Optional[int],
    cache: Dict[str, Optional[int]],
    stats: Optional[Dict[str, Any]] = None,
) -> Optional[int]:
    """按 file_id 找到或**登记**知识来源（附件型提取的自愈入口）。

    为什么放在写入侧：会话附件不是 KnowledgeSource，模型手上只有 file_id，
    平台却要求依据锚到分片——那就由平台按 file_id 把这份资料登记成知识来源
    （复用知识提取任务同一条解析/登记口径），模型不需要多走任何一步。
    """

    if file_id in cache:
        return cache[file_id]
    from app.models import File
    from app.models.knowledge_v2 import KnowledgeSource

    existing = (
        await db.execute(
            select(KnowledgeSource.id)
            .where(
                KnowledgeSource.project_id == int(project_id),
                KnowledgeSource.source_kind == "document",
                or_(
                    KnowledgeSource.source_uri.ilike(f"%{file_id}%"),
                    KnowledgeSource.metadata_json["file_id"].as_string() == file_id,
                ),
            )
            .order_by(KnowledgeSource.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        cache[file_id] = int(existing)
        return cache[file_id]

    file_record = (
        await db.execute(
            select(File).where(
                File.file_id == file_id,
                File.project_id == int(project_id),
                File.is_active.is_(True),
                File.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if file_record is None:
        cache[file_id] = None
        return None
    # 登记人优先取会话归属，其次取文件上传者：缺归属时不能凭空造，如实报 no_source
    owner_id = _safe_int(user_id) or _safe_int(getattr(file_record, "uploader_id", None))
    if not owner_id:
        cache[file_id] = None
        return None

    try:
        from services.ai_runtime.attachment_tools import (
            inspect_uploaded_file,
            register_as_knowledge_asset,
        )
        from services.file_storage import file_storage

        physical_path = file_storage.resolve_file_path(str(file_record.file_path or ""))
        if not physical_path.exists():
            cache[file_id] = None
            return None
        parse_result = await inspect_uploaded_file(
            str(physical_path), file_name=file_record.file_name
        )
        registered = await register_as_knowledge_asset(
            db,
            project_id=int(project_id),
            user_id=int(owner_id),
            file_name=file_record.file_name,
            object_key=str(file_record.file_path or ""),
            attachment_id=None,
            file_id=file_record.file_id,
            parse_result=parse_result,
            create_extraction_job=False,
        )
    except Exception as exc:  # noqa: BLE001 - 登记失败不阻断知识写入，如实报 no_source
        logger.warning("auto register knowledge source for %s failed: %s", file_id, str(exc)[:300])
        cache[file_id] = None
        return None
    resolved = _safe_int((registered or {}).get("source_id"))
    if resolved and stats is not None:
        stats["auto_registered_sources"] = int(stats.get("auto_registered_sources") or 0) + 1
    cache[file_id] = resolved
    return resolved


async def _resolve_knowledge_evidence_source_id(
    db: AsyncSession,
    *,
    project_id: int,
    evidence: Dict[str, Any],
    default_source_id: Optional[int],
    source_cache: Optional[Dict[str, Optional[int]]] = None,
    user_id: Optional[int] = None,
    anchor_stats: Optional[Dict[str, Any]] = None,
) -> Optional[int]:
    from app.models.knowledge_v2 import KnowledgeSource

    explicit_source_id = _safe_int(evidence.get("source_id") or evidence.get("knowledge_source_id"))
    if explicit_source_id:
        matched = await db.execute(
            select(KnowledgeSource.id).where(
                KnowledgeSource.id == explicit_source_id,
                KnowledgeSource.project_id == int(project_id),
            )
        )
        if matched.scalar_one_or_none() is not None:
            return explicit_source_id

    source_name = _first_text(evidence, "source_name", "document_name", "datasource_name", "file_name")
    locator = evidence.get("locator") if isinstance(evidence.get("locator"), dict) else {}
    datasource_id = _safe_int(evidence.get("datasource_id") or locator.get("datasource_id"))
    if source_name or datasource_id:
        conditions = [KnowledgeSource.project_id == int(project_id)]
        if source_name:
            conditions.append(func.lower(KnowledgeSource.source_name) == source_name.lower())
        if datasource_id:
            conditions.append(KnowledgeSource.datasource_id == datasource_id)
        matched = await db.execute(
            select(KnowledgeSource.id).where(*conditions).order_by(KnowledgeSource.id.desc()).limit(1)
        )
        matched_source_id = matched.scalar_one_or_none()
        if matched_source_id is not None:
            return int(matched_source_id)

    # 附件型依据：模型给的是 file_id，平台按它找到/登记知识来源（不需要模型多走一步）
    locator_dict = evidence.get("locator") if isinstance(evidence.get("locator"), dict) else {}
    candidate_file_id = _evidence_file_id(evidence, locator_dict)
    if candidate_file_id and source_cache is not None:
        ensured = await _ensure_knowledge_source_for_file(
            db,
            project_id=int(project_id),
            file_id=candidate_file_id,
            user_id=user_id,
            cache=source_cache,
            stats=anchor_stats,
        )
        if ensured:
            return ensured

    return _safe_int(default_source_id) or None


async def _knowledge_search_vocabulary(db: AsyncSession, project_id: int) -> Optional[list]:
    """检索扩词用的项目词表（对象名/术语名 + 别名）；读不到就返回 None，不影响检索。"""
    try:
        from services.knowledge_query_service import load_project_vocabulary

        return await load_project_vocabulary(db, project_id)
    except Exception as exc:
        logger.warning("load project vocabulary for search failed: %s", exc)
        return None


async def _search_project_knowledge(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Search the project semantic index behind read_knowledge."""
    project_id = _knowledge_project_id(payload, conversation)
    if not project_id:
        return {"success": False, "error": "缺少 project_id"}, "failed", False

    query = (payload.get("query") or "").strip()
    if not query:
        return {
            "success": False,
            "mode": "search",
            "error": "mode=search 时必须提供 query",
            "items": [],
            "total": 0,
        }, "failed", False
    limit = min(int(payload.get("limit", 20) or 20), 50)
    knowledge_types = payload.get("knowledge_types")
    if knowledge_types is not None and not isinstance(knowledge_types, list):
        knowledge_types = [str(knowledge_types)]
    required_knowledge_types = payload.get("required_knowledge_types")
    if required_knowledge_types is not None and not isinstance(required_knowledge_types, list):
        required_knowledge_types = [str(required_knowledge_types)]
    keywords = payload.get("keywords")
    if keywords is not None and not isinstance(keywords, list):
        keywords = [str(keywords)]
    # min_score 透传：不传（None）时由检索服务默认滤掉零信号命中；显式 0 表示全量浏览
    raw_min_score = payload.get("min_score")
    if raw_min_score in (None, ""):
        min_score = None
    else:
        try:
            min_score = max(0.0, float(raw_min_score))
        except (TypeError, ValueError):
            min_score = None
    try:
        relative_floor = max(0.0, min(1.0, float(payload.get("relative_floor") or 0.0)))
    except (TypeError, ValueError):
        relative_floor = 0.0
    evidence_scope = payload.get("evidence_scope")
    if evidence_scope is not None and not isinstance(evidence_scope, dict):
        evidence_scope = None
    scope_resolution: List[Dict[str, Any]] = []
    if isinstance(evidence_scope, dict):
        # 2026-11-02：证据域的 source_ids 与读工具同一宽容口径——模型常把
        # datasource_id 当 source_id 传（真机 conv_84fe334ccf0f 的根因）。
        raw_scope_source_ids = _normalize_source_ids(evidence_scope.get("source_ids"))
        if raw_scope_source_ids:
            scope_resolution, unresolved_ids, catalog = (
                await _resolve_requested_knowledge_source_ids(
                    db, project_id=int(project_id), requested_ids=raw_scope_source_ids
                )
            )
            if unresolved_ids:
                return _knowledge_sources_not_found_error(
                    project_id=int(project_id),
                    requested_ids=unresolved_ids,
                    catalog=catalog,
                ), "failed", False
            evidence_scope = {
                **evidence_scope,
                "source_ids": [
                    int(item["resolved_source_id"]) for item in scope_resolution
                ],
            }
    expand_vocabulary = payload.get("expand_vocabulary")
    expand_vocabulary = True if expand_vocabulary is None else bool(expand_vocabulary)

    try:
        search_result = await KnowledgeSemanticSearchService().search(
            project_id=int(project_id),
            query=query,
            limit=limit,
            knowledge_types=knowledge_types,
            min_score=min_score,
            relative_floor=relative_floor,
            required_knowledge_types=required_knowledge_types,
            keywords=keywords,
            evidence_scope=evidence_scope,
            vocabulary=(
                await _knowledge_search_vocabulary(db, int(project_id))
                if expand_vocabulary
                else None
            ),
        )
        items = search_result.get("items") if isinstance(search_result.get("items"), list) else []
        total = search_result.get("total") or len(items)
        if not search_result.get("success", True):
            return search_result, "failed", False
        search_result["mode"] = "search"
        search_result["project_id"] = int(project_id)
        if scope_resolution:
            search_result["source_id_resolution"] = scope_resolution
            search_result["resolved_source_ids"] = [
                int(item["resolved_source_id"]) for item in scope_resolution
            ]
            search_result["resolved_from"] = scope_resolution[0]["resolved_from"]
            search_result["resolved_source_id"] = int(
                scope_resolution[0]["resolved_source_id"]
            )
        # 记录召回事实（best-effort）：事后统计"召回没找到"与"找到但没被采用"
        try:
            from services.knowledge_retrieval_quality import record_retrieval

            await record_retrieval(
                db,
                project_id=int(project_id),
                query=query,
                semantic_result=search_result,
                session_id=session_id,
            )
        except Exception as exc:
            logger.warning("record retrieval log failed: %s", exc)
        # 召回只是候选线索：把"够不够"的口径一并回给模型，避免把命中当结论
        search_result["candidate_only"] = True
        if "display" not in search_result:
            degraded = search_result.get("degraded_reason")
            mode_label = search_result.get("retrieval_mode", "vector")
            scope_applied = bool((search_result.get("evidence_scope") or {}).get("applied"))
            expansions = search_result.get("vocabulary_expansions") or []
            search_result["display"] = {
                "title": f"语义检索: {query[:30]}" if query else "语义检索知识库",
                "summary": (
                    f"召回 {total} 条候选线索（检索模式 {mode_label}，"
                    f"证据是否充分：{'是' if search_result.get('evidence_sufficient') else '否'}"
                    + ("；已限定证据域" if scope_applied else "")
                    + (f"；词表扩词 {len(expansions)} 项" if expansions else "")
                    + (f"；已降级：{degraded}，仅字面命中" if degraded else "")
                    + "）"
                ),
                "highlights": [
                    f"{total} 条结果",
                    f"模式: {mode_label}",
                    f"依据充分: {'是' if search_result.get('evidence_sufficient') else '否'}",
                    *(["已限定证据域"] if scope_applied else []),
                    *([f"词表扩词: {len(expansions)} 项"] if expansions else []),
                    *([f"降级: {degraded}"] if degraded else []),
                ],
                "metrics": {
                    "total": total,
                    "retrieval_mode": mode_label,
                    "evidence_sufficient": bool(search_result.get("evidence_sufficient")),
                    "degraded_reason": degraded,
                    "evidence_scope_applied": scope_applied,
                    "vocabulary_expansion_count": len(expansions),
                },
                "action_links": [],
            }
        return search_result, "completed", True
    except Exception as e:
        logger.error("read_knowledge search failed: %s", e)
        return {
            "success": False,
            "retrieval_mode": "vector",
            "evidence_sufficient": False,
            "summary": "知识语义检索异常。",
            "error": str(e),
            "total": 0,
            "items": [],
            "query": query,
            "reason": "adapter_exception",
        }, "failed", False




# 多表代表性抽样允许的策略：随机/分层/水库只在「已落库文件行」类数据源真正生效，
# 关系型 / API 源由 SourceDataReader 降级为受控分页并在 sampling_meta 说明。
SAMPLING_METHODS_ALLOWED = frozenset({"first_n", "spread", "random", "stratified", "reservoir"})


async def adapter_sample_records(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Read representative records from one project-scoped datasource."""
    project_id = _knowledge_project_id(payload, conversation)
    datasource_id = payload.get("datasource_id")
    table_names = payload.get("table_names") or []
    table_names = [str(name).strip() for name in table_names if str(name).strip()]
    requested_table_names = list(table_names)
    requested_field_names = list(
        dict.fromkeys(
            str(name).strip()
            for name in (payload.get("field_names") or [])
            if str(name).strip()
        )
    )
    if not project_id:
        return {"samples": [], "error": "缺少项目 ID，无法抽样。"}, "missing_params", False
    if not datasource_id:
        return {"samples": [], "error": "缺少数据源 ID，无法抽样。"}, "missing_params", False

    requested_sample_size = max(1, min(int(payload.get("sample_size", 30)), 100))
    try:
        sample_offset = max(0, min(int(payload.get("offset") or 0), 1_000_000))
    except (TypeError, ValueError):
        return {"samples": [], "error": "offset 必须是非负整数。"}, "invalid_params", False
    max_tables = 20
    method = str(payload.get("sampling_strategy") or "").strip().lower()
    if not method:
        # 项目策略 dataAccessDefaults.samplingStrategy 作为默认策略（过去只声明未消费）
        try:
            from app.services.project_policy_service import get_project_policy, resolve_data_access_defaults

            method = (
                resolve_data_access_defaults(await get_project_policy(db, int(project_id))).get(
                    "sampling_strategy"
                )
                or "spread"
            )
        except Exception:
            method = "spread"
    if method not in SAMPLING_METHODS_ALLOWED:
        return {
            "samples": [],
            "error": "sampling_strategy 只允许 spread / first_n / random / stratified / reservoir。",
        }, "invalid_params", False
    if method != "first_n" and sample_offset:
        return {
            "samples": [],
            "error": "offset 只用于 sampling_strategy=first_n；代表性抽样请保持 offset=0。",
        }, "invalid_params", False
    stratify_fields = [
        str(item).strip()
        for item in (payload.get("stratify_fields") or [])
        if str(item).strip()
    ]
    random_seed: int | None = None
    if payload.get("random_seed") not in (None, ""):
        try:
            random_seed = int(payload["random_seed"])
        except (TypeError, ValueError):
            random_seed = None
    sample_size = requested_sample_size

    try:
        result = await db.execute(
            select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )
        ds = result.scalar_one_or_none()
        if ds is None:
            return {
                "samples": [],
                "error": "数据源不存在或不属于当前项目。",
            }, "datasource_not_found", False

        from services.document_source_evidence import build_document_evidence_from_datasource_with_chunks, is_document_source

        if is_document_source(ds):
            evidence = await build_document_evidence_from_datasource_with_chunks(
                db,
                ds,
                project_id=getattr(ds, "project_id", None),
            )
            chunk_count = len(evidence.get("chunks") or evidence.get("items") or []) if isinstance(evidence, dict) else 0
            document_payload = {
                "samples": [],
                "total_sampled": 0,
                "sample_scope": "document_evidence",
                "is_complete": True,
                "datasource_evidence_kind": "document",
                "available_table_count": 0,
                "sampled_table_count": 0,
                "requested_table_count": len(requested_table_names),
                "requested_table_names": requested_table_names,
                "unfetched_table_names": [],
                "requested_sample_size": requested_sample_size,
                "sample_size": sample_size,
                "requested_field_names": requested_field_names,
                "sampling_strategy": method,
                "offset": sample_offset,
                "method": method,
                "datasource_id": datasource_id,
                "table_name": None,
                "columns": [],
                "document_evidence": evidence,
                "sampled_at": datetime.now().isoformat(),
                "display": {
                    "title": f"文档抽样: {ds.name}",
                    "summary": f"文档型数据源，已提取 {chunk_count} 个分块依据",
                    "highlights": [f"{chunk_count} 个分块", "文档型数据源"],
                    "metrics": {"chunk_count": chunk_count},
                    "action_links": [],
                },
            }
            from services.ontology_modeling_source_evidence import (
                apply_modeling_scope_projection_if_needed,
            )
            return await apply_modeling_scope_projection_if_needed(
                db,
                payload=payload,
                result=document_payload,
                datasource_id=int(datasource_id),
            ), "document_evidence", True

        table_alias_index: Dict[str, str] = {}
        normalize_alias = lambda value: str(value or "").strip().lower()
        schema_result = await db.execute(
            select(TableSchema)
            .where(TableSchema.data_source_id == int(datasource_id))
            .order_by(TableSchema.id.asc())
        )
        schema_rows = list(schema_result.scalars().all())
        available_table_names = [
            str(row.table_name or row.table_ref or "").strip()
            for row in schema_rows
            if str(row.table_name or row.table_ref or "").strip()
        ]
        # 表 → 合法列名：多表抽样把 field_names 作为列投影下推时必须先按 schema 收敛，
        # 否则请求里未匹配的字段名会撞上「投影列不在表 schema 中」的校验。
        schema_columns_by_table: Dict[str, set] = {}
        for row in schema_rows:
            names = {
                str(col.get("name") or "").strip()
                for col in (getattr(row, "columns", None) or [])
                if isinstance(col, dict) and str(col.get("name") or "").strip()
            }
            for key in (getattr(row, "table_name", None), getattr(row, "table_ref", None)):
                normalized_key = str(key or "").strip().lower()
                if normalized_key:
                    schema_columns_by_table[normalized_key] = names
        if not table_names:
            table_names = available_table_names[:max_tables]
        if not table_names:
            return {
                "samples": [],
                "error": "当前数据源没有可抽样的已知表结构。请先读取或刷新 Schema。",
                "datasource_id": datasource_id,
                "datasource_name": ds.name,
            }, "missing_tables", False
        if len(table_names) > 0:
            try:
                from services.tools.adapters.data_access import _build_table_alias_index, _normalize_table_alias
                table_alias_index = await _build_table_alias_index(db, int(datasource_id))
                normalize_alias = _normalize_table_alias
            except Exception:
                table_alias_index = {}

        samples_by_table: Dict[str, Any] = {}
        columns_by_table: Dict[str, Any] = {}
        sampling_by_table: Dict[str, Any] = {}
        unmatched_field_names_by_table: Dict[str, List[str]] = {}
        total_sampled = 0
        from services.source_data_reader import SourceDataReader
        from services.source_sample_coverage import api_sample_coverage

        reader = SourceDataReader(db)
        for current_table in table_names:
            connector_table = _resolve_sample_table_reference(
                current_table,
                alias_index=table_alias_index,
                available_table_names=available_table_names,
            )
            if connector_table is None:
                return {
                    "samples": [],
                    "error": f"未找到数据源 {datasource_id} 中的表 {current_table}。",
                    "code": "table_reference_not_found",
                    "datasource_id": datasource_id,
                    "requested_table_name": current_table,
                    "available_table_names": available_table_names,
                }, "table_reference_not_found", False
            allowed_field_names = (
                schema_columns_by_table.get(str(connector_table or "").strip().lower())
                or schema_columns_by_table.get(str(current_table or "").strip().lower())
                or set()
            )
            projected_field_names = [
                name for name in requested_field_names if name in allowed_field_names
            ]
            read_result = await reader.read_table_sample(
                project_id=int(project_id),
                datasource_id=int(datasource_id),
                table_name=connector_table,
                limit=sample_size,
                offset=sample_offset,
                purpose="tool_sample_records",
                strategy=method,
                stratify_fields=stratify_fields or None,
                sampling_seed=random_seed,
                columns=projected_field_names or None,
            )
            table_samples = read_result.rows[:sample_size]
            table_columns = list(read_result.columns or [])
            if requested_field_names:
                available_names = list(
                    dict.fromkeys(
                        [*table_columns, *(key for row in table_samples for key in row.keys())]
                    )
                )
                available_index = {
                    str(name).strip().lower(): str(name)
                    for name in available_names
                    if str(name).strip()
                }
                matched_fields = [
                    available_index[name.lower()]
                    for name in requested_field_names
                    if name.lower() in available_index
                ]
                unmatched_field_names_by_table[current_table] = [
                    name for name in requested_field_names if name.lower() not in available_index
                ]
                table_samples = [
                    {field: row.get(field) for field in matched_fields}
                    for row in table_samples
                ]
                table_columns = matched_fields
            samples_by_table[current_table] = table_samples
            columns_by_table[current_table] = table_columns
            meta = read_result.sampling_meta or {}
            coverage = api_sample_coverage(
                getattr(read_result, "pagination", None), returned_count=len(table_samples), offset=sample_offset,
            )
            sampling_by_table[current_table] = {
                **({"read_coverage": coverage} if coverage else {}),
                **({"query_timed_out": True} if meta.get("query_timed_out") else {}),
                "requested_strategy": meta.get("requested_strategy") or method,
                "effective_strategy": meta.get("effective_strategy") or read_result.strategy,
                "candidate_row_count": meta.get("candidate_row_count", read_result.total_count),
                "selection_reason": meta.get("selection_reason") or "按受控样本读取当前表数据。",
                "sample_scope": meta.get("source") or read_result.storage_mode,
                "storage_mode": read_result.storage_mode,
                "sampled": read_result.sampled,
                "total_count": read_result.total_count,
                "returned_count": read_result.returned_count,
                "offset": sample_offset,
                "requested_field_names": requested_field_names,
                "returned_field_names": table_columns,
            }
            total_sampled += len(table_samples)

        row_count = total_sampled
        col_count = sum(len(cols or []) for cols in columns_by_table.values())
        primary_table = table_names[0]
        from services.tools.adapters.data_access import _build_table_scope_metadata, _table_scope_summary

        scope_metadata = _build_table_scope_metadata(
            datasource_type=ds.type,
            available_table_names=available_table_names or table_names,
            fetched_table_names=list(samples_by_table.keys()),
            requested_table_names=requested_table_names,
            max_tables=max_tables,
            scope_key="sample_scope",
        )
        summary = _table_scope_summary("已抽样", scope_metadata, f"{row_count} 行、{col_count} 列")
        sample_payload = {
            "samples": samples_by_table.get(primary_table, []),
            "samples_by_table": samples_by_table,
            "total_sampled": row_count,
            **scope_metadata,
            "sampled_table_count": len(samples_by_table),
            "requested_sample_size": requested_sample_size,
            "sample_size": sample_size,
            "requested_field_names": requested_field_names,
            "unmatched_field_names_by_table": unmatched_field_names_by_table,
            "sampling_strategy": method,
            "offset": sample_offset,
            "method": method,
            "sampling_by_table": sampling_by_table,
            "datasource_id": datasource_id,
            "table_name": primary_table,
            "table_names": table_names,
            "columns": columns_by_table.get(primary_table, []),
            "columns_by_table": columns_by_table,
            "sampled_at": datetime.now().isoformat(),
            "display": {
                "title": f"数据抽样: {len(table_names)} 张表" if len(table_names) > 1 else f"数据抽样: {primary_table}",
                "summary": summary,
                "highlights": [f"{len(table_names)}/{scope_metadata['available_table_count']} 张表", f"{row_count} 行", f"{col_count} 列"],
                "metrics": {
                    "table_count": len(table_names),
                    "available_table_count": scope_metadata["available_table_count"],
                    "sampled_table_count": len(samples_by_table),
                    "row_count": row_count,
                    "column_count": col_count,
                    "requested_sample_size": requested_sample_size,
                    "sample_size": sample_size,
                    "effective_strategy": sampling_by_table.get(primary_table, {}).get("effective_strategy") or method,
                    "is_complete": scope_metadata["is_complete"],
                },
                "action_links": [],
            },
        }
        from services.ontology_modeling_source_evidence import (
            apply_modeling_scope_projection_if_needed,
        )
        return await apply_modeling_scope_projection_if_needed(
            db,
            payload=payload,
            result=sample_payload,
            datasource_id=int(datasource_id),
        ), "completed", True

    except Exception as exc:
        logger.exception(f"sample_records failed for {datasource_id}.{table_names}: {exc}")
        return {"samples": [], "error": str(exc)}, "error", False


def _resolve_sample_table_reference(
    requested_table: Any,
    *,
    alias_index: Dict[str, str],
    available_table_names: List[str],
) -> str | None:
    """Resolve a user/sheet alias to a datasource-local technical table name."""

    requested = str(requested_table or "").strip()
    if not requested:
        return None
    normalized = requested.casefold()
    canonical = alias_index.get(normalized)
    if canonical:
        return canonical
    for table_name in available_table_names:
        if str(table_name or "").strip().casefold() == normalized:
            return str(table_name).strip()
    return None


async def _knowledge_job_source_schemas(
    db: AsyncSession,
    *,
    project_id: int,
    job: Any,
) -> Dict[str, Dict[str, Any]]:
    if job is None:
        return {}
    from app.models.knowledge_v2 import KnowledgeSource

    options = dict(job.options_json or {}) if isinstance(job.options_json, dict) else {}
    source_ids = _normalize_source_ids(
        [
            *_normalize_source_ids(options.get("knowledge_source_ids")),
            *([_safe_int(job.source_id)] if _safe_int(job.source_id) else []),
        ]
    )
    file_ids = _unique_non_empty_strings(_collect_file_ids(options))
    source_filters = []
    if source_ids:
        source_filters.append(KnowledgeSource.id.in_(source_ids))
    if file_ids:
        source_filters.append(
            KnowledgeSource.metadata_json["file_id"].as_string().in_(file_ids)
        )
    source_rows = []
    if source_filters:
        source_rows = (
            await db.execute(
                select(KnowledgeSource)
                .where(
                    KnowledgeSource.project_id == int(project_id),
                    or_(*source_filters),
                )
                .order_by(KnowledgeSource.id.asc())
            )
        ).scalars().all()

    datasource_ids = _normalize_source_ids(
        [
            options.get("datasource_id"),
            *_normalize_source_ids(options.get("datasource_ids")),
            *[
                item.get("datasource_id")
                for item in (options.get("selected_datasources") or [])
                if isinstance(item, dict)
            ],
            *[
                source.datasource_id
                for source in source_rows
                if source.datasource_id is not None
            ],
        ]
    )
    cache_key = json.dumps(
        {
            "source_ids": sorted(source_ids),
            "datasource_ids": sorted(datasource_ids),
        },
        sort_keys=True,
    )
    cached_schema = options.get("knowledge_schema_cache")
    if (
        isinstance(cached_schema, dict)
        and cached_schema.get("cache_key") == cache_key
        and isinstance(cached_schema.get("schemas"), dict)
    ):
        return dict(cached_schema["schemas"])
    source_ids_by_datasource: Dict[int, List[int]] = {}
    for source in source_rows:
        datasource_id = _safe_int(source.datasource_id)
        if datasource_id is None:
            continue
        source_ids_by_datasource.setdefault(datasource_id, []).append(int(source.id))
    schemas: Dict[str, Dict[str, Any]] = {}

    def add_table(
        *,
        table_name: Any,
        columns: Any,
        source_id: Optional[int] = None,
        source_ids: Any = None,
        datasource_id: Optional[int] = None,
        source_name: str = "",
    ) -> None:
        display_name = str(table_name or "").strip()
        if not display_name or not isinstance(columns, list):
            return
        normalized_columns: Dict[str, str] = {}
        for raw_column in columns:
            column = _knowledge_schema_column_payload(raw_column)
            if column is None:
                continue
            name = str(column["name"]).strip()
            if name:
                normalized_columns.setdefault(name.casefold(), name)
        if not normalized_columns:
            return
        table_key = display_name.casefold()
        schema = schemas.setdefault(
            table_key,
            {
                "table_name": display_name,
                "columns": {},
                "source_ids": [],
                "datasource_ids": [],
                "source_names": [],
            },
        )
        schema["columns"].update(normalized_columns)
        if source_id is not None and int(source_id) not in schema["source_ids"]:
            schema["source_ids"].append(int(source_id))
        for scoped_source_id in _normalize_source_ids(source_ids):
            if scoped_source_id not in schema["source_ids"]:
                schema["source_ids"].append(scoped_source_id)
        if datasource_id is not None and int(datasource_id) not in schema["datasource_ids"]:
            schema["datasource_ids"].append(int(datasource_id))
        if source_name and source_name not in schema["source_names"]:
            schema["source_names"].append(source_name)

    for source in source_rows:
        metadata = dict(source.metadata_json or {}) if isinstance(source.metadata_json, dict) else {}
        for table in metadata.get("tables") or []:
            if not isinstance(table, dict):
                continue
            add_table(
                table_name=table.get("table_name") or table.get("sheet_name"),
                columns=table.get("columns"),
                source_id=int(source.id),
                datasource_id=_safe_int(source.datasource_id),
                source_name=str(source.source_name or ""),
            )

    if datasource_ids:
        table_rows = (
            await db.execute(
                select(TableSchema)
                .join(DataSource, DataSource.id == TableSchema.data_source_id)
                .where(
                    DataSource.project_id == int(project_id),
                    TableSchema.data_source_id.in_(datasource_ids),
                )
                .order_by(TableSchema.data_source_id.asc(), TableSchema.id.asc())
            )
        ).scalars().all()
        for table in table_rows:
            add_table(
                table_name=table.table_name,
                columns=table.columns,
                source_ids=source_ids_by_datasource.get(int(table.data_source_id), []),
                datasource_id=int(table.data_source_id),
            )
    if job is not None:
        options["knowledge_schema_cache"] = {
            "cache_key": cache_key,
            "schemas": schemas,
        }
        job.options_json = options
    return schemas


def _knowledge_schema_reconciliation_issues(
    *,
    schemas: Dict[str, Dict[str, Any]],
    object_profiles: List[Dict[str, Any]],
    attributes_by_object: Dict[int, List[Any]],
) -> List[Dict[str, Any]]:
    if not schemas:
        return []
    issues: List[Dict[str, Any]] = []
    invalid_attributes: List[Dict[str, Any]] = []

    for profile in object_profiles:
        obj = profile["object"]
        object_id = int(obj.id)
        object_name = str(obj.display_name or obj.canonical_name or "")
        object_tables = {
            table_key
            for table_key in profile["source_tables"]
            if table_key in schemas
        }
        invalid_fields: List[str] = []

        for attribute in attributes_by_object.get(object_id, []):
            source_bindings = _knowledge_attribute_source_bindings(
                attribute.source_field_hint
            )
            if source_bindings:
                for binding in source_bindings:
                    candidate_tables = _knowledge_binding_schema_keys(binding, schemas)
                    if not candidate_tables:
                        continue
                    normalized = str(binding.get("field") or "").strip()
                    if not normalized:
                        continue
                    field_key = normalized.rsplit(".", 1)[-1].casefold()
                    valid_tables = {
                        table_key
                        for table_key in candidate_tables
                        if field_key in schemas[table_key]["columns"]
                    }
                    if not valid_tables:
                        invalid_fields.append(normalized)
                continue

            source_fields = _knowledge_attribute_source_fields(attribute.source_field_hint)
            if not source_fields:
                continue

            for raw_field in source_fields:
                normalized = str(raw_field or "").strip()
                if not normalized:
                    continue
                field_key = normalized.rsplit(".", 1)[-1].casefold()
                explicit_table = (
                    normalized.rsplit(".", 1)[0].casefold()
                    if "." in normalized
                    else ""
                )
                candidate_tables = set(object_tables)
                if explicit_table:
                    candidate_tables = {
                        table_key
                        for table_key in schemas
                        if _knowledge_schema_table_matches(explicit_table, table_key)
                    }
                valid_tables = {
                    table_key
                    for table_key in candidate_tables
                    if field_key in schemas[table_key]["columns"]
                }
                if not valid_tables and not explicit_table:
                    valid_tables = {
                        table_key
                        for table_key, schema in schemas.items()
                        if field_key in schema["columns"]
                    }
                if candidate_tables and not valid_tables:
                    invalid_fields.append(normalized)

        if invalid_fields:
            invalid_attributes.append(
                {
                    "object_id": object_id,
                    "object_name": object_name,
                    "fields": _unique_strings(invalid_fields),
                }
            )
    if invalid_attributes:
        issues.append(
            {
                "code": "invalid_source_schema_fields",
                "message": "知识对象属性引用了结构化来源中不存在的字段。",
                "objects": invalid_attributes[:50],
                "required_operation": "save_knowledge_candidates",
            }
        )
    return issues


async def _knowledge_completion_integrity_issues(
    db: AsyncSession,
    *,
    project_id: int,
    KnowledgeObject: Any,
    KnowledgeObjectAttribute: Any,
    job: Any = None,
) -> List[Dict[str, Any]]:
    objects = list(
        (
            await db.execute(
                select(KnowledgeObject)
                .where(
                    KnowledgeObject.project_id == int(project_id),
                )
                .order_by(KnowledgeObject.id.asc())
            )
        ).scalars().all()
    )
    object_ids = [int(item.id) for item in objects]
    attributes = []
    if object_ids:
        attributes = list(
            (
                await db.execute(
                    select(KnowledgeObjectAttribute)
                    .where(KnowledgeObjectAttribute.object_id.in_(object_ids))
                    .order_by(KnowledgeObjectAttribute.id.asc())
                )
            ).scalars().all()
        )
    attributes_by_object: Dict[int, List[Any]] = {}
    for attribute in attributes:
        attributes_by_object.setdefault(int(attribute.object_id), []).append(attribute)

    issues: List[Dict[str, Any]] = []
    for obj in objects:
        duplicate_groups = _knowledge_duplicate_attribute_groups(
            attributes_by_object.get(int(obj.id), [])
        )
        if duplicate_groups:
            issues.append(
                {
                    "code": "duplicate_object_attributes",
                    "message": f"对象「{obj.display_name or obj.canonical_name}」存在重复属性。",
                    "object_id": int(obj.id),
                    "object_name": str(obj.display_name or obj.canonical_name or ""),
                    "duplicate_groups": duplicate_groups[:20],
                    "required_operation": "save_knowledge_candidates",
                }
            )

    object_profiles = [
        {
            "object": obj,
            "source_tables": _knowledge_object_source_tables(
                obj,
                attributes_by_object.get(int(obj.id), []),
            ),
        }
        for obj in objects
    ]
    source_schemas = await _knowledge_job_source_schemas(
        db,
        project_id=int(project_id),
        job=job,
    )
    issues.extend(
        _knowledge_schema_reconciliation_issues(
            schemas=source_schemas,
            object_profiles=object_profiles,
            attributes_by_object=attributes_by_object,
        )
    )
    return issues


def _knowledge_duplicate_attribute_groups(attributes: List[Any]) -> List[Dict[str, Any]]:
    key_to_attribute: Dict[str, Any] = {}
    groups: Dict[int, Dict[str, Any]] = {}
    for attribute in attributes:
        keys = _knowledge_attribute_lookup_keys(
            name=str(attribute.name or ""),
            display_name=str(attribute.display_name or ""),
            source_field_hint=attribute.source_field_hint,
        )
        matches = {
            int(key_to_attribute[key].id): key_to_attribute[key]
            for key in keys
            if key in key_to_attribute and int(key_to_attribute[key].id) != int(attribute.id)
        }
        if matches:
            canonical = matches[min(matches)]
            group = groups.setdefault(
                int(canonical.id),
                {
                    "attribute_ids": [int(canonical.id)],
                    "attribute_names": [str(canonical.display_name or canonical.name or "")],
                    "match_keys": [],
                },
            )
            group["attribute_ids"].append(int(attribute.id))
            group["attribute_names"].append(str(attribute.display_name or attribute.name or ""))
            group["match_keys"].extend(
                key for key in keys if key in key_to_attribute
            )
            group["attribute_ids"] = sorted(set(group["attribute_ids"]))
            group["attribute_names"] = _unique_strings(group["attribute_names"])
            group["match_keys"] = _unique_strings(group["match_keys"])
        for key in keys:
            key_to_attribute.setdefault(key, attribute)
    return list(groups.values())


def _knowledge_object_source_tables(obj: Any, attributes: List[Any]) -> set[str]:
    source_summary = obj.source_summary if isinstance(obj.source_summary, dict) else {}
    values: List[Any] = [
        source_summary.get("source_table"),
        *_list(source_summary.get("source_tables")),
    ]
    for evidence in _evidence_value_list(source_summary.get("evidence_refs")):
        if not isinstance(evidence, dict):
            continue
        locator = evidence.get("locator") if isinstance(evidence.get("locator"), dict) else {}
        values.append(locator.get("table_name"))
    for attribute in attributes:
        for source_field in _knowledge_attribute_source_fields(attribute.source_field_hint):
            if "." in source_field:
                values.append(source_field.rsplit(".", 1)[0])
    return {
        str(value or "").strip().casefold()
        for value in values
        if str(value or "").strip()
    }


def _knowledge_no_change_attempt_issue(
    attempts: Any,
) -> Optional[Dict[str, Any]]:
    """Prevent no-change completion after a candidate write was attempted."""

    if not isinstance(attempts, list):
        return None
    for attempt in attempts:
        if not isinstance(attempt, dict):
            continue
        if str(attempt.get("tool_key") or "").strip() != "save_knowledge_candidates":
            continue
        if attempt.get("success") is False:
            return {
                "code": "candidate_save_failed_before_no_change",
                "message": "本轮知识候选保存未成功，不能用 no_change 关闭提取任务。",
                "error_code": str(attempt.get("error_code") or "tool_failed"),
            }
        for field in (
            "submitted_counts",
            "persisted_counts",
            "created_counts",
            "updated_counts",
        ):
            counts = attempt.get(field)
            if isinstance(counts, dict) and any(
                (_safe_int(value) or 0) > 0
                for value in counts.values()
            ):
                return {
                    "code": "candidate_save_requires_completed_mode",
                    "message": "本轮已保存知识候选，必须使用 completed 关闭提取任务。",
                }
    return None


def _knowledge_completion_closure(corpus_context: Dict[str, Any]) -> Dict[str, Any]:
    """把完成时的语料上下文折算成收尾交代清单（纯函数，不查库、不设门禁）。

    2026-11-01：完成工具此前只回显 `coverage_gap` 数字，模型仍可能用一句"已抽取完成"
    把差集带过。这里统一折算成"还差哪几项 + 收尾前必做什么（含抽检）"，与
    `inspect_document_extraction_coverage` 的 `closure` 同一口径、同一实现。
    """
    from services.knowledge_document_coverage import build_closure_hint

    context = corpus_context if isinstance(corpus_context, dict) else {}
    corpus = context.get("corpus") if isinstance(context.get("corpus"), dict) else {}
    ledger = context.get("mining_ledger") if isinstance(context.get("mining_ledger"), dict) else {}
    return build_closure_hint(
        corpus.get("documents") or [],
        coverage_gap=context.get("coverage_gap"),
        ledger_exists=bool(ledger.get("exists")),
        scope="本轮语料",
    )


def _knowledge_closure_summary_nudge(summary: str, closure: Dict[str, Any]) -> str:
    """收尾提示语：差集没解释时，在完成回执里追加一句"要逐项交代"。

    只改文案、不阻断完成（遵守"不复活事后完成门禁"）：完成本身已经成功，
    但回复里不能再用一句"已抽取完成"盖过差集。
    """
    if not isinstance(closure, dict) or closure.get("ready_for_finalize"):
        return summary
    pending = int(closure.get("open_item_total") or 0)
    return (
        f"{summary} 收尾提示：本轮还有 {pending} 项差集"
        "没有解释；回复里请按 `closure.required_before_finalize` 逐项交代"
        "（差集结论 + 抽检已保存候选 + 账本回写），不要用一句「已抽取完成」收尾。"
    )


async def _complete_knowledge_extraction(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    import uuid
    _t0 = time.perf_counter()
    def _mark(_label: str) -> None:
        logger.info("kex_timing stage=%s elapsed_ms=%d", _label, int((time.perf_counter() - _t0) * 1000))

    from app.models.knowledge_v2 import (
        KnowledgeEvidence,
        KnowledgeExtractionJob,
        KnowledgeFlow,
        KnowledgeObject,
        KnowledgeObjectAttribute,
        KnowledgeRelation,
        KnowledgeRule,
        KnowledgeTerm,
    )

    operation = str(payload.get("op") or "").strip().lower()
    no_change = operation == "complete_no_change"
    completion_kind = "no_change" if no_change else "completed"
    project_id = _knowledge_project_id(payload, conversation)
    reason = str(payload.get("reason") or "").strip()
    if not project_id:
        return {"success": False, "error": "缺少 project_id"}, "failed", False
    if no_change and not reason:
        return {
            "success": False,
            "error": {
                "code": "missing_no_change_reason",
                "message": "没有新增知识时必须说明已比较的依据和无新增原因。",
            },
            "summary": "知识提取任务未完成：缺少无新增原因。",
        }, "failed", False
    if no_change:
        attempt_issue = _knowledge_no_change_attempt_issue(
            payload.get("_tool_attempts")
        )
        if attempt_issue:
            return {
                "success": False,
                "op": operation,
                "completion_kind": "blocked",
                "error": attempt_issue,
                "required_actions": [
                    {
                        "op": "save_knowledge_candidates",
                        "reason": "先修正并重新保存本轮知识候选，再使用 completed 完成提取。",
                    }
                ],
                "summary": "知识提取尚未完成：本轮候选保存未形成可完成的持久化结果。",
            }, "blocked", False

    job, job_error = await _resolve_existing_knowledge_extraction_job(
        db,
        project_id=int(project_id),
        payload=payload,
        conversation=conversation,
        session_id=session_id,
    )
    if job_error:
        return {
            "success": False,
            "op": operation,
            "error": {
                "code": "invalid_knowledge_job",
                "message": job_error,
            },
            "summary": f"知识提取任务未完成：{job_error}。",
        }, "failed", False
    job_id = int(job.id) if job is not None else None
    previous_job_status = (
        str(job.status or "").strip().lower() if job is not None else ""
    )
    if not no_change and job is None:
        return {
            "success": False,
            "op": operation,
            "error": {
                "code": "missing_knowledge_job_id",
                "message": "完成已写入知识的提取任务时必须提供 job_id。",
            },
            "summary": "知识提取任务未完成：缺少 job_id。",
        }, "failed", False
    integrity_issues = await _knowledge_completion_integrity_issues(
        db,
        project_id=int(project_id),
        KnowledgeObject=KnowledgeObject,
        KnowledgeObjectAttribute=KnowledgeObjectAttribute,
        job=job,
    )
    if integrity_issues:
        required_operations = {
            "duplicate_object_attributes": "save_knowledge_candidates",
            "invalid_source_schema_fields": "save_knowledge_candidates",
        }
        required_actions = []
        for issue in integrity_issues:
            required_operation = str(issue.get("required_operation") or "").strip()
            if not required_operation:
                required_operation = required_operations.get(
                    str(issue.get("code") or "")
                )
            if not required_operation or any(
                item["op"] == required_operation for item in required_actions
            ):
                continue
            required_actions.append(
                {
                    "op": required_operation,
                    "reason": (
                        "重新提交对应候选以修正属性、来源字段绑定或字段处置。"
                        if required_operation == "save_knowledge_candidates"
                        else "修正完成检查返回的知识一致性问题。"
                    ),
                }
            )
        return {
            "success": False,
            "op": operation,
            "completion_kind": "blocked",
            "error": {
                "code": "knowledge_integrity_requires_reconciliation",
                "message": "知识候选仍有确定性一致性问题，不能完成提取任务。",
            },
            "validation_issues": integrity_issues,
            "required_actions": required_actions,
            "summary": "知识提取尚未完成：请按真实来源修正重复属性或无效字段引用。",
        }, "validation_failed", False

    _mark("validate")
    batch_prefix = "knowledge_no_change" if no_change else "knowledge_complete"
    batch_id = str(payload.get("batch_id") or f"{batch_prefix}_{uuid.uuid4().hex[:12]}")
    now = datetime.now()
    if job is None:
        job = KnowledgeExtractionJob(
            project_id=int(project_id),
            job_type=str(payload.get("job_type") or "agent_extraction")[:32],
            status="completed",
            progress=100,
            current_step="知识提取已完成，本轮无新增知识",
            review_required=False,
            created_by=_safe_int(getattr(conversation, "owner_user_id", None)),
            started_at=now,
        )
        db.add(job)
        await db.flush()

    empty_counts: Dict[str, int] = {
        "objects": 0,
        "attributes": 0,
        "terms": 0,
        "rules": 0,
        "relations": 0,
        "flows": 0,
        "evidences": 0,
        "removed_objects": 0,
        "removed_attributes": 0,
        "removed_terms": 0,
        "removed_rules": 0,
        "removed_relations": 0,
        "removed_flows": 0,
        "removed_evidences": 0,
    }
    if no_change:
        for key in tuple(key for key in empty_counts if key.startswith("removed_")):
            empty_counts.pop(key)
    persisted_counts = dict(empty_counts)
    linked_counts = dict(empty_counts)
    if not no_change:
        existing_counts = (
            dict(job.result_counts_json)
            if isinstance(job.result_counts_json, dict)
            else {}
        )
        linked_counts = await _knowledge_job_asset_counts(
            db,
            project_id=int(project_id),
            job_id=int(job.id),
            KnowledgeObject=KnowledgeObject,
            KnowledgeObjectAttribute=KnowledgeObjectAttribute,
            KnowledgeTerm=KnowledgeTerm,
            KnowledgeRule=KnowledgeRule,
            KnowledgeRelation=KnowledgeRelation,
            KnowledgeFlow=KnowledgeFlow,
            KnowledgeEvidence=KnowledgeEvidence,
        )
        persisted_counts = {
            key: max(
                int(existing_counts.get(key) or 0),
                int(linked_counts.get(key) or 0),
            )
            for key in empty_counts
        }
    current_counts = await _project_knowledge_counts(
        db,
        int(project_id),
        KnowledgeObject=KnowledgeObject,
        KnowledgeTerm=KnowledgeTerm,
        KnowledgeRule=KnowledgeRule,
        KnowledgeRelation=KnowledgeRelation,
        KnowledgeFlow=KnowledgeFlow,
    )
    business_keys = ("objects", "relations", "terms", "rules", "flows")
    created_counts = {
        key: int(linked_counts.get(key) or 0)
        for key in business_keys
    }
    updated_counts = {
        key: max(
            0,
            int(persisted_counts.get(key) or 0) - int(created_counts.get(key) or 0),
        )
        for key in business_keys
    }
    before_counts = {
        key: max(
            0,
            int(current_counts.get(key) or 0) - int(created_counts.get(key) or 0),
        )
        for key in business_keys
    }
    persistence_summary = _build_persistence_summary(
        before_counts=current_counts if no_change else before_counts,
        submitted_counts=persisted_counts,
        created_counts=created_counts,
        updated_counts=updated_counts,
        after_counts=current_counts,
    )
    options = dict(job.options_json or {})
    options.update({
        "completion_kind": completion_kind,
        "batch_id": batch_id,
        "conversation_id": _knowledge_conversation_id(conversation, session_id)
        or options.get("conversation_id"),
    })
    terminal_execution_id = str(payload.get("execution_id") or "").strip()
    if terminal_execution_id:
        options["terminal_execution_id"] = terminal_execution_id
    else:
        options.pop("terminal_execution_id", None)
    if no_change:
        options["no_change_reason"] = reason
    elif reason:
        options["completion_reason"] = reason
    logs = list(job.logs or [])
    logs.append({
        "at": now.isoformat(),
        "event": "completed_no_change" if no_change else "completed",
        "reason": reason,
        "batch_id": batch_id,
        "execution_id": terminal_execution_id or None,
        "previous_status": previous_job_status or None,
    })
    job.status = "completed"
    job.progress = 100
    job.current_step = "知识提取已完成，本轮无新增知识" if no_change else "知识提取已完成"
    job.options_json = options
    job.result_counts_json = persisted_counts
    job.logs = logs
    job.error_message = None
    job.started_at = job.started_at or now
    job.completed_at = now
    job.updated_at = now
    await db.flush()

    _mark("persist")
    try:
        indexed, index_tool_status, index_success = await _refresh_project_knowledge_index(
            db,
            payload={**payload, "project_id": int(project_id), "job_id": int(job.id)},
            conversation=conversation,
            session_id=session_id,
        )
    except Exception as exc:
        logger.exception("Knowledge source indexing failed after extraction completion")
        indexed = {
            "success": False,
            "indexed_count": 0,
            "errors": [str(exc)],
            "summary": "原始资料已保留，语义索引刷新失败。",
        }
        index_tool_status = "failed"
        index_success = False
    _mark("index")
    indexed_count = int(indexed.get("indexed_count") or indexed.get("indexed") or 0)
    deferred_chunks = int(indexed.get("deferred_document_chunks") or 0)
    backfill_queued = bool(indexed.get("index_backfill_queued"))
    index_status = str(indexed.get("index_status") or ("completed" if index_success else "partial_failed"))
    index_warning = None
    if not index_success or deferred_chunks:
        warning_summary = indexed.get("summary") or indexed.get("message") or "原始资料已保留，语义索引刷新失败。"
        index_warning = {
            "status": index_tool_status,
            "errors": indexed.get("errors") or [],
            "deferred_document_chunks": deferred_chunks,
            "backfill_queued": backfill_queued,
            "summary": warning_summary,
        }
    if no_change:
        summary = f"知识提取已完成：{reason}"
    else:
        persisted_total = sum(int(persisted_counts.get(key) or 0) for key in business_keys)
        current_total = sum(int(current_counts.get(key) or 0) for key in business_keys)
        summary = f"知识提取已完成：本轮累计保存 {persisted_total} 项，当前项目共 {current_total} 项。"
        if reason:
            summary = f"{summary} {reason}"
    if index_success:
        summary = f"{summary}；原始资料索引刷新 {indexed_count} 条。"
        if deferred_chunks:
            follow_up = "已排队后台补齐" if backfill_queued else "等待后续增量索引"
            summary = f"{summary} 其中 {deferred_chunks} 个原文分片{follow_up}。"
    # 覆盖缺口**只暴露不设门禁**（遵守"不复活事后完成门禁"）：把事实摆在结果里，
    # 让模型在收尾回复里逐条交代——上一轮就是靠一句"那是另一个层面"把 12 个未引用分片解释掉的
    coverage_echo: Dict[str, Any] = {}
    try:
        corpus_context = await _knowledge_corpus_and_existing_context(
            db,
            project_id=int(project_id),
            knowledge_source_ids=_normalize_source_ids(payload.get("knowledge_source_ids")),
        )
        closure = _knowledge_completion_closure(corpus_context)
        coverage_echo = {
            "coverage_gap": corpus_context["coverage_gap"],
            "corpus": corpus_context["corpus"],
            "mining_ledger": corpus_context["mining_ledger"],
            "existing_knowledge": corpus_context["existing_knowledge"],
            # 收尾提示：差集 + 必做动作（含抽检）。只暴露不设门禁。
            "closure": closure,
        }
        gap = corpus_context["coverage_gap"]
        if int(gap.get("unexplained_chunk_total") or 0) > 0:
            summary = (
                f"{summary} 注意：本轮语料还有 {int(gap['unexplained_chunk_total'])} 个分片"
                "既没有被任何依据引用、也没有在账本里给出结论；请在回复里逐条交代"
                "（补依据 / 判为无业务信息并写明理由 / 确认为缺口并留痕），"
                "平台只给事实，不替你做结论。"
            )
        if not closure.get("ready_for_finalize"):
            summary = _knowledge_closure_summary_nudge(summary, closure)
        # 「有没有账本」与「缺口多大」是两件独立的事：账本不存在时即使这一轮把缺口
        # 都交代完了，下一轮/换个人续挖仍然没有载体。所以两条事实各自回显，不互斥。
        if not corpus_context["mining_ledger"]["exists"]:
            summary = f"{summary} 提示：本项目还没有深挖账本（第 0 遍要先建账本），跨会话续挖与维度收敛会缺载体。"
    except Exception as exc:  # 缺口回显是增强项，算不出来不能影响完成结果
        logger.warning("coverage echo after completion failed: %s", exc)
    _mark("corpus")
    return {
        "success": True,
        "op": operation,
        "completion_kind": completion_kind,
        "batch_id": batch_id,
        "job_id": int(job.id),
        "persisted_counts": persisted_counts,
        "created_counts": created_counts,
        "updated_counts": updated_counts,
        "rejected_counts": {"objects": 0, "terms": 0, "rules": 0, "relations": 0, "flows": 0},
        "persistence_summary": persistence_summary,
        "indexed_count": indexed_count,
        "index_status": index_status,
        "index_warning": index_warning,
        "index_result": indexed,
        "evidence_refs": [],
        "reason": reason,
        # 覆盖缺口与账本状态：外部只读事实，供模型收尾逐条解释（不是完成条件）
        **coverage_echo,
        "summary": summary,
        "display": {
            "title": "完成知识提取",
            "summary": summary,
            "highlights": ["本轮无新增知识"] if no_change else _knowledge_count_highlights(persisted_counts),
            "metrics": {
                "created_total": sum(created_counts.values()),
                "after_total": persistence_summary["total"]["after"],
                "indexed_count": indexed_count,
            },
            "action_links": [],
        },
    }, "completed", True


async def adapter_save_knowledge_candidates(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Persist one bounded candidate batch through the existing write service."""
    result, status, success = await _persist_knowledge_candidates(
        db,
        payload={**payload, "op": "persist_extraction"},
        conversation=conversation,
        session_id=session_id,
    )
    if isinstance(result, dict):
        result.setdefault("success", success)
        result["op"] = "save_knowledge_candidates"
        result.setdefault("completion_kind", "batch_persisted")
        rejected_evidence = int(result.get("rejected_evidence_total") or 0)
        if rejected_evidence:
            result["required_actions"] = [{
                "op": "save_knowledge_candidates",
                "reason": (
                    f"有 {rejected_evidence} 条依据未写入：补真实 chunk_index，"
                    "或把 snippet 换成该分片原文逐字片段（12–120 字）后重发这几条。"
                ),
            }]
    return result, status, success


async def adapter_finalize_knowledge_extraction(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Run deterministic completion checks and close the extraction job."""
    mode = str(payload.get("mode") or "").strip().lower()
    if mode not in {"completed", "no_change"}:
        return {
            "success": False,
            "error": {
                "code": "invalid_finalization_mode",
                "message": "mode 必须是 completed 或 no_change。",
            },
            "summary": "知识提取任务未完成：缺少有效的完成模式。",
        }, "failed", False
    operation = "complete_no_change" if mode == "no_change" else "complete_extraction"
    result, status, success = await _complete_knowledge_extraction(
        db,
        payload={**payload, "op": operation},
        conversation=conversation,
        session_id=session_id,
    )
    if isinstance(result, dict):
        result.setdefault("success", success)
        result["finalization_mode"] = mode
    return result, status, success


async def adapter_search_artifacts(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Search artifact catalog for governed intermediate outputs.

    payload expectations:
        project_id  (int, optional — defaults to conversation project)
        bundle_type (str, optional)
        status      (str, optional)
        limit       (int, default 20)
        offset      (int, default 0)

    Returns:
        (result_payload, status_text, success_bool)
    """
    project_id = payload.get("project_id") or (getattr(conversation, "project_id", None) if conversation else None)
    if not project_id:
        return {"artifacts": [], "total": 0, "error": "Missing project_id"}, "missing_params", False

    bundle_type = payload.get("bundle_type")
    status = payload.get("status", "completed")
    limit = int(payload.get("limit", 20))
    offset = int(payload.get("offset", 0))

    try:
        stmt = select(ArtifactBundle).where(ArtifactBundle.project_id == int(project_id))
        if bundle_type:
            stmt = stmt.where(ArtifactBundle.bundle_type == bundle_type)
        if status:
            stmt = stmt.where(ArtifactBundle.status == status)
        stmt = stmt.order_by(ArtifactBundle.created_at.desc()).offset(offset).limit(limit)

        result = await db.execute(stmt)
        bundles = result.scalars().all()

        artifacts = []
        for bundle in bundles:
            bundle_dict = {
                "bundle_id": bundle.bundle_id,
                "bundle_type": bundle.bundle_type,
                "status": bundle.status,
                "risk_level": bundle.risk_level,
                "datasource_id": bundle.data_source_id,
                "analysis_run_id": bundle.analysis_run_id,
                "manifest_uri": bundle.manifest_uri,
                "recommended_next_action": bundle.recommended_next_action,
                "summary": dict(bundle.summary or {}),
                "created_at": bundle.created_at.isoformat() if bundle.created_at else None,
            }
            artifacts.append(bundle_dict)

        return {
            "artifacts": artifacts,
            "total": len(artifacts),
            "limit": limit,
            "offset": offset,
            "project_id": project_id,
            "searched_at": datetime.now().isoformat(),
        }, "completed", True

    except Exception as exc:
        logger.exception(f"search_artifacts failed: {exc}")
        return {"artifacts": [], "total": 0, "error": str(exc)}, "error", False




async def adapter_run_distribution_analysis(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """Compute governed distribution and profiling statistics.

    payload expectations:
        datasource_id (int)
        table_name    (str)
        columns       (list[str], optional — which columns to profile)
        bins          (int, default 10)

    Returns:
        (result_payload, status_text, success_bool)
    """
    datasource_id = payload.get("datasource_id")
    table_name = payload.get("table_name")
    if not datasource_id or not table_name:
        return {"profiles": [], "error": "缺少数据源 ID 或表名，无法分析字段分布。"}, "missing_params", False

    target_columns = payload.get("columns", [])
    bins = int(payload.get("bins", 10))

    try:
        from services.connector_manager import connector_manager
        from services.connectors.base import normalize_preview_result

        result = await db.execute(
            select(DataSource).where(DataSource.id == int(datasource_id))
        )
        ds = result.scalar_one_or_none()
        if ds is None:
            return {"profiles": [], "error": f"未找到数据源：{datasource_id}"}, "datasource_not_found", False

        connector = connector_manager.get_connector(ds.type, ds.config)
        raw_preview = await connector.preview_data(table_name=table_name, limit=1000)
        preview = normalize_preview_result(raw_preview, limit=1000)
        try:
            await connector.close()
        except Exception:
            pass

        columns = target_columns if target_columns else preview.columns
        profiles: List[Dict[str, Any]] = []

        for col in columns:
            values = [row.get(col) for row in preview.rows if row.get(col) is not None]
            numeric_values = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
            string_values = [str(v) for v in values]

            profile = {
                "column": col,
                "total_count": len(preview.rows),
                "non_null_count": len(values),
                "null_count": len(preview.rows) - len(values),
                "null_pct": round((len(preview.rows) - len(values)) / max(len(preview.rows), 1) * 100, 2),
                "unique_count": len(set(string_values)),
            }

            if numeric_values:
                profile.update({
                    "numeric": True,
                    "min": min(numeric_values),
                    "max": max(numeric_values),
                    "mean": round(sum(numeric_values) / len(numeric_values), 2),
                    "median": round(sorted(numeric_values)[len(numeric_values) // 2], 2),
                })
            else:
                profile["numeric"] = False

            # Simple frequency distribution for string columns
            if not numeric_values and string_values:
                from collections import Counter
                freq = Counter(string_values).most_common(min(bins, len(set(string_values))))
                profile["top_values"] = [{"value": v, "count": c} for v, c in freq[:bins]]

            profiles.append(profile)

        return {
            "profiles": profiles,
            "total_columns": len(profiles),
            "total_rows": len(preview.rows),
            "datasource_id": datasource_id,
            "table_name": table_name,
            "analyzed_at": datetime.now().isoformat(),
        }, "completed", True

    except Exception as exc:
        logger.exception(f"distribution_analysis failed: {exc}")
        return {"profiles": [], "error": str(exc)}, "error", False

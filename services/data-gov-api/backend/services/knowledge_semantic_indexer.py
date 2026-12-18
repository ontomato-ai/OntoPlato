"""Unified semantic indexer for extracted business knowledge.

This service turns persisted AI knowledge into project semantic memories for
vector retrieval. It deliberately fails explicitly when embeddings cannot be
generated, instead of fabricating semantic search data.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from services.knowledge_index_policy import (
    ChunkIndexDecision,
    decide_chunk_index,
    normalize_index_policy,
    resolve_source_index_policy,
    summarize_policy_decisions,
)
from services.memory.embedder import RemoteConfiguredEmbedder
from services.memory.persistent_store import (
    KNOWLEDGE_INDEX_SOURCE_TYPE,
    MemoryDimension,
    MemoryQuery,
    MemoryType,
    PersistentMemoryStore,
)

logger = get_logger(__name__)


@dataclass
class KnowledgeIndexDocument:
    knowledge_type: str
    source_id: str
    content: str
    context: Dict[str, Any]
    tags: List[str]
    confidence: float


class KnowledgeSemanticIndexService:
    """Index project knowledge into the semantic memory store."""

    def __init__(
        self,
        *,
        store: Optional[PersistentMemoryStore] = None,
        embedder: Optional[RemoteConfiguredEmbedder] = None,
        batch_size: int = 32,
    ) -> None:
        self.store = store or PersistentMemoryStore()
        self.embedder = embedder or RemoteConfiguredEmbedder()
        self.batch_size = batch_size

    async def index_project_knowledge(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        job_id: Optional[int] = None,
        max_document_chunks: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Index visible project knowledge and return an explicit status payload.

        ``max_document_chunks``：本次最多同步索引多少个原文分片。大文档超过上限时
        只索引前 N 片，并把 ``deferred_document_chunks`` 如实回报（由后续增量索引补齐），
        避免 finalize 重新变成长时间阻塞。``None`` 表示不限制（后台/离线重建用）。
        """
        from app.config import settings as _settings
        if not bool(getattr(_settings, "KNOWLEDGE_INDEX_ENABLED", True)):
            # 2026-10-28：知识索引与「长期记忆」解耦；记忆可关闭，知识索引必须能单独工作。
            return {
                "success": True,
                "indexed": 0,
                "counts": {},
                "skipped": "knowledge_index_disabled",
                "message": "知识语义索引已关闭（KNOWLEDGE_INDEX_ENABLED=false）。",
            }
        documents, chunk_total, chunk_loaded = await self._load_documents(
            db,
            int(project_id),
            job_id=job_id,
            max_document_chunks=max_document_chunks,
        )
        deferred_document_chunks = max(0, int(chunk_total) - int(chunk_loaded))
        # 按来源策略过滤：跳过的分片不嵌入、不写 chunk_embeddings，但仍保留原文，
        # 仍可走字面/trgm 检索；用 embedding_id 哨兵标记，避免后台补齐反复重试。
        chunk_documents = [doc for doc in documents if doc.knowledge_type == "document_chunk"]
        skipped_chunk_ids = [
            int(doc.context.get("knowledge_id"))
            for doc in chunk_documents
            if not doc.context.get("should_index", True) and doc.context.get("knowledge_id") is not None
        ]
        policy_summary = summarize_policy_decisions([
            ChunkIndexDecision(
                should_index=bool(doc.context.get("should_index", True)),
                score=float(doc.context.get("index_score") or 0.0),
                reason=str(doc.context.get("index_reason") or ""),
                policy=str(doc.context.get("index_policy") or ""),
            )
            for doc in chunk_documents
        ])
        if skipped_chunk_ids:
            await self._mark_document_chunks_skipped(db, skipped_chunk_ids)
        documents = [doc for doc in documents if doc.context.get("should_index", True)]
        if not documents:
            return {
                "success": True,
                "indexed": 0,
                "counts": {},
                "deferred_document_chunks": deferred_document_chunks,
                "skipped_document_chunks": len(skipped_chunk_ids),
                "index_policy_summary": policy_summary,
                "message": "当前索引策略下没有需要向量化的知识（原文仍保留并可字面检索）。",
            }

        texts = [doc.content for doc in documents]
        # 2026-10-28：同一内容（content_hash 相同）的分片复用已有向量，不再重复调嵌入。
        # 330kV 数据 exact duplicate 约 17%；换文档/重解析时命中率更高。
        reused_embeddings: Dict[str, List[float]] = {}
        try:
            reused_embeddings = await self._reuse_chunk_embeddings(
                db,
                project_id=int(project_id),
                documents=documents,
            )
        except Exception as exc:  # noqa: BLE001 - 复用是优化，失败就全量重嵌
            logger.warning("reuse chunk embeddings failed, embedding all: %s", exc)

        embeddings: List[List[float]] = [[] for _ in documents]
        missing_positions: List[int] = []
        missing_texts: List[str] = []
        for position, doc in enumerate(documents):
            content_hash = self._content_hash(doc.content) if doc.knowledge_type == "document_chunk" else ""
            if content_hash and content_hash in reused_embeddings:
                embeddings[position] = reused_embeddings[content_hash]
                continue
            missing_positions.append(position)
            missing_texts.append(doc.content)
        try:
            if missing_texts:
                from services.platform_model_runtime import (
                    is_platform_model_mode,
                    platform_domain_scope,
                    resolve_verified_domain_id,
                )

                domain_id = (
                    await resolve_verified_domain_id(db, project_id=int(project_id))
                    if is_platform_model_mode()
                    else None
                )
                with platform_domain_scope(domain_id):
                    embedded = await self.embedder.embed_batch(
                        missing_texts,
                        batch_size=self.batch_size,
                    )
                if len(embedded) != len(missing_texts):
                    raise RuntimeError(
                        f"嵌入数量不一致：texts={len(missing_texts)}, embeddings={len(embedded)}"
                    )
                for position, embedding in zip(missing_positions, embedded):
                    embeddings[position] = embedding
        except Exception as exc:
            logger.exception("Knowledge semantic embedding failed for project %s", project_id)
            return {
                "success": False,
                "indexed": 0,
                "counts": self._count_by_type(documents),
                "deferred_document_chunks": deferred_document_chunks,
                "error": "embedding_failed",
                "message": str(exc),
            }

        if len(embeddings) != len(documents):
            return {
                "success": False,
                "indexed": 0,
                "counts": self._count_by_type(documents),
                "deferred_document_chunks": deferred_document_chunks,
                "error": "embedding_count_mismatch",
                "message": f"嵌入数量不一致：documents={len(documents)}, embeddings={len(embeddings)}",
            }

        indexed = 0
        errors: List[str] = []
        pending: List[tuple[KnowledgeIndexDocument, List[float]]] = []
        for doc, embedding in zip(documents, embeddings):
            if not embedding:
                errors.append(f"{doc.knowledge_type}:{doc.source_id}: empty_embedding")
                continue
            pending.append((doc, embedding))

        chunk_pending = [
            (doc, embedding)
            for doc, embedding in pending
            if doc.knowledge_type == "document_chunk"
        ]
        structured_pending = [
            (doc, embedding)
            for doc, embedding in pending
            if doc.knowledge_type != "document_chunk"
        ]

        # 同一来源的多条结构化知识只需归档一次；逐条 archive 会让每条多一次 UPDATE+commit。
        archived_sources: set[str] = set()
        try:
            for doc, _embedding in structured_pending:
                if doc.source_id in archived_sources:
                    continue
                await self.store.archive_by_source(
                    project_id=int(project_id),
                    source_type=KNOWLEDGE_INDEX_SOURCE_TYPE,
                    source_id=doc.source_id,
                )
                archived_sources.add(doc.source_id)
        except Exception as exc:
            logger.warning("Failed to archive previous knowledge index: %s", exc)
            errors.append(f"archive_failed: {exc}")

        def _record(doc: KnowledgeIndexDocument, embedding: List[float]) -> Dict[str, Any]:
            return {
                "dimension": MemoryDimension.PROJECT,
                "memory_type": MemoryType.SEMANTIC,
                "content": doc.content,
                "project_id": int(project_id),
                "embedding": embedding,
                "tags": doc.tags,
                "source_type": KNOWLEDGE_INDEX_SOURCE_TYPE,
                "source_id": doc.source_id,
                "context": doc.context,
                "metadata": {"knowledge_type": doc.knowledge_type, "job_id": job_id},
                "confidence": doc.confidence,
            }

        # 原文分片优先写独立向量表（HNSW 可索引）；表不可用/开关关闭时回退 memories。
        from app.config import settings as _index_settings

        chunk_written = 0
        fallback_chunk_pending: List[tuple[KnowledgeIndexDocument, List[float]]] = []
        if chunk_pending and not bool(
            getattr(_index_settings, "KNOWLEDGE_CHUNK_EMBEDDINGS_ENABLED", True)
        ):
            fallback_chunk_pending = chunk_pending
        elif chunk_pending:
            try:
                chunk_written = await self._store_chunk_embeddings(
                    db,
                    project_id=int(project_id),
                    chunk_pending=chunk_pending,
                )
            except Exception as exc:
                logger.warning(
                    "chunk_embeddings write failed, fallback to memories: %s", exc
                )
                errors.append(f"chunk_embeddings_failed: {exc}")
                chunk_written = 0
                fallback_chunk_pending = chunk_pending

        records = [
            _record(doc, embedding)
            for doc, embedding in [*structured_pending, *fallback_chunk_pending]
        ]
        if records:
            try:
                memory_ids = await self.store.store_many(records, knowledge_index=True)
            except Exception as exc:
                logger.warning("Failed to bulk store indexed knowledge: %s", exc)
                memory_ids = []
                errors.append(f"store_failed: {exc}")
            indexed += len(memory_ids)
            if fallback_chunk_pending and memory_ids:
                chunk_pairs: List[tuple[int, str]] = []
                for (doc, _embedding), memory_id in zip(fallback_chunk_pending, memory_ids[-len(fallback_chunk_pending):]):
                    try:
                        chunk_id = int(str(doc.source_id).split(":", 1)[1])
                    except (TypeError, ValueError, IndexError):
                        continue
                    chunk_pairs.append((chunk_id, str(memory_id)))
                if chunk_pairs:
                    await self._mark_document_chunks_indexed(db, chunk_pairs)

        if chunk_written:
            indexed += chunk_written
            chunk_pairs = []
            for doc, _embedding in chunk_pending:
                try:
                    chunk_id = int(str(doc.source_id).split(":", 1)[1])
                except (TypeError, ValueError, IndexError):
                    continue
                chunk_pairs.append((chunk_id, f"chunk_embedding:{chunk_id}"))
            if chunk_pairs:
                await self._mark_document_chunks_indexed(db, chunk_pairs)

        message = "知识语义索引完成" if not errors else "部分知识语义索引失败"
        if deferred_document_chunks:
            message = (
                f"{message}；原文分片本次索引 {int(chunk_loaded)}/{int(chunk_total)} 片，"
                f"剩余 {deferred_document_chunks} 片标记 deferred，等待后续增量索引"
            )
        return {
            "success": not errors,
            "indexed": indexed,
            "counts": self._count_by_type(documents),
            "deferred_document_chunks": deferred_document_chunks,
            "document_chunk_total": int(chunk_total),
            "document_chunk_indexed": int(chunk_loaded),
            "skipped_document_chunks": len(skipped_chunk_ids),
            "index_policy_summary": policy_summary,
            "errors": errors,
            "message": message,
        }

    async def _mark_document_chunk_indexed(self, db: AsyncSession, source_id: str, memory_id: Any) -> None:
        if not memory_id:
            return
        try:
            chunk_id = int(str(source_id).split(":", 1)[1])
        except Exception:
            return
        try:
            from app.models import DocumentChunk

            result = await db.execute(select(DocumentChunk).where(DocumentChunk.id == chunk_id))
            chunk = result.scalars().first()
            if chunk is not None:
                chunk.embedding_id = str(memory_id)
                flush = getattr(db, "flush", None)
                if callable(flush):
                    await flush()
        except Exception as exc:
            logger.warning("Failed to mark document chunk %s indexed: %s", source_id, exc)

    async def _mark_document_chunks_indexed(
        self,
        db: AsyncSession,
        pairs: List[tuple[int, str]],
    ) -> None:
        """批量回写 `document_chunks.embedding_id`（一条 executemany，避免逐片 SELECT）。"""
        if not pairs:
            return
        try:
            from sqlalchemy import bindparam

            from app.models import DocumentChunk

            # 用 Core table update（ORM 的 update() + 参数列表会被识别成
            # “Bulk UPDATE by Primary Key”，要求参数键是 `id`，不适合按 chunk_id 批量）。
            table = DocumentChunk.__table__
            stmt = (
                table.update()
                .where(table.c.id == bindparam("chunk_id"))
                .values(embedding_id=bindparam("memory_id"))
            )
            await db.execute(
                stmt,
                [{"chunk_id": chunk_id, "memory_id": memory_id} for chunk_id, memory_id in pairs],
            )
        except Exception as exc:
            logger.warning("Failed to batch mark %s document chunks indexed: %s", len(pairs), exc)
            # 批量更新失败时逐条更新（不回退到逐条 SELECT，代价仍可控）
            try:
                from sqlalchemy import update

                from app.models import DocumentChunk

                for chunk_id, memory_id in pairs:
                    await db.execute(
                        update(DocumentChunk)
                        .where(DocumentChunk.id == int(chunk_id))
                        .values(embedding_id=str(memory_id))
                    )
            except Exception as fallback_exc:
                logger.warning("Failed to mark document chunks indexed: %s", fallback_exc)

    async def _mark_document_chunks_skipped(
        self,
        db: AsyncSession,
        chunk_ids: List[int],
    ) -> None:
        """把策略跳过的分片标记为 skipped（不写向量），避免后台补齐反复重试。"""
        if not chunk_ids:
            return
        from sqlalchemy import update

        from app.models import DocumentChunk

        unique_ids = sorted({int(value) for value in chunk_ids if value is not None})
        for start in range(0, len(unique_ids), 500):
            batch = unique_ids[start:start + 500]
            try:
                await db.execute(
                    update(DocumentChunk)
                    .where(
                        DocumentChunk.id.in_(batch),
                        DocumentChunk.embedding_id.is_(None),
                    )
                    .values(embedding_id="skipped:policy")
                )
            except Exception as exc:  # noqa: BLE001 - 标记失败不影响主流程
                logger.warning("Failed to mark document chunks skipped: %s", exc)
                return

    @staticmethod
    def _content_hash(content: str) -> str:
        return hashlib.sha256(str(content or "").encode("utf-8")).hexdigest()

    async def _reuse_chunk_embeddings(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        documents: List[KnowledgeIndexDocument],
    ) -> Dict[str, List[float]]:
        """按 content_hash 复用项目内已有分片向量（不重复调用嵌入）。"""
        from sqlalchemy import bindparam, text

        hashes = sorted({
            self._content_hash(doc.content)
            for doc in documents
            if doc.knowledge_type == "document_chunk" and str(doc.content or "").strip()
        })
        if not hashes:
            return {}
        statement = text(
            "SELECT content_hash, embedding::text AS embedding_text FROM chunk_embeddings "
            "WHERE project_id = :project_id AND content_hash IN :hashes"
        ).bindparams(bindparam("hashes", expanding=True))
        rows = (await db.execute(
            statement, {"project_id": int(project_id), "hashes": hashes}
        )).all()
        reused: Dict[str, List[float]] = {}
        for row in rows:
            content_hash = str(getattr(row, "content_hash", "") or "").strip()
            raw = str(getattr(row, "embedding_text", "") or "").strip()
            if not content_hash or not raw:
                continue
            try:
                vector = json.loads(raw)
                if isinstance(vector, list):
                    reused[content_hash] = [float(value) for value in vector]
            except Exception:
                continue
        return reused

    async def _store_chunk_embeddings(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        chunk_pending: List[tuple[KnowledgeIndexDocument, List[float]]],
    ) -> int:
        """批量 upsert 原文分片向量到 `chunk_embeddings`（pgvector，可走 HNSW）。"""
        import hashlib

        from sqlalchemy import text

        if not chunk_pending:
            return 0
        model_name = str(getattr(self.embedder, "model", None) or "configured")
        rows: List[Dict[str, Any]] = []
        for doc, embedding in chunk_pending:
            try:
                chunk_id = int(str(doc.source_id).split(":", 1)[1])
            except (TypeError, ValueError, IndexError):
                continue
            vector_text = "[" + ",".join(f"{float(value):.8f}" for value in embedding) + "]"
            rows.append({
                "chunk_id": chunk_id,
                "project_id": int(project_id),
                "model": model_name[:100],
                "dim": len(embedding),
                "content_hash": hashlib.sha256(doc.content.encode("utf-8")).hexdigest(),
                "embedding": vector_text,
            })
        if not rows:
            return 0
        stmt = text(
            """
            INSERT INTO chunk_embeddings
                (chunk_id, project_id, model, dim, content_hash, embedding)
            VALUES
                (:chunk_id, :project_id, :model, :dim, :content_hash, CAST(:embedding AS vector))
            ON CONFLICT (chunk_id) DO UPDATE SET
                project_id = EXCLUDED.project_id,
                model = EXCLUDED.model,
                dim = EXCLUDED.dim,
                content_hash = EXCLUDED.content_hash,
                embedding = EXCLUDED.embedding,
                updated_at = now()
            """
        )
        for start in range(0, len(rows), 500):
            await db.execute(stmt, rows[start:start + 500])
        return len(rows)

    async def _load_documents(
        self,
        db: AsyncSession,
        project_id: int,
        *,
        job_id: Optional[int],
        max_document_chunks: Optional[int] = None,
    ) -> tuple[List[KnowledgeIndexDocument], int, int]:
        """加载待索引知识。

        返回 ``(documents, chunk_total, chunk_loaded)``：``chunk_total`` 是范围内原文分片
        总数（SQL count），``chunk_loaded`` 是本次实际装入的分片数。两者不等即表示本次
        只索引了一部分（finalize 需要把剩余量作为 deferred 如实回报）。
        """
        from app.models import DocumentChunk
        from app.models.business_question import BusinessQuestion
        from app.models.knowledge_v2 import KnowledgeFlow, KnowledgeObject, KnowledgeRelation, KnowledgeRule, KnowledgeTerm

        objects = await self._fetch_rows(db, KnowledgeObject, project_id, job_id)
        object_name_map = {
            item.id: item.display_name or item.canonical_name
            for item in objects
        }
        terms = await self._fetch_rows(db, KnowledgeTerm, project_id, job_id)
        relations = await self._fetch_rows(db, KnowledgeRelation, project_id, job_id)
        rules = await self._fetch_rows(db, KnowledgeRule, project_id, job_id)
        flows = await self._fetch_rows(db, KnowledgeFlow, project_id, job_id)
        questions = [] if job_id is not None else await self._fetch_question_rows(db, BusinessQuestion, project_id)

        chunk_budget = None if max_document_chunks is None else max(0, int(max_document_chunks))
        chunk_total: Optional[int] = None
        document_chunks: List[Any] = []
        if job_id is None:
            if chunk_budget is None:
                document_chunks = await self._fetch_document_chunk_rows(db, DocumentChunk, project_id)
            else:
                chunk_total = await self._count_document_chunk_rows(
                    db, DocumentChunk, project_id, only_unindexed=True
                )
                if chunk_budget > 0:
                    document_chunks = await self._fetch_document_chunk_rows(
                        db,
                        DocumentChunk,
                        project_id,
                        limit=chunk_budget,
                        only_unindexed=True,
                    )
        else:
            job_sources = await self._fetch_job_sources(
                db,
                project_id=project_id,
                job_id=job_id,
            )
            seen_chunk_ids: set[Any] = set()
            if chunk_budget is not None:
                chunk_total = 0
            for source in job_sources:
                if chunk_budget is not None:
                    chunk_total = int(chunk_total or 0) + await self._count_document_chunk_rows(
                        db,
                        DocumentChunk,
                        project_id,
                        source=source,
                        only_unindexed=True,
                    )
                    if chunk_budget <= 0:
                        continue
                source_chunks = await self._fetch_document_chunk_rows(
                    db,
                    DocumentChunk,
                    project_id,
                    source=source,
                    limit=chunk_budget,
                    only_unindexed=chunk_budget is not None,
                )
                accepted = 0
                for chunk in source_chunks:
                    marker = getattr(chunk, "id", None) or (
                        getattr(chunk, "document_id", None),
                        getattr(chunk, "chunk_index", None),
                    )
                    if marker in seen_chunk_ids:
                        continue
                    seen_chunk_ids.add(marker)
                    document_chunks.append(chunk)
                    accepted += 1
                if chunk_budget is not None:
                    chunk_budget = max(0, chunk_budget - accepted)

        policy_by_source = await self._load_source_index_policies(
            db, project_id=project_id, chunks=document_chunks
        )
        documents: List[KnowledgeIndexDocument] = []
        documents.extend(self._object_documents(objects))
        documents.extend(self._term_documents(terms))
        documents.extend(self._relation_documents(relations, object_name_map))
        documents.extend(self._rule_documents(rules))
        documents.extend(self._flow_documents(flows))
        documents.extend(self._question_documents(questions))
        documents.extend(self._document_chunk_documents(document_chunks, policy_by_source=policy_by_source))
        if chunk_total is None:
            chunk_total = len(document_chunks)
        return documents, int(chunk_total), len(document_chunks)

    async def _load_source_index_policies(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        chunks: Iterable[Any],
    ) -> Dict[int, str]:
        """按分片的 knowledge_source_id 读取来源 metadata_json.index_policy。"""
        from app.config import settings as _settings
        from app.models.knowledge_v2 import KnowledgeSource

        default_policy = normalize_index_policy(
            getattr(_settings, "KNOWLEDGE_INDEX_POLICY_DEFAULT", "full")
        )
        source_ids: set[int] = set()
        for chunk in chunks:
            source_ref = getattr(chunk, "source_ref", None)
            source_ref = source_ref if isinstance(source_ref, dict) else {}
            value = source_ref.get("knowledge_source_id")
            try:
                source_id = int(value)
            except (TypeError, ValueError):
                continue
            if source_id > 0:
                source_ids.add(source_id)
        if not source_ids:
            return {}
        try:
            rows = (await db.execute(
                select(KnowledgeSource).where(
                    KnowledgeSource.project_id == int(project_id),
                    KnowledgeSource.id.in_(sorted(source_ids)),
                )
            )).scalars().all()
        except Exception as exc:  # noqa: BLE001 - 策略读取失败不影响索引默认行为
            logger.warning("load source index policies failed: %s", exc)
            return {}
        return {
            int(row.id): resolve_source_index_policy(row, default=default_policy)
            for row in rows
        }

    async def _fetch_rows(self, db: AsyncSession, model: Any, project_id: int, job_id: Optional[int]) -> List[Any]:
        stmt = select(model).where(
            model.project_id == project_id,
        )
        if job_id is not None and hasattr(model, "created_from_job_id"):
            stmt = stmt.where(model.created_from_job_id == job_id)
        result = await db.execute(stmt)
        return list(result.scalars().all())

    async def _fetch_question_rows(self, db: AsyncSession, model: Any, project_id: int) -> List[Any]:
        stmt = select(model).where(
            model.project_id == project_id,
            model.status.in_(("confirmed",)),
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def _fetch_job_sources(
        db: AsyncSession,
        *,
        project_id: int,
        job_id: int,
    ) -> List[Any]:
        from app.models.knowledge_v2 import KnowledgeExtractionJob, KnowledgeSource

        job = await db.get(KnowledgeExtractionJob, int(job_id))
        if job is None or int(getattr(job, "project_id", 0) or 0) != int(project_id):
            return []
        options = getattr(job, "options_json", None)
        options = options if isinstance(options, dict) else {}
        raw_source_ids = options.get("knowledge_source_ids")
        raw_source_ids = raw_source_ids if isinstance(raw_source_ids, list) else []
        source_ids: List[int] = []
        for value in [getattr(job, "source_id", None), *raw_source_ids]:
            try:
                source_id = int(value)
            except (TypeError, ValueError):
                continue
            if source_id > 0 and source_id not in source_ids:
                source_ids.append(source_id)

        sources: List[Any] = []
        for source_id in source_ids:
            source = await db.get(KnowledgeSource, source_id)
            if source is None:
                continue
            if int(getattr(source, "project_id", 0) or 0) != int(project_id):
                continue
            sources.append(source)
        return sources

    def _document_chunk_scope_stmt(
        self,
        model: Any,
        project_id: int,
        *,
        source: Any | None = None,
        only_unindexed: bool = False,
    ):
        """原文分片的范围过滤（索引用），返回未排序/未限量的 select。

        ``only_unindexed=True`` 只看 `embedding_id IS NULL` 的分片：finalize 的同步索引
        有上限，每次只推进"还没索引"的那一批，重复调用才会真正把 backlog 往前推
        （否则每次都从文档头部取同一批，deferred 永远补不上）。
        """
        stmt = select(model).where(model.project_id == project_id)
        if only_unindexed and hasattr(model, "embedding_id"):
            stmt = stmt.where(model.embedding_id.is_(None))
        if source is not None:
            source_id = int(source.id)
            source_filters = [
                model.document_id == f"knowledge-source-{source_id}",
                model.source_ref["knowledge_source_id"].as_integer() == source_id,
            ]
            if getattr(source, "datasource_id", None) is not None:
                source_filters.append(model.datasource_id == int(source.datasource_id))
            file_ids = self._knowledge_source_file_ids(source)
            if file_ids:
                source_filters.append(model.file_id.in_(sorted(file_ids)))
            stmt = stmt.where(or_(*source_filters))
        return stmt

    async def _count_document_chunk_rows(
        self,
        db: AsyncSession,
        model: Any,
        project_id: int,
        *,
        source: Any | None = None,
        only_unindexed: bool = False,
    ) -> int:
        """范围内分片总数（SQL count，不把分片行读进 Python）。"""
        stmt = self._document_chunk_scope_stmt(
            model, project_id, source=source, only_unindexed=only_unindexed
        )
        total = await db.scalar(select(func.count()).select_from(stmt.subquery()))
        return int(total or 0)

    async def _fetch_document_chunk_rows(
        self,
        db: AsyncSession,
        model: Any,
        project_id: int,
        *,
        source: Any | None = None,
        limit: Optional[int] = None,
        only_unindexed: bool = False,
    ) -> List[Any]:
        stmt = self._document_chunk_scope_stmt(
            model, project_id, source=source, only_unindexed=only_unindexed
        ).order_by(
            model.datasource_id.asc(), model.chunk_index.asc()
        )
        if limit is not None:
            stmt = stmt.limit(max(0, int(limit)))
        result = await db.execute(stmt)
        rows = list(result.scalars().all())
        if source is None:
            return rows
        return [row for row in rows if self._document_chunk_matches_source(row, source)]

    @staticmethod
    def _knowledge_source_file_ids(source: Any) -> set[str]:
        metadata = getattr(source, "metadata_json", None)
        metadata = metadata if isinstance(metadata, dict) else {}
        nested_file = metadata.get("file") if isinstance(metadata.get("file"), dict) else {}
        values = [metadata.get("file_id"), nested_file.get("file_id")]
        return {str(value) for value in values if str(value or "").strip()}

    async def fetch_document_chunks_for_source(
        self,
        db: AsyncSession,
        *,
        project_id: int,
        source: Any,
    ) -> List[Any]:
        """取某份知识来源（文档）的全部持久化分片。

        公开入口：文档抽取覆盖与下钻展示要按同一套匹配口径取分片，不能各自实现一遍
        （否则「同一份文档有几个 chunk」会出现两个答案）。
        """
        from app.models import DocumentChunk

        return await self._fetch_document_chunk_rows(
            db,
            DocumentChunk,
            int(project_id),
            source=source,
        )

    @classmethod
    def _document_chunk_matches_source(cls, chunk: Any, source: Any) -> bool:
        source_id = int(source.id)
        if str(getattr(chunk, "document_id", "") or "") == f"knowledge-source-{source_id}":
            return True
        source_ref = getattr(chunk, "source_ref", None)
        source_ref = source_ref if isinstance(source_ref, dict) else {}
        try:
            if int(source_ref.get("knowledge_source_id") or 0) == source_id:
                return True
        except (TypeError, ValueError):
            pass
        if getattr(source, "datasource_id", None) is not None:
            try:
                if int(getattr(chunk, "datasource_id", 0) or 0) == int(source.datasource_id):
                    return True
            except (TypeError, ValueError):
                pass
        return str(getattr(chunk, "file_id", "") or "") in cls._knowledge_source_file_ids(source)

    def _object_documents(self, objects: Iterable[Any]) -> List[KnowledgeIndexDocument]:
        documents = []
        for item in objects:
            name = item.display_name or item.canonical_name
            content = self._join_parts([
                f"业务对象: {name}",
                f"英文/规范名: {item.canonical_name}",
                f"类型: {item.object_type}" if item.object_type else "",
                f"业务域: {item.domain}" if item.domain else "",
                f"定义: {item.definition}" if item.definition else "",
                f"来源: {item.source_summary}" if item.source_summary else "",
            ])
            documents.append(KnowledgeIndexDocument(
                knowledge_type="object",
                source_id=f"knowledge_object:{item.id}",
                content=content,
                context={
                    "knowledge_type": "object",
                    "knowledge_id": item.id,
                    "name": name,
                    "canonical_name": item.canonical_name,
                    "object_type": item.object_type,
                    "domain": item.domain,
                    "source_summary": item.source_summary or {},
                },
                tags=self._tags("object", item.domain, item.object_type),
                confidence=float(item.confidence or 0.0),
            ))
        return documents

    def _term_documents(self, terms: Iterable[Any]) -> List[KnowledgeIndexDocument]:
        documents = []
        for item in terms:
            content = self._join_parts([
                f"业务术语: {item.term}",
                f"英文名: {item.english_name}" if item.english_name else "",
                f"别名: {', '.join(item.aliases_json or [])}" if item.aliases_json else "",
                f"业务域: {item.domain}" if item.domain else "",
                f"定义: {item.definition}" if item.definition else "",
                f"字段映射提示: {item.field_mapping_hint}" if item.field_mapping_hint else "",
            ])
            documents.append(KnowledgeIndexDocument(
                knowledge_type="term",
                source_id=f"knowledge_term:{item.id}",
                content=content,
                context={
                    "knowledge_type": "term",
                    "knowledge_id": item.id,
                    "name": item.term,
                    "domain": item.domain,
                    "related_object_id": item.related_object_id,
                },
                tags=self._tags("term", item.domain),
                confidence=float(item.confidence or 0.0),
            ))
        return documents

    def _relation_documents(self, relations: Iterable[Any], object_name_map: Dict[int, str]) -> List[KnowledgeIndexDocument]:
        documents = []
        for item in relations:
            subject_name = object_name_map.get(item.subject_object_id) or str(item.subject_object_id)
            object_name = object_name_map.get(item.object_object_id) or str(item.object_object_id)
            triple = f"{subject_name} --[{item.predicate}]--> {object_name}"
            content = self._join_parts([
                f"业务关系: {triple}",
                f"关系类型: {item.relation_type}" if item.relation_type else "",
                f"说明: {item.description}" if item.description else "",
                f"依据: {item.evidence_type}" if item.evidence_type else "",
            ])
            documents.append(KnowledgeIndexDocument(
                knowledge_type="relation",
                source_id=f"knowledge_relation:{item.id}",
                content=content,
                context={
                    "knowledge_type": "relation",
                    "knowledge_id": item.id,
                    "subject_object_id": item.subject_object_id,
                    "subject_name": subject_name,
                    "predicate": item.predicate,
                    "object_object_id": item.object_object_id,
                    "object_name": object_name,
                    "relation_type": item.relation_type,
                    "evidence_type": item.evidence_type,
                },
                tags=self._tags("relation", item.relation_type),
                confidence=float(item.confidence or 0.0),
            ))
        return documents

    def _rule_documents(self, rules: Iterable[Any]) -> List[KnowledgeIndexDocument]:
        documents = []
        for item in rules:
            content = self._join_parts([
                f"业务规则: {item.name}",
                f"规则类型: {item.rule_kind}" if item.rule_kind else "",
                f"说明: {item.description}" if item.description else "",
                f"适用范围: {item.applicable_scope}" if item.applicable_scope else "",
                f"条件: {item.condition_expression}" if item.condition_expression else "",
                f"公式: {item.business_formula}" if item.business_formula else "",
                f"严重级别: {item.severity}" if item.severity else "",
            ])
            documents.append(KnowledgeIndexDocument(
                knowledge_type="rule",
                source_id=f"knowledge_rule:{item.id}",
                content=content,
                context={
                    "knowledge_type": "rule",
                    "knowledge_id": item.id,
                    "name": item.name,
                    "rule_kind": item.rule_kind,
                    "applicable_object_id": item.applicable_object_id,
                    "severity": item.severity,
                },
                tags=self._tags("rule", item.rule_kind, item.severity),
                confidence=float(item.confidence or 0.0),
            ))
        return documents

    def _flow_documents(self, flows: Iterable[Any]) -> List[KnowledgeIndexDocument]:
        documents = []
        for item in flows:
            steps = []
            for node in item.nodes_json or []:
                if isinstance(node, dict):
                    name = node.get("name")
                    if name:
                        steps.append(str(name))
                elif node:
                    steps.append(str(node))
            content = self._join_parts([
                f"业务流程: {item.name}",
                f"流程类型: {item.flow_type}" if item.flow_type else "",
                f"说明: {item.description}" if item.description else "",
                f"参与方: {', '.join(item.participants_json or [])}" if item.participants_json else "",
                f"步骤: {' -> '.join(steps)}" if steps else "",
            ])
            documents.append(KnowledgeIndexDocument(
                knowledge_type="flow",
                source_id=f"knowledge_flow:{item.id}",
                content=content,
                context={
                    "knowledge_type": "flow",
                    "knowledge_id": item.id,
                    "name": item.name,
                    "flow_type": item.flow_type,
                    "participants": item.participants_json or [],
                    "steps": steps,
                },
                tags=self._tags("flow", item.flow_type),
                confidence=float(item.confidence or 0.0),
            ))
        return documents

    def _question_documents(self, questions: Iterable[Any]) -> List[KnowledgeIndexDocument]:
        documents = []
        for item in questions:
            content = self._join_parts([
                f"业务问题: {item.title}",
                f"问题正文: {item.question_text}",
                f"场景: {item.scenario_type}",
                f"问题类型: {item.question_type}",
                f"期望实体: {', '.join(item.expected_entities or [])}" if item.expected_entities else "",
                f"期望关系: {', '.join(item.expected_relations or [])}" if item.expected_relations else "",
                f"期望属性: {', '.join(item.expected_attributes or [])}" if item.expected_attributes else "",
                f"依据摘要: {item.evidence_summary}" if item.evidence_summary else "",
            ])
            documents.append(KnowledgeIndexDocument(
                knowledge_type="business_question",
                source_id=f"business_question:{item.id}",
                content=content,
                context={
                    "knowledge_type": "business_question",
                    "knowledge_id": item.id,
                    "question_id": item.question_id,
                    "title": item.title,
                    "question_type": item.question_type,
                    "scenario_type": item.scenario_type,
                    "priority": item.priority,
                    "expected_entities": item.expected_entities or [],
                    "expected_relations": item.expected_relations or [],
                    "expected_attributes": item.expected_attributes or [],
                    "expected_datasources": item.expected_datasources or [],
                },
                tags=self._tags("business_question", item.question_type, item.scenario_type, item.priority),
                confidence=float(item.confidence_score or 0.8),
            ))
        return documents

    def _document_chunk_documents(
        self,
        chunks: Iterable[Any],
        *,
        policy_by_source: Optional[Dict[int, str]] = None,
    ) -> List[KnowledgeIndexDocument]:
        from app.config import settings as _settings

        policy_by_source = policy_by_source or {}
        default_policy = normalize_index_policy(
            getattr(_settings, "KNOWLEDGE_INDEX_POLICY_DEFAULT", "full")
        )
        min_score = float(getattr(_settings, "KNOWLEDGE_INDEX_SELECTIVE_MIN_SCORE", 0.35) or 0.35)
        documents = []
        for item in chunks:
            content_text = str(getattr(item, "content", "") or "").strip()
            if not content_text:
                continue
            source_ref = getattr(item, "source_ref", None)
            source_ref = source_ref if isinstance(source_ref, dict) else {}
            try:
                source_id = int(source_ref.get("knowledge_source_id"))
            except (TypeError, ValueError):
                source_id = None
            policy = policy_by_source.get(source_id, default_policy) if source_id else default_policy
            decision = decide_chunk_index(content_text, policy=policy, min_score=min_score)
            chapter_title = getattr(item, "chapter_title", None)
            chunk_index = getattr(item, "chunk_index", None)
            display_name = self._join_parts([
                chapter_title or "文档分块",
                f"#{chunk_index}" if chunk_index is not None else "",
            ]).replace("\n", " ").strip()
            content = self._join_parts([
                f"文档分块: {display_name}",
                f"文档ID: {getattr(item, 'document_id', None)}" if getattr(item, "document_id", None) else "",
                f"数据源ID: {getattr(item, 'datasource_id', None)}" if getattr(item, "datasource_id", None) else "",
                f"章节: {chapter_title}" if chapter_title else "",
                f"摘要: {getattr(item, 'summary', None)}" if getattr(item, "summary", None) else "",
                f"关键词: {', '.join(getattr(item, 'keywords', None) or [])}" if getattr(item, "keywords", None) else "",
                f"正文: {content_text}",
            ])
            documents.append(KnowledgeIndexDocument(
                knowledge_type="document_chunk",
                source_id=f"document_chunk:{getattr(item, 'id', '')}",
                content=content,
                context={
                    "knowledge_type": "document_chunk",
                    "knowledge_id": getattr(item, "id", None),
                    "name": display_name,
                    "document_id": getattr(item, "document_id", None),
                    "datasource_id": getattr(item, "datasource_id", None),
                    "file_id": getattr(item, "file_id", None),
                    "chapter_no": getattr(item, "chapter_no", None),
                    "chapter_title": chapter_title,
                    "chunk_index": chunk_index,
                    "chunk_key": getattr(item, "chunk_key", None),
                    "source_ref": source_ref,
                    "knowledge_source_id": source_id,
                    "index_policy": decision.policy,
                    "should_index": decision.should_index,
                    "index_score": decision.score,
                    "index_reason": decision.reason,
                },
                tags=self._tags("document_chunk", "document_source", chapter_title),
                confidence=0.8,
            ))
        return documents

    @staticmethod
    def _join_parts(parts: Iterable[Any]) -> str:
        return "\n".join(str(part).strip() for part in parts if str(part or "").strip())

    @staticmethod
    def _tags(knowledge_type: str, *values: Any) -> List[str]:
        tags = ["knowledge", f"knowledge:{knowledge_type}"]
        for value in values:
            text = str(value or "").strip()
            if text:
                tags.append(text)
        return tags

    @staticmethod
    def _count_by_type(documents: Iterable[KnowledgeIndexDocument]) -> Dict[str, int]:
        counts: Dict[str, int] = {}
        for doc in documents:
            counts[doc.knowledge_type] = counts.get(doc.knowledge_type, 0) + 1
        return counts


_KEYWORD_SPLIT_PATTERN = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)
_MAX_SEARCH_KEYWORDS = 8
_MIN_SEARCH_KEYWORD_CHARS = 2
_MAX_SEARCH_KEYWORD_CHARS = 24


def _normalize_search_keywords(value: Any) -> List[str]:
    """调用方显式给出的关键词：去空、去重、限长限量。"""
    raw = value if isinstance(value, (list, tuple, set)) else ([value] if value else [])
    keywords: List[str] = []
    seen = set()
    for item in raw:
        text = str(item or "").strip()
        if not (_MIN_SEARCH_KEYWORD_CHARS <= len(text) <= _MAX_SEARCH_KEYWORD_CHARS):
            continue
        lowered = text.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        keywords.append(text)
        if len(keywords) >= _MAX_SEARCH_KEYWORDS:
            break
    return keywords


def derive_search_keywords(query_text: str) -> List[str]:
    """从检索问题里确定性拆出关键词（不调用模型）。

    说明与边界：这里只按标点/空白切段并做长度过滤，是一个**廉价的字面信号**，用来让底层
    混排的关键词权重真正生效（此前知识检索根本不传关键词，那 0.3 权重是死的）。它不做中文
    分词，因此长句整体可能命中不到——这是已知限制：它是"补充信号"，不替代语义召回，也不
    声称等价于 BM25。要做真正的中文全文检索，应换分词方案而不是在这里堆规则。
    """
    text = str(query_text or "").strip()
    if not text:
        return []
    keywords: List[str] = []
    seen = set()
    for token in _KEYWORD_SPLIT_PATTERN.split(text):
        candidate = token.strip()
        if not (_MIN_SEARCH_KEYWORD_CHARS <= len(candidate) <= _MAX_SEARCH_KEYWORD_CHARS):
            continue
        lowered = candidate.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        keywords.append(candidate)
        if len(keywords) >= _MAX_SEARCH_KEYWORDS:
            break
    return keywords


def _matched_keywords(content: str, keywords: List[str]) -> List[str]:
    text = str(content or "").lower()
    if not text:
        return []
    return [keyword for keyword in keywords if keyword and keyword.lower() in text]


def expand_keywords_with_vocabulary(
    query_text: str,
    vocabulary: Optional[Iterable[Any]],
    *,
    limit: int = 6,
) -> dict:
    """用项目本体/术语词表确定性扩词（不调用模型）。

    两个方向都用，都可复核：

    1. **词表名出现在问题里** → 补它的**别名**（"售后" → "退换货"）；
    2. **问题里的词出现在词表名里** → 补它的**规范名与别名**（问题说"退货"，词表里有"退货单"，
       那"退货单"就是更具体的说法，值得一并召回）。

    只补不替换、去重、限量；每次扩展都记录 `matched` / `via` / `added`，随结果返回，
    调用方能看到"这次为什么多召回了几条"，也能整体关掉。

    词表条目形如 `{"name": "...", "aliases": ["..."], "kind": "term|object"}`；由调用方从项目
    知识里读出来传进来（本函数是纯函数，便于测试）。
    """
    text = str(query_text or "").strip().lower()
    if not text or not vocabulary:
        return {"keywords": [], "expansions": []}

    keywords: List[str] = []
    expansions: List[dict] = []
    seen = {token.lower() for token in derive_search_keywords(query_text)}
    query_tokens = [token for token in derive_search_keywords(query_text)]

    def _add(candidates: Iterable[Any]) -> List[str]:
        added: List[str] = []
        for candidate in candidates:
            token = str(candidate or "").strip()
            if not (_MIN_SEARCH_KEYWORD_CHARS <= len(token) <= _MAX_SEARCH_KEYWORD_CHARS):
                continue
            if token.lower() in seen:
                continue
            seen.add(token.lower())
            keywords.append(token)
            added.append(token)
            if len(keywords) >= limit:
                break
        return added

    normalized: List[tuple[str, List[str], str]] = []
    for item in vocabulary:
        if isinstance(item, str):
            normalized.append((item, [], "vocabulary"))
        elif isinstance(item, Mapping):
            name = _text(item.get("name"))
            aliases = item.get("aliases") if isinstance(item.get("aliases"), list) else []
            normalized.append((name, [str(alias) for alias in aliases], _text(item.get("kind")) or "vocabulary"))

    # 方向一：问题里点到了词表名 → 补别名
    for name, aliases, kind in normalized:
        if not name or name.lower() not in text:
            continue
        added = _add(aliases)
        if added:
            expansions.append({"matched": name, "kind": kind, "via": "query_contains_name", "added": added})
        if len(keywords) >= limit:
            break

    # 方向二：问题里的词出现在词表名里 → 补规范名与别名（"退货" → "退货单"）
    if len(keywords) < limit:
        for name, aliases, kind in normalized:
            if not name or name.lower() in text:
                continue
            if not any(token.lower() in name.lower() for token in query_tokens if len(token) >= _MIN_SEARCH_KEYWORD_CHARS):
                continue
            added = _add([name, *aliases])
            if added:
                expansions.append({"matched": name, "kind": kind, "via": "name_contains_query", "added": added})
            if len(keywords) >= limit:
                break

    return {"keywords": keywords, "expansions": expansions}


def build_evidence_scope_filters(scope: Optional[Mapping[str, Any]]) -> dict:
    """把证据域作用域转成存储层的 context 过滤条件（确定性，键值均可审计）。

    支持的域（都在分片记忆的 `context` 里）：
    `source_ids`（知识来源）、`file_ids`、`document_ids`、`chunk_indexes`、`chunk_keys`、
    `chapter_titles`。多个域之间是 AND：既限定资料又限定章节是合法的。
    """
    if not isinstance(scope, Mapping) or not scope:
        return {"context_equals": {}, "context_in": {}}
    context_equals: Dict[str, Any] = {}
    context_in: Dict[str, List[Any]] = {}

    def _texts(value: Any) -> List[str]:
        raw = value if isinstance(value, (list, tuple, set)) else [value]
        collected: List[str] = []
        for item in raw:
            # 注意：不能写成 `item or ""`——chunk_index=0 是合法取值，会被误丢
            if item is None:
                continue
            text = str(item).strip()
            if text:
                collected.append(text)
        return collected

    source_ids = _texts(scope.get("source_ids"))
    if source_ids:
        # 分片记忆的 document_id 形如 knowledge-source-<来源 id>，是唯一可直接过滤的来源维度
        context_in["document_id"] = [f"knowledge-source-{value}" for value in source_ids]
    file_ids = _texts(scope.get("file_ids"))
    if file_ids:
        context_in["file_id"] = file_ids
    document_ids = _texts(scope.get("document_ids"))
    if document_ids:
        context_in["document_id"] = sorted(set(context_in.get("document_id") or []) | set(document_ids))
    chunk_indexes = _texts(scope.get("chunk_indexes"))
    if chunk_indexes:
        context_in["chunk_index"] = chunk_indexes
    chunk_keys = _texts(scope.get("chunk_keys"))
    if chunk_keys:
        context_in["chunk_key"] = chunk_keys
    chapter_titles = _texts(scope.get("chapter_titles"))
    if chapter_titles:
        context_in["chapter_title"] = chapter_titles

    return {
        "context_equals": {key: value for key, value in context_equals.items() if value not in (None, "")},
        "context_in": {key: value for key, value in context_in.items() if value},
    }


def _text(value: Any) -> str:
    return str(value or "").strip()


def _usable_query_embedding(raw: Any) -> Optional[List[float]]:
    """把「拿到的不是可用查询向量」统一收敛成 None。

    嵌入服务返回 `[[]]`（空向量）时，`embeddings[0]` 是**假值但非 None**——如果直接当向量用，
    会同时把两件事说错：`retrieval_mode` 谎报 `hybrid`（实际是纯字面召回），
    `semantic_active` 也让每条命中的 `match_reason` 声称"语义相近"（其实根本没有向量）。
    """
    if raw is None:
        return None
    try:
        if len(raw) == 0:
            return None
    except TypeError:
        # 不可测长度的标量：按原样当作向量传下去，由存储层自己判断
        pass
    return raw


class KnowledgeSemanticSearchService:
    """Semantic retrieval over indexed project knowledge."""
    def __init__(
        self,
        *,
        store: Optional[PersistentMemoryStore] = None,
        embedder: Optional[RemoteConfiguredEmbedder] = None,
    ) -> None:
        self.store = store or PersistentMemoryStore()
        self.embedder = embedder or RemoteConfiguredEmbedder()

    async def search(
        self,
        *,
        project_id: int,
        query: str,
        limit: int = 20,
        knowledge_types: Optional[List[str]] = None,
        min_score: Optional[float] = None,
        relative_floor: float = 0.0,
        required_knowledge_types: Optional[List[str]] = None,
        keywords: Optional[List[str]] = None,
        evidence_scope: Optional[Mapping[str, Any]] = None,
        vocabulary: Optional[Iterable[Any]] = None,
        db: Optional[AsyncSession] = None,
    ) -> Dict[str, Any]:
        """项目知识的候选召回。

        三条与"召回可信度"有关的口径（2026-09-19 起）：

        1. **混合召回真正打开**：查询会拆出关键词喂进底层混排（向量 + 关键词 + 相关性 + 维度），
           不再只靠语义相似度；`retrieval_mode` 如实报 `hybrid` / `vector`。
        2. **命中有分数门限**：`min_score` 绝对下限 + `relative_floor` 相对最高分的比例下限，
           低于门限的命中不再混进结果。
        3. **`evidence_sufficient` 改为需求驱动**：调用方声明需要哪些类型的知识
           （`required_knowledge_types`）时，只有每类都有命中才算够；没声明时才退化为
           "门限之上有命中"。**"召回到东西"不等于"依据够了"。**

        每个命中都带 `hit_type`（结构化知识 / 原文分片）、`match_reason`（命中依据：语义相近、
        命中的关键词）与 `chunk_meta`（原文分片的资料与序号），供调用方判断这条线索值不值得回读。

        **降级可用**：嵌入模型不可用（未配置/调用失败）时不直接失败——只要还有关键词，就退化为
        纯字面召回（`retrieval_mode="lexical"`，并给出 `degraded_reason`）。此前这种情况直接返回
        `empty_embedding`，让"检索坏了"看起来像"没有相关依据"，是更糟的失败方式。
        """
        query_text = str(query or "").strip()
        if not query_text:
            return {
                "success": True,
                "retrieval_mode": "vector",
                "evidence_sufficient": False,
                "summary": "缺少检索问题，无法进行语义知识检索。",
                "items": [],
                "total": 0,
                "query": query_text,
                "reason": "empty_query",
            }

        from app.config import settings as _settings
        if not bool(getattr(_settings, "KNOWLEDGE_INDEX_ENABLED", True)):
            # 知识索引被显式关闭：如实回报降级原因，禁止把「索引没开」呈现成「项目没有依据」。
            return {
                "success": True,
                "retrieval_mode": "disabled",
                "evidence_sufficient": False,
                "summary": "知识语义索引已关闭（KNOWLEDGE_INDEX_ENABLED=false），本次只能确认索引不可用，不能据此判断项目没有依据。",
                "items": [],
                "total": 0,
                "query": query_text,
                "degraded_reason": "index_disabled",
                "reason": "index_disabled",
            }

        query_keywords = _normalize_search_keywords(keywords)
        if not query_keywords:
            query_keywords = derive_search_keywords(query_text)
        # 本体/术语词表扩词：补别名（"售后" → "退换货"），不替换原始关键词
        vocabulary_result = expand_keywords_with_vocabulary(query_text, vocabulary)
        for token in vocabulary_result["keywords"]:
            if token not in query_keywords:
                query_keywords.append(token)
        scope_filters = build_evidence_scope_filters(evidence_scope)

        degraded_reason: Optional[str] = None
        query_embedding: Optional[List[float]] = None
        try:
            embeddings = await self.embedder.embed([query_text])
            query_embedding = _usable_query_embedding(embeddings[0] if embeddings else None)
        except Exception as exc:
            logger.warning(
                "Knowledge semantic query embedding failed for project %s, falling back to lexical: %s",
                project_id,
                exc,
            )
            degraded_reason = "embedding_failed"
        if not query_embedding and degraded_reason is None:
            degraded_reason = "embedding_unavailable"

        if query_embedding is None and not query_keywords:
            # 既没有向量也没有关键词：没有任何可排序的信号，如实失败，不要给空结果冒充"没有依据"
            return {
                "success": False,
                "retrieval_mode": "vector",
                "evidence_sufficient": False,
                "summary": "知识语义检索失败：既无法生成查询向量，也没有可用的关键词。",
                "items": [],
                "total": 0,
                "query": query_text,
                "keywords": [],
                "reason": degraded_reason or "embedding_unavailable",
            }

        retrieval_mode = (
            "lexical" if query_embedding is None
            else "hybrid" if query_keywords
            else "vector"
        )

        # 原文分片优先走独立向量表（HNSW）；memories 里的旧 document_chunk 命中会被替换，
        # 避免 98k 片继续走 JSON 向量全扫。
        chunk_vector_items: List[Dict[str, Any]] = []
        if db is not None and query_embedding is not None:
            try:
                from services.knowledge_chunk_vector_search import search_chunk_embeddings

                chunk_vector_items = await search_chunk_embeddings(
                    db,
                    project_id=int(project_id),
                    query_embedding=query_embedding,
                    limit=max(1, min(int(limit or 20), 50)),
                    evidence_scope=evidence_scope,
                )
            except Exception as exc:  # 独立表不可用时继续用 memories，不阻断检索
                logger.warning("chunk_embeddings search failed: %s", exc)

        try:
            memories, total = await self.store.retrieve(
                MemoryQuery(
                    dimension=MemoryDimension.PROJECT,
                    memory_type=MemoryType.SEMANTIC,
                    project_id=int(project_id),
                    query_text=query_text,
                    # 关键词真正传进去，混排里的关键词权重才会生效（否则只有纯向量）
                    keywords=query_keywords or None,
                    tags=["knowledge"],
                    # 证据域过滤：限定在某份资料/某个分片/某一章里找，而不是全项目平铺
                    context_equals=scope_filters["context_equals"] or None,
                    context_in=scope_filters["context_in"] or None,
                    limit=max(1, min(int(limit or 20), 50)),
                ),
                embeddings=query_embedding,
                # 知识索引与「长期记忆」解耦：记忆关闭时仍要能读到知识向量。
                knowledge_index=True,
            )
        except Exception as exc:
            logger.exception("Knowledge semantic memory retrieval failed for project %s", project_id)
            return {
                "success": False,
                "retrieval_mode": retrieval_mode,
                "evidence_sufficient": False,
                "summary": "知识语义检索失败：向量存储不可用。",
                "items": [],
                "total": 0,
                "query": query_text,
                "keywords": query_keywords,
                "degraded_reason": degraded_reason,
                "reason": "vector_store_failed",
                "error": str(exc),
            }

        normalized = [
            self._describe_hit(
                item,
                query_keywords=query_keywords,
                semantic_active=query_embedding is not None,
            )
            for item in (
                self._memory_to_item(memory)
                for memory in memories
            )
            if item is not None
        ]
        if knowledge_types:
            allowed = {str(item).strip() for item in knowledge_types if str(item).strip()}
            normalized = [item for item in normalized if item.get("_type") in allowed]
        normalized = self._deduplicate_items(normalized)
        if chunk_vector_items:
            # 独立表命中带真实分片元数据；去掉 memories 里同 source_id 的旧条目再合并。
            normalized = [
                item for item in normalized
                if not (item.get("_type") == "document_chunk")
            ]
            normalized.extend(chunk_vector_items)
            normalized = self._deduplicate_items(normalized)

        # 门限：`min_score` 绝对下限（未指定时=**滤掉零信号命中**，即向量与关键词分量都为 0 的
        # 纯地板分条目）+ `relative_floor` 相对最高分的比例下限。显式传 0 表示全量浏览。
        default_signal_filter_applied = min_score is None
        absolute_floor = 0.0 if default_signal_filter_applied else max(0.0, float(min_score or 0.0))
        top_score = max((float(item.get("score") or 0.0) for item in normalized), default=0.0)
        relative_floor_value = max(0.0, float(relative_floor or 0.0)) * top_score
        gate = max(absolute_floor, relative_floor_value)

        def _keep(item: Mapping[str, Any]) -> bool:
            # 只在"分量已知且确实零信号"时才按默认规则丢弃；拿不到分量就不猜
            if (
                default_signal_filter_applied
                and item.get("signal_components_known")
                and str(item.get("signal") or "") == "none"
            ):
                return False
            return float(item.get("score") or 0.0) >= gate if gate > 0 else True

        kept = [item for item in normalized if _keep(item)]
        dropped_by_gate = len(normalized) - len(kept)

        required_types = {
            str(item).strip()
            for item in (required_knowledge_types or [])
            if str(item).strip()
        }
        covered_types = {str(item.get("_type") or "") for item in kept}
        missing_required_types = sorted(required_types - covered_types)
        if required_types:
            evidence_sufficient = not missing_required_types
            reason = None if evidence_sufficient else (
                "no_semantic_hits" if not kept else "required_types_missing"
            )
        else:
            evidence_sufficient = bool(kept)
            reason = None if evidence_sufficient else (
                "no_semantic_hits" if not normalized else "below_score_gate"
            )

        if evidence_sufficient:
            summary = self._build_summary(kept)
        elif kept:
            summary = "召回结果未覆盖本次需要的知识类型，不能当作依据充分。"
        elif normalized:
            summary = "召回到了候选，但都低于相关性门限，不作为依据。"
        elif degraded_reason:
            summary = "嵌入模型不可用，已退化为字面检索，但仍未命中相关线索。"
        else:
            summary = "未检索到足够相关的业务知识。"
        return {
            "success": True,
            "retrieval_mode": retrieval_mode,
            "evidence_sufficient": evidence_sufficient,
            "summary": summary,
            "items": kept[:limit],
            "total": len(kept),
            "raw_total": total,
            "query": query_text,
            "keywords": query_keywords,
            "keyword_weight_active": bool(query_keywords),
            "vocabulary_expansions": vocabulary_result["expansions"],
            "evidence_scope": {
                "applied": bool(scope_filters["context_equals"] or scope_filters["context_in"]),
                "context_equals": scope_filters["context_equals"],
                "context_in": scope_filters["context_in"],
            },
            "score_gate": {
                "min_score": absolute_floor,
                "default_signal_filter_applied": default_signal_filter_applied,
                "relative_floor": float(relative_floor or 0.0),
                "effective": gate,
                "top_score": top_score,
                "dropped": dropped_by_gate,
            },
            "required_knowledge_types": sorted(required_types),
            "missing_required_knowledge_types": missing_required_types,
            "degraded_reason": degraded_reason,
            "default_signal_filter_applied": default_signal_filter_applied,
            "reason": reason,
        }

    @staticmethod
    def _describe_hit(
        item: Dict[str, Any],
        *,
        query_keywords: List[str],
        semantic_active: bool = True,
    ) -> Dict[str, Any]:
        """给每个命中补上"这条线索是什么、凭什么命中"，供调用方判断值不值得回读。

        严格区分三种命中信号，避免把"零信号"说成"语义相近"：

        - `semantic`：分数高于零信号地板（说明向量确实贡献了相似度）；
        - `keyword`：命中了查询关键词；
        - `none`：只拿到相关性+维度的地板分——**既没语义相近也没关键词命中**，
          这种命中不该被当成"相关线索"（无嵌入、走纯字面召回时也很常见）。
        """
        knowledge_type = str(item.get("_type") or "knowledge")
        is_chunk = knowledge_type in {"chunk", "document_chunk"} or bool(
            item.get("chunk_index") is not None or item.get("document_id")
        )
        content = str(item.get("content") or "")
        matched = _matched_keywords(content, query_keywords)
        score = float(item.get("score") or 0.0)
        # 命中来源优先看**分量**：`relevance_score` 会随访问次数增长（可能 > 1），只用总分阈值
        # 判断"有没有信号"会把纯地板分误判成"语义相近"（实测：纯乱码问题也能到 0.41）。
        # 分量拿不到时（非主查询读路径或其他存储实现）退回总分判断，并且**不参与零信号过滤**——
        # 拿不到证据时宁可多给候选，也不能把命中全丢掉。
        components_known = (
            item.get("vector_score") is not None or item.get("keyword_score") is not None
        )
        vector_component = float(item.get("vector_score") or 0.0)
        keyword_component = float(item.get("keyword_score") or 0.0)
        if components_known:
            has_semantic = semantic_active and vector_component > 0
            has_keyword = bool(matched) or keyword_component > 0
        else:
            has_semantic = semantic_active and score > 0
            has_keyword = bool(matched)
        reasons: List[str] = []
        if has_semantic:
            reasons.append("语义相近")
        if matched:
            reasons.append("关键词命中: " + "、".join(matched[:4]))
        elif has_keyword:
            reasons.append("字面命中")
        signal = "semantic" if has_semantic else ("keyword" if has_keyword else "none")
        item["hit_type"] = "document_chunk" if is_chunk else "knowledge"
        item["signal"] = signal
        item["signal_components_known"] = components_known
        item["score_components"] = {
            "vector": vector_component,
            "keyword": keyword_component,
            "total": score,
        }
        item["match_reason"] = "；".join(reasons) or "无命中信号（只剩相关性/维度分）"
        item["matched_keywords"] = matched
        if is_chunk:
            item["chunk_meta"] = {
                "document_id": item.get("document_id"),
                "datasource_id": item.get("datasource_id"),
                "file_id": item.get("file_id"),
                "chunk_index": item.get("chunk_index"),
                "chapter_title": item.get("chapter_title") or item.get("section_title"),
                "chunk_key": item.get("chunk_key") or item.get("chunk_id"),
            }
        return item

    @staticmethod
    def _deduplicate_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Collapse concept-level duplicate hits while keeping the strongest evidence."""
        deduped: List[Dict[str, Any]] = []
        seen = set()
        for item in sorted(items, key=lambda entry: float(entry.get("score") or 0.0), reverse=True):
            item_type = str(item.get("_type") or item.get("type") or "knowledge").strip()
            name = str(item.get("name") or "").strip().lower()
            if item_type == "relation":
                key = (
                    item_type,
                    item.get("subject_object_id"),
                    str(item.get("predicate") or "").strip().lower(),
                    item.get("object_object_id"),
                )
            else:
                key = (item_type, name or str(item.get("content") or "")[:120].strip().lower())
            if key in seen:
                continue
            seen.add(key)
            deduped.append(item)
        return deduped

    @staticmethod
    def _memory_to_item(memory: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        context = memory.get("context") if isinstance(memory.get("context"), dict) else {}
        knowledge_type = context.get("knowledge_type")
        if not knowledge_type:
            tags = memory.get("tags") or []
            for tag in tags:
                if isinstance(tag, str) and tag.startswith("knowledge:"):
                    knowledge_type = tag.split(":", 1)[1]
                    break
        knowledge_type = knowledge_type or "knowledge"
        content = str(memory.get("content") or "").strip()
        if not content:
            return None
        score = float(memory.get("hybrid_score") or memory.get("score") or 0.0)
        return {
            "_type": knowledge_type,
            "type": knowledge_type,
            "name": context.get("name") or context.get("title") or context.get("predicate") or "",
            "content": content,
            "summary": content[:260],
            "score": score,
            # 分数分量：命中来源判定用（纯地板分 vs 真命中）；非主查询读路径为 None
            "vector_score": memory.get("vector_score"),
            "keyword_score": memory.get("keyword_score"),
            "confidence": memory.get("confidence"),
            "source_type": memory.get("source_type"),
            "source_id": memory.get("source_id"),
            "evidence": {
                "source_type": memory.get("source_type"),
                "source_id": memory.get("source_id"),
                "knowledge_id": context.get("knowledge_id"),
                "knowledge_type": knowledge_type,
            },
            **{k: v for k, v in context.items() if v is not None},
        }

    @staticmethod
    def _build_summary(items: List[Dict[str, Any]]) -> str:
        counts: Dict[str, int] = {}
        names: List[str] = []
        for item in items:
            item_type = str(item.get("_type") or "knowledge")
            counts[item_type] = counts.get(item_type, 0) + 1
            name = str(item.get("name") or "").strip()
            if name:
                names.append(name)
        count_text = "，".join(f"{key} {value} 条" for key, value in counts.items())
        name_text = f"；关键命中：{', '.join(names[:8])}" if names else ""
        return f"语义检索命中 {len(items)} 条相关知识（{count_text}）{name_text}"


async def index_project_knowledge(
    db: AsyncSession,
    project_id: int,
    *,
    job_id: Optional[int] = None,
    batch_size: int = 20,
) -> Dict[str, Any]:
    """Compatibility function for callers that previously used knowledge_indexer."""
    service = KnowledgeSemanticIndexService(batch_size=batch_size)
    return await service.index_project_knowledge(db, project_id=project_id, job_id=job_id)

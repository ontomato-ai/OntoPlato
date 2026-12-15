"""
持久化记忆存储服务 - PostgreSQL + pgvector

支持：
1. 多维度记忆存储 (System/User/Project)
2. 三种记忆类型 (Episodic/Semantic/Procedural)
3. 向量检索 (pgvector)
4. 记忆关联
5. 自动归档和清理
"""
import asyncio
import uuid
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass, field
from enum import Enum
import json

from sqlalchemy import String, bindparam, select, and_, or_, func, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert

from app.database import AsyncSessionLocal
from app.models.memory import MemoryModel, MemoryLink, FeedbackModel, SuccessCaseModel
from app.log_config import get_logger

logger = get_logger(__name__)

# memories 表同时承载两类数据：① Agent 长期记忆（retain/recall，用户主动、稀疏、
# 高价值）；② 知识语义索引（source_type=knowledge_semantic_index，由
# knowledge_semantic_indexer 批量镜像业务对象/术语/关系/规则/流程/文档分片，供
# 按 tags=["knowledge"] 过滤的知识检索使用）。② 不是需要注入每轮上下文的「记忆」：
# 实测某项目 3179 条记忆 100% 来自它，其中文档分片平均 1872 字符。Agent 记忆召回
# 显式排除这些 source_type；知识检索按 tag 过滤，不受影响。
KNOWLEDGE_INDEX_SOURCE_TYPE = "knowledge_semantic_index"
EXCLUDED_MEMORY_SOURCE_TYPES = (KNOWLEDGE_INDEX_SOURCE_TYPE,)


class MemoryType(str, Enum):
    """记忆类型"""
    EPISODIC = "episodic"       # 情景记忆
    SEMANTIC = "semantic"        # 语义记忆
    PROCEDURAL = "procedural"     # 过程记忆


class MemoryDimension(str, Enum):
    """记忆维度
    
    长期治理三层：
    - SYSTEM: 系统级知识、规则、成功案例
    - PROJECT: 项目级上下文、决策历史、术语
    - USER: 用户偏好、历史交互
    
    运行时扩展两类：
    - SESSION: 会话工作记忆（临时上下文、即时反馈）
    - CASE: 成功/失败案例沉淀（经验复用）
    """
    SYSTEM = "system"            # 系统维度
    USER = "user"                # 个人维度
    PROJECT = "project"          # 项目维度
    SESSION = "session"          # 会话维度（运行时扩展）
    CASE = "case"                # 案例维度（运行时扩展）


def _runtime_store_namespace(
    *,
    dimension: MemoryDimension,
    user_id: Optional[int],
    project_id: Optional[int],
    session_id: Optional[str],
) -> tuple[str, ...] | None:
    if dimension == MemoryDimension.SYSTEM:
        return ("system", "memory")
    if dimension == MemoryDimension.PROJECT:
        return ("project", str(project_id), "memory") if project_id is not None else None
    if dimension == MemoryDimension.USER:
        return ("user", str(user_id), "memory") if user_id is not None else None
    if dimension == MemoryDimension.SESSION:
        return ("session", str(session_id), "memory") if session_id else None
    if dimension == MemoryDimension.CASE:
        return ("case", str(project_id), "memory") if project_id is not None else ("case", "memory")
    return None


def _runtime_store_value(raw: Any) -> Dict[str, Any] | None:
    value = getattr(raw, "value", raw)
    if not isinstance(value, dict):
        return None
    content = str(value.get("content") or "").strip()
    if not content:
        return None
    return value


# 混合评分里"零信号"的分数地板：向量权重 0.4 与关键词权重 0.3 都没贡献时，
# 分数只剩 相关性(默认 1.0)×0.2 + 项目维度 0.5×0.1 = 0.25。也就是说：
# **分数 ≤ 该地板的命中，说明这次查询既没有语义相近也没有关键词命中**（实测：无关问题
# 5 条命中全是 0.25，相关问题 0.56–0.58）。改上面任一权重都必须同步改这个常量，
# 否则"零信号判定"会失真。
NO_SIGNAL_SCORE_FLOOR = 0.25


@dataclass
class MemoryQuery:
    """记忆查询条件"""
    dimension: Optional[MemoryDimension] = None
    memory_type: Optional[MemoryType] = None
    user_id: Optional[int] = None
    project_id: Optional[int] = None
    query_text: Optional[str] = None
    keywords: Optional[List[str]] = None
    tags: Optional[List[str]] = None
    # 记忆 context JSON 上的**确定性作用域过滤**：`context_equals` 逐键等值（AND），
    # `context_in` 逐键取值集合（AND + IN）。用于把召回限定在某个证据域（某份资料/某个分片/
    # 某一章），而不是全项目平铺——"找依据"最怕找回来一堆语义相似但出处无关的片段。
    # 键与值都走绑定参数，不拼 SQL 字符串。
    context_equals: Optional[Dict[str, Any]] = None
    context_in: Optional[Dict[str, List[Any]]] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    include_archived: bool = False
    limit: int = 10
    offset: int = 0


@dataclass
class RetrievalConfig:
    """检索配置"""
    dimension_weights: Dict[str, float] = field(default_factory=lambda: {
        "system": 0.2,
        "user": 0.3,
        "project": 0.5
    })
    type_weights: Dict[str, float] = field(default_factory=lambda: {
        "episodic": 0.2,
        "semantic": 0.5,
        "procedural": 0.3
    })
    use_vector_search: bool = True
    hybrid_alpha: float = 0.7  # 向量检索权重


class PersistentMemoryStore:
    """持久化记忆存储服务

    使用 PostgreSQL + pgvector 实现：
    1. 关系型存储 (元数据、标签、上下文)
    2. 向量检索 (语义相似度)
    3. 全文检索 (关键词匹配)
    """

    def __init__(self):
        self._initialized = False

    async def initialize(self):
        """初始化向量扩展"""
        if self._initialized:
            return

        async with AsyncSessionLocal() as session:
            try:
                # 启用 pgvector 扩展
                await session.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
                await session.commit()
                logger.info("pgvector extension enabled")
            except Exception as e:
                await session.rollback()
                logger.warning(f"Could not enable pgvector: {e}")

            self._initialized = True

    def _generate_memory_id(self) -> str:
        """生成唯一记忆 ID"""
        return f"mem_{uuid.uuid4().hex[:12]}"

    async def store(
        self,
        dimension: MemoryDimension,
        memory_type: MemoryType,
        content: str,
        user_id: Optional[int] = None,
        project_id: Optional[int] = None,
        context: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        tags: Optional[List[str]] = None,
        source_type: str = "agent",
        source_id: str = "",
        session_id: Optional[str] = None,
        embedding: Optional[List[float]] = None,
        confidence: float = 1.0,
        parent_id: Optional[int] = None,
        knowledge_index: bool = False,
    ) -> str:
        """存储记忆。

        ``knowledge_index=True`` 表示本次写入是**知识语义索引**（``source_type=knowledge_semantic_index``），
        与「长期记忆」是两类用途：记忆机制关闭（``MEMORY_ENABLED=False``）时知识索引仍需工作，
        否则知识提取产出的原文分片永远无法被召回（2026-10-28 修复：此前两者共用一个总开关）。
        """
        from app.config import settings as _settings
        if not bool(getattr(_settings, "MEMORY_ENABLED", False)) and not knowledge_index:
            return None
        await self.initialize()

        memory_id = self._generate_memory_id()

        async with AsyncSessionLocal() as session:
            memory = MemoryModel(
                memory_id=memory_id,
                dimension=dimension.value,
                memory_type=memory_type.value,
                content=content,
                context=context or {},
                extra_data=metadata or {},
                tags=tags or [],
                source_type=source_type,
                source_id=source_id,
                user_id=user_id,
                project_id=project_id,
                session_id=session_id,
                embedding=embedding,
                confidence=confidence,
                parent_id=parent_id,
                created_at=datetime.now(),
                updated_at=datetime.now()
            )

            session.add(memory)
            await session.commit()
            if not knowledge_index:
                await session.refresh(memory)
            logger.info(f"Stored memory: {memory_id}, dimension={dimension.value}, type={memory_type.value}")
            if knowledge_index:
                # 知识语义索引只服务检索，不需要镜像到 LangGraph runtime store。
                # 每片一次镜像写会把这条件变成 98k 次额外写（2026-10-28 真机实测拖慢索引）。
                return memory_id
            await self._mirror_to_runtime_store(
                memory_id=memory_id,
                dimension=dimension,
                memory_type=memory_type,
                content=content,
                user_id=user_id,
                project_id=project_id,
                session_id=session_id,
                context=context or {},
                metadata=metadata or {},
                tags=tags or [],
                source_type=source_type,
                source_id=source_id,
                confidence=confidence,
            )

            return memory_id

    async def store_many(
        self,
        records: List[Dict[str, Any]],
        *,
        knowledge_index: bool = True,
    ) -> List[str]:
        """批量写入知识语义索引（一个 session、一次 commit）。

        逐条 ``store()`` 在 9.8 万片规模下会变成 9.8 万次 commit；知识索引只需要
        "写入 + 可检索"，不需要 runtime store 镜像，因此提供批接口。返回与输入同序的
        memory_id 列表（空记录返回空列表）。
        """
        from app.config import settings as _settings
        if not records:
            return []
        if not bool(getattr(_settings, "MEMORY_ENABLED", False)) and not knowledge_index:
            return []
        await self.initialize()
        memory_ids: List[str] = []
        async with AsyncSessionLocal() as session:
            for record in records:
                memory_id = self._generate_memory_id()
                memory_ids.append(memory_id)
                session.add(MemoryModel(
                    memory_id=memory_id,
                    dimension=str(record.get("dimension") or MemoryDimension.PROJECT.value),
                    memory_type=str(record.get("memory_type") or MemoryType.SEMANTIC.value),
                    content=str(record.get("content") or ""),
                    context=record.get("context") or {},
                    extra_data=record.get("metadata") or {},
                    tags=record.get("tags") or [],
                    source_type=str(record.get("source_type") or "knowledge_semantic_index"),
                    source_id=str(record.get("source_id") or ""),
                    user_id=record.get("user_id"),
                    project_id=record.get("project_id"),
                    session_id=record.get("session_id"),
                    embedding=record.get("embedding"),
                    confidence=float(record.get("confidence") or 1.0),
                    parent_id=record.get("parent_id"),
                    created_at=datetime.now(),
                    updated_at=datetime.now(),
                ))
            await session.commit()
        return memory_ids

    async def _mirror_to_runtime_store(
        self,
        *,
        memory_id: str,
        dimension: MemoryDimension,
        memory_type: MemoryType,
        content: str,
        user_id: Optional[int],
        project_id: Optional[int],
        session_id: Optional[str],
        context: Dict[str, Any],
        metadata: Dict[str, Any],
        tags: List[str],
        source_type: str,
        source_id: str,
        confidence: float,
    ) -> None:
        """Mirror governed memory to LangGraph store for DeepAgents runtime use."""

        try:
            from services.ai_runtime.runtime_store import get_runtime_store

            namespace = _runtime_store_namespace(
                dimension=dimension,
                user_id=user_id,
                project_id=project_id,
                session_id=session_id,
            )
            if namespace is None:
                return
            store = await get_runtime_store()
            await store.aput(
                namespace,
                memory_id,
                {
                    "memory_id": memory_id,
                    "dimension": dimension.value,
                    "memory_type": memory_type.value,
                    "content": content,
                    "context": context,
                    "metadata": metadata,
                    "tags": tags,
                    "source_type": source_type,
                    "source_id": source_id,
                    "user_id": user_id,
                    "project_id": project_id,
                    "session_id": session_id,
                    "confidence": confidence,
                    "deepagents_memory_source": "/memory/AGENTS.md",
                    "runtime_injection": "DeepAgents MemoryMiddleware",
                    "updated_at": datetime.now().isoformat(),
                },
            )
        except Exception as exc:
            logger.warning(f"Could not mirror memory {memory_id} to LangGraph store: {exc}")

    async def _remove_from_runtime_store(
        self,
        *,
        memory_id: str,
        dimension: MemoryDimension,
        user_id: Optional[int],
        project_id: Optional[int],
        session_id: Optional[str],
    ) -> None:
        """Remove inactive governed memory from the LangGraph runtime store."""

        try:
            from services.ai_runtime.runtime_store import get_runtime_store

            namespace = _runtime_store_namespace(
                dimension=dimension,
                user_id=user_id,
                project_id=project_id,
                session_id=session_id,
            )
            if namespace is None:
                return
            store = await get_runtime_store()
            await store.aput(namespace, memory_id, None)
        except Exception as exc:
            logger.warning(f"Could not remove memory {memory_id} from LangGraph store: {exc}")

    async def search_runtime_store(
        self,
        *,
        dimensions: List[MemoryDimension],
        user_id: Optional[int],
        project_id: Optional[int],
        session_id: Optional[str],
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        """Best-effort recall from the native LangGraph store mirrored for DeepAgents."""

        try:
            from services.ai_runtime.runtime_store import get_runtime_store

            store = await get_runtime_store()
        except Exception as exc:
            logger.debug(f"LangGraph runtime memory store unavailable: {exc}")
            return []

        memories: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for dimension in dimensions:
            namespace = _runtime_store_namespace(
                dimension=dimension,
                user_id=user_id,
                project_id=project_id,
                session_id=session_id,
            )
            if namespace is None:
                continue
            try:
                rows = await store.asearch(namespace, limit=max(1, limit))
            except Exception as exc:
                logger.debug(f"Could not list LangGraph memory namespace {namespace}: {exc}")
                continue
            for row in rows or []:
                value = _runtime_store_value(row)
                if value is None:
                    continue
                # 知识语义索引镜像不是「记忆」：同库共存但不参与 Agent 记忆召回
                # （与 MultiDimensionMemoryRetriever 的排除口径保持一致）。
                if str(value.get("source_type") or "").strip() in EXCLUDED_MEMORY_SOURCE_TYPES:
                    continue
                memory_id = str(value.get("memory_id") or getattr(row, "key", "") or "").strip()
                dedupe_key = memory_id or f"{dimension.value}:{value.get('content')}"
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                memories.append({
                    "id": memory_id or dedupe_key,
                    "memory_id": memory_id or dedupe_key,
                    "memory_type": value.get("memory_type") or MemoryType.SEMANTIC.value,
                    "dimension": value.get("dimension") or dimension.value,
                    "domain": value.get("domain"),
                    "content": value.get("content"),
                    "context": value.get("context") or {},
                    "metadata": {
                        **(value.get("metadata") or {}),
                        "runtime_store": True,
                    },
                    "tags": value.get("tags") or [],
                    "source_type": value.get("source_type") or "langgraph_runtime_store",
                    "source_id": value.get("source_id") or memory_id,
                    "user_id": value.get("user_id") or user_id,
                    "project_id": value.get("project_id") or project_id,
                    "session_id": value.get("session_id") or session_id,
                    "confidence": value.get("confidence") or 1.0,
                })
                if len(memories) >= limit:
                    return memories
        return memories

    async def archive_by_source(
        self,
        *,
        project_id: int,
        source_type: str,
        source_id: str,
    ) -> int:
        """Archive active memories for a source before replacing semantic index entries."""
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                update(MemoryModel)
                .where(
                    MemoryModel.project_id == int(project_id),
                    MemoryModel.source_type == source_type,
                    MemoryModel.source_id == source_id,
                    MemoryModel.is_active == True,
                    MemoryModel.is_archived == False,
                )
                .values(
                    is_active=False,
                    is_archived=True,
                    updated_at=datetime.now(),
                )
            )
            await session.commit()
            return int(result.rowcount or 0)

    async def retrieve(
        self,
        query: MemoryQuery,
        embeddings: Optional[List[float]] = None,
        *,
        knowledge_index: bool = False,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """检索记忆 - 使用 pgvector 向量检索 + 关键词混合排序

        混排逻辑：向量分数(0.4) + 关键词(0.3) + 相关性(0.2) + 维度(0.1)

        Args:
            query: 查询条件
            embeddings: 查询向量（用于 pgvector cosine_similarity 检索）
            knowledge_index: 知识语义索引专用读（记忆关闭时仍可读；见 ``store`` 说明）

        Returns:
            (memories, total_count) — 每条记忆附带 hybrid_score 字段
        """
        from app.config import settings as _settings
        if not bool(getattr(_settings, "MEMORY_ENABLED", False)) and not knowledge_index:
            return [], 0
        await self.initialize()

        async with AsyncSessionLocal() as session:
            # 检测数据库类型，pgvector 仅在 PostgreSQL 上可用
            db_dialect = session.get_bind().dialect.name
            use_postgresql = db_dialect == "postgresql"
            use_pgvector = use_postgresql and await self._has_pgvector_extension(session)

            # ================= 构建 WHERE 条件（raw SQL） =================
            conditions: List[str] = []
            params: Dict[str, Any] = {}

            if query.dimension:
                conditions.append("m.dimension = :dimension")
                params["dimension"] = query.dimension.value
            if query.memory_type:
                conditions.append("m.memory_type = :memory_type")
                params["memory_type"] = query.memory_type.value
            if query.user_id:
                conditions.append("m.user_id = :user_id")
                params["user_id"] = query.user_id
            if query.project_id:
                conditions.append("m.project_id = :project_id")
                params["project_id"] = query.project_id
            if not query.include_archived:
                conditions.append("m.is_active = TRUE")
                conditions.append("m.is_archived = FALSE")
            if query.start_time:
                conditions.append("m.created_at >= :start_time")
                params["start_time"] = query.start_time
            if query.end_time:
                conditions.append("m.created_at <= :end_time")
                params["end_time"] = query.end_time

            # 标签过滤（JSONB contains）
            jsonb_bind_params = []
            if query.tags:
                for i, tag in enumerate(query.tags):
                    param_name = f"tag_{i}"
                    conditions.append(f"m.tags::jsonb @> :{param_name}")
                    params[param_name] = [tag]
                    if use_postgresql:
                        jsonb_bind_params.append(bindparam(param_name, type_=JSONB))

            # context 作用域过滤（确定性证据域）：键与值都走绑定参数。
            # `::jsonb ->>` 是 PostgreSQL 语法；非 PG 方言下忽略这两个过滤（向量检索本身也只在 PG 上可用）。
            if use_postgresql and query.context_equals:
                for i, (key, value) in enumerate(query.context_equals.items()):
                    if value in (None, ""):
                        continue
                    key_param = f"ctx_key_{i}"
                    value_param = f"ctx_val_{i}"
                    conditions.append(f"m.context::jsonb ->> :{key_param} = :{value_param}")
                    params[key_param] = str(key)
                    params[value_param] = str(value)
            if use_postgresql and query.context_in:
                for i, (key, values) in enumerate(query.context_in.items()):
                    normalized = [str(item) for item in (values or []) if str(item or "").strip()]
                    if not normalized:
                        continue
                    key_param = f"ctx_in_key_{i}"
                    value_param = f"ctx_in_vals_{i}"
                    # 显式 CAST，避免 asyncpg 把 text[] 当未知类型
                    conditions.append(
                        f"m.context::jsonb ->> :{key_param} = ANY(CAST(:{value_param} AS text[]))"
                    )
                    params[key_param] = str(key)
                    params[value_param] = normalized

            where_clause = " AND ".join(conditions) if conditions else "TRUE"

            # ================= 构建混合评分 SQL =================
            has_vector: bool = (
                use_pgvector
                and embeddings is not None
                and len(embeddings) > 0
            )
            has_text: bool = bool(query.query_text and query.query_text.strip())
            has_keywords: bool = bool(query.keywords)

            score_parts: List[str] = []
            extra_where: List[str] = []

            # --- 1. 向量分数 (权重 0.4) ---
            if has_vector:
                vector_part = (
                    "COALESCE(1.0 - (m.embedding::text::vector <=> CAST(:query_vec AS vector)), 0.0) * 0.4"
                )
                params["query_vec"] = "[" + ",".join(str(float(value)) for value in embeddings) + "]"
                params["query_embedding_dim"] = len(embeddings)
                extra_where.append("m.embedding IS NOT NULL")
                extra_where.append("jsonb_array_length(m.embedding::jsonb) = :query_embedding_dim")
            else:
                vector_part = "0.0"
            score_parts.append(vector_part)

            # --- 2. 关键词分数 (权重 0.3) ---
            if has_text and has_keywords:
                # 组合：ILIKE 全文字段 + 逐关键词匹配
                kw_checks: List[str] = [
                    "CASE WHEN m.content ILIKE :query_text_pat THEN 1.0 ELSE 0.0 END"
                ]
                params["query_text_pat"] = f"%{query.query_text}%"
                for i, kw in enumerate(query.keywords):
                    kw_checks.append(
                        f"CASE WHEN m.content ILIKE :kw_{i} THEN 1.0 ELSE 0.0 END"
                    )
                    params[f"kw_{i}"] = f"%{kw}%"
                kw_sum = " + ".join(kw_checks)
                kw_count = 1 + len(query.keywords)
                keyword_part = f"(({kw_sum}) / {kw_count}) * 0.3"
            elif has_text:
                keyword_part = (
                    "CASE WHEN m.content ILIKE :query_text_pat THEN 1.0 ELSE 0.0 END * 0.3"
                )
                params["query_text_pat"] = f"%{query.query_text}%"
            elif has_keywords:
                kw_checks = []
                for i, kw in enumerate(query.keywords):
                    kw_checks.append(
                        f"CASE WHEN m.content ILIKE :kw_{i} THEN 1.0 ELSE 0.0 END"
                    )
                    params[f"kw_{i}"] = f"%{kw}%"
                kw_sum = " + ".join(kw_checks)
                keyword_part = f"(({kw_sum}) / {len(query.keywords)}) * 0.3"
            else:
                keyword_part = "0.0"
            score_parts.append(keyword_part)

            # --- 3. 相关性分数 (权重 0.2) ---
            # 注意：`relevance_score` 会随访问次数增长，可能 > 1，所以**不能**用总分阈值判断
            # "有没有语义/关键词信号"——必须看分量（这也是返回值里给 vector_score/keyword_score 的原因）。
            relevance_part = "COALESCE(m.relevance_score, 1.0) * 0.2"
            score_parts.append(relevance_part)

            # --- 4. 维度分数 (权重 0.1) ---
            config = RetrievalConfig()
            dim_weights = config.dimension_weights
            score_parts.append(f"""
                CASE m.dimension
                    WHEN 'system' THEN {dim_weights.get('system', 0.2)}
                    WHEN 'user' THEN {dim_weights.get('user', 0.3)}
                    WHEN 'project' THEN {dim_weights.get('project', 0.5)}
                    WHEN 'session' THEN 0.1
                    WHEN 'case' THEN 0.15
                    ELSE 0.0
                END * 0.1
            """)

            total_score = " + ".join(score_parts)
            # 分量随结果返回：调用方据此判断"这条命中到底凭什么来的"（纯地板分 vs 真命中）
            vector_score_expr = f"({vector_part})"
            keyword_score_expr = f"({keyword_part})"

            # ================= 组合最终查询 =================
            final_where = " AND ".join([where_clause] + extra_where)

            # 统计总数
            count_sql = f"SELECT COUNT(*) FROM memories m WHERE {final_where}"
            count_statement = text(count_sql)
            if jsonb_bind_params:
                count_statement = count_statement.bindparams(*jsonb_bind_params)
            count_result = await session.execute(count_statement, params)
            total: int = count_result.scalar() or 0

            # 主查询（按混合分数排序）；分量一并返回，供调用方判断命中来源
            select_sql = f"""
                SELECT m.*,
                       ({total_score}) AS hybrid_score,
                       {vector_score_expr} AS vector_score,
                       {keyword_score_expr} AS keyword_score
                FROM memories m
                WHERE {final_where}
                ORDER BY hybrid_score DESC
                LIMIT :limit OFFSET :offset
            """
            params["limit"] = query.limit
            params["offset"] = query.offset

            select_statement = text(select_sql)
            if has_vector:
                select_statement = select_statement.bindparams(bindparam("query_vec", type_=String))
            if jsonb_bind_params:
                select_statement = select_statement.bindparams(*jsonb_bind_params)
            result = await session.execute(select_statement, params)
            rows = result.fetchall()

            # ================= 构建返回结果 =================
            memory_ids: List[int] = []
            memories: List[Dict[str, Any]] = []
            for row in rows:
                memory_dict = self._row_to_memory_dict(row)
                memories.append(memory_dict)
                memory_ids.append(row.id)

            # 批量更新访问统计
            if memory_ids:
                await session.execute(
                    update(MemoryModel)
                    .where(MemoryModel.id.in_(memory_ids))
                    .values(
                        access_count=MemoryModel.access_count + 1,
                        accessed_at=datetime.now()
                    )
                )
                await session.commit()

            return memories, total

    @staticmethod
    async def _has_pgvector_extension(session) -> bool:
        try:
            result = await session.execute(
                text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')")
            )
            return bool(result.scalar())
        except Exception as exc:
            logger.warning("Could not detect pgvector extension, falling back to keyword memory retrieval: %s", exc)
            return False

    @staticmethod
    def _row_to_memory_dict(row: Any) -> Dict[str, Any]:
        """Map raw SQL rows and ORM-like rows into the public memory dict shape."""
        metadata = getattr(row, "metadata", None)
        if metadata is None:
            metadata = getattr(row, "extra_data", None)
        return {
            "id": row.id,
            "memory_id": row.memory_id,
            "memory_type": row.memory_type,
            "dimension": row.dimension,
            "content": row.content,
            "context": row.context or {},
            "metadata": metadata or {},
            "tags": row.tags or [],
            "source_type": row.source_type,
            "source_id": row.source_id,
            "user_id": row.user_id,
            "project_id": row.project_id,
            "access_count": row.access_count,
            "relevance_score": row.relevance_score,
            "confidence": row.confidence,
            "is_pinned": row.is_pinned,
            "is_active": row.is_active,
            "is_archived": row.is_archived,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            "accessed_at": row.accessed_at.isoformat() if row.accessed_at else None,
            "hybrid_score": float(row.hybrid_score) if row.hybrid_score is not None else 0.0,
            # 分数分量（主查询才带；其他读路径为 None）：判断"这条命中凭什么来的"
            "vector_score": (
                float(row.vector_score)
                if getattr(row, "vector_score", None) is not None
                else None
            ),
            "keyword_score": (
                float(row.keyword_score)
                if getattr(row, "keyword_score", None) is not None
                else None
            ),
        }

    async def get(self, memory_id: str) -> Optional[Dict[str, Any]]:
        """获取单个记忆"""
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                select(MemoryModel).where(MemoryModel.memory_id == memory_id)
            )
            memory = result.scalar_one_or_none()

            if memory:
                memory.access_count += 1
                memory.accessed_at = datetime.now()
                await session.commit()
                return memory.to_dict()

            return None

    async def update(
        self,
        memory_id: str,
        content: Optional[str] = None,
        context: Optional[Dict[str, Any]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        tags: Optional[List[str]] = None,
        is_pinned: Optional[bool] = None,
        embedding: Optional[List[float]] = None
    ) -> bool:
        """更新记忆"""
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                select(MemoryModel).where(MemoryModel.memory_id == memory_id)
            )
            memory = result.scalar_one_or_none()

            if not memory:
                return False

            update_values = {"updated_at": datetime.now()}

            if content is not None:
                update_values["content"] = content
            if context is not None:
                update_values["context"] = context
            if metadata is not None:
                update_values["extra_data"] = metadata
            if tags is not None:
                update_values["tags"] = tags
            if is_pinned is not None:
                update_values["is_pinned"] = is_pinned
            if embedding is not None:
                update_values["embedding"] = embedding

            await session.execute(
                update(MemoryModel)
                .where(MemoryModel.memory_id == memory_id)
                .values(**update_values)
            )
            await session.commit()

            await session.refresh(memory)
            if memory.is_active and not memory.is_archived:
                await self._mirror_to_runtime_store(
                    memory_id=memory.memory_id,
                    dimension=MemoryDimension(memory.dimension),
                    memory_type=MemoryType(memory.memory_type),
                    content=memory.content,
                    user_id=memory.user_id,
                    project_id=memory.project_id,
                    session_id=memory.session_id,
                    context=memory.context or {},
                    metadata=memory.extra_data or {},
                    tags=memory.tags or [],
                    source_type=memory.source_type or "",
                    source_id=memory.source_id or "",
                    confidence=float(memory.confidence or 1.0),
                )
            else:
                await self._remove_from_runtime_store(
                    memory_id=memory.memory_id,
                    dimension=MemoryDimension(memory.dimension),
                    user_id=memory.user_id,
                    project_id=memory.project_id,
                    session_id=memory.session_id,
                )

            logger.info(f"Updated memory: {memory_id}")
            return True

    async def delete(self, memory_id: str, permanent: bool = False) -> bool:
        """删除记忆"""
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                select(MemoryModel).where(MemoryModel.memory_id == memory_id)
            )
            memory = result.scalar_one_or_none()

            if not memory:
                return False

            dimension = MemoryDimension(memory.dimension)
            user_id = memory.user_id
            project_id = memory.project_id
            session_ref = memory.session_id

            if permanent:
                # 硬删除
                await session.delete(memory)
                logger.info(f"Permanently deleted memory: {memory_id}")
            else:
                # 软删除
                memory.is_active = False
                memory.is_archived = True
                logger.info(f"Archived memory: {memory_id}")

            await session.commit()
            await self._remove_from_runtime_store(
                memory_id=memory_id,
                dimension=dimension,
                user_id=user_id,
                project_id=project_id,
                session_id=session_ref,
            )
            return True

    async def archive(
        self,
        days: int = 30,
        dimension: Optional[MemoryDimension] = None,
        memory_type: Optional[MemoryType] = None
    ) -> int:
        """归档旧记忆

        Args:
            days: 归档多少天前的记忆
            dimension: 只归档指定维度
            memory_type: 只归档指定类型

        Returns:
            归档的记忆数量
        """
        await self.initialize()

        cutoff = datetime.now() - timedelta(days=days)
        conditions = [
            MemoryModel.is_active == True,
            MemoryModel.is_archived == False,
            MemoryModel.is_pinned == False,
            MemoryModel.access_count < 3,  # 低访问频率
            MemoryModel.created_at < cutoff
        ]

        if dimension:
            conditions.append(MemoryModel.dimension == dimension.value)
        if memory_type:
            conditions.append(MemoryModel.memory_type == memory_type.value)

        async with AsyncSessionLocal() as session:
            result = await session.execute(
                update(MemoryModel)
                .where(and_(*conditions))
                .values(is_archived=True, is_active=False)
            )
            await session.commit()

            archived_count = result.rowcount
            logger.info(f"Archived {archived_count} old memories")
            return archived_count

    async def link_memories(
        self,
        from_memory_id: str,
        to_memory_id: str,
        link_type: str = "related",
        weight: float = 1.0,
        metadata: Optional[Dict[str, Any]] = None
    ) -> bool:
        """关联记忆"""
        await self.initialize()

        # 获取内存 ID
        async with AsyncSessionLocal() as session:
            from_result = await session.execute(
                select(MemoryModel.id).where(MemoryModel.memory_id == from_memory_id)
            )
            from_id = from_result.scalar_one_or_none()

            to_result = await session.execute(
                select(MemoryModel.id).where(MemoryModel.memory_id == to_memory_id)
            )
            to_id = to_result.scalar_one_or_none()

            if not from_id or not to_id:
                return False

            link_id = f"link_{uuid.uuid4().hex[:12]}"

            link = MemoryLink(
                link_id=link_id,
                from_memory_id=from_id,
                to_memory_id=to_id,
                link_type=link_type,
                weight=weight,
                metadata=metadata or {}
            )

            session.add(link)
            await session.commit()

            logger.info(f"Linked memories: {from_memory_id} -> {to_memory_id}")
            return True

    async def get_related(self, memory_id: str, limit: int = 5) -> List[Dict[str, Any]]:
        """获取关联记忆"""
        async with AsyncSessionLocal() as session:
            # 获取内存 ID
            result = await session.execute(
                select(MemoryModel.id).where(MemoryModel.memory_id == memory_id)
            )
            memory_pk = result.scalar_one_or_none()

            if not memory_pk:
                return []

            # 查询关联
            related_query = select(MemoryModel).join(
                MemoryLink,
                or_(
                    MemoryLink.from_memory_id == memory_pk,
                    MemoryLink.to_memory_id == memory_pk
                )
            ).where(
                MemoryModel.memory_id != memory_id,
                MemoryModel.is_active == True
            ).limit(limit)

            result = await session.execute(related_query)
            related = result.scalars().all()

            return [m.to_dict() for m in related]

    async def consolidate(self, threshold: float = 0.85) -> Dict[str, int]:
        """整合相似记忆

        Args:
            threshold: 相似度阈值

        Returns:
            整合统计
        """
        await self.initialize()

        stats = {
            "scanned": 0,
            "merged": 0,
            "deleted": 0
        }

        async with AsyncSessionLocal() as session:
            # 查找所有活跃记忆
            result = await session.execute(
                select(MemoryModel).where(
                    MemoryModel.is_active == True,
                    MemoryModel.is_archived == False
                )
            )
            all_memories = result.scalars().all()
            stats["scanned"] = len(all_memories)

            # 分组相似的记忆
            groups: Dict[str, List[int]] = {}

            for memory in all_memories:
                # 使用内容前50个字符作为简单指纹
                if len(memory.content) >= 50:
                    key = memory.content[:50].lower()
                    if key not in groups:
                        groups[key] = []
                    groups[key].append(memory.id)

            # 合并每组
            for key, memory_ids in groups.items():
                if len(memory_ids) > 1:
                    # 保留第一个，其他标记为归档
                    primary_id = memory_ids[0]
                    for secondary_id in memory_ids[1:]:
                        await session.execute(
                            update(MemoryModel)
                            .where(MemoryModel.id == secondary_id)
                            .values(
                                is_active=False,
                                is_archived=True,
                                parent_id=primary_id
                            )
                        )
                        stats["merged"] += 1
                        stats["deleted"] += 1

            await session.commit()
            logger.info(f"Consolidated memories: {stats}")
            return stats

    async def get_stats(
        self,
        user_id: Optional[int] = None,
        project_id: Optional[int] = None
    ) -> Dict[str, Any]:
        """获取记忆统计"""
        async with AsyncSessionLocal() as session:
            conditions = [MemoryModel.is_active == True]

            if user_id:
                conditions.append(MemoryModel.user_id == user_id)
            if project_id:
                conditions.append(MemoryModel.project_id == project_id)

            # 按维度统计
            dim_query = select(
                MemoryModel.dimension,
                func.count(MemoryModel.id).label("count")
            ).where(and_(*conditions)).group_by(MemoryModel.dimension)

            dim_result = await session.execute(dim_query)
            by_dimension = {row.dimension: row.count for row in dim_result}

            # 按类型统计
            type_query = select(
                MemoryModel.memory_type,
                func.count(MemoryModel.id).label("count")
            ).where(and_(*conditions)).group_by(MemoryModel.memory_type)

            type_result = await session.execute(type_query)
            by_type = {row.memory_type: row.count for row in type_result}

            # 总数
            total_query = select(func.count(MemoryModel.id)).where(and_(*conditions))
            total_result = await session.execute(total_query)
            total = total_result.scalar() or 0

            return {
                "total": total,
                "by_dimension": by_dimension,
                "by_type": by_type
            }


# 全局实例
memory_store = PersistentMemoryStore()

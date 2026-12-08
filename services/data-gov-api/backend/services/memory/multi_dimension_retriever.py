"""多维度记忆检索 - 五维检索（System/Project/User/Session/Case）。

与真实 MemoryModel / SuccessCaseModel / FailureExperienceModel 集成，
为统一 Harness Agent 上下文组装提供多维度记忆检索能力。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from sqlalchemy import select, func, or_, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from app.models.memory import MemoryModel, SuccessCaseModel, FailureExperienceModel
from app.models.ai_runtime import ConversationMessage, ConversationSession
from app.database import AsyncSessionLocal

logger = get_logger(__name__)

# 向量检索候选上限：只对「该 scope 下最近 N 条 active 记忆」算余弦相似度，
# 避免记忆量增长后每次全量加载 + 全量计算。
_MEMORY_VECTOR_CANDIDATE_LIMIT = 2000

# 知识语义索引在 memories 表里与「Agent 长期记忆」同表共存，但它是知识检索的
# 索引而非需要注入每轮上下文的记忆；排除口径的事实源在 persistent_store。
from services.memory.persistent_store import EXCLUDED_MEMORY_SOURCE_TYPES


def _cosine_similarity(a: Any, b: Any) -> float:
    """两个浮点向量的余弦相似度（维度不一致或非法输入返回 0）。"""
    try:
        left = [float(x) for x in a]
        right = [float(x) for x in b]
    except (TypeError, ValueError):
        return 0.0
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(x * y for x, y in zip(left, right))
    norm_a = math.sqrt(sum(x * x for x in left))
    norm_b = math.sqrt(sum(x * x for x in right))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


async def _embed_texts(texts: List[str]) -> List[List[float]]:
    """复用平台 embedder 生成向量；不可用时抛异常（由调用方回退 ILike）。"""
    from services.memory.embedder import default_embedder

    return await default_embedder.embed(texts)


class MemoryDimension(str, Enum):
    """记忆维度枚举。"""
    SYSTEM = "system"      # 系统级记忆（全局规则、最佳实践）
    PROJECT = "project"    # 项目级记忆（项目特定知识）
    USER = "user"          # 用户级记忆（个人偏好、习惯）
    SESSION = "session"    # 会话级记忆（对话历史、临时上下文）
    CASE = "case"          # 案例记忆（成功案例、失败经验）


class MemoryType(str, Enum):
    """记忆类型枚举。"""
    EPISODIC = "episodic"      # 情景记忆（对话历史、任务执行）
    SEMANTIC = "semantic"      # 语义记忆（知识、概念）
    PROCEDURAL = "procedural"  # 过程记忆（规则、流程）


@dataclass
class MemoryEntry:
    """记忆条目。"""
    id: int
    memory_id: Optional[str]
    dimension: MemoryDimension
    memory_type: MemoryType
    domain: str  # 领域，如 "ontology_modeling", "mapping_rule_design"
    content: str
    embedding: Optional[List[float]] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


@dataclass
class MemorySearchResult:
    """记忆搜索结果。"""
    memories: List[MemoryEntry]
    total: int
    dimension_breakdown: Dict[str, int]


class MultiDimensionMemoryRetriever:
    """多维度记忆检索器。

    支持五维记忆检索（System/Project/User/Session/Case）：
    - System: 查询 memories 表（dimension='system'），全局规则/最佳实践
    - Project: 查询 memories 表（dimension='project'），按 project_id 过滤
    - User: 查询 memories 表（dimension='user'），按 user_id 过滤
    - Session: 查询 conversation_messages 表，按 conversation_id 过滤
    - Case: 查询 success_cases + failure_experiences 表

    三种类型过滤（Episodic/Semantic/Procedural）。
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def search(
        self,
        query_text: str,
        dimensions: Optional[List[MemoryDimension]] = None,
        memory_types: Optional[List[MemoryType]] = None,
        domain: Optional[str] = None,
        limit: int = 10,
        project_id: Optional[int] = None,
        user_id: Optional[int] = None,
        session_id: Optional[str] = None,
    ) -> MemorySearchResult:
        """多维度记忆检索。

        Args:
            query_text: 搜索关键词
            dimensions: 指定维度（不指定则搜索所有维度）
            memory_types: 指定类型（不指定则搜索所有类型）
            domain: 领域过滤（使用 tags JSON 字段匹配）
            limit: 返回数量限制
            project_id: 项目 ID（用于 Project 维度过滤）
            user_id: 用户 ID（用于 User 维度过滤）
            session_id: 会话 ID（用于 Session 维度过滤）

        Returns:
            MemorySearchResult: 搜索结果
        """
        if dimensions is None:
            dimensions = list(MemoryDimension)

        all_memories: List[MemoryEntry] = []
        dimension_breakdown: Dict[str, int] = {}

        for dim in dimensions:
            dim_results = []
            if dim == MemoryDimension.CASE:
                dim_results = await self._search_cases(query_text, limit, project_id, user_id)
            elif dim == MemoryDimension.SESSION:
                # 同时检索 conversation_messages 和 memories 表（双写后 memories 也可能有 session 记忆）
                dim_results = await self._search_session(query_text, limit, session_id)
                if session_id:
                    mem_results = await self._search_memory_table(
                        query_text=query_text,
                        dimension=dim,
                        memory_types=memory_types,
                        domain=domain,
                        limit=limit,
                        project_id=project_id,
                        user_id=user_id,
                        session_id=session_id,
                    )
                    # 合并去重（优先保留 _search_session 结果）
                    existing_ids = {m.id for m in dim_results}
                    for m in mem_results:
                        if m.id not in existing_ids:
                            dim_results.append(m)
                            existing_ids.add(m.id)
            else:
                dim_results = await self._search_memory_table(
                    query_text=query_text,
                    dimension=dim,
                    memory_types=memory_types,
                    domain=domain,
                    limit=limit,
                    project_id=project_id,
                    user_id=user_id,
                )

            if dim_results:
                dimension_breakdown[dim.value] = len(dim_results)
                all_memories.extend(dim_results)

        # 去重并限制总数
        seen = set()
        unique_memories = []
        for m in all_memories:
            key = f"{m.dimension.value}:{m.id}"
            if key not in seen:
                seen.add(key)
                unique_memories.append(m)
                if len(unique_memories) >= limit:
                    break

        return MemorySearchResult(
            memories=unique_memories,
            total=len(unique_memories),
            dimension_breakdown=dimension_breakdown,
        )

    async def _search_memory_table(
        self,
        query_text: str,
        dimension: MemoryDimension,
        memory_types: Optional[List[MemoryType]] = None,
        domain: Optional[str] = None,
        limit: int = 10,
        project_id: Optional[int] = None,
        user_id: Optional[int] = None,
        session_id: Optional[str] = None,
    ) -> List[MemoryEntry]:
        """从 memories 表检索（System/Project/User/Session 维度）。

        有 query 时优先向量检索（embedding 余弦相似度），embedder 不可用或
        无向量命中时回退 ILIKE 关键词；无 query 时返回该 scope 下最近记忆。
        """
        conditions = [
            MemoryModel.dimension == dimension.value,
            MemoryModel.is_active == True,
            MemoryModel.is_archived == False,
        ]

        # 排除知识语义索引行：同表共存但不是「记忆」，见模块顶部说明。
        conditions.append(
            or_(
                MemoryModel.source_type.is_(None),
                MemoryModel.source_type.notin_(EXCLUDED_MEMORY_SOURCE_TYPES),
            )
        )

        # 类型过滤
        if memory_types:
            conditions.append(
                MemoryModel.memory_type.in_([t.value for t in memory_types])
            )

        # 项目过滤（仅 project 维度）
        if dimension == MemoryDimension.PROJECT and project_id is not None:
            conditions.append(MemoryModel.project_id == project_id)

        # 用户过滤（仅 user 维度）
        if dimension == MemoryDimension.USER and user_id is not None:
            conditions.append(MemoryModel.user_id == user_id)

        # 会话过滤（仅 session 维度）
        if dimension == MemoryDimension.SESSION and session_id is not None:
            conditions.append(MemoryModel.session_id == session_id)

        # 候选查询：不带文本过滤（文本匹配交给向量/ILIKE 兜底），限制候选规模。
        base_query = (
            select(MemoryModel)
            .where(and_(*conditions))
            .order_by(
                MemoryModel.is_pinned.desc(),
                MemoryModel.access_count.desc(),
                MemoryModel.relevance_score.desc(),
                MemoryModel.created_at.desc(),
            )
            .limit(_MEMORY_VECTOR_CANDIDATE_LIMIT)
        )
        result = await self.db.execute(base_query)
        rows = result.scalars().all()
        if not rows:
            return []

        if query_text:
            # 1) 向量检索（优先）
            vector_rows = await self._vector_search(rows, query_text, limit)
            if vector_rows:
                return self._memory_entries(vector_rows, domain)
            # 2) ILIKE 关键词兜底
            ilike_rows = [
                row
                for row in rows
                if query_text.lower() in (row.content or "").lower()
            ]
            if ilike_rows:
                return self._memory_entries(ilike_rows[:limit], domain)
            # query 非空但向量/关键词都未命中：返回空（保持语义，不硬凑）。
            return []

        # 无 query：返回该 scope 下最近记忆。
        return self._memory_entries(rows[:limit], domain)

    async def _vector_search(
        self,
        rows: List[MemoryModel],
        query_text: str,
        limit: int,
    ) -> List[MemoryModel]:
        """对候选记忆做 embedding 余弦相似度排序；embedder 不可用时返回空。"""
        try:
            vectors = await _embed_texts([query_text])
        except Exception as exc:
            logger.warning("memory vector search unavailable, falling back to ILIKE: %s", exc)
            return []
        if not vectors or not vectors[0]:
            return []
        query_vec = vectors[0]
        scored: List[tuple[float, MemoryModel]] = []
        for row in rows:
            if not row.embedding:
                continue
            similarity = _cosine_similarity(query_vec, row.embedding)
            if similarity > 0.0:
                scored.append((similarity, row))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [row for _similarity, row in scored[:limit]]

    @staticmethod
    def _memory_entries(rows: List[MemoryModel], domain: Optional[str]) -> List[MemoryEntry]:
        """把 ORM 行投影为 MemoryEntry（从 tags 提取 domain）。"""
        entries: List[MemoryEntry] = []
        for row in rows:
            resolved_domain = domain or ""
            if row.tags:
                for tag in row.tags:
                    if isinstance(tag, str) and tag.startswith("domain:"):
                        resolved_domain = tag.split(":", 1)[1]
                        break

            entries.append(MemoryEntry(
                id=row.id,
                memory_id=row.memory_id,
                dimension=MemoryDimension(row.dimension),
                memory_type=MemoryType(row.memory_type),
                domain=resolved_domain,
                content=row.content or "",
                embedding=row.embedding,
                metadata=row.extra_data or {},
                created_at=row.created_at,
                updated_at=row.updated_at,
            ))
        return entries

    async def _search_session(
        self,
        query_text: str,
        limit: int,
        session_id: Optional[str] = None,
    ) -> List[MemoryEntry]:
        """从 conversation_messages 表检索会话记忆。"""
        if not session_id:
            # 无 session_id 时不检索会话记忆
            return []

        # 先通过 conversation_id 找到会话的 PK
        conv_result = await self.db.execute(
            select(ConversationSession.id).where(
                ConversationSession.conversation_id == session_id
            )
        )
        conv_pk = conv_result.scalar_one_or_none()
        if not conv_pk:
            return []

        conditions = [
            ConversationMessage.conversation_pk_id == conv_pk,
        ]

        if query_text:
            conditions.append(
                ConversationMessage.content.ilike(f"%{query_text}%")
            )

        query = (
            select(ConversationMessage)
            .where(and_(*conditions))
            .order_by(ConversationMessage.created_at.desc())
            .limit(limit)
        )

        result = await self.db.execute(query)
        rows = result.scalars().all()

        entries = []
        for i, row in enumerate(rows):
            entries.append(MemoryEntry(
                id=row.id,
                memory_id=f"message:{row.message_id or row.id}",
                dimension=MemoryDimension.SESSION,
                memory_type=MemoryType.EPISODIC,
                domain="conversation",
                content=row.content or "",
                embedding=None,
                metadata={
                    "role": row.role,
                    "message_type": row.message_type,
                    "message_id": row.message_id,
                },
                created_at=row.created_at,
                updated_at=row.created_at,
            ))

        return entries

    async def _search_cases(
        self,
        query_text: str,
        limit: int,
        project_id: Optional[int] = None,
        user_id: Optional[int] = None,
    ) -> List[MemoryEntry]:
        """从 success_cases 和 failure_experiences 表检索案例记忆。"""
        entries: List[MemoryEntry] = []

        # 成功案例
        success_conditions = [SuccessCaseModel.is_active == True]
        if query_text:
            success_conditions.append(
                or_(
                    SuccessCaseModel.title.ilike(f"%{query_text}%"),
                    SuccessCaseModel.description.ilike(f"%{query_text}%"),
                )
            )
        if project_id is not None:
            success_conditions.append(SuccessCaseModel.project_id == project_id)
        if user_id is not None:
            success_conditions.append(SuccessCaseModel.user_id == user_id)

        success_query = (
            select(SuccessCaseModel)
            .where(and_(*success_conditions))
            .order_by(
                SuccessCaseModel.success_count.desc(),
                SuccessCaseModel.quality_score.desc(),
            )
            .limit(max(1, limit // 2))
        )
        success_result = await self.db.execute(success_query)
        for row in success_result.scalars().all():
            entries.append(MemoryEntry(
                id=row.id,
                memory_id=f"success_case:{row.case_id or row.id}",
                dimension=MemoryDimension.CASE,
                memory_type=MemoryType.EPISODIC,
                domain=row.case_type or "general",
                content=f"[成功案例] {row.title}: {row.description or ''}",
                embedding=None,
                metadata={
                    "case_type": row.case_type,
                    "case_id": row.case_id,
                    "quality_score": row.quality_score,
                    "success_count": row.success_count,
                    "is_success": True,
                },
                created_at=row.created_at,
                updated_at=row.updated_at,
            ))

        # 失败经验
        fail_conditions = [FailureExperienceModel.is_active == True]
        if query_text:
            fail_conditions.append(
                or_(
                    FailureExperienceModel.title.ilike(f"%{query_text}%"),
                    FailureExperienceModel.description.ilike(f"%{query_text}%"),
                )
            )
        if project_id is not None:
            fail_conditions.append(FailureExperienceModel.project_id == project_id)
        if user_id is not None:
            fail_conditions.append(FailureExperienceModel.user_id == user_id)

        fail_query = (
            select(FailureExperienceModel)
            .where(and_(*fail_conditions))
            .order_by(
                FailureExperienceModel.occurrence_count.desc(),
            )
            .limit(max(1, limit // 2))
        )
        fail_result = await self.db.execute(fail_query)
        for row in fail_result.scalars().all():
            entries.append(MemoryEntry(
                id=row.id,
                memory_id=f"failure_experience:{row.experience_id or row.id}",
                dimension=MemoryDimension.CASE,
                memory_type=MemoryType.EPISODIC,
                domain=row.case_type or "general",
                content=f"[失败经验] {row.title}: {row.description or ''} (根因: {row.root_cause or '未知'})",
                embedding=None,
                metadata={
                    "case_type": row.case_type,
                    "experience_id": row.experience_id,
                    "error_type": row.error_type,
                    "root_cause": row.root_cause,
                    "suggested_fix": row.suggested_fix,
                    "occurrence_count": row.occurrence_count,
                    "is_success": False,
                },
                created_at=row.created_at,
                updated_at=row.updated_at,
            ))

        return entries

    async def get_context_summary(
        self,
        query_text: str,
        project_id: Optional[int] = None,
        user_id: Optional[int] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """获取记忆上下文摘要（用于 AI 决策）。

        返回结构化的五维记忆上下文：
        - system_rules: 系统规则/最佳实践
        - project_knowledge: 项目特定知识
        - user_preferences: 用户偏好
        - session_context: 会话历史摘要
        - related_cases: 相关成功/失败案例
        """
        # 1. 系统级记忆（全局规则、最佳实践）
        system_result = await self.search(
            query_text=query_text,
            dimensions=[MemoryDimension.SYSTEM],
            memory_types=[MemoryType.PROCEDURAL, MemoryType.SEMANTIC],
            limit=3,
        )

        # 2. 项目级记忆
        project_result = await self.search(
            query_text=query_text,
            dimensions=[MemoryDimension.PROJECT],
            memory_types=[MemoryType.SEMANTIC, MemoryType.PROCEDURAL],
            project_id=project_id,
            limit=5,
        ) if project_id else MemorySearchResult(memories=[], total=0, dimension_breakdown={})

        # 3. 用户级记忆（个人偏好、习惯）
        user_result = await self.search(
            query_text=query_text,
            dimensions=[MemoryDimension.USER],
            memory_types=[MemoryType.PROCEDURAL, MemoryType.EPISODIC],
            user_id=user_id,
            limit=3,
        ) if user_id else MemorySearchResult(memories=[], total=0, dimension_breakdown={})

        # 4. 会话级记忆（最近对话历史）
        session_result = await self.search(
            query_text=query_text,
            dimensions=[MemoryDimension.SESSION],
            session_id=session_id,
            limit=5,
        ) if session_id else MemorySearchResult(memories=[], total=0, dimension_breakdown={})

        # 5. 案例记忆（成功/失败经验）
        case_result = await self.search(
            query_text=query_text,
            dimensions=[MemoryDimension.CASE],
            limit=4,
            project_id=project_id,
        )

        return {
            "system_rules": [
                {
                    "content": m.content,
                    "domain": m.domain,
                    "type": m.memory_type.value,
                }
                for m in system_result.memories
            ],
            "project_knowledge": [
                {
                    "content": m.content,
                    "domain": m.domain,
                    "type": m.memory_type.value,
                }
                for m in project_result.memories
            ],
            "user_preferences": [
                {
                    "content": m.content,
                    "domain": m.domain,
                    "type": m.memory_type.value,
                }
                for m in user_result.memories
            ],
            "session_context": [
                {
                    "content": m.content,
                    "role": m.metadata.get("role", "unknown"),
                }
                for m in session_result.memories
            ],
            "related_cases": [
                {
                    "content": m.content,
                    "case_type": m.metadata.get("case_type", ""),
                    "success": m.metadata.get("is_success", True),
                    "lessons": (
                        [m.metadata.get("root_cause", "")]
                        if not m.metadata.get("is_success", True)
                        else []
                    ),
                }
                for m in case_result.memories
            ],
            "summary": {
                "system_count": system_result.total,
                "project_count": project_result.total,
                "user_count": user_result.total,
                "session_count": session_result.total,
                "case_count": case_result.total,
            },
        }

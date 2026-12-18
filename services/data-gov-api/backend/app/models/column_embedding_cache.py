"""列语义文本的嵌入向量缓存（表间关系线索扫描的语义召回预热）。

语义召回要嵌入最多 800 条列语义文本；实测 411 条文本的远端嵌入调用
约 102 秒，占单次扫描耗时的 99%（确定性值重叠采样仅约 1 秒）。同一项目的
Schema 与列说明在结构识别之间是稳定的，因此把向量按「文本 + 模型签名」缓存，
首次预热后后续扫描只做缓存命中，扫描耗时回落到采样量级。

缓存只存列语义文本的向量，不存业务数据值；文本键用 sha256，避免把原始
字段说明直接当主键写库。
"""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import Column, DateTime, Index, Integer, JSON, String, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import Base
from app.time_utils import utc_now

CACHE_VERSION = "column_semantic_text/v1"


class ColumnEmbeddingCache(Base):
    """列语义文本 → 嵌入向量 的持久缓存。"""

    __tablename__ = "column_embedding_cache"

    id = Column(Integer, primary_key=True, autoincrement=True)
    # 列语义文本的稳定哈希（含文本口径版本）
    text_hash = Column(String(64), nullable=False)
    # 嵌入模型签名：换模型即换缓存空间，避免维度/语义错配
    model_signature = Column(String(160), nullable=False)
    # 命中次数，便于运维判断缓存价值
    hit_count = Column(Integer, default=0, nullable=False)
    vector = Column(JSON, nullable=False)
    dimensions = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=utc_now, nullable=False)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now, nullable=False)

    __table_args__ = (
        Index(
            "uq_column_embedding_cache_text_model",
            "text_hash",
            "model_signature",
            unique=True,
        ),
    )


def semantic_text_hash(text: str) -> str:
    """列语义文本的稳定哈希键（含缓存版本，文本口径变更时自动失效）。"""
    digest = hashlib.sha256()
    digest.update(CACHE_VERSION.encode("utf-8"))
    digest.update(b"\x1f")
    digest.update(str(text or "").encode("utf-8"))
    return digest.hexdigest()


def model_signature(provider: str, model: str, dimensions: Any = None) -> str:
    """嵌入模型的稳定签名；换模型即换缓存空间，避免维度/语义错配。"""
    parts = [
        str(provider or "auto").strip().lower(),
        str(model or "default").strip().lower(),
        str(dimensions if dimensions is not None else "").strip(),
    ]
    return "|".join(parts)[:160]


def resolve_embedding_signature() -> str:
    """解析当前生效的嵌入模型签名（不含维度）。

    不能把 `default_embedder.dimensions` 算进签名：它在首次成功嵌入后会被
    就地改写（配置默认值 → 实际维度），导致同一模型前后两次算出不同签名、
    缓存永远不命中（实测 1536 → 1024）。维度只作为缓存行属性记录，不参与键。
    """
    from services.platform_model_runtime import (
        get_current_platform_domain_id,
        get_current_platform_embedding_model,
        is_platform_model_mode,
    )

    if is_platform_model_mode():
        domain_id = get_current_platform_domain_id()
        embedding_model = get_current_platform_embedding_model()
        if not domain_id or not embedding_model:
            return ""
        return model_signature(f"platform:{domain_id}", embedding_model)

    provider = ""
    model = ""
    try:  # 已配置的 embedding 场景 provider/model 才是稳定事实源
        from utils.llm.manager import llm_manager

        name = llm_manager._select_embedding_provider(None)
        if name:
            provider = str(name)
            config = llm_manager._providers.get(name)
            model = str(getattr(config, "model", "") or "")
    except Exception:  # noqa: BLE001 - 解析失败时退回嵌入器自身属性
        provider = ""
        model = ""
    if not provider:
        try:
            import importlib

            embedder = importlib.import_module("services.memory.embedder").default_embedder
            provider = str(getattr(embedder, "provider", "") or "auto")
            model = str(getattr(embedder, "model", "") or "default")
        except Exception:  # noqa: BLE001
            provider, model = "auto", "default"
    return model_signature(provider, model or "default")


async def load_cached_vectors(
    db: AsyncSession,
    *,
    text_hashes: list[str],
    signature: str,
) -> dict[str, list[float]]:
    """按文本哈希批量读取缓存向量；缺失的键不出现在返回结果里。"""
    if not text_hashes or not str(signature or "").strip():
        return {}
    rows = (
        await db.execute(
            select(
                ColumnEmbeddingCache.text_hash,
                ColumnEmbeddingCache.vector,
            ).where(
                ColumnEmbeddingCache.model_signature == signature,
                ColumnEmbeddingCache.text_hash.in_(list(dict.fromkeys(text_hashes))),
            )
        )
    ).all()
    cached: dict[str, list[float]] = {}
    for text_hash, vector in rows:
        if isinstance(vector, list) and vector:
            cached[str(text_hash)] = [float(item) for item in vector]
    return cached


async def store_vectors(
    db: AsyncSession,
    *,
    signature: str,
    vectors_by_hash: dict[str, list[float]],
) -> int:
    """幂等写入缓存向量；同键只刷新向量与维度，不重复插入。"""
    if not str(signature or "").strip():
        return 0
    payload = [
        {
            "text_hash": text_hash,
            "model_signature": signature,
            "vector": [float(item) for item in vector],
            "dimensions": len(vector),
        }
        for text_hash, vector in vectors_by_hash.items()
        if text_hash and isinstance(vector, list) and vector
    ]
    if not payload:
        return 0
    statement = pg_insert(ColumnEmbeddingCache).values(payload)
    statement = statement.on_conflict_do_update(
        index_elements=[
            ColumnEmbeddingCache.text_hash,
            ColumnEmbeddingCache.model_signature,
        ],
        set_={
            "vector": statement.excluded.vector,
            "dimensions": statement.excluded.dimensions,
            "updated_at": utc_now(),
        },
    )
    await db.execute(statement)
    return len(payload)

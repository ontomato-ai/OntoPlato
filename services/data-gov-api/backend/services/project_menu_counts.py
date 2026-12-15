"""项目左栏菜单统计（合并计数）。

背景（用户 2026-10-19）：左栏「资料库 / 数据源 / 知识资产 / 问数语义」四个数字原来由前端并发打
7 个接口取数；其中知识资产用的 4 个列表接口**不认 limit**（返回完整知识目录 + 证据/采纳信息），
本体/知识规模一大，单次刷新就是几百 KB 到几 MB 的下载 + 序列化。切项目想快、又要扛多用户，
必须换成「一次请求 + 只做 COUNT」的轻量口径。

约束：
  - 口径必须与各模块页面一致（不能为了快另造一个数）：
      · library     = 资料库面板同一服务 `search_project_context_resources(file/artifact, limit=100)` 的条数
      · datasources = 数据源树同一过滤 `is_catalog_datasource` 后的条数
      · knowledge   = 对象 + 术语 + 规则 + 关系，排除「来源已删」的派生产物（与知识列表一致）
      · analytics   = 问数语义资产（term/rule/metric 三类，与列表接口一致）
  - 多用户：进程内按项目做**短 TTL 缓存**（默认 3s，可用环境变量
    `PROJECT_MENU_COUNTS_CACHE_SECONDS` 覆盖），同一项目并发请求合并成一次计算；
    前端在用户操作后（上传/AI 完成）用 `fresh=true` 绕过缓存，保证及时性。
  - 缓存只存纯数据 dict，不跨会话共享 ORM 对象；权限校验仍由路由每请求执行。
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AnalyticsSemanticAsset,
    DataSource,
    KnowledgeObject,
    KnowledgeRelation,
    KnowledgeRule,
    KnowledgeTerm,
)
from services.ai_runtime.project_context_resources import (
    search_project_context_resources,
)
from services.datasource_catalog import is_catalog_datasource
from services.knowledge_source_lifecycle import (
    exclude_removed_origin,
    removed_extraction_job_ids,
)

# 与 `app/api/analytics_semantics.py::VALID_ASSET_TYPES` 同口径（改一处必须同步另一处）。
ANALYTICS_ASSET_TYPES = ("term", "rule", "metric")

DEFAULT_CACHE_SECONDS = 3.0
_MAX_CACHE_ENTRIES = 500

# project_id -> (computed_at_monotonic, counts)
_counts_cache: dict[int, tuple[float, dict[str, int]]] = {}
_compute_locks: dict[int, asyncio.Lock] = {}


def _cache_ttl_seconds() -> float:
    raw = str(os.getenv("PROJECT_MENU_COUNTS_CACHE_SECONDS", "") or "").strip()
    if not raw:
        return DEFAULT_CACHE_SECONDS
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_CACHE_SECONDS
    return max(0.0, min(value, 60.0))


def reset_project_menu_counts_cache() -> None:
    """单测/排障用：清空进程内缓存与锁。"""
    _counts_cache.clear()
    _compute_locks.clear()


def _prune_cache(now: float) -> None:
    if len(_counts_cache) <= _MAX_CACHE_ENTRIES:
        return
    ttl = _cache_ttl_seconds()
    stale = [
        project_id
        for project_id, (computed_at, _) in _counts_cache.items()
        if now - computed_at > max(ttl * 4, 60.0)
    ]
    for project_id in stale:
        _counts_cache.pop(project_id, None)
        _compute_locks.pop(project_id, None)


async def _count_project_datasources(db: AsyncSession, project_id: int) -> int:
    """与数据源树同口径：只要「正常业务数据源」，排除仅作结构/语义材料的隐藏行。"""
    rows = (
        await db.execute(
            select(DataSource.id, DataSource.config).where(
                DataSource.project_id == project_id
            )
        )
    ).all()
    return sum(1 for _row_id, config in rows if is_catalog_datasource(config))


async def _count_project_knowledge(db: AsyncSession, project_id: int) -> int:
    """知识资产 = 对象 + 术语 + 规则 + 关系；排除来源已删的派生产物。"""
    removed_job_ids = await removed_extraction_job_ids(db, project_id=int(project_id))
    total = 0
    for model in (KnowledgeObject, KnowledgeTerm, KnowledgeRule, KnowledgeRelation):
        total += int(
            (
                await db.scalar(
                    select(func.count(model.id)).where(
                        model.project_id == project_id,
                        exclude_removed_origin(model.created_from_job_id, removed_job_ids),
                    )
                )
            )
            or 0
        )
    return total


async def _count_project_analytics(db: AsyncSession, project_id: int) -> int:
    return int(
        (
            await db.scalar(
                select(func.count(AnalyticsSemanticAsset.id)).where(
                    AnalyticsSemanticAsset.project_id == project_id,
                    AnalyticsSemanticAsset.asset_type.in_(ANALYTICS_ASSET_TYPES),
                )
            )
        )
        or 0
    )


async def _compute_project_menu_counts(
    db: AsyncSession, project_id: int
) -> dict[str, int]:
    # 资料库与面板共用同一服务/上限：数字与「共 N 项」保持一致。
    library_payload = await search_project_context_resources(
        db,
        project_id=int(project_id),
        query="",
        resource_types=["file", "artifact"],
        limit_per_type=100,
    )
    library = len(library_payload.get("resources") or [])
    datasources = await _count_project_datasources(db, project_id)
    knowledge = await _count_project_knowledge(db, project_id)
    analytics = await _count_project_analytics(db, project_id)
    return {
        "library": int(library),
        "datasources": int(datasources),
        "knowledge": int(knowledge),
        "analytics": int(analytics),
    }


async def get_project_menu_counts(
    db: AsyncSession,
    project_id: int,
    *,
    fresh: bool = False,
) -> dict[str, Any]:
    """返回项目左栏统计（带短 TTL 缓存）。

    :param fresh: 用户刚写过数据（上传 / AI 完成）时传 True，跳过缓存立即重算。
    """
    pid = int(project_id)
    ttl = _cache_ttl_seconds()
    now = time.monotonic()
    if not fresh and ttl > 0:
        cached = _counts_cache.get(pid)
        if cached and (now - cached[0]) <= ttl:
            return {"counts": dict(cached[1]), "cached": True}

    lock = _compute_locks.setdefault(pid, asyncio.Lock())
    async with lock:
        # 等锁期间可能已有别的请求算完（多用户同项目并发），命中就直接复用。
        if not fresh and ttl > 0:
            cached = _counts_cache.get(pid)
            if cached and (time.monotonic() - cached[0]) <= ttl:
                return {"counts": dict(cached[1]), "cached": True}
        counts = await _compute_project_menu_counts(db, pid)
        computed_at = time.monotonic()
        _counts_cache[pid] = (computed_at, dict(counts))
        _prune_cache(computed_at)
        return {"counts": counts, "cached": False}


__all__ = [
    "ANALYTICS_ASSET_TYPES",
    "get_project_menu_counts",
    "reset_project_menu_counts_cache",
]

"""确定性的表间关系线索扫描服务。

只扫线索、不建关系：对项目内结构化表做有界采样，按列对计算值重叠率、
目标唯一性与类型兼容性，输出带依据的关系线索池。线索仍需由 Agent 结合业务语义
判断，并统一通过 verify_relationship_candidates 做受控样本核验；本服务不使用
LLM，也不按 ID 后缀、表名或字段名相似度生成线索——只依据真实样本值重叠。
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DataSource, TableSchema
from services.datasource_types import DOCUMENT_SOURCE_TYPES

logger = logging.getLogger(__name__)

DEFAULT_SAMPLE_SIZE = 200
MAX_SAMPLE_SIZE = 1000
# 单次扫描覆盖的表数上限。**它只是安全阀，不是覆盖率工具**：真机 409（100 张表 / 8070 字段）
# 曾因这里写死 80 而只扫 80 张表，完成校验的 `source_relationship_analysis_truncated` 告警
# 因此常驻、"跨表关系可能漏报"。当前 100 表项目不再被排除；真正会先撞上的约束是下面的
# 列对预算（100 表 × ~83 列 ≈ 6900 万列对，20 万预算只覆盖 ~0.3%），见 `pairs_budget` 与
# 返回里的 `truncation_hint`。
MAX_TABLES = 400
MAX_COLUMNS_PER_TABLE = 160
# 列对枚举上限：这是「覆盖是否完整」的真实指标（截断即代表部分列对没做过比较）。
# 2026-09-13 从 4000 提到 200000：4000 对 23 表 / 382 列的项目只覆盖 ~2.9%，
# 于是每个多表项目的扫描都必然被截断、门禁永久挂一条「截断」告警。列级派生量
# 预计算后单次比较只剩集合求交，200000 对的开销是秒级且与样本量解耦。
# 2026-10-12：允许调用方按需提高（`max_pairs`），但设硬顶避免病态耗时。
MAX_PAIRS_EVALUATED = 200_000
MAX_PAIRS_CEILING = 5_000_000
MAX_TOTAL_CANDIDATES = 200


def relationship_truncation_hint(summary: Mapping[str, Any] | None) -> str:
    """把「线索扫描被截断」翻成**可执行的下一步**（纯函数，服务/工具适配器/完成校验共用一份）。

    为什么要有它：只报"被截断"会让调用方（与人）以为"本项目关系就这么多"。真正的出路有两条，
    都必须写出来——按业务域/表簇分批（`table_names` 已支持）或提高列对预算（`max_pairs`）。
    """
    info = dict(summary or {})
    if not (info.get("tables_truncated") or info.get("pairs_truncated")):
        return ""
    reasons: list[str] = []
    if info.get("tables_truncated"):
        reasons.append(f"表数量超单次上限（只扫了 {int(info.get('tables_scanned') or info.get('table_count') or 0)} 张）")
    if info.get("pairs_truncated"):
        reasons.append(
            "列对枚举达预算（已评估 "
            f"{int(info.get('pairs_evaluated') or 0)} / {int(info.get('pairs_budget') or 0) or MAX_PAIRS_EVALUATED} 对）"
        )
    return (
        "；".join(reasons)
        + "：跨表关系可能有漏报。两条出路——① 按业务域/表簇分批扫描（传 table_names，单批 ≤ "
        f"{MAX_TABLES} 表）后合并结果；② 显式提高 max_pairs（硬顶 {MAX_PAIRS_CEILING}）换取更全覆盖，代价是耗时。"
    )
# 候选池单次回传给模型的默认/上限条数：整池（可达数百条）会放大后续
# 每一次 LLM 往返的 prompt，改为落库 + 分页，默认只回 Top-N。
DEFAULT_CANDIDATE_PAGE_SIZE = 20
MAX_CANDIDATE_PAGE_SIZE = 200
MIN_OVERLAP_RATE = 0.05
MAX_SEMANTIC_COLUMNS = 800
DEFAULT_SEMANTIC_THRESHOLD = 0.78
DEFAULT_SEMANTIC_TOP_K = 5

# 采样并发：每张表独立会话，避免共享 AsyncSession 的并发限制。
# 文件源在本地库、收益小；在线关系型/API 源是远端往返，并发收益明显。
SAMPLE_CONCURRENCY = 6
# 语义召回嵌入并发：远端嵌入按 32 条/批串行会累积成分钟级。
EMBED_BATCH_SIZE = 32
EMBED_CONCURRENCY = 4

_IDENTIFIER_VALUE_RE = re.compile(r"^[A-Za-z0-9._:/\-]+$")


def _column_semantic_text(
    column: dict[str, Any],
    *,
    table_name: str,
    table_comment: str,
) -> str:
    name = str(column.get("name") or "").strip()
    display_name = str(
        column.get("display_name") or column.get("semantic_name") or ""
    ).strip()
    description = str(
        column.get("semantic_description") or column.get("comment") or ""
    ).strip()
    unique_parts: list[str] = []
    for part in (table_comment, table_name, display_name, name, description):
        part = str(part or "").strip()
        if part and part not in unique_parts:
            unique_parts.append(part)
    return " ".join(unique_parts)


def _cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = sum(a * a for a in left) ** 0.5
    right_norm = sum(b * b for b in right) ** 0.5
    if not left_norm or not right_norm:
        return 0.0
    return dot / (left_norm * right_norm)


async def _embed_texts_concurrently(
    embedder: Any,
    texts: list[str],
) -> list[list[float]]:
    """按固定批次并发嵌入，保持返回顺序与输入一致。

    远端嵌入单批约数秒；串行 13 批会累积成分钟级，这里是画像耗时的主要来源。
    """
    if not texts:
        return []
    batches = [
        texts[index : index + EMBED_BATCH_SIZE]
        for index in range(0, len(texts), EMBED_BATCH_SIZE)
    ]
    semaphore = asyncio.Semaphore(max(1, EMBED_CONCURRENCY))

    async def _run(batch: list[str]) -> list[list[float]]:
        async with semaphore:
            return await embedder.embed(batch)

    results = await asyncio.gather(*(_run(batch) for batch in batches))
    vectors: list[list[float]] = []
    for chunk in results:
        vectors.extend(chunk)
    return vectors


async def _semantic_candidate_pass(
    db: AsyncSession,
    *,
    tables: list[dict[str, Any]],
    columns_by_table: dict[tuple[int, str], list[dict[str, Any]]],
    threshold: float,
    top_k: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """列语义向量召回：优先命中持久缓存，未命中部分并发嵌入后回写；不可用时优雅降级。"""
    # services.memory.embedder 的模块名会被包内 embedder 实例遮蔽，
    # 统一用 importlib 取真实模块，避免取到实例。
    import importlib

    from services.platform_model_runtime import (
        is_platform_model_mode,
        platform_domain_scope,
        resolve_domain_embedding_model_name,
        resolve_verified_domain_id,
    )

    platform_domain_id = None
    platform_embedding_model = None
    if is_platform_model_mode():
        platform_domain_id = await resolve_verified_domain_id(db, project_id=int(project_id))
        platform_embedding_model = await resolve_domain_embedding_model_name(platform_domain_id)

    with platform_domain_scope(
        platform_domain_id,
        embedding_model=platform_embedding_model,
    ):
        return await _warm_column_embeddings_scoped(
            db,
            project_id=project_id,
            datasource_ids=datasource_ids,
        )


async def _warm_column_embeddings_scoped(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: list[int] | None = None,
) -> dict[str, Any]:
    from app.models.column_embedding_cache import (
        load_cached_vectors,
        resolve_embedding_signature,
        semantic_text_hash,
        store_vectors,
    )

    embedder_module = importlib.import_module("services.memory.embedder")
    default_embedder = embedder_module.default_embedder
    EmbeddingUnavailableError = embedder_module.EmbeddingUnavailableError

    items: list[dict[str, Any]] = []
    for table in tables:
        for column in columns_by_table.get(
            (table["datasource_id"], table["table_name"]), []
        ):
            items.append(
                {
                    "datasource_id": table["datasource_id"],
                    "table_name": table["table_name"],
                    "field_name": str(column.get("name") or "").strip(),
                    "text": _column_semantic_text(
                        column,
                        table_name=table["table_name"],
                        table_comment=table.get("table_comment") or "",
                    ),
                }
            )
    if not items:
        return [], {"available": False, "reason": "no_columns"}
    if len(items) > MAX_SEMANTIC_COLUMNS:
        return [], {
            "available": False,
            "reason": "column_budget_exceeded",
            "column_count": len(items),
            "max_columns": MAX_SEMANTIC_COLUMNS,
        }

    from services.platform_model_runtime import (
        get_current_platform_domain_id,
        get_current_platform_embedding_model,
        is_platform_model_mode,
        resolve_domain_embedding_model_name,
        set_current_platform_embedding_model,
    )

    if is_platform_model_mode() and not get_current_platform_embedding_model():
        active_domain = get_current_platform_domain_id()
        if active_domain:
            set_current_platform_embedding_model(
                await resolve_domain_embedding_model_name(active_domain)
            )
    signature = resolve_embedding_signature()
    for item in items:
        item["text_hash"] = semantic_text_hash(item["text"])

    cache_hits = 0
    vectors_by_hash: dict[str, list[float]] = {}
    try:
        vectors_by_hash = await load_cached_vectors(
            db,
            text_hashes=[item["text_hash"] for item in items],
            signature=signature,
        )
        cache_hits = len(vectors_by_hash)
    except Exception as exc:  # noqa: BLE001 - 缓存不可用不应阻断画像
        logger.warning("column embedding cache read failed: %s", str(exc)[:200])
        vectors_by_hash = {}
        cache_hits = 0

    missing_items = [item for item in items if item["text_hash"] not in vectors_by_hash]
    embedded_count = 0
    if missing_items:
        try:
            fresh_vectors = await _embed_texts_concurrently(
                default_embedder,
                [item["text"] for item in missing_items],
            )
        except (EmbeddingUnavailableError, Exception) as exc:  # noqa: BLE001
            logger.info("semantic column recall unavailable: %s", str(exc)[:200])
            return [], {
                "available": False,
                "reason": "embedding_unavailable",
                "cache_hit_count": cache_hits,
            }
        if len(fresh_vectors) != len(missing_items):
            return [], {
                "available": False,
                "reason": "embedding_size_mismatch",
                "cache_hit_count": cache_hits,
            }
        for item, vector in zip(missing_items, fresh_vectors):
            if not vector:
                continue
            vectors_by_hash[item["text_hash"]] = [float(value) for value in vector]
            embedded_count += 1
        try:
            await store_vectors(
                db,
                signature=signature,
                vectors_by_hash={
                    item["text_hash"]: vectors_by_hash[item["text_hash"]]
                    for item in missing_items
                    if item["text_hash"] in vectors_by_hash
                },
            )
        except Exception as exc:  # noqa: BLE001 - 回写失败只影响下次预热
            logger.warning("column embedding cache write failed: %s", str(exc)[:200])

    vectors = [vectors_by_hash.get(item["text_hash"]) or [] for item in items]

    # 相似度矩阵：纯 Python 逐对余弦在 411 列上要算 ~17 万对 × 1024 维
    # （实测约 20 秒，缓存命中后它反而成了主要耗时）。用 numpy 一次矩阵乘
    # 得到整个得分矩阵，等价但快几个数量级；numpy 不可用时退回逐对计算。
    similarity_rows: list[Any] | None = None
    try:
        import numpy as np

        if all(len(vector) == len(vectors[0]) and vector for vector in vectors) and vectors:
            matrix = np.asarray(vectors, dtype=float)
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            norms[norms == 0] = 1.0
            similarity_rows = matrix / norms @ (matrix / norms).T
    except Exception as exc:  # noqa: BLE001 - 退回逐对计算
        logger.info("semantic similarity matrix unavailable: %s", str(exc)[:200])
        similarity_rows = None

    candidates: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        scored: list[tuple[float, dict[str, Any]]] = []
        for other_index, other in enumerate(items):
            if other_index == index:
                continue
            if (
                item["datasource_id"] == other["datasource_id"]
                and item["table_name"] == other["table_name"]
            ):
                # 同表列语义相似多为同义/派生列，由对象边界判断处理，不进连接候选。
                continue
            score = (
                float(similarity_rows[index][other_index])
                if similarity_rows is not None
                else _cosine_similarity(vectors[index], vectors[other_index])
            )
            if score < threshold:
                continue
            scored.append((score, other))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        for score, other in scored[:top_k]:
            candidates.append(
                {
                    "source": {
                        "datasource_id": item["datasource_id"],
                        "table_name": item["table_name"],
                        "field_name": item["field_name"],
                    },
                    "target": {
                        "datasource_id": other["datasource_id"],
                        "table_name": other["table_name"],
                        "field_name": other["field_name"],
                    },
                    "evidence": {
                        "semantic_score": round(score, 4),
                        "semantic_threshold": threshold,
                        "semantic_text": item["text"][:160],
                        "target_semantic_text": other["text"][:160],
                    },
                    "type_compatibility": "semantic",
                    "self_table_pair": False,
                    "signal": "semantic_similarity",
                }
            )
    return candidates, {
        "available": True,
        "column_count": len(items),
        "candidate_count": len(candidates),
        "threshold": threshold,
        # 缓存预热可观测性：命中数 / 本次新嵌入数 / 模型签名
        "cache_hit_count": cache_hits,
        "embedded_count": embedded_count,
        "model_signature": signature,
    }


def _normalize_value(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _identifier_like(value: str | None) -> bool:
    return bool(value) and bool(_IDENTIFIER_VALUE_RE.match(value))


def _families_compatible(left: str, right: str) -> bool:
    if left == right:
        return True
    if left in {"integer", "decimal"} and right in {"integer", "decimal"}:
        return True
    return False


def _mostly_identifier_like(values: list[str], *, threshold: float = 0.8) -> bool:
    if not values:
        return False
    hits = sum(1 for value in values if _identifier_like(value))
    return hits / len(values) >= threshold


def _sampled_family(values: list[str]) -> str:
    """用样本值形态修正声明类型的家族判断（例如文本列全是数字）。"""
    if not values:
        return "unknown"
    if all(v.lstrip("-").isdigit() for v in values):
        return "integer"
    if all(_IDENTIFIER_VALUE_RE.match(v) for v in values):
        return "text"
    return "text"


async def _sample_columns(
    reader: Any,
    *,
    project_id: int,
    datasource_id: int,
    table_name: str,
    columns: list[str],
    sample_size: int,
) -> dict[str, list[str]]:
    try:
        sample = await reader.read_table_sample(
            project_id=project_id,
            datasource_id=datasource_id,
            table_name=table_name,
            limit=sample_size,
            purpose="relationship_candidate_profiling",
            strategy="spread",
        )
    except Exception as exc:
        logger.info(
            "relationship profiling sample unavailable ds=%s table=%s reason=%s",
            datasource_id,
            table_name,
            str(exc)[:200],
        )
        return {}
    values_by_column: dict[str, list[str]] = {column: [] for column in columns}
    for row in list(getattr(sample, "rows", None) or []):
        for column in columns:
            value = _normalize_value(row.get(column))
            if value is not None:
                values_by_column[column].append(value)
    return values_by_column


async def load_profile_run_pool(
    db: AsyncSession,
    *,
    project_id: int,
    profile_run_id: int,
) -> list[dict[str, Any]]:
    """读取已落库画像运行的完整候选池（内部调用方用；工具面只回分页）。"""
    from app.models.relationship_profile_run import RelationshipProfileRun

    run = (
        await db.execute(
            select(RelationshipProfileRun).where(
                RelationshipProfileRun.id == int(profile_run_id),
                RelationshipProfileRun.project_id == int(project_id),
            )
        )
    ).scalars().first()
    if run is None:
        return []
    return list(run.candidates or [])


async def warm_column_embeddings(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: list[int] | None = None,
) -> dict[str, Any]:
    """后台预热列语义嵌入缓存（不产出候选、不写关系）。

    只对缓存缺失的列语义文本做嵌入并回写；命中缓存的列不重复调用嵌入模型。
    结构识别/文件接入完成后由后台任务调用，使随后的画像首次调用即可命中缓存。
    """
    from services.platform_model_runtime import (
        is_platform_model_mode,
        platform_domain_scope,
        resolve_domain_embedding_model_name,
        resolve_verified_domain_id,
    )

    platform_domain_id = None
    platform_embedding_model = None
    if is_platform_model_mode():
        platform_domain_id = await resolve_verified_domain_id(db, project_id=int(project_id))
        platform_embedding_model = await resolve_domain_embedding_model_name(platform_domain_id)

    with platform_domain_scope(
        platform_domain_id,
        embedding_model=platform_embedding_model,
    ):
        return await _warm_column_embeddings_scoped(
            db,
            project_id=project_id,
            datasource_ids=datasource_ids,
        )


async def _warm_column_embeddings_scoped(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: list[int] | None = None,
) -> dict[str, Any]:
    from app.models.column_embedding_cache import (
        load_cached_vectors,
        resolve_embedding_signature,
        semantic_text_hash,
        store_vectors,
    )

    source_query = select(DataSource).where(DataSource.project_id == int(project_id))
    if datasource_ids:
        source_query = source_query.where(
            DataSource.id.in_([int(item) for item in datasource_ids])
        )
    sources = list((await db.execute(source_query)).scalars().all())
    if not sources:
        return {"success": False, "error": "当前项目没有可预热的数据源。"}

    schema_query = (
        select(TableSchema)
        .join(DataSource, TableSchema.data_source_id == DataSource.id)
        .where(
            DataSource.project_id == int(project_id),
            TableSchema.data_source_id.in_([int(item.id) for item in sources]),
            ~func.lower(DataSource.type).in_(sorted(DOCUMENT_SOURCE_TYPES)),
        )
        .order_by(TableSchema.data_source_id.asc(), TableSchema.table_name.asc())
    )
    schema_rows = list((await db.execute(schema_query)).scalars().all())[:MAX_TABLES]

    items: list[dict[str, Any]] = []
    for row in schema_rows:
        raw_columns = [
            column
            for column in list(getattr(row, "columns", None) or [])
            if isinstance(column, dict)
            and str(column.get("name") or "").strip()
            and column.get("synthetic") is not True
        ]
        raw_columns = sorted(
            raw_columns, key=lambda item: str(item.get("name") or "").strip().lower()
        )[:MAX_COLUMNS_PER_TABLE]
        table_name = str(row.table_name or "")
        table_comment = str(getattr(row, "table_comment", None) or "").strip()
        for column in raw_columns:
            items.append(
                {
                    "text": _column_semantic_text(
                        column,
                        table_name=table_name,
                        table_comment=table_comment,
                    )
                }
            )
    if not items:
        return {
            "success": True,
            "project_id": int(project_id),
            "column_count": 0,
            "cache_hit_count": 0,
            "embedded_count": 0,
            "reason": "no_columns",
        }
    if len(items) > MAX_SEMANTIC_COLUMNS:
        items = items[:MAX_SEMANTIC_COLUMNS]

    import importlib

    embedder_module = importlib.import_module("services.memory.embedder")
    default_embedder = embedder_module.default_embedder
    EmbeddingUnavailableError = embedder_module.EmbeddingUnavailableError

    from services.platform_model_runtime import (
        get_current_platform_domain_id,
        get_current_platform_embedding_model,
        is_platform_model_mode,
        resolve_domain_embedding_model_name,
        set_current_platform_embedding_model,
    )

    if is_platform_model_mode() and not get_current_platform_embedding_model():
        active_domain = get_current_platform_domain_id()
        if active_domain:
            set_current_platform_embedding_model(
                await resolve_domain_embedding_model_name(active_domain)
            )
    signature = resolve_embedding_signature()
    for item in items:
        item["text_hash"] = semantic_text_hash(item["text"])

    try:
        cached = await load_cached_vectors(
            db,
            text_hashes=[item["text_hash"] for item in items],
            signature=signature,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("column embedding cache read failed: %s", str(exc)[:200])
        cached = {}

    missing = [item for item in items if item["text_hash"] not in cached]
    if not missing:
        return {
            "success": True,
            "project_id": int(project_id),
            "column_count": len(items),
            "cache_hit_count": len(cached),
            "embedded_count": 0,
            "model_signature": signature,
        }

    try:
        vectors = await _embed_texts_concurrently(
            default_embedder, [item["text"] for item in missing]
        )
    except (EmbeddingUnavailableError, Exception) as exc:  # noqa: BLE001
        logger.info("column embedding warm unavailable: %s", str(exc)[:200])
        return {
            "success": False,
            "project_id": int(project_id),
            "column_count": len(items),
            "cache_hit_count": len(cached),
            "embedded_count": 0,
            "reason": "embedding_unavailable",
        }

    vectors_by_hash = {
        item["text_hash"]: [float(value) for value in vector]
        for item, vector in zip(missing, vectors)
        if vector
    }
    try:
        await store_vectors(db, signature=signature, vectors_by_hash=vectors_by_hash)
    except Exception as exc:  # noqa: BLE001
        logger.warning("column embedding cache warm write failed: %s", str(exc)[:200])
    return {
        "success": True,
        "project_id": int(project_id),
        "column_count": len(items),
        "cache_hit_count": len(cached),
        "embedded_count": len(vectors_by_hash),
        "model_signature": signature,
    }


async def profile_relationship_candidates(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_ids: list[int] | None = None,
    table_names: list[str] | None = None,
    sample_size: int = DEFAULT_SAMPLE_SIZE,
    max_candidates: int = MAX_TOTAL_CANDIDATES,
    enable_semantic_recall: bool = True,
    semantic_threshold: float = DEFAULT_SEMANTIC_THRESHOLD,
    semantic_top_k: int = DEFAULT_SEMANTIC_TOP_K,
    max_pairs: int = MAX_PAIRS_EVALUATED,
) -> dict[str, Any]:
    """项目范围内的确定性关系线索扫描。"""
    from services.source_data_reader import SourceDataReader

    sample_size = max(20, min(int(sample_size or DEFAULT_SAMPLE_SIZE), MAX_SAMPLE_SIZE))
    max_candidates = max(1, min(int(max_candidates or MAX_TOTAL_CANDIDATES), 500))
    # 列对预算可按调用方要求提高（大项目想一次扫全就得付时间），但有硬顶。
    pairs_budget = max(1_000, min(int(max_pairs or MAX_PAIRS_EVALUATED), MAX_PAIRS_CEILING))
    semantic_threshold = max(
        0.0,
        min(float(semantic_threshold or DEFAULT_SEMANTIC_THRESHOLD), 1.0),
    )
    semantic_top_k = max(1, min(int(semantic_top_k or DEFAULT_SEMANTIC_TOP_K), 10))
    source_query = select(DataSource).where(DataSource.project_id == int(project_id))
    if datasource_ids:
        source_query = source_query.where(DataSource.id.in_([int(i) for i in datasource_ids]))
    sources = list((await db.execute(source_query)).scalars().all())
    if not sources:
        return {
            "success": False,
            "error": "当前项目没有可画像的数据源。",
        }

    schema_query = (
        select(TableSchema)
        .join(DataSource, TableSchema.data_source_id == DataSource.id)
        .where(
            DataSource.project_id == int(project_id),
            TableSchema.data_source_id.in_([int(item.id) for item in sources]),
            ~func.lower(DataSource.type).in_(sorted(DOCUMENT_SOURCE_TYPES)),
        )
        .order_by(TableSchema.data_source_id.asc(), TableSchema.table_name.asc())
    )
    if table_names:
        schema_query = schema_query.where(TableSchema.table_name.in_(table_names))
    schema_rows = list((await db.execute(schema_query)).scalars().all())
    tables_truncated = len(schema_rows) > MAX_TABLES
    schema_rows = schema_rows[:MAX_TABLES]

    # 表元数据 + 列清单（按名称排序保证确定性）。
    tables: list[dict[str, Any]] = []
    columns_by_table: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for row in schema_rows:
        raw_columns = [
            column
            for column in list(getattr(row, "columns", None) or [])
            if isinstance(column, dict)
            and str(column.get("name") or "").strip()
            and column.get("synthetic") is not True  # 平台合成身份/连接字段不参与关系画像
        ]
        raw_columns = sorted(
            raw_columns, key=lambda item: str(item.get("name") or "").strip().lower()
        )[:MAX_COLUMNS_PER_TABLE]
        columns = [str(column.get("name") or "").strip() for column in raw_columns]
        tables.append(
            {
                "datasource_id": int(row.data_source_id),
                "table_name": str(row.table_name or ""),
                "table_comment": str(
                    getattr(row, "table_comment", None) or ""
                ).strip(),
                "columns": columns,
            }
        )
        columns_by_table[(int(row.data_source_id), str(row.table_name or ""))] = (
            raw_columns
        )

    sampled: dict[tuple[int, str], dict[str, list[str]]] = {}
    # 采样按表并发（每张表独立会话）：在线关系型/API 源是远端往返，串行会线性累积；
    # 文件源走本地库收益较小。共享 AsyncSession 不允许并发使用，因此为每个采样任务
    # 开独立会话；独立会话不可用（或只有一张表）时回退到调用方会话串行采样。
    shared_reader = SourceDataReader(db)

    async def _sample_with(reader: Any, table: dict[str, Any]) -> dict[str, list[str]]:
        try:
            return await _sample_columns(
                reader,
                project_id=int(project_id),
                datasource_id=table["datasource_id"],
                table_name=table["table_name"],
                columns=table["columns"],
                sample_size=sample_size,
            )
        except Exception as exc:  # noqa: BLE001 - 单表采样失败不阻断整批
            logger.info(
                "relationship profiling sample unavailable ds=%s table=%s reason=%s",
                table["datasource_id"],
                table["table_name"],
                str(exc)[:200],
            )
            return {}

    own_session_factory = None
    if len(tables) > 1:
        try:
            from app.database import AsyncSessionLocal

            own_session_factory = AsyncSessionLocal
        except Exception:  # noqa: BLE001 - 取不到独立会话工厂时回退串行
            own_session_factory = None

    if own_session_factory is None:
        for table in tables:
            sampled[(table["datasource_id"], table["table_name"])] = await _sample_with(
                shared_reader, table
            )
    else:
        semaphore = asyncio.Semaphore(max(1, SAMPLE_CONCURRENCY))

        async def _sample_table(table: dict[str, Any]) -> tuple[tuple[int, str], dict[str, list[str]]]:
            key = (table["datasource_id"], table["table_name"])
            async with semaphore:
                try:
                    async with own_session_factory() as own_db:
                        return key, await _sample_with(SourceDataReader(own_db), table)
                except Exception:  # noqa: BLE001 - 独立会话失败时用调用方会话兜底
                    return key, await _sample_with(shared_reader, table)

        for key, values in await asyncio.gather(*(_sample_table(table) for table in tables)):
            sampled[key] = values

    candidates: list[dict[str, Any]] = []
    pairs_evaluated = 0
    pairs_truncated = False
    # 列级派生量只依赖该列自己的样本，与「和谁配对」无关：先算一次再进双层循环。
    # 历史实现在最内层对每个列对重算 _sampled_family / set(sample)，128k 列对下
    # 开销放大了近 700 倍（2026-09-13 实测：重算 6.5s → 预计算后见 pairs 覆盖上限提升）。
    column_meta: dict[tuple[int, str, str], dict[str, Any]] = {}
    for table in tables:
        values_by_column = sampled[(table["datasource_id"], table["table_name"])]
        for field_name in table["columns"]:
            values = values_by_column.get(field_name) or []
            distinct = set(values)
            column_meta[(table["datasource_id"], table["table_name"], field_name)] = {
                "values": values,
                "distinct": distinct,
                "distinct_count": len(distinct),
                "value_count": len(values),
                "unique_in_sample": len(values) == len(distinct),
                "family": _sampled_family(values),
                "identifier_like": _mostly_identifier_like(values),
            }
    # 评估全部有向表对（含自表对的两个方向）：值重叠率是方向敏感的，
    # 两个方向都给 Agent 提供 join 方向判断依据；本服务不做方向裁决。
    for left in tables:
        for right in tables:
            same_table = (
                left["datasource_id"] == right["datasource_id"]
                and left["table_name"] == right["table_name"]
            )
            for left_field in left["columns"]:
                left_col = column_meta[(left["datasource_id"], left["table_name"], left_field)]
                for right_field in right["columns"]:
                    if same_table and left_field == right_field:
                        continue
                    if pairs_evaluated >= pairs_budget:
                        pairs_truncated = True
                        break
                    pairs_evaluated += 1
                    right_col = column_meta[
                        (right["datasource_id"], right["table_name"], right_field)
                    ]
                    if not left_col["values"] or not right_col["values"]:
                        continue
                    families_compatible = _families_compatible(
                        left_col["family"], right_col["family"]
                    )
                    # 跨家族只放行"两侧都像标识符"的列对（例如 int id ↔ varchar code），
                    # 避免把金额、日期、描述等值域偶然重叠的列对当候选。
                    if not families_compatible and not (
                        left_col["identifier_like"] and right_col["identifier_like"]
                    ):
                        continue
                    matched = left_col["distinct"] & right_col["distinct"]
                    if not matched:
                        continue
                    source_distinct_count = left_col["distinct_count"]
                    overlap_rate = (
                        len(matched) / source_distinct_count if source_distinct_count else 0.0
                    )
                    if overlap_rate < MIN_OVERLAP_RATE and len(matched) < 3:
                        continue
                    candidates.append(
                        {
                            "source": {
                                "datasource_id": left["datasource_id"],
                                "table_name": left["table_name"],
                                "field_name": left_field,
                            },
                            "target": {
                                "datasource_id": right["datasource_id"],
                                "table_name": right["table_name"],
                                "field_name": right_field,
                            },
                            "evidence": {
                                "sample_size": sample_size,
                                "source_sample_count": left_col["value_count"],
                                "target_sample_count": right_col["value_count"],
                                "source_distinct_count": source_distinct_count,
                                "target_distinct_count": right_col["distinct_count"],
                                "matched_source_distinct_count": len(matched),
                                "overlap_rate": round(overlap_rate, 4),
                                "target_unique_in_sample": right_col["unique_in_sample"],
                            },
                            "type_compatibility": (
                                "same_family"
                                if families_compatible
                                else "cross_family_identifier_like"
                            ),
                            "self_table_pair": same_table,
                            "signal": "value_overlap",
                        }
                    )
                if pairs_truncated:
                    break
            if pairs_truncated:
                break

    # 列语义向量召回：只补充"值重叠未发现、语义可定位"的跨表候选；
    # 嵌入不可用或列预算超限时优雅降级，不影响确定性值重叠候选。
    semantic_candidates: list[dict[str, Any]] = []
    semantic_recall: dict[str, Any] = {"available": False, "reason": "disabled"}
    if enable_semantic_recall:
        semantic_candidates, semantic_recall = await _semantic_candidate_pass(
            db,
            tables=tables,
            columns_by_table=columns_by_table,
            threshold=semantic_threshold,
            top_k=semantic_top_k,
        )

    # 端点对去重合并：值重叠依据优先，语义候选只补充未被值重叠覆盖的列对。
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in [*candidates, *semantic_candidates]:
        key = (
            item["source"]["datasource_id"],
            item["source"]["table_name"],
            item["source"]["field_name"],
            item["target"]["datasource_id"],
            item["target"]["table_name"],
            item["target"]["field_name"],
        )
        existing = merged.get(key)
        if existing is None:
            merged[key] = item
            continue
        if existing["signal"] == "semantic_similarity" and item["signal"] == "value_overlap":
            merged[key] = item

    candidates = list(merged.values())
    # 排序：值重叠依据优先（目标唯一、匹配数、重叠率），语义候选按分数随后。
    candidates.sort(
        key=lambda item: (
            item["signal"] != "value_overlap",
            not bool(item["evidence"].get("target_unique_in_sample")),
            -int(item["evidence"].get("matched_source_distinct_count") or 0),
            -float(item["evidence"].get("overlap_rate") or 0.0),
            -float(item["evidence"].get("semantic_score") or 0.0),
        )
    )
    candidates_truncated = len(candidates) > max_candidates
    ranked = candidates[:max_candidates]
    for index, item in enumerate(ranked):
        item["candidate_id"] = f"profile-{index + 1}"
        item["rank"] = index + 1

    return {
        "success": True,
        "project_id": int(project_id),
        "candidates": ranked,
        "candidate_count": len(ranked),
        "candidates_truncated": candidates_truncated,
        # 截断必须**可操作**：只报"被截断"会让调用方以为"本项目关系就这么多"。
        # 文案由纯函数统一生成（服务结果 / 工具适配器回读 / 完成校验告警共用一份）。
        "truncation_hint": relationship_truncation_hint({
            "tables_truncated": tables_truncated,
            "tables_scanned": len(tables),
            "pairs_truncated": pairs_truncated,
            "pairs_evaluated": pairs_evaluated,
            "pairs_budget": pairs_budget,
        }),
        "semantic_recall": {
            **semantic_recall,
            "merged_candidate_count": len(semantic_candidates),
        },
        "summary": {
            "table_count": len(tables),
            "tables_scanned": len(tables),
            "tables_truncated": tables_truncated,
            "column_count": sum(len(table["columns"]) for table in tables),
            "sample_size": sample_size,
            "pairs_evaluated": pairs_evaluated,
            "pairs_budget": pairs_budget,
            "pairs_truncated": pairs_truncated,
            "semantic_recall": semantic_recall,
            "scope": {
                "datasource_ids": [int(item.id) for item in sources],
                "table_names": list(table_names or []),
            },
            "rule": (
                "值重叠线索只依据受控样本的值重叠与目标唯一性统计生成；"
                "语义线索只依据列语义向量的相似度补充跨表提名。两者都不按 ID 后缀、"
                "表名或字段名硬规则配对。线索仍需 verify_relationship_candidates 核验与业务语义判断。"
            ),
        },
        "display": {
            "title": "表间关系线索扫描",
            "summary": (
                f"对 {len(tables)} 张表完成确定性关系线索扫描"
                + (
                    f"与列语义召回（{semantic_recall.get('candidate_count', 0)} 项语义线索）"
                    if semantic_recall.get("available")
                    else "（语义召回不可用，仅值重叠线索）"
                )
                + f"，产出 {len(ranked)} 条关系线索；只做线索提名，未写入任何关系。"
            ),
            "presentation_kind": "analysis",
        },
    }

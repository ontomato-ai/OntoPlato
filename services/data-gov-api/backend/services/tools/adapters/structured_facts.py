"""机器结构化文件事实查询：优先读结构化事实表，缺失时确定性解析并持久化。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from app.models.knowledge_v2 import KnowledgeSource
from services.structured_document_parsers import parse_structured_document
from services.structured_fact_store import (
    count_facts,
    facts_summary,
    persist_parsed_facts,
    query_facts,
)

logger = get_logger(__name__)


def _resolve_storage_path(file_path: str, *, project_id: int) -> Path:
    from app.config import settings

    raw_path = Path(str(file_path or ""))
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


async def _load_source(db: AsyncSession, *, project_id: int, source_id: int) -> Optional[KnowledgeSource]:
    source = await db.get(KnowledgeSource, int(source_id))
    if source is None or int(getattr(source, "project_id", 0) or 0) != int(project_id):
        return None
    return source


def _resolve_source_file(source: KnowledgeSource, *, project_id: int) -> Path:
    metadata = source.metadata_json if isinstance(source.metadata_json, dict) else {}
    file_path = str(metadata.get("file_path") or getattr(source, "source_uri", "") or "")
    if not file_path:
        raise ValueError("该来源没有可解析的文件路径")
    physical = _resolve_storage_path(file_path, project_id=int(project_id))
    if not physical.exists():
        raise ValueError(f"源文件不存在：{physical}")
    return physical


async def adapter_query_structured_facts(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[Dict[str, Any], str, bool]:
    """按来源查询机器结构化文件事实（确定性解析/持久化，不向量化）。"""
    from services.tools.adapters.knowledge import _knowledge_project_id

    project_id = _knowledge_project_id(payload, conversation)
    if not project_id:
        return {"success": False, "error": "缺少 project_id"}, "failed", False
    source_id = payload.get("source_id")
    if source_id is None:
        return {"success": False, "error": "缺少 source_id（知识来源）"}, "failed", False
    source = await _load_source(db, project_id=int(project_id), source_id=int(source_id))
    if source is None:
        return {"success": False, "error": f"未找到项目 {project_id} 的来源 {source_id}"}, "failed", False

    fact_type = str(payload.get("fact_type") or "all").strip().lower()
    query = str(payload.get("query") or payload.get("name") or payload.get("path") or "").strip()
    limit = max(1, min(50, int(payload.get("limit") or 20)))
    include_connections = bool(payload.get("include_connections", fact_type in {"connection", "all"}))

    parse_info: dict[str, Any] = {}
    persisted = await count_facts(db, project_id=int(project_id), source_id=int(source_id))
    if persisted <= 0:
        try:
            physical = _resolve_source_file(source, project_id=int(project_id))
            parsed = parse_structured_document(
                physical,
                file_name=str(getattr(source, "source_name", "") or physical.name),
            )
            parse_info = await persist_parsed_facts(
                db,
                project_id=int(project_id),
                source_id=int(source_id),
                parsed=parsed,
            )
            await db.commit()
        except Exception as exc:  # noqa: BLE001 - 解析失败显式回报
            logger.warning("query_structured_facts parse/persist failed: %s", exc)
            return {"success": False, "error": str(exc)}, "failed", False

    try:
        items = await query_facts(
            db,
            project_id=int(project_id),
            source_id=int(source_id),
            fact_type=fact_type,
            query=query,
            limit=limit,
        )
        if fact_type == "all":
            items = [item for item in items if str(item.get("fact_type")) != "connection"]
            # 连接单独返回，避免和常规事实抢 limit
            connection_items = await query_facts(
                db,
                project_id=int(project_id),
                source_id=int(source_id),
                fact_type="connection",
                query=query,
                limit=limit,
            ) if include_connections else []
        else:
            connection_items = []
            if include_connections:
                connection_items = await query_facts(
                    db,
                    project_id=int(project_id),
                    source_id=int(source_id),
                    fact_type="connection",
                    query=query,
                    limit=limit,
                )
        counts = await facts_summary(db, project_id=int(project_id), source_id=int(source_id))
    except Exception as exc:  # noqa: BLE001
        logger.warning("query_structured_facts read failed: %s", exc)
        return {"success": False, "error": str(exc)}, "failed", False

    return {
        "success": True,
        "project_id": int(project_id),
        "source_id": int(source_id),
        "source_name": getattr(source, "source_name", None),
        "parser": parse_info.get("parser") or "structured_fact_store",
        "parsed_now": bool(parse_info),
        "summary": {
            "fact_counts": counts,
            "fact_total": sum(counts.values()),
            "connections": counts.get("connection", 0),
        },
        "query": {"fact_type": fact_type, "query": query, "limit": limit},
        "items": items,
        "connections": connection_items,
        "summary_text": (
            f"结构化事实表共 {sum(counts.values())} 条（连接 {counts.get('connection', 0)} 条）；"
            f"本次返回 {len(items)} 条事实、{len(connection_items)} 条连接。"
        ),
        "display": {
            "title": "查询结构化事实",
            "summary": f"返回 {len(items)} 条事实、{len(connection_items)} 条连接",
            "block_kind": "tool",
            "presentation_kind": "structured_facts",
        },
    }, "completed", True

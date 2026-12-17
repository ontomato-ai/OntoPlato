"""Read-only context and artifact adapters for the unified Harness runtime."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ArtifactBundle, ArtifactItem
from app.models.ai_runtime import ExecutionContextSnapshot
from services.tools.tool_result import build_tool_result


async def adapter_read_execution_context(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    """Read the latest context snapshot for the current Harness turn."""

    conversation_id = str(payload.get("conversation_id") or getattr(conversation, "conversation_id", "") or session_id)
    execution_context_id = str(payload.get("execution_context_id") or "").strip()

    conditions = []
    if conversation_id:
        conditions.append(ExecutionContextSnapshot.conversation_id == conversation_id)
    if execution_context_id:
        conditions.append(ExecutionContextSnapshot.execution_context_id == execution_context_id)
    if not conditions:
        return _not_found_result("缺少 conversation_id 或 execution_context_id")

    stmt = select(ExecutionContextSnapshot).where(*conditions).order_by(
        ExecutionContextSnapshot.created_at.desc(),
        ExecutionContextSnapshot.id.desc(),
    )
    result = await db.execute(stmt)
    snapshot = result.scalars().first()
    if snapshot is None:
        return _not_found_result("未找到执行上下文快照")

    tool_pack = snapshot.tool_pack or {}
    skill_pack = snapshot.skill_pack or {}
    context_summary = snapshot.context_summary or {}
    data = {
        "found": True,
        "execution_context_id": snapshot.execution_context_id,
        "conversation_id": snapshot.conversation_id,
        "runtime_id": snapshot.runtime_id,
        "runtime_type": snapshot.runtime_type,
        "execution_status": snapshot.execution_status,
        "skill_keys": list(skill_pack.get("skill_keys") or skill_pack.get("selected_skill_keys") or []),
        "tool_summary": {
            "tool_keys": list(tool_pack.get("tool_keys") or []),
            "recommended_tool_keys": list(tool_pack.get("recommended_tool_keys") or []),
        },
        "context_keys": sorted(str(key) for key in context_summary.keys())[:50],
        "context_summary": _compact_context_summary(context_summary),
    }
    return build_tool_result(
        status="completed",
        summary="已读取当前 Harness 上下文快照",
        data=data,
        display={
            "title": "读取执行上下文",
            "summary": f"{len(data['tool_summary']['tool_keys'])} 个可用工具",
        },
    ), "completed", True


async def adapter_read_artifact(
    db: AsyncSession,
    *,
    payload: dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> tuple[dict[str, Any], str, bool]:
    """Read a governed artifact bundle summary and its latest items."""

    mode = str(payload.get("mode") or "bundle").strip().lower()
    if mode == "search":
        from services.tools.adapters.knowledge import adapter_search_artifacts

        return await adapter_search_artifacts(
            db,
            payload=payload,
            conversation=conversation,
            session_id=session_id,
        )

    project_id = payload.get("project_id") or getattr(conversation, "project_id", None)
    if not project_id:
        return _not_found_result("缺少 project_id")

    bundle_id = str(payload.get("bundle_id") or "").strip()
    datasource_id = payload.get("datasource_id") or payload.get("data_source_id")
    stmt = select(ArtifactBundle).where(ArtifactBundle.project_id == int(project_id))
    if bundle_id:
        stmt = stmt.where(ArtifactBundle.bundle_id == bundle_id)
    elif datasource_id is not None:
        stmt = stmt.where(ArtifactBundle.data_source_id == int(datasource_id))
    stmt = stmt.order_by(ArtifactBundle.created_at.desc(), ArtifactBundle.id.desc())

    bundle_result = await db.execute(stmt)
    bundle = bundle_result.scalars().first()
    if bundle is None:
        return _not_found_result("未找到匹配的治理产物")

    item_stmt = (
        select(ArtifactItem)
        .where(ArtifactItem.bundle_id == bundle.id)
        .order_by(ArtifactItem.created_at.desc(), ArtifactItem.id.desc())
        .limit(int(payload.get("limit") or 5))
    )
    item_result = await db.execute(item_stmt)
    items = item_result.scalars().all()
    count_result = await db.execute(select(func.count(ArtifactItem.id)).where(ArtifactItem.bundle_id == bundle.id))
    item_count = int(count_result.scalar() or 0)
    data = {
        "found": True,
        "bundle_id": bundle.bundle_id,
        "bundle_type": bundle.bundle_type,
        "status": bundle.status,
        "risk_level": bundle.risk_level,
        "datasource_id": bundle.data_source_id,
        "analysis_run_id": bundle.analysis_run_id,
        "manifest_uri": bundle.manifest_uri,
        "recommended_next_action": bundle.recommended_next_action,
        "summary": dict(bundle.summary or {}),
        "item_count": item_count,
        "items": [
            {
                "artifact_type": item.artifact_type,
                "storage_uri": item.storage_uri,
                "mime_type": item.mime_type,
                "inline_summary": dict(item.inline_summary or {}),
                "is_latest": bool(item.is_latest),
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
            for item in items
        ],
    }
    return build_tool_result(
        status="completed",
        summary=f"已读取治理产物：{bundle.bundle_id}",
        data=data,
        display={"title": "读取治理产物", "summary": f"{bundle.bundle_type} / {item_count} 个条目"},
    ), "completed", True


def _not_found_result(message: str) -> tuple[dict[str, Any], str, bool]:
    return build_tool_result(
        status="not_found",
        success=False,
        summary=message,
        data={"found": False, "message": message},
        error=message,
        retryable=False,
        display={"title": "读取上下文", "summary": message},
    ), "not_found", False


def _compact_context_summary(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    compact: dict[str, Any] = {}
    for key, item in value.items():
        if isinstance(item, (str, int, float, bool)) or item is None:
            compact[str(key)] = item
        elif isinstance(item, list):
            compact[str(key)] = {"type": "list", "count": len(item)}
        elif isinstance(item, dict):
            compact[str(key)] = {"type": "object", "keys": sorted(str(k) for k in item.keys())[:20]}
        else:
            compact[str(key)] = {"type": item.__class__.__name__}
    return compact

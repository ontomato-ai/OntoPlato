"""Auto-split from adapters.py"""
from __future__ import annotations
import logging
from typing import Any, Dict, Tuple
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


async def adapter_write_artifact(
    db: AsyncSession,
    *,
    payload: Dict[str, Any],
    conversation: Any = None,
    session_id: str = "",
) -> Tuple[Dict[str, Any], str, bool]:
    """读取并确认 Harness Agent 已持久化的源分析报告制品。"""
    datasource_id = payload.get("datasource_id")
    project_id = payload.get("project_id") or (getattr(conversation, "project_id", None) if conversation else None)
    if not datasource_id or not project_id:
        return {"success": False, "error": "缺少 datasource_id/project_id"}, "missing_params", False

    try:
        from app.api.data_access.helpers import _load_latest_artifact_bundle_row, _serialize_artifact_bundle_summary

        bundle = await _load_latest_artifact_bundle_row(db, project_id=int(project_id), datasource_id=int(datasource_id))
        if bundle:
            summary_data = _serialize_artifact_bundle_summary(bundle)
            return {
                "success": True,
                "completed": True,
                "bundle_id": bundle.bundle_id,
                "status": bundle.status,
                "summary": summary_data,
                "display": {
                    "title": "源分析报告",
                    "summary": f"分析报告已生成 (bundle: {bundle.bundle_id})",
                    "highlights": [f"状态: {bundle.status}"],
                    "metrics": {"bundle_id": bundle.bundle_id},
                    "action_links": [{"label": "查看分析报告", "type": "navigate", "target": "source_analysis_result"}],
                },
            }, "completed", True
        else:
            return {
                "success": True,
                "completed": True,
                "summary": "未找到已持久化的源分析报告",
                "display": {
                    "title": "源分析报告",
                    "summary": "当前数据源尚无源分析报告产物",
                    "action_links": [{"label": "查看源分析结果", "type": "navigate", "target": "source_analysis_result"}],
                },
            }, "completed", True
    except Exception as exc:
        logger.exception(f"write_artifact failed: {exc}")
        return {"success": False, "error": str(exc)}, "failed", False


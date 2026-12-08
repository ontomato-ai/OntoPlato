"""Harness adapter：逐批建模 walkthrough。

单个原子 Tool，op 区分 start/state/batch/stage_items/resolve/commit_batch/advance/close。
不调用 LLM，不执行流程编排；流程由 Skill 决定，状态由本 Tool 读写。
"""

from __future__ import annotations

import json
from typing import Any, Mapping

from services.modeling_walkthrough import (
    advance_walkthrough,
    close_walkthrough,
    commit_batch,
    create_walkthrough,
    get_batch,
    get_walkthrough_state,
    resolve_items,
    stage_items,
    suggest_items,
)


def _payload_dict(payload: Any) -> dict[str, Any]:
    if isinstance(payload, Mapping):
        return dict(payload)
    if isinstance(payload, str):
        try:
            value = json.loads(payload)
            return dict(value) if isinstance(value, Mapping) else {}
        except Exception:
            return {}
    return {}


def _conversation_project_id(conversation: Any) -> int:
    for attr in ("project_id", "projectId"):
        try:
            value = int(getattr(conversation, attr, 0) or 0)
        except Exception:
            value = 0
        if value:
            return value
    return 0


async def adapter_manage_modeling_walkthrough(
    db: Any,
    *,
    payload: Any,
    conversation: Any = None,
    session_id: str = "",
):
    """逐批建模状态与裁决入口。"""
    data = _payload_dict(payload)
    op = str(data.get("op") or "").strip().lower()
    project_id = int(data.get("project_id") or _conversation_project_id(conversation) or 0)
    if not project_id:
        return {
            "success": False,
            "error": "project_id_required",
            "message": "缺少项目上下文，无法操作逐批建模",
        }, "failed", False

    walkthrough_id = str(data.get("walkthrough_id") or "").strip()
    try:
        if op == "start":
            result = await create_walkthrough(
                db,
                project_id=project_id,
                ontology_id=int(data.get("ontology_id") or 0),
                dimension=str(data.get("dimension") or "source"),
                batch_size=int(data.get("batch_size") or 4),
                scope=data.get("scope") if isinstance(data.get("scope"), Mapping) else {},
            )
        elif op in ("state", "get"):
            result = await get_walkthrough_state(
                db,
                project_id=project_id,
                walkthrough_id=walkthrough_id,
                batch_no=int(data.get("batch_no") or 0),
            )
        elif op in ("batch", "get_batch"):
            if not walkthrough_id:
                return {"success": False, "error": "walkthrough_id_required"}, "failed", False
            result = await get_batch(
                db,
                project_id=project_id,
                walkthrough_id=walkthrough_id,
                batch_no=int(data.get("batch_no") or 0),
            )
        elif op in ("stage", "stage_items"):
            if not walkthrough_id:
                return {"success": False, "error": "walkthrough_id_required"}, "failed", False
            result = await stage_items(
                db,
                project_id=project_id,
                walkthrough_id=walkthrough_id,
                items=data.get("items") if isinstance(data.get("items"), list) else [],
            )
        elif op in ("suggest", "suggest_items"):
            if not walkthrough_id:
                return {"success": False, "error": "walkthrough_id_required"}, "failed", False
            result = await suggest_items(
                db,
                project_id=project_id,
                walkthrough_id=walkthrough_id,
                suggestions=data.get("suggestions") if isinstance(data.get("suggestions"), list) else [],
            )
        elif op in ("resolve", "resolve_items"):
            if not walkthrough_id:
                return {"success": False, "error": "walkthrough_id_required"}, "failed", False
            result = await resolve_items(
                db,
                project_id=project_id,
                walkthrough_id=walkthrough_id,
                decisions=data.get("decisions") if isinstance(data.get("decisions"), list) else [],
            )
        elif op in ("commit", "commit_batch"):
            if not walkthrough_id:
                return {"success": False, "error": "walkthrough_id_required"}, "failed", False
            result = await commit_batch(
                db, project_id=project_id, walkthrough_id=walkthrough_id
            )
        elif op in ("advance", "next_batch"):
            if not walkthrough_id:
                return {"success": False, "error": "walkthrough_id_required"}, "failed", False
            result = await advance_walkthrough(
                db, project_id=project_id, walkthrough_id=walkthrough_id
            )
        elif op in ("close", "pause"):
            if not walkthrough_id:
                return {"success": False, "error": "walkthrough_id_required"}, "failed", False
            result = await close_walkthrough(
                db,
                project_id=project_id,
                walkthrough_id=walkthrough_id,
                status=str(data.get("status") or "paused"),
            )
        else:
            result = {
                "success": False,
                "error": f"unsupported_op:{op}",
                "message": "支持 start/state/batch/stage_items/suggest/resolve/commit_batch/advance/close",
            }
    except Exception as error:  # noqa: BLE001 - Tool 返回明确失败，不把异常抛给 Harness
        return {
            "success": False,
            "error": "walkthrough_exception",
            "message": str(error),
        }, "failed", False

    ok = result.get("success") is not False
    return result, ("completed" if ok else "failed"), ok



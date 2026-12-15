"""Industry knowledge pack Tool adapters for Harness."""
from __future__ import annotations

from typing import Any

from services.industry_knowledge_pack_service import industry_knowledge_pack_service


def _as_int(value: Any) -> int | None:
    try:
        if value in (None, ""):
            return None
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if value in (None, ""):
        return []
    return [value]


def _project_id_from_payload_or_conversation(payload: dict[str, Any], conversation: Any = None) -> int | None:
    project_id = _as_int(payload.get("project_id"))
    if project_id:
        return project_id
    if conversation is not None:
        return _as_int(getattr(conversation, "project_id", None))
    return None


async def adapter_read_industry_knowledge_context(db, *, payload, conversation=None, session_id: str = ""):
    """Read bound industry pack context for the current project (candidate reference only)."""
    _ = session_id
    payload = payload or {}
    project_id = _project_id_from_payload_or_conversation(payload, conversation)
    if not project_id:
        return {"error": "缺少 project_id，无法读取项目绑定的行业知识素材包。"}, "failed", False

    def _int_list(value: Any) -> list[int]:
        return [item for item in (_as_int(entry) for entry in _as_list(value)) if item]

    def _str_list(value: Any) -> list[str]:
        return [str(entry).strip() for entry in _as_list(value) if str(entry).strip()]

    asset_types = _str_list(payload.get("asset_types"))
    limit = _as_int(payload.get("limit")) or 30
    context = await industry_knowledge_pack_service.read_project_context(
        db,
        project_id=project_id,
        intent=str(payload.get("intent") or "").strip() or None,
        query=str(payload.get("query") or "").strip() or None,
        asset_types=asset_types or None,
        limit=max(1, min(limit, 100)),
        pack_ids=_int_list(payload.get("pack_ids") or payload.get("pack_id")) or None,
        asset_ids=_int_list(payload.get("asset_ids") or payload.get("asset_id")) or None,
        asset_keys=_str_list(payload.get("asset_keys") or payload.get("asset_key")) or None,
        offset=max(0, _as_int(payload.get("offset")) or 0),
        include_payload=payload.get("include_payload") is not False,
    )
    return context, "completed", True


async def adapter_list_industry_knowledge_packs(db, *, payload, conversation=None, session_id: str = ""):
    """Browse/search industry knowledge packs (read-only; no binding required).

    给"要不要向用户推荐引用"提供依据：返回包信息、素材类型分布、少量样例素材、
    本项目是否已绑定，以及匹配理由。**是否引用由用户决定**，本工具不绑定也不采纳。
    """
    _ = session_id
    payload = payload or {}
    project_id = _project_id_from_payload_or_conversation(payload, conversation)
    keyword = str(payload.get("keyword") or payload.get("query") or payload.get("intent") or "").strip()
    result = await industry_knowledge_pack_service.list_packs_for_project(
        db,
        project_id=project_id or None,
        keyword=keyword or None,
        industry_id=str(payload.get("industry_id") or "").strip() or None,
        status=str(payload.get("status") or "published").strip() or "published",
        include_asset_samples=_as_int(payload.get("include_asset_samples")) if payload.get("include_asset_samples") is not None else 3,
        limit=max(1, min(_as_int(payload.get("limit")) or 50, 200)),
    )
    return result, "completed", True


async def adapter_apply_industry_knowledge_operations(db, *, payload, conversation=None, session_id: str = ""):
    """Apply one deterministic industry knowledge operation."""
    _ = session_id
    payload = payload or {}
    op = str(payload.get("op") or "").strip()
    project_id = _project_id_from_payload_or_conversation(payload, conversation)
    user_id = _as_int(payload.get("user_id") or getattr(conversation, "user_id", None))

    if not op:
        return {"error": "缺少 op，无法执行行业知识素材操作。"}, "failed", False
    if not project_id:
        return {"error": "缺少 project_id，无法执行行业知识素材操作。"}, "failed", False

    try:
        if op == "bind_pack_to_project":
            pack_id = _as_int(payload.get("pack_id"))
            if not pack_id:
                return {"error": "绑定行业知识素材包需要 pack_id。"}, "failed", False
            result = await industry_knowledge_pack_service.bind_pack_to_project(
                db,
                project_id=project_id,
                pack_id=pack_id,
                user_id=user_id,
                reason=str(payload.get("reason") or "").strip() or None,
                priority=_as_int(payload.get("priority")) or 100,
            )
        elif op == "unbind_pack_from_project":
            pack_id = _as_int(payload.get("pack_id"))
            if not pack_id:
                return {"error": "停用项目行业知识素材包需要 pack_id。"}, "failed", False
            result = await industry_knowledge_pack_service.unbind_pack_from_project(
                db,
                project_id=project_id,
                pack_id=pack_id,
            )
        elif op in {"import_assets_to_project_knowledge", "adopt_asset_group_to_project_knowledge"}:
            asset_ids = [_as_int(item) for item in _as_list(payload.get("asset_ids"))]
            asset_ids = [item for item in asset_ids if item]
            if not asset_ids:
                return {"error": "采纳行业知识素材需要 asset_ids。"}, "failed", False
            result = await industry_knowledge_pack_service.adopt_assets_to_project(
                db,
                project_id=project_id,
                asset_ids=asset_ids,
                user_id=user_id,
                reason=str(payload.get("reason") or "").strip() or None,
            )
        elif op == "compare_project_knowledge_with_pack":
            pack_id = _as_int(payload.get("pack_id"))
            if not pack_id:
                return {"error": "对照项目知识与行业包需要 pack_id。"}, "failed", False
            result = await industry_knowledge_pack_service.compare_project_with_pack(
                db,
                project_id=project_id,
                pack_id=pack_id,
            )
        else:
            return {"error": f"不支持的行业知识素材操作: {op}"}, "failed", False
    except Exception as exc:
        return {"error": str(exc), "operation": op}, "failed", False

    return {
        "operation": op,
        "project_id": project_id,
        "result": result,
        "usage_boundary": "行业知识素材包只作为候选参考；采纳结果进入项目知识素材，不直接写入最终本体。",
        "business_refresh_events": ["industry_knowledge_updated", "knowledge_assets_updated"],
    }, "completed", True


async def adapter_generate_industry_knowledge_pack(db, *, payload, conversation=None, session_id: str = ""):
    """Persist an AI-generated industry knowledge pack draft through the unified Tool boundary."""
    _ = session_id
    payload = payload or {}
    user_id = _as_int(payload.get("user_id") or getattr(conversation, "user_id", None))
    try:
        result = await industry_knowledge_pack_service.create_ai_generation_job(
            db,
            industry_id=str(payload.get("industry_id") or "").strip() or None,
            industry_name=str(payload.get("industry_name") or "").strip(),
            scenario=str(payload.get("scenario") or "").strip() or None,
            depth="deep",
            source_policy=payload.get("source_policy") or {},
            pack_key=str(payload.get("pack_key") or "").strip() or None,
            user_id=user_id,
            generated_assets=payload.get("generated_assets") if isinstance(payload.get("generated_assets"), list) else None,
        )
    except Exception as exc:
        return {"error": str(exc), "operation": "generate_industry_knowledge_pack"}, "failed", False

    return {
        "operation": "generate_industry_knowledge_pack",
        "result": result,
        "usage_boundary": "AI 生成行业知识素材包为候选草稿，启用和项目采纳前都需要管理员审阅。",
        "business_refresh_events": ["industry_knowledge_updated"],
    }, "completed", True

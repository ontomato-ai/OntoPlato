"""Context-aware welcome bubbles for the global AI NPC."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Mapping, Optional

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.log_config import get_logger
from app.models import DataSource, LLMConfig, OntologyModel, Project, ProjectMember, ReleaseBatch, User

logger = get_logger(__name__)


class NpcSuggestionRequest(BaseModel):
    module: str = Field(default="general_ai", max_length=80)
    route_name: Optional[str] = Field(default=None, max_length=120)
    route_path: Optional[str] = Field(default=None, max_length=300)
    project_id: Optional[int] = None
    summary: Optional[str] = Field(default=None, max_length=300)
    runtime_summary: dict[str, Any] = Field(default_factory=dict)
    selection: dict[str, Any] = Field(default_factory=dict)
    client_usage: dict[str, Any] = Field(default_factory=dict)
    limit: int = Field(default=3, ge=1, le=3)


@dataclass(slots=True)
class NpcUsageContext:
    llm_configured: bool = True
    project_count: int = 0
    datasource_count: int = 0
    ontology_count: int = 0
    completed_sync_count: int = 0
    running_task_count: int = 0
    recent_projects: list[dict[str, Any]] = field(default_factory=list)
    client_usage: dict[str, Any] = field(default_factory=dict)

    @property
    def usage_stage(self) -> str:
        if self.project_count <= 0:
            return "first_visit"
        if self.datasource_count <= 0:
            return "project_created"
        if self.ontology_count <= 0:
            return "datasource_connected"
        if self.completed_sync_count <= 0:
            return "modeled_not_synced"
        return "governance_loop_ready"


async def build_npc_usage_context(
    db: AsyncSession,
    current_user: User,
    request: NpcSuggestionRequest,
) -> NpcUsageContext:
    """Build compact product-usage signals for NPC suggestions."""
    client_usage = _sanitize_client_usage(request.client_usage)
    project_ids_query = select(ProjectMember.project_id).where(ProjectMember.user_id == current_user.id)

    if request.project_id is not None:
        project_filter = Project.id == request.project_id
        datasource_filter = DataSource.project_id == request.project_id
        ontology_filter = OntologyModel.project_id == request.project_id
        release_filter = ReleaseBatch.project_id == request.project_id
        project_count = 1
    else:
        project_filter = Project.id.in_(project_ids_query)
        datasource_filter = DataSource.project_id.in_(project_ids_query)
        ontology_filter = OntologyModel.project_id.in_(project_ids_query)
        release_filter = ReleaseBatch.project_id.in_(project_ids_query)
        project_count = await _count_scalar(db, select(func.count(Project.id)).where(project_filter))

    datasource_count = await _count_scalar(db, select(func.count(DataSource.id)).where(datasource_filter))
    ontology_count = await _count_scalar(db, select(func.count(OntologyModel.id)).where(ontology_filter))
    completed_sync_count = await _count_scalar(
        db,
        select(func.count(ReleaseBatch.id)).where(
            release_filter,
            ReleaseBatch.status == "completed",
        ),
    )
    running_task_count = await _count_scalar(
        db,
        select(func.count(ReleaseBatch.id)).where(
            release_filter,
            ReleaseBatch.status.in_(["running", "queued"]),
        ),
    )

    recent_projects = await _recent_project_summaries(db, current_user, request.project_id)
    llm_configured = await _has_default_llm_config(db)
    return NpcUsageContext(
        llm_configured=llm_configured,
        project_count=project_count,
        datasource_count=datasource_count,
        ontology_count=ontology_count,
        completed_sync_count=completed_sync_count,
        running_task_count=running_task_count,
        recent_projects=recent_projects,
        client_usage=client_usage,
    )


async def suggest_npc_bubbles(
    db: AsyncSession,
    current_user: User,
    request: NpcSuggestionRequest,
) -> list[dict[str, Any]]:
    """首页欢迎气泡完全机械生成，不调用大模型。

    依据当前用户的产品使用阶段（usage_stage）返回固定的引导建议，
    保证首页气泡稳定、可预期、无模型依赖。
    """
    context = await build_npc_usage_context(db, current_user, request)
    return build_fallback_npc_suggestions(request, context)[: request.limit]


def build_fallback_npc_suggestions(
    request: NpcSuggestionRequest,
    context: Optional[NpcUsageContext] = None,
) -> list[dict[str, Any]]:
    module_key = str(request.module or "general_ai")
    context = context or NpcUsageContext(client_usage=_sanitize_client_usage(request.client_usage))
    if not context.llm_configured:
        return [_llm_config_required_suggestion()]
    if module_key in {"platform_onboarding", "platform"}:
        return _platform_fallback_suggestions(context)
    if module_key.startswith("project"):
        return [
            {
                "bubble_text": "要我看看这个项目下一步做什么吗？",
                "user_intent": "请结合当前项目上下文，判断这个项目下一步最应该推进什么，并给出执行计划。",
            },
            {
                "bubble_text": "我可以帮你梳理接入、建模和同步。",
                "user_intent": "请帮我梳理当前项目的数据接入、本体建模、映射和同步工作进展，并指出缺口。",
            },
        ]
    return [
        {
            "bubble_text": "需要我结合当前页面给建议吗？",
            "user_intent": "请结合当前页面和上下文，告诉我现在可以让 AI 帮我完成什么。",
        },
        {
            "bubble_text": "点我，我可以帮你规划下一步。",
            "user_intent": "请根据当前上下文，为我规划下一步操作。",
        },
    ]


def _platform_fallback_suggestions(context: NpcUsageContext) -> list[dict[str, Any]]:
    stage = context.usage_stage
    first_client_visit = bool(context.client_usage.get("is_first_platform_visit"))
    if stage == "first_visit" or first_client_visit:
        return [
            {
                "bubble_text": "第一次进来？我可以带你从创建项目开始。",
                "user_intent": "请根据当前平台概览，带我从零开始创建一个数据治理项目，并说明每一步要做什么。",
                "action": {"type": "chat", "label": "让 AI 带我"},
            },
            {
                "bubble_text": "要不要先弄清楚平台的工作方式？",
                "user_intent": "请用简单的话解释数据接入、本体建模和数据映射之间的关系，并建议我应该从哪里开始。",
                "action": {"type": "chat", "label": "了解模式"},
            },
            {
                "bubble_text": "我可以给你一个入门计划。",
                "user_intent": "请结合我第一次使用平台的情况，给我一个从创建项目到数据治理闭环的入门计划。",
            },
        ]
    if stage == "project_created":
        return [
            {
                "bubble_text": "项目已经有了，要不要先接入数据源？",
                "user_intent": "请结合我已有的项目，指导我完成第一个数据源接入。",
            },
            {
                "bubble_text": "我可以帮你选下一步。",
                "user_intent": "请根据我当前项目情况，建议接下来优先做本体建模、数据映射还是数据同步。",
            },
        ]
    if stage == "datasource_connected":
        return [
            {
                "bubble_text": "数据源已经有了，要不要让 AI 建模？",
                "user_intent": "请根据已接入的数据源，规划本体建模的下一步并说明需要我确认什么。",
            },
            {
                "bubble_text": "我可以先帮你看看数据治理缺口。",
                "user_intent": "请结合我的数据源接入情况，检查现在最值得推进的数据治理任务。",
            },
        ]
    if stage == "modeled_not_synced":
        return [
            {
                "bubble_text": "模型已经有了，要不要看看同步闭环？",
                "user_intent": "请帮我检查当前模型到数据同步发布的准备情况，并给出下一步。",
            },
            {
                "bubble_text": "我可以帮你做发布前检查。",
                "user_intent": "请结合当前本体模型和数据源，检查发布同步前还缺哪些准备。",
            },
        ]
    return [
        {
            "bubble_text": "最近项目有进展，要我找下一步缺口吗？",
            "user_intent": "请结合我最近的项目使用情况，找出最值得推进的治理任务。",
        },
        {
            "bubble_text": "要不要复盘一下治理闭环？",
            "user_intent": "请从数据接入、建模、映射到同步发布，帮我复盘当前治理闭环并指出优化点。",
        },
    ]


def _llm_config_required_suggestion() -> dict[str, Any]:
    return {
        "bubble_text": "先配置通用大模型，我就能开始帮你做治理分析。",
        "user_intent": "请带我配置系统通用大模型。",
        "action": {
            "type": "route",
            "label": "去配置",
            "route_name": "platform-settings",
            "route_path": "/platform/settings",
            "query": {"tab": "llm"},
        },
    }


def _sanitize_suggestion_action(value: Any) -> Optional[dict[str, Any]]:
    if not isinstance(value, Mapping):
        return None
    action_type = str(value.get("type") or "").strip()
    if action_type not in {"route", "chat"}:
        return None
    label = re.sub(r"\s+", " ", str(value.get("label") or "")).strip()[:12]
    if not label:
        label = "去看看" if action_type == "route" else "问问 AI"
    action: dict[str, Any] = {"type": action_type, "label": label}
    if action_type == "chat":
        return action
    route_name = re.sub(r"[^a-zA-Z0-9_.:-]", "", str(value.get("route_name") or ""))[:120]
    route_path = str(value.get("route_path") or "").strip()
    if route_name:
        action["route_name"] = route_name
    if route_path.startswith("/"):
        action["route_path"] = route_path[:240]
    query = _sanitize_action_query(value.get("query"))
    if query:
        action["query"] = query
    return action if action.get("route_name") or action.get("route_path") else None


def _sanitize_action_query(value: Any) -> dict[str, str]:
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, str] = {}
    for key, raw in value.items():
        if len(result) >= 6:
            break
        safe_key = re.sub(r"[^a-zA-Z0-9_-]", "", str(key or ""))[:40]
        if not safe_key or isinstance(raw, (Mapping, list, tuple, set)):
            continue
        safe_value = str(raw).strip()[:120]
        if safe_value:
            result[safe_key] = safe_value
    return result


async def _has_default_llm_config(db: AsyncSession) -> bool:
    from services.platform_model_runtime import (
        PlatformModelError,
        fetch_domain_model_status,
        is_platform_model_mode,
        resolve_verified_domain_id,
    )

    if is_platform_model_mode():
        try:
            domain_id = await resolve_verified_domain_id(db)
            status = await fetch_domain_model_status(domain_id)
            return status.get("status_reason") == "configured"
        except PlatformModelError:
            return False

    query = select(LLMConfig.id).where(
        LLMConfig.scene == "default",
        LLMConfig.is_active == True,
    )
    if hasattr(LLMConfig, "project_id"):
        query = query.where(LLMConfig.project_id.is_(None))
    result = await db.execute(query.limit(1))
    return result.scalar_one_or_none() is not None


async def _count_scalar(db: AsyncSession, stmt: Any) -> int:
    result = await db.execute(stmt)
    return int(result.scalar() or 0)


async def _recent_project_summaries(
    db: AsyncSession,
    current_user: User,
    project_id: Optional[int],
) -> list[dict[str, Any]]:
    stmt = (
        select(Project.id, Project.name, Project.updated_at)
        .join(ProjectMember, ProjectMember.project_id == Project.id)
        .where(ProjectMember.user_id == current_user.id)
        .order_by(Project.updated_at.desc())
        .limit(5)
    )
    if project_id is not None:
        stmt = stmt.where(Project.id == project_id)
    rows = (await db.execute(stmt)).all()
    return [
        {
            "id": row.id,
            "name": row.name,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
        for row in rows
    ]


def _sanitize_client_usage(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, Any] = {}
    if "is_first_platform_visit" in value:
        result["is_first_platform_visit"] = bool(value.get("is_first_platform_visit"))
    for key in ("platform_visit_count", "session_visit_count"):
        try:
            result[key] = max(0, min(int(value.get(key) or 0), 100000))
        except Exception:
            pass
    for key in ("last_platform_visit_at", "last_route_name"):
        raw = str(value.get(key) or "").strip()
        if raw:
            result[key] = raw[:80]
    recent_routes = value.get("recent_route_names")
    if isinstance(recent_routes, list):
        result["recent_route_names"] = [str(item)[:80] for item in recent_routes[:8] if item]
    return result

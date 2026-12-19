"""AI Runtime 对话 API。"""
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
import asyncio
import inspect
import json
import os
import re
import shutil
import socket
import time
import uuid
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, AsyncIterator, Dict, List, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Header, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, delete, exists, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db, AsyncSessionLocal
from app.deps import get_current_user
from app.exceptions import (
    BadRequestException,
    ConflictException,
    ForbiddenException,
    NotFoundException,
)
from app.log_config import get_logger
from app.time_utils import local_now, local_now_iso, utc_now

logger = get_logger(__name__)
from app.models import ArtifactBundle, ArtifactItem, User
from app.services.authz.project_access import verify_project_access
from app.models.ai_agent_run import AIAgentRun
from app.models.ai_runtime import (
    AuthorizationEnvelope,
    ConversationAttachment,
    ConversationBranch,
    ConversationContextItem,
    ConversationGoal,
    ConversationMessage,
    ConversationQueueItem,
    ConversationSession,
    ConversationTimelineEvent,
    ExecutionContextSnapshot,
)
from app.models.knowledge_v2 import KnowledgeExtractionJob
from app.schemas.ai_runtime import (
    AddConversationAttachmentRequest,
    AuthorizationEnvelopeResponse,
    ConversationAttachmentResponse,
    ConversationAttachmentBatchUploadResponse,
    ConversationBranchResponse,
    ConversationContextItemResponse,
    ConversationContextSummaryResponse,
    ConversationDetailResponse,
    ConversationGoalResponse,
    ConversationGoalUpdateRequest,
    ConversationGoalUpsertRequest,
    ConversationMessageResponse,
    ConversationQueueItemCreateRequest,
    ConversationQueueItemResponse,
    ConversationQueueItemUpdateRequest,
    ConversationRuntimeEventReplayResponse,
    ConversationSessionResponse,
    CreateConversationBranchRequest,
    CreateConversationContextItemRequest,
    CreateConversationMessageRequest,
    CreateConversationSessionRequest,
    ExecutionContextSnapshotResponse,
    PersistPartialAssistantMessageRequest,
    StopConversationStreamRequest,
    RuntimeExecutionResponse,
    RuntimeArtifactPreviewResponse,
    ResumeConversationRequest,
    StreamChatRequest,
    UpdateConversationSessionRequest,
)
from app.schemas_base import BaseResponse, BaseSchema
from services.ai_runtime.execution_status import normalize_execution_status
from services.ai_runtime.agent_profiles import get_agent_profile, is_known_agent_key
from services.ai_runtime.agent_registry import (
    AgentForbiddenError,
    AgentNotFoundError,
    AgentNotPublishedError,
    ensure_agent_usable,
)
from services.ai_runtime.user_input_contract import (
    AskContractError,
    answer_json,
    answer_to_message,
    answer_to_user_input,
    normalize_ask_answer,
    normalize_ask_questions,
    redact_ask_answer,
)
from services.ai_runtime.message_content import strip_legacy_reasoning_markers
from services.ai_runtime.model_request_events import (
    MODEL_REQUEST_FAILURE_CODES,
    bind_model_request_event_sink,
    reset_model_request_event_sink,
)
from services.ai_runtime.context_assembly import HarnessContextAssembler
from services.ai_runtime.contracts import (
    EntryEvent,
    EntryEventBuilder,
    EntryProjectScopeMismatchError,
)
from services.ai_runtime.event_store import persist_runtime_events
from services.ai_runtime import runtime_event_catalog
from services.ai_runtime.workspace_paths import resolve_workspace_root
from services.ai_runtime.run_lifecycle import (
    TERMINAL_STATUSES,
    assign_agent_run_celery_task,
    claim_agent_run,
    create_agent_run,
    finish_agent_run,
    heartbeat_agent_run_tree,
    requeue_agent_run_after_user_input,
    suspend_agent_run_for_user_input,
    transition_agent_run_stage,
)
from services.ai_runtime.trace_lifecycle import (
    ensure_primary_trace_run,
    finish_trace,
    mark_trace_running,
    mark_trace_waiting_for_user_input,
    requeue_trace_after_user_input,
    update_trace_observability,
)
from services.ai_runtime.llm_factory import build_langchain_llm_for_module
from services.ai_runtime.runtime_policy import (
    get_runtime_policy,
    runtime_celery_task_options,
    runtime_lease_seconds,
)
from services.ai_runtime.conversation_titles import (
    apply_immediate_conversation_title as _apply_immediate_conversation_title,
    conversation_title_can_be_replaced_by_ai as _conversation_title_can_be_replaced_by_ai,
    conversation_title_payload_from_conversation as _conversation_title_payload_from_conversation,
    fallback_conversation_title_from_user_content as _fallback_conversation_title_from_user_content,
    is_default_conversation_title as _is_default_conversation_title,
    is_malformed_conversation_title as _is_malformed_conversation_title,
    normalize_conversation_title_suggestion as _normalize_conversation_title_suggestion,
    schedule_conversation_title_for_user_message as _schedule_conversation_title_for_user_message,
    suggest_conversation_title as _suggest_conversation_title,
)
from services.ai_runtime.runtime_display_projector import RuntimeDisplayProjector
from services.object_storage import object_storage_service
from services.ooxml_preview_compat import normalize_ooxml_for_preview
from services.platform_ontology.token_cache import platform_token_cache
from services.ai_runtime.deepagents_kernel import DeepAgentsKernel
from services.ai_runtime.deepagents_event_adapter import DeepAgentsEventAdapter
from services.ai_runtime.db_tool_capacity import effective_db_tool_capacity
from services.ai_runtime.finalization import (
    build_quality_review_skipped_event,
    quality_review_required,
)
from services.ai_runtime.checkpoint_saver import get_checkpointer
from services.ai_runtime.observability.collector import DeepAgentsObservabilityCollector
from services.ai_runtime.observability.contracts import SpanRecord
from services.ai_runtime.observability.service import get_observability_service
from services.ai_runtime.quality_policy import QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS
from services.ai_runtime.project_context_resources import search_project_context_resources
from services.ai_runtime.runtime_store import get_runtime_store
from services.ai_runtime.tools.gateway import ToolGateway
from app.services.authz.snapshot_service import SnapshotService
from services.ai_runtime.skill_packages import SkillPackageResolver
from services.tools.registry import ToolRegistry
from services.npc.npc_suggestion_service import NpcSuggestionRequest, suggest_npc_bubbles as suggest_npc_bubbles_service

DB_TOOL_CAPACITY = effective_db_tool_capacity(
    settings.DATABASE_POOL_SIZE,
    settings.DATABASE_MAX_OVERFLOW,
)
DB_TOOL_SEMAPHORE = asyncio.Semaphore(DB_TOOL_CAPACITY)


def _hydrate_knowledge_message_files(payload: dict, job_files_by_id: dict[int, list[dict]]) -> dict:
    """Expose registered extraction files for display without changing execution input."""
    hydrated = dict(payload or {})
    if hydrated.get("attachments") or hydrated.get("files") or hydrated.get("attachment_files"):
        return hydrated
    execution_context = hydrated.get("execution_context")
    job_id = execution_context.get("job_id") if isinstance(execution_context, dict) else None
    try:
        job_files = job_files_by_id.get(int(job_id)) if job_id is not None else None
    except (TypeError, ValueError):
        job_files = None
    if job_files:
        hydrated["attachments"] = job_files
        hydrated["files"] = job_files
    return hydrated


def _serialize_knowledge_job_files(job: KnowledgeExtractionJob) -> list[dict]:
    options = job.options_json or {}
    files = options.get("files")
    if not isinstance(files, list) or not files:
        files = [{
            "file_id": options.get("file_id"),
            "file_name": options.get("file_name"),
            "file_type": options.get("file_type"),
            "file_size": options.get("file_size"),
        }]
    serialized: list[dict] = []
    seen: set[str] = set()
    for item in files:
        if not isinstance(item, dict):
            continue
        file_id = str(item.get("file_id") or "").strip()
        file_name = str(item.get("file_name") or item.get("name") or "").strip()
        key = file_id or file_name
        if not key or not file_name or key in seen:
            continue
        seen.add(key)
        serialized.append({
            "file_id": file_id or None,
            "file_name": file_name,
            "file_type": item.get("file_type"),
            "file_size": item.get("file_size"),
            "download_url": f"/api/v1/files/{file_id}/download" if file_id else None,
        })
    return serialized


router = APIRouter(prefix="/ai/conversations", tags=["AI Runtime"])
# Single fact source: runtime_event_catalog owns the event vocabulary shared
# by the kernel, the replay/SSE contract and the frontend-generated catalog.
TERMINAL_RUNTIME_EVENT_TYPES = runtime_event_catalog.TERMINAL_RUNTIME_EVENT_TYPES


_RUNTIME_DISPLAY_PROJECTOR = RuntimeDisplayProjector()
_ACTIVE_STREAM_CANCEL_REQUESTS: set[tuple[str, str]] = set()
_ACTIVE_HARNESS_BACKGROUND_TASKS: dict[tuple[str, str], asyncio.Task] = {}
_ACTIVE_HARNESS_BACKGROUND_TASKS_LOCK = asyncio.Lock()
_ACTIVE_OBSERVABILITY_CLOSE_TASKS: set[asyncio.Task[Any]] = set()
_HARNESS_EXECUTION_SEMAPHORE: Optional[asyncio.Semaphore] = None
_HARNESS_EXECUTION_SEMAPHORE_LIMIT: Optional[int] = None
_STREAM_TERMINAL_STATE_LOCKS: dict[tuple[str, str], asyncio.Lock] = {}
_STREAM_TERMINAL_STATE_LOCKS_LOCK = asyncio.Lock()


class SearchContextResourcesRequest(BaseModel):
    project_id: int
    query: str = ""
    resource_types: List[str] = Field(default_factory=list)
    module: Optional[str] = None
    current_context: Dict[str, Any] = Field(default_factory=dict)
    context_refs: List[Dict[str, Any]] = Field(default_factory=list)
    limit_per_type: int = Field(default=8, ge=1, le=20)
    page: int = Field(default=1, ge=1)
    page_size: Optional[int] = Field(default=None, ge=1, le=100)


def _runtime_json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(k): _runtime_json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_runtime_json_safe(item) for item in value]
    return value

async def _build_langchain_llm_for_module(
    db: AsyncSession,
    module: str,
    project_id: int = 0,
    model_config_id: int | None = None,
):
    """构建本轮 Harness 使用的模型客户端。

    `model_config_id` 是**已解析好的生效档案 id**：链为
    会话级模型绑定（`conversation_sessions.model_config_id`，NULL = 跟随默认）
    → 用户级默认模型（`users.settings`，见文件末尾 `_resolve_effective_model_config_id`）
    → None（= 平台默认场景档案）。切换下一轮生效（每轮都重新读库 + 缓存 key 含档案 id）。
    """
    return await build_langchain_llm_for_module(
        db,
        module,
        project_id=project_id,
        model_config_id=model_config_id,
    )


def _build_tool_caller(tools_by_name: dict):
    """构建标准 ToolCaller。"""
    async def _call(tool_key: str, args: dict) -> dict:
        tool = tools_by_name.get(tool_key)
        if tool is None:
            raise KeyError(f"Tool not found: {tool_key}")
        raw_result = await tool.ainvoke(args)
        if isinstance(raw_result, str):
            return {"result": raw_result}
        if isinstance(raw_result, dict):
            return raw_result
        return {"result": str(raw_result)}
    return _call


def _current_message_execution_context(
    user_msg: Optional[ConversationMessage],
    request_execution_context: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Return the structured context that belongs to the current user turn only."""
    payload = getattr(user_msg, "structured_payload", None)
    if isinstance(request_execution_context, dict):
        context = dict(request_execution_context)
        if (
            "page_context" not in context
            and isinstance(payload, dict)
            and isinstance(payload.get("page_context"), dict)
        ):
            context["page_context"] = dict(payload["page_context"])
        _merge_current_message_files(context, payload)
        return context
    if isinstance(payload, dict) and isinstance(payload.get("execution_context"), dict):
        context = dict(payload["execution_context"])
        if isinstance(payload.get("page_context"), dict):
            context.setdefault("page_context", dict(payload["page_context"]))
        _merge_current_message_files(context, payload)
        return context
    context: Dict[str, Any] = {}
    _merge_current_message_files(context, payload)
    return context


def _merge_current_message_files(
    context: Dict[str, Any],
    payload: Optional[Dict[str, Any]],
) -> None:
    """Merge current user message attachments into the Harness entry context."""
    if not isinstance(payload, dict):
        return
    attachments = _dedupe_context_files([
        *(context.get("attachments") if isinstance(context.get("attachments"), list) else []),
        *(payload.get("attachments") if isinstance(payload.get("attachments"), list) else []),
        *(payload.get("files") if isinstance(payload.get("files"), list) else []),
    ])
    if not attachments:
        return
    context["attachments"] = attachments
    context["files"] = _dedupe_context_files([
        *(context.get("files") if isinstance(context.get("files"), list) else []),
        *attachments,
    ])


def _dedupe_context_files(files: List[Any]) -> List[Dict[str, Any]]:
    deduped: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for item in files:
        if not isinstance(item, dict):
            continue
        key = str(
            item.get("attachment_id")
            or item.get("file_id")
            or item.get("object_key")
            or item.get("workspace_path")
            or item.get("file_name")
            or item.get("name")
            or ""
        ).strip()
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(dict(item))
    return deduped


_RELATED_ENTITY_ECTX_KEY = {
    "datasource": "datasource_id",
    "data_source": "datasource_id",
    "ontology_workspace": "workspace_id",
    "ontology_model": "model_id",
    "ontology_session": "session_id",
}


def _inject_related_entity_context(
    conversation: ConversationSession,
    execution_context: Dict[str, Any],
) -> Dict[str, Any]:
    """把会话关联实体注入执行上下文（如 data_access 会话的 datasource_id）。

    当 execution_context 显式声明 entity_type 为 null（项目级意图，例如工作台
    「一键建模」入口已由 buildProjectWideAiExecutionContext 剥离实体）时，不得用
    会话绑定的单一数据源覆盖该意图，否则项目级建模会被收窄到单个数据源。
    """
    context = dict(execution_context)
    if not conversation.related_entity_type or not conversation.related_entity_id:
        return context
    entity_scope_explicitly_null = (
        "entity_type" in context and context.get("entity_type") in (None, "")
    )
    if entity_scope_explicitly_null:
        return context
    _ectx_key = _RELATED_ENTITY_ECTX_KEY.get(conversation.related_entity_type)
    if not _ectx_key:
        return context
    if _ectx_key in context:
        logger.debug(
            "skip entity-bound injection: %s=%s already in execution_context (conversation_id=%s)",
            _ectx_key, context.get(_ectx_key), conversation.conversation_id,
        )
        return context
    _raw_id = str(conversation.related_entity_id)
    # 处理 "datasource:105" 格式
    if ":" in _raw_id:
        _raw_id = _raw_id.split(":", 1)[-1]
    try:
        context[_ectx_key] = int(_raw_id)
    except (ValueError, TypeError):
        context[_ectx_key] = _raw_id
    return context


def _rule_domains_for_stage(stage: Optional[str]) -> list[str]:
    """按阶段给出默认 Rule Domain 摘要。"""
    if stage == "phase_c_ontology_modeling":
        return ["ontology_modeling", "tool_governance"]
    if stage == "phase_d_knowledge_extraction":
        return ["knowledge_extraction", "tool_governance"]
    if stage == "phase_e_mapping_rule_design":
        return ["mapping_rule_design", "tool_governance"]
    return ["global_agent_runtime"]


def _derive_allowed_memory_scopes(*, project_id: Optional[int], system_permissions: set[str]) -> list[str]:
    """基于当前权限快照推导可用记忆层级。"""
    scopes = ["session", "user"]
    if project_id is not None:
        scopes.append("project")
    if "system.setting.manage" in system_permissions:
        scopes.extend(["system", "case"])
    return scopes


def _derive_allowed_prompt_layers(*, project_id: Optional[int]) -> list[str]:
    """按最新治理口径返回可用提示层。"""
    layers = ["system"]
    if project_id is not None:
        layers.append("project")
    layers.extend(["user", "session"])
    return layers


async def _ensure_authorization_envelope(
    db: AsyncSession,
    *,
    current_user: User,
    project_id: Optional[int],
) -> AuthorizationEnvelope:
    """生成并绑定最小可审计的授权包。"""
    snapshot = await SnapshotService(db).build_for_user(current_user)
    system_permissions = set(snapshot.get("system_permissions") or [])
    project_permissions = set()
    if project_id is not None:
        project_permissions = set((snapshot.get("project_permissions") or {}).get(str(project_id), []))

    allowed_skill_keys: list[str] = []
    runtime_tool_keys: list[str] = []
    tool_registry = ToolRegistry()
    try:
        allowed_skill_keys = sorted(package.skill_key for package in SkillPackageResolver(project_id=project_id).list_packages())
        runtime_tool_keys = tool_registry.get_runtime_tool_keys(
            system_permissions=system_permissions,
            project_permissions=project_permissions,
            is_superuser=bool(current_user.is_superuser),
        )
    except Exception:
        allowed_skill_keys = []
        runtime_tool_keys = []

    envelope = AuthorizationEnvelope(
        envelope_id=f"env_{uuid.uuid4().hex[:20]}",
        user_id=current_user.id,
        project_id=project_id,
        organization_ids=[],
        group_ids=[],
        global_roles=[],
        project_roles=[],
        domain_ids=list(((snapshot.get("data_access_summary") or {}).get("domain_ids") or [])),
        permission_snapshot={
            "system_permissions": sorted(system_permissions),
            "project_permissions": (
                {str(project_id): sorted(project_permissions)}
                if project_id is not None
                else {}
            ),
            "domain_permissions": snapshot.get("domain_permissions", {}),
            "memberships": snapshot.get("memberships", {}),
            "meta": snapshot.get("meta", {}),
        },
        data_policy_snapshot={
            "project_id": project_id,
            "data_access_summary": snapshot.get("data_access_summary", {}),
            "requires_project_scope": project_id is not None,
        },
        runtime_tool_keys=runtime_tool_keys,
        allowed_skill_keys=allowed_skill_keys,
        allowed_memory_scopes=_derive_allowed_memory_scopes(
            project_id=project_id,
            system_permissions=system_permissions,
        ),
        allowed_memory_domains=list(((snapshot.get("data_access_summary") or {}).get("domain_ids") or [])),
        allowed_prompt_layers=_derive_allowed_prompt_layers(project_id=project_id),
    )
    db.add(envelope)
    await db.flush()
    return envelope


def _extract_runtime_context_summary(
    conversation: ConversationSession,
    db_context_items: list[ConversationContextItem],
    db_attachments: list[ConversationAttachment],
    latest_execution_context: Optional[ExecutionContextSnapshot] = None,
) -> Dict[str, Any]:
    """从页面上下文与会话上下文中提取统一摘要。"""
    summary: Dict[str, Any] = {}
    if conversation.related_entity_type:
        summary["related_entity_type"] = conversation.related_entity_type
    if conversation.related_entity_id:
        summary["related_entity_id"] = conversation.related_entity_id
    for item in db_context_items:
        if item.item_type != "page_context":
            continue
        content = dict(item.normalized_content or {})
        summary.update({
            "module": content.get("module"),
            "route_name": content.get("route_name"),
            "route_path": content.get("route_path"),
            "project_id": content.get("project_id") or conversation.project_id,
            "entity_type": content.get("entity_type"),
            "entity_id": content.get("entity_id"),
            "summary": content.get("summary"),
        })
        selection = dict(content.get("selection") or {})
        runtime_summary = dict(content.get("runtime_summary") or {})
        filters = dict(content.get("filters") or {})
        if selection:
            summary["selection"] = selection
        if filters:
            summary["filters"] = filters
        summary.update(runtime_summary)
    if db_attachments:
        latest_attachment = db_attachments[-1]
        summary["latest_attachment"] = {
            "attachment_id": latest_attachment.attachment_id,
            "file_name": latest_attachment.file_name,
            "file_type": latest_attachment.file_type,
            "object_key": latest_attachment.object_key,
            "summary": latest_attachment.summary,
        }
        summary["attachment_count"] = len(db_attachments)
    if latest_execution_context is not None:
        execution_summary = dict(latest_execution_context.context_summary or {})
        if execution_summary:
            summary["latest_execution"] = {
                "runtime_id": latest_execution_context.runtime_id,
                "runtime_type": latest_execution_context.runtime_type,
                "execution_status": latest_execution_context.execution_status,
                "summary": execution_summary.get("decision_summary"),
            }
            if execution_summary.get("artifact_ref"):
                summary["artifact_ref"] = execution_summary.get("artifact_ref")
                artifact_ref = dict(execution_summary.get("artifact_ref") or {})
                for key in ["datasource_id", "bundle_id", "snapshot_id", "artifact_id", "session_id", "report_id"]:
                    if artifact_ref.get(key) is not None and summary.get(key) is None:
                        summary[key] = artifact_ref.get(key)
            if execution_summary.get("task_ref"):
                summary["task_ref"] = execution_summary.get("task_ref")
                task_ref = dict(execution_summary.get("task_ref") or {})
                for key in ["session_id", "task_id", "status"]:
                    if task_ref.get(key) is not None and summary.get(key) is None:
                        summary[key] = task_ref.get(key)
            if execution_summary.get("jump_target"):
                summary["jump_target"] = execution_summary.get("jump_target")
    if conversation.project_id and "project_id" not in summary:
        summary["project_id"] = conversation.project_id
    return summary


async def _get_conversation_or_404(
    db: AsyncSession,
    conversation_id: str,
    current_user: User,
    *,
    for_update: bool = False,
) -> ConversationSession:
    statement = select(ConversationSession).where(
        ConversationSession.conversation_id == conversation_id
    )
    if for_update:
        statement = statement.with_for_update()
    result = await db.execute(statement)
    conversation = result.scalar_one_or_none()
    if not conversation:
        raise NotFoundException("ConversationSession", conversation_id)
    if conversation.project_id is not None:
        await verify_project_access(conversation.project_id, current_user, db)
    elif conversation.owner_user_id != current_user.id and not current_user.is_superuser:
        raise NotFoundException("ConversationSession", conversation_id)
    return conversation


# ==================== 会话级模型绑定（2026-10-08） ====================
# 用户需求：像 DSH 一样在对话框里快捷切换大模型，同时保留平台精细化的模型配置。
# 口径：
#   * 选择（selection）与会话绑定，改的是"这个会话下一轮用哪条模型档案"，不动全局；
#   * NULL = 跟随该场景的平台默认模型；
#   * 切换下一轮生效（每轮重新读库 + LLM 缓存 key 含档案 id）；
#   * 只有**会话所有者**（或超级管理员）能改；其他有访问权的人只读展示。
# 超时不在模型档案上做文章：见 `services.ai_runtime.runtime_policy` 的模型请求超时。
#
# **候选池只列「通用大模型」场景（用户 2026-10-08 纠正）**：要的是"通用大模型可以配置
# 多个不同地址/密钥的档案，用户在对话框下面挑一个"，不是"通用 ↔ 轻量"的场景切换。
# 轻量模型是平台内部角色（标题生成/结构化等），不进用户可见的模型切换列表。

_CONVERSATION_MODEL_SCENE = "default"


def _endpoint_host(base_url: Any) -> str:
    """端点主机名（候选卡片用它区分"同模型不同地址"，**不含路径与任何凭据**）。"""
    text = str(base_url or "").strip()
    if not text:
        return ""
    without_scheme = text.split("://", 1)[-1]
    return without_scheme.split("/", 1)[0]


def _model_candidate_payload(config: Any, *, connection: Any = None) -> Dict[str, Any]:
    """候选模型卡片：只暴露选择需要的字段（**不含完整 base_url / api_key**）。"""
    runtime_config = config.config if isinstance(config.config, dict) else {}
    endpoint = getattr(connection, "base_url", None) or getattr(config, "base_url", None)
    return {
        "id": int(config.id),
        "label": str(config.name or config.model_name or f"配置 {config.id}"),
        "model_name": str(config.model_name or ""),
        "scene": str(config.scene or "default"),
        "is_active": bool(config.is_active),
        "priority": int(config.priority or 0),
        # 连接（端点 + 密钥）是拆出来的一层：候选之间可能"同名模型、不同地址/密钥"
        "connection_id": getattr(config, "provider_id", None),
        "connection_name": str(getattr(connection, "name", "") or ""),
        "endpoint_host": _endpoint_host(endpoint),
        "has_api_key": bool(getattr(connection, "api_key_encrypted", None)) or bool(
            getattr(config, "api_key_encrypted", None)
        ),
        "context_window_k": runtime_config.get("context_window_k"),
        "max_tokens": runtime_config.get("max_tokens"),
        "reasoning_effort": runtime_config.get("reasoning_effort"),
        # 档案上的超时是"可选覆盖"：null 表示跟随 AI 运行策略。
        "timeout_override_seconds": runtime_config.get("timeout_seconds"),
    }


async def _conversation_model_payload(
    db: AsyncSession,
    conversation: ConversationSession,
    *,
    current_user: User,
) -> Dict[str, Any]:
    """会话模型绑定现状 + 可切换的候选池（一次请求给前端足够渲染的东西）。"""
    from app.models import LLMConfig, LLMProvider

    candidates = list(
        (
            await db.execute(
                select(LLMConfig)
                .where(LLMConfig.scene == _CONVERSATION_MODEL_SCENE)
                .order_by(
                    LLMConfig.is_active.desc(),
                    LLMConfig.priority.asc(),
                    LLMConfig.id.asc(),
                )
            )
        ).scalars().all()
    )
    connection_ids = {
        int(item.provider_id)
        for item in candidates
        if getattr(item, "provider_id", None) is not None
    }
    connections = {}
    if connection_ids:
        connections = {
            provider.id: provider
            for provider in (
                await db.execute(
                    select(LLMProvider).where(LLMProvider.id.in_(connection_ids))
                )
            ).scalars().all()
        }
    platform_default = next((item for item in candidates if item.is_active), None)
    bound_id = getattr(conversation, "model_config_id", None)
    bound = next((item for item in candidates if item.id == bound_id), None)
    # 用户级默认模型（2026-10-08 P1）：只在**会话没有绑定**时参与解析，即
    # 「会话绑定 → 用户默认 → 平台默认」；会话列的 `NULL = 跟随默认` 语义不变。
    # 取值口径与候选池相同（必须是通用场景档案），指向不可用档案时自动回退平台默认。
    user_default_pref_id = await _user_default_model_config_id(
        db, getattr(conversation, "owner_user_id", None)
    )
    user_default = next((item for item in candidates if item.id == user_default_pref_id), None)
    effective = bound or user_default or platform_default
    is_owner = (
        getattr(conversation, "owner_user_id", None) == current_user.id
        or bool(getattr(current_user, "is_superuser", False))
    )
    can_promote = bool(is_owner) and await _can_manage_models(db, current_user)
    return {
        "conversation_id": conversation.conversation_id,
        "model_config_id": int(bound.id) if bound is not None else None,
        "model_name": str(effective.model_name) if effective is not None else "",
        "model_label": (
            str(effective.name or effective.model_name) if effective is not None else ""
        ),
        "model_endpoint_host": _endpoint_host(
            getattr(effective, "base_url", None)
            if effective is not None
            else None
        ),
        # conversation = 本会话绑定；user_default = 会话未绑定、走该用户的默认模型；
        # platform_default = 跟随平台默认（含绑定/用户默认失效后的回落）。
        # 前端目前只判 `source === 'conversation'`，新增取值向后兼容。
        "source": (
            "conversation"
            if bound is not None
            else ("user_default" if user_default is not None else "platform_default")
        ),
        "binding_missing": bound_id is not None and bound is None,
        # 用户默认模型（供对话框模型入口渲染"用户默认"一档）
        "user_default_model_id": int(user_default.id) if user_default is not None else None,
        "user_default_model_label": (
            str(user_default.name or user_default.model_name or "")
            if user_default is not None
            else ""
        ),
        "can_switch": bool(is_owner),
        # 「把当前模型设为平台默认」是平台级写入：只有能管理模型配置的人才给这个入口
        # （否则非管理员会看到并点到它，然后吃 403）。
        "can_promote": can_promote,
        "platform_default_model_id": int(platform_default.id) if platform_default is not None else None,
        "candidates": [
            _model_candidate_payload(
                item,
                connection=connections.get(getattr(item, "provider_id", None)),
            )
            for item in candidates
        ],
    }


async def _can_manage_models(db: AsyncSession, user: User) -> bool:
    """是否有权管理模型配置（决定"设为平台默认"这类入口是否可见）。"""
    if bool(getattr(user, "is_superuser", False)):
        return True
    from app.services.authz.authorization_service import AuthorizationService

    try:
        return await AuthorizationService(db).has_permission(
            user=user,
            permission_code="system.user.manage",
            scope_type="system",
            scope_id=None,
        )
    except Exception:
        return False


async def _conversation_model_bindings(
    db: AsyncSession,
    conversations: list,
) -> Dict[str, Dict[str, Any]]:
    """批量投影"每个会话用哪个模型"（供会话列表/详情展示，避免左栏看不出来）。

    只回名称与端点主机名，不回完整 URL（与候选池同一口径）。
    """
    from app.models import LLMConfig, LLMProvider

    ids = {
        int(item.model_config_id)
        for item in conversations
        if getattr(item, "model_config_id", None) is not None
    }
    if not ids:
        return {}
    configs = {
        config.id: config
        for config in (
            await db.execute(select(LLMConfig).where(LLMConfig.id.in_(ids)))
        ).scalars().all()
    }
    provider_ids = {
        int(config.provider_id)
        for config in configs.values()
        if getattr(config, "provider_id", None) is not None
    }
    providers = {}
    if provider_ids:
        providers = {
            provider.id: provider
            for provider in (
                await db.execute(select(LLMProvider).where(LLMProvider.id.in_(provider_ids)))
            ).scalars().all()
        }
    bindings: Dict[str, Dict[str, Any]] = {}
    for conversation in conversations:
        bound_id = getattr(conversation, "model_config_id", None)
        if bound_id is None:
            continue
        config = configs.get(int(bound_id))
        if config is None:  # 档案被删（外键 SET NULL 之外的脏数据）→ 当作没绑定
            continue
        provider = providers.get(getattr(config, "provider_id", None))
        endpoint = getattr(provider, "base_url", None) or getattr(config, "base_url", None)
        bindings[conversation.conversation_id] = {
            "model_config_id": int(config.id),
            "model_label": str(config.name or config.model_name or ""),
            "model_name": str(config.model_name or ""),
            "connection_name": str(getattr(provider, "name", "") or ""),
            "endpoint_host": _endpoint_host(endpoint),
        }
    return bindings


class ConversationModelUpdate(BaseModel):
    """会话级模型绑定更新（null = 恢复跟随平台默认）。"""

    model_config_id: Optional[int] = Field(
        None,
        description="llm_configs.id；传 null 表示恢复跟随平台默认模型",
    )


@router.get("/{conversation_id}/model")
async def get_conversation_model(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """读取会话当前使用的模型与可切换候选（供 AI 对话框底部的模型入口）。"""
    from services.platform_model_runtime import (
        PlatformModelError,
        build_platform_model_payload,
        is_platform_model_mode,
        resolve_verified_domain_id,
        user_can_manage_platform_models,
    )

    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    if is_platform_model_mode():
        try:
            domain_id = await resolve_verified_domain_id(
                db,
                project_id=conversation.project_id,
                user=current_user,
            )
        except PlatformModelError:
            domain_id = None
        return BaseResponse.ok(
            message="会话模型已返回",
            data=await build_platform_model_payload(
                domain_id,
                can_manage_models=user_can_manage_platform_models(current_user),
                conversation_id=conversation.conversation_id,
            ),
        )
    return BaseResponse.ok(
        message="会话模型已返回",
        data=await _conversation_model_payload(db, conversation, current_user=current_user),
    )


@router.put("/{conversation_id}/model")
async def update_conversation_model(
    conversation_id: str,
    payload: ConversationModelUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """切换该会话使用的模型（下一轮生效）；传 null 恢复跟随默认。

    成功后追加一条**用户可见的时间线留痕**（"本会话模型已切换为…"），
    复用现有事件类型，见文件末尾 `_record_conversation_model_switch` 的说明。
    """
    from app.models import LLMConfig
    from services.platform_model_runtime import is_platform_model_mode

    if is_platform_model_mode():
        raise ForbiddenException(
            "融合部署模式下模型由平台按域统一管理，请在平台「系统设置 → 模型配置」中维护"
        )

    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    is_owner = (
        getattr(conversation, "owner_user_id", None) == current_user.id
        or bool(getattr(current_user, "is_superuser", False))
    )
    if not is_owner:
        raise ForbiddenException("只有会话所有者可以切换该会话使用的模型")

    bound_config = None
    if payload.model_config_id is None:
        conversation.model_config_id = None
    else:
        config = (
            await db.execute(select(LLMConfig).where(LLMConfig.id == int(payload.model_config_id)))
        ).scalar_one_or_none()
        if config is None:
            raise NotFoundException("LLMConfig", payload.model_config_id)
        if str(config.scene or "") != _CONVERSATION_MODEL_SCENE:
            raise BadRequestException(
                "只能把「通用大模型」设为会话模型；向量嵌入模型不能对话，轻量模型是平台内部角色"
            )
        conversation.model_config_id = int(config.id)
        bound_config = config
    await db.commit()
    await db.refresh(conversation)
    logger.info(
        "Conversation model switched: conversation=%s user=%s model_config_id=%s",
        conversation.conversation_id,
        current_user.id,
        conversation.model_config_id,
    )
    # 切换留痕：对话历史里要看得出来"这条回答是哪个模型给的"、模型自己也知道上一轮换了模型。
    # 留痕失败不能让"切换"本身失败（模型已经切过去了），所以只记日志、不向上抛。
    notice_event = None
    try:
        notice_event = await _record_conversation_model_switch(
            db,
            conversation=conversation,
            bound_config=bound_config,
        )
    except Exception:
        await db.rollback()
        logger.exception(
            "Failed to record conversation model switch notice: conversation=%s",
            conversation.conversation_id,
        )
        # rollback 会让会话对象过期；下面还要组装响应，先把属性重新读回来。
        await db.refresh(conversation)
    response_payload = await _conversation_model_payload(
        db, conversation, current_user=current_user
    )
    if notice_event:
        # 把刚落库的留痕事件一并回给前端：省一次时间线重放就能立刻显示"模型已切换"。
        response_payload = {**response_payload, "model_switch_notice": notice_event}
    return BaseResponse.ok(
        message="会话模型已更新（下一轮生效）",
        data=response_payload,
    )


def _sync_conversation_execution_state(
    conversation: ConversationSession,
    *,
    execution_status: Optional[str] = None,
    summary: Optional[str] = None,
) -> None:
    """同步会话摘要和是否仍在运行，业务结果状态由各自事件承载。"""
    if execution_status is not None:
        conversation.last_execution_status = _normalize_conversation_runtime_status(execution_status)
    if summary is not None:
        conversation.current_summary = strip_legacy_reasoning_markers(summary)


def _normalize_conversation_runtime_status(status: Optional[str]) -> str:
    raw = str(status or "").strip().lower()
    if raw in {
        "waiting_user_input",
        "waiting_confirmation",
        "pending_confirmation",
        "suspended",
    }:
        return "waiting_user_input"
    if raw in {"streaming", "running", "in_progress", "processing", "executing", "queued", "pending"}:
        return "running"
    return "ended"


def _conversation_runtime_is_running(status: Optional[str]) -> bool:
    return _normalize_conversation_runtime_status(status) == "running"


def _conversation_response_payload(
    conversation: ConversationSession,
    *,
    latest_execution_context: Optional[ExecutionContextSnapshot] = None,
    runtime_status: Optional[str] = None,
    message_count: Optional[int] = None,
    first_user_content: Optional[str] = None,
    goal_phase: Optional[str] = None,
) -> Dict[str, Any]:
    """构造会话列表响应，并附带最新运行态摘要供工作台导航使用。"""
    payload = ConversationSessionResponse.model_validate(conversation).model_dump()
    if isinstance(payload.get("current_summary"), str):
        payload["current_summary"] = strip_legacy_reasoning_markers(
            payload["current_summary"]
        )
    if _is_malformed_conversation_title(payload.get("title")):
        payload["title"] = _fallback_conversation_title_from_user_content(
            first_user_content or conversation.current_summary,
        )
    resolved_status = runtime_status or _resolve_conversation_runtime_status(
        conversation,
        latest_execution_context=latest_execution_context,
    )
    read_state = _derive_conversation_read_state(conversation)
    payload.update({
        "runtime_status": resolved_status,
        "last_execution_status": resolved_status,
        "read_state": read_state["read_state"],
        "has_unread": read_state["has_unread"],
        "unread_count": read_state["unread_count"],
    })
    if message_count is not None:
        payload["message_count"] = message_count
    if latest_execution_context:
        payload["context_summary"] = dict(latest_execution_context.context_summary or {})
    payload["goal_phase"] = goal_phase
    # 会话级模型绑定（有就带上；名称/主机名由 `_conversation_model_bindings` 批量补齐）
    payload["model_config_id"] = getattr(conversation, "model_config_id", None)
    return payload


def _derive_conversation_read_state(conversation: ConversationSession) -> Dict[str, Any]:
    """基于会话访问时间推导单用户会话已读状态。"""
    last_message_at = conversation.last_message_at
    last_accessed_at = conversation.last_accessed_at
    has_unread = False
    if last_message_at is not None and last_accessed_at is None:
        has_unread = True
    elif last_message_at is not None and last_accessed_at is not None:
        try:
            has_unread = last_message_at > last_accessed_at
        except TypeError:
            has_unread = False
    return {
        "read_state": "unread" if has_unread else "read",
        "has_unread": has_unread,
        "unread_count": 1 if has_unread else 0,
    }


def _resolve_conversation_runtime_status(
    conversation: ConversationSession,
    *,
    latest_execution_context: Optional[ExecutionContextSnapshot] = None,
    terminal_event_status: Optional[str] = None,
    latest_runtime_event_at: Optional[datetime] = None,
    active_agent_run: Optional[AIAgentRun] = None,
) -> str:
    """会话只投影是否仍在处理；工具和业务操作保留各自结果状态。"""
    conversation_status = _normalize_conversation_runtime_status(
        conversation.last_execution_status
    )
    if _agent_run_has_live_lease(active_agent_run):
        return "running"
    if conversation_status == "waiting_user_input":
        return "waiting_user_input"
    if terminal_event_status:
        return "ended"
    if (
        active_agent_run is not None
        and str(active_agent_run.status or "").strip().lower() in TERMINAL_STATUSES
    ):
        # 最新一轮 Agent Run 已是终态（succeeded/failed/timed_out/cancelled），
        # 会话运行态立即结束，不再等待 conversation.last_execution_status 的异步同步。
        return "ended"

    if (
        _is_stale_runtime_without_terminal_event(latest_runtime_event_at)
        and not _agent_run_has_live_lease(active_agent_run)
    ):
        if _conversation_runtime_is_running(conversation.last_execution_status) or (
            latest_execution_context is not None
            and _conversation_runtime_is_running(latest_execution_context.execution_status)
        ):
            return "ended"

    if conversation_status == "running":
        if latest_runtime_event_at:
            return "running"
        return "ended" if (
            _is_stale_running_conversation(conversation)
            and not _agent_run_has_live_lease(active_agent_run)
        ) else "running"

    if latest_execution_context is not None:
        execution_status = _normalize_conversation_runtime_status(
            latest_execution_context.execution_status
        )
        if execution_status == "waiting_user_input":
            return "waiting_user_input"
        if execution_status == "running":
            if latest_runtime_event_at:
                return "running"
            return "ended" if (
                _is_stale_running_conversation(conversation)
                and not _agent_run_has_live_lease(active_agent_run)
            ) else "running"
        return "ended"
    return "ended"


def _runtime_event_execution_status(payload: Optional[Dict[str, Any]]) -> Optional[str]:
    """从 runtime event 推导会话是否已结束，不解释业务执行结果。"""
    if not isinstance(payload, dict):
        return None
    event_type = str(payload.get("event_type") or payload.get("type") or "")
    if event_type == "error":
        return "ended"
    if event_type != "done":
        return None
    return "ended"


def _runtime_event_is_terminal(payload: Optional[Dict[str, Any]]) -> bool:
    return _runtime_event_execution_status(payload) is not None


def _runtime_event_indicates_running(payload: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(payload, dict):
        return False
    event_type = str(payload.get("event_type") or payload.get("type") or "")
    if event_type in {"tool_call_started", "assistant_message_delta", "state_patch", "context_snapshot_created"}:
        return True
    status = str(payload.get("status") or "").strip().lower()
    return status in {"running", "pending", "queued", "in_progress"}


def _runtime_event_indicates_waiting_user_input(
    payload: Optional[Dict[str, Any]],
) -> bool:
    return bool(
        isinstance(payload, dict)
        and str(payload.get("event_type") or payload.get("type") or "")
        == "waiting_user_input"
    )


def _agent_run_stage_for_runtime_event(
    payload: Optional[Dict[str, Any]],
) -> Optional[str]:
    """Map a truthful runtime lifecycle event to the durable parent Run stage."""

    if not isinstance(payload, dict):
        return None
    event_type = str(payload.get("event_type") or payload.get("type") or "")
    if event_type.startswith("tool_call_"):
        return "tool_running"
    if event_type == "model_request_status":
        # 模型请求的生命周期必须落到阶段上：否则工具跑完、模型请求已发出但还没吐 token 的
        # 这段时间里，stage 会**滞留在 tool_running** —— 看护按"工具无进展"（300s）判死，
        # 并把模型侧卡顿误标成 `tool_idle_timeout`（真机 409：最后一次工具 13:40:51 返回，
        # 之后 332 秒无产出，报的却是"工具执行长时间没有进展。"）。
        # 取值来源：`services/ai_runtime/observed_litellm.py` 的 `state=`
        # （waiting / streaming / recovered / completed / compacting）。
        state = str(payload.get("state") or payload.get("phase") or "").strip().lower()
        if state in {"waiting", "compacting"}:
            return "waiting_first_token"
        if state in {"streaming", "recovered"}:
            return "model_streaming"
        return None
    if event_type in {"assistant_message_delta", "assistant_reasoning_delta"}:
        # 推理（thinking）增量同样是**模型在输出**：不把它算作模型活动的话，
        # 长推理阶段会被按当前阶段预算判"无进展"（前者是 model_streaming 的
        # 180s 预算里没有 token 进账，后者可能还停在 tool_running 吃 300s 预算）。
        return "model_streaming"
    if (
        event_type == "quality_agent_activity_changed"
        and str(payload.get("status") or "").strip().lower() == "running"
    ):
        return "quality_review"
    return None


RUN_STAGE_REFRESH_SECONDS = 20.0


def _should_record_run_stage(
    current_stage: Optional[str],
    target_stage: Optional[str],
    *,
    seconds_since_last_record: float,
    refresh_seconds: float = RUN_STAGE_REFRESH_SECONDS,
) -> bool:
    """是否要把这次事件反映到 Run 的 stage 上（**纯函数**，便于锁住这条容易被写错的规则）。

    背景：`trace_lifecycle._expired_run_terminal` 按 stage 选超时预算
    （waiting_first_token / model_streaming / tool_running），所以 stage 必须跟着
    "当前在等模型还是在跑工具"来回切。历史实现只记一次 `model_streaming`，
    结果**首次工具调用之后**整轮都停在 `tool_running`：模型侧的长响应被按
    "工具无进展"（300s）预算判死，并误标成 `tool_idle_timeout`
    （真机 70 条 tool_idle_timeout 里 61 条其实已经拿到过模型 token）。

    - `tool_running` / `quality_review`：阶段变化才写（工具事件本身不密集）；
    - `model_streaming`：阶段变化必写（从工具切回模型），同阶段按 `refresh_seconds`
      节流刷新——既保证长流式响应持续更新活动时间，又不会每个增量都写库。
    """
    if not target_stage:
        return False
    if target_stage in {"tool_running", "quality_review"}:
        return current_stage != target_stage
    if target_stage == "model_streaming":
        return current_stage != target_stage or seconds_since_last_record >= max(float(refresh_seconds), 1.0)
    return False


def _runtime_event_indicates_open_turn(payload: Optional[Dict[str, Any]]) -> bool:
    """识别本轮已有运行事件但还没有 done/error 终态。"""
    if not isinstance(payload, dict):
        return False
    if _runtime_event_is_terminal(payload):
        return False
    event_type = str(payload.get("event_type") or payload.get("type") or "")
    return event_type in {
        "context_snapshot_created",
        "state_patch",
        "assistant_message_delta",
        "tool_call_started",
        "tool_call_finished",
        "tool_call_failed",
        "assistant_reasoning_delta",
        "assistant_reasoning_completed",
        "display_tool_step",
        "artifact_created",
        "display_artifact",
        "memory_maintenance",
        "runtime_interrupted",
    }


def _runtime_event_sequence_value(payload: Optional[Dict[str, Any]], fallback: int = 0) -> int:
    if isinstance(payload, dict):
        try:
            value = int(payload.get("sequence") or fallback or 0)
        except (TypeError, ValueError):
            value = fallback
    else:
        value = fallback
    return value if value >= 0 else fallback


def _runtime_event_source_message_id(
    payload: Optional[Dict[str, Any]],
    fallback_message_id: Optional[str] = "",
) -> str:
    if not isinstance(payload, dict):
        return str(fallback_message_id or "")
    return str(
        payload.get("source_message_id")
        or payload.get("parent_message_id")
        or fallback_message_id
        or payload.get("message_id")
        or ""
    )


def _terminal_event_matches_latest_runtime_turn(
    terminal_payload: Optional[Dict[str, Any]],
    *,
    terminal_message_id: Optional[str] = "",
    latest_payload: Optional[Dict[str, Any]] = None,
    latest_message_id: Optional[str] = "",
) -> bool:
    """判断会话级最新终态是否仍属于最新运行轮次。"""
    if not isinstance(terminal_payload, dict) or not isinstance(latest_payload, dict):
        return True
    terminal_sequence = _runtime_event_sequence_value(terminal_payload)
    latest_sequence = _runtime_event_sequence_value(latest_payload)
    if latest_sequence <= terminal_sequence:
        return True
    terminal_source = _runtime_event_source_message_id(terminal_payload, terminal_message_id)
    latest_source = _runtime_event_source_message_id(latest_payload, latest_message_id)
    if terminal_source and latest_source and terminal_source != latest_source:
        return False
    return True


def _is_stale_running_conversation(conversation: ConversationSession) -> bool:
    """识别服务重启或旧链路遗留的孤儿运行态。"""
    if not _conversation_runtime_is_running(conversation.last_execution_status):
        return False
    last_seen = conversation.last_message_at or conversation.updated_at or conversation.created_at
    if not last_seen:
        return False
    try:
        age_seconds = (datetime.now() - last_seen).total_seconds()
    except TypeError:
        age_seconds = (datetime.now(timezone.utc) - last_seen).total_seconds()
    return age_seconds > 3 * 60


def _agent_run_has_live_lease(
    agent_run: Optional[AIAgentRun],
    *,
    now: Optional[datetime] = None,
) -> bool:
    """Return whether a durable Agent Run still owns the execution.

    Timeline events can be quiet while a worker is parsing a large file or
    waiting on a tool. The run lease/heartbeat is the authoritative liveness
    signal in that window; a quiet timeline alone must not end the turn.
    """
    if agent_run is None:
        return False
    current_time = now or utc_now()
    status = str(agent_run.status or "").strip().lower()
    if status == "queued":
        return agent_run.queue_deadline_at is None or agent_run.queue_deadline_at >= current_time
    if status != "running":
        return False
    if agent_run.deadline_at is not None and agent_run.deadline_at < current_time:
        return False
    if agent_run.lease_expires_at is not None and agent_run.lease_expires_at < current_time:
        return False
    # A persisted lease is the fencing contract. Do not apply a shorter
    # heartbeat age limit to a live lease: tools can legitimately be silent
    # longer than three minutes while the heartbeat worker renews it.
    if agent_run.lease_expires_at is not None:
        return True
    # Legacy rows may not have a lease. Use their heartbeat/activity only as a
    # bounded fallback so they can still be reclaimed after a real outage.
    last_seen = agent_run.last_heartbeat_at or agent_run.last_activity_at
    if last_seen is None:
        return False
    try:
        age_seconds = (current_time - last_seen).total_seconds()
    except TypeError:
        age_seconds = (datetime.now(timezone.utc) - last_seen).total_seconds()
    return age_seconds <= 3 * 60


def _is_stale_runtime_without_terminal_event(last_event_at: Optional[datetime]) -> bool:
    """识别没有 done/error 终态但时间线已经停止推进的运行。"""
    if not last_event_at:
        return False
    try:
        age_seconds = (datetime.now() - last_event_at).total_seconds()
    except TypeError:
        age_seconds = (datetime.now(timezone.utc) - last_event_at).total_seconds()
    return age_seconds > 3 * 60


async def _finish_reconciled_agent_runs(
    db: AsyncSession,
    *,
    conversation_id: str,
    source_message_id: str = "",
    status: str,
    error_code: Optional[str],
    error_summary: Optional[str],
) -> int:
    """Close durable Agent/Trace facts when a runtime turn is reconciled."""
    conditions = [
        AIAgentRun.conversation_id == conversation_id,
        AIAgentRun.status.not_in(tuple(TERMINAL_STATUSES)),
    ]
    if source_message_id:
        conditions.append(AIAgentRun.source_message_id == source_message_id)
    runs = list(
        (
            await db.execute(
                select(AIAgentRun)
                .where(*conditions)
                .order_by(AIAgentRun.sequence.asc(), AIAgentRun.id.asc())
            )
        ).scalars().all()
    )
    closed = 0
    for run in sorted(
        runs,
        key=lambda item: 0 if str(item.agent_role or "").lower() == "primary" else 1,
    ):
        changed = await finish_agent_run(
            db,
            agent_run_id=run.agent_run_id,
            status=status,
            error_code=error_code,
            error_summary=error_summary,
        )
        if not changed:
            continue
        closed += 1
        if str(run.agent_role or "").lower() == "primary" and run.root_trace_id:
            await finish_trace(
                db,
                root_trace_id=run.root_trace_id,
                status=status,
            )
    return closed


async def _quality_review_is_active(
    db: AsyncSession,
    *,
    conversation_id: str,
    source_message_id: str,
) -> bool:
    result = await db.execute(
        select(ConversationTimelineEvent)
        .where(
            ConversationTimelineEvent.conversation_id == conversation_id,
            ConversationTimelineEvent.event_type.in_((
                "quality_agent_activity_changed",
                "quality_review_evaluated",
                "quality_review_skipped",
            )),
        )
        .order_by(
            ConversationTimelineEvent.sequence.desc(),
            ConversationTimelineEvent.id.desc(),
        )
        .limit(1)
    )
    event = result.scalar_one_or_none()
    if event is None:
        return False
    payload = event.event_data if isinstance(event.event_data, dict) else {}
    event_source_message_id = _runtime_event_source_message_id(payload, event.message_id)
    if source_message_id and event_source_message_id != source_message_id:
        return False
    return (
        str(event.event_type or "") == "quality_agent_activity_changed"
        and str(payload.get("status") or "").strip().lower() == "running"
    )


async def _latest_primary_agent_run(
    db: AsyncSession,
    *,
    conversation_id: str,
    source_message_id: str = "",
) -> Optional[AIAgentRun]:
    """Load the durable primary run used to decide whether a turn is alive."""
    conditions = [
        AIAgentRun.conversation_id == conversation_id,
        AIAgentRun.agent_role == "primary",
        AIAgentRun.parent_agent_run_id.is_(None),
    ]
    if source_message_id:
        conditions.append(AIAgentRun.source_message_id == source_message_id)
    result = await db.execute(
        select(AIAgentRun)
        .where(*conditions)
        .order_by(AIAgentRun.created_at.desc(), AIAgentRun.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def _reconcile_orphan_running_conversation(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    latest_runtime_event_at: Optional[datetime],
    source_message_id: str = "",
    ignore_previous_terminal_status: bool = False,
    force: bool = False,
) -> List[Dict[str, Any]]:
    """为服务重启/SSE 中断留下的 orphan running 会话补中性终态。"""
    if not force and not _is_stale_runtime_without_terminal_event(latest_runtime_event_at):
        return []
    active_run = await _latest_primary_agent_run(
        db,
        conversation_id=conversation.conversation_id,
        source_message_id=source_message_id,
    )
    if not force and _agent_run_has_live_lease(active_run):
        return []
    if (
        not ignore_previous_terminal_status
        and not _conversation_runtime_is_running(conversation.last_execution_status)
    ):
        return []

    if not ignore_previous_terminal_status:
        terminal_result = await db.execute(
            select(ConversationTimelineEvent)
            .where(
                ConversationTimelineEvent.conversation_id == conversation.conversation_id,
                ConversationTimelineEvent.event_type.in_(TERMINAL_RUNTIME_EVENT_TYPES),
            )
            .order_by(ConversationTimelineEvent.sequence.desc(), ConversationTimelineEvent.id.desc())
            .limit(1)
        )
        terminal_event = terminal_result.scalar_one_or_none()
        if terminal_event and _runtime_event_is_terminal(terminal_event.event_data):
            terminal_status = _runtime_event_execution_status(terminal_event.event_data)
            terminal_payload = terminal_event.event_data or {}
            run_status, run_error_code, run_error_summary = _terminal_agent_run_outcome(
                terminal_payload
            )
            if str(terminal_payload.get("reason") or "") == "orphan_running_reconciled":
                run_status = "failed"
                run_error_code = "runtime_restarted"
                run_error_summary = str(
                    terminal_payload.get("final_summary")
                    or terminal_payload.get("summary")
                    or "执行服务重启，本轮任务已中断。"
                )
            await _finish_reconciled_agent_runs(
                db,
                conversation_id=conversation.conversation_id,
                source_message_id=_runtime_event_source_message_id(
                    terminal_payload,
                    terminal_event.message_id,
                ),
                status=run_status,
                error_code=run_error_code,
                error_summary=run_error_summary,
            )
            if terminal_status:
                _sync_conversation_execution_state(
                    conversation,
                    execution_status=terminal_status,
                    summary=(
                        (terminal_event.event_data or {}).get("final_summary")
                        or (terminal_event.event_data or {}).get("summary")
                        or conversation.current_summary
                    ),
                )
                conversation.updated_at = datetime.now()
                await db.flush()
            return []

    latest_result = await db.execute(
        select(ConversationTimelineEvent)
        .where(ConversationTimelineEvent.conversation_id == conversation.conversation_id)
        .order_by(ConversationTimelineEvent.sequence.desc(), ConversationTimelineEvent.id.desc())
        .limit(1)
    )
    latest_event = latest_result.scalar_one_or_none()
    if (
        latest_event is not None
        and latest_runtime_event_at is not None
        and latest_event.created_at is not None
        and latest_event.created_at > latest_runtime_event_at
        and _runtime_event_indicates_open_turn(latest_event.event_data)
    ):
        # The caller may have read an old timeline snapshot. A newer open
        # event is proof that the worker is still progressing.
        return []
    latest_data = latest_event.event_data if latest_event and isinstance(latest_event.event_data, dict) else {}
    resolved_source_message_id = str(
        source_message_id
        or latest_data.get("source_message_id")
        or latest_data.get("message_id")
        or (latest_event.message_id if latest_event else "")
        or ""
    )
    if active_run is not None:
        await _terminate_harness_execution(
            conversation_id=conversation.conversation_id,
            source_message_id=resolved_source_message_id,
            celery_task_id=str(active_run.celery_task_id or ""),
        )
    event_suffix = f"{conversation.conversation_id}_{resolved_source_message_id or 'latest'}"
    orphan_done_event_id = f"evt_orphan_running_done_{event_suffix}"[:100]
    existing_orphan_done = (
        await db.execute(
            select(ConversationTimelineEvent.id).where(
                ConversationTimelineEvent.conversation_id == conversation.conversation_id,
                ConversationTimelineEvent.event_data["event_id"].as_string() == orphan_done_event_id,
            )
        )
    ).scalar_one_or_none()
    summary = "服务重启后本轮执行未返回终态，已停止等待。"
    await _finish_reconciled_agent_runs(
        db,
        conversation_id=conversation.conversation_id,
        source_message_id=resolved_source_message_id,
        status="failed",
        error_code="runtime_restarted",
        error_summary=summary,
    )
    _sync_conversation_execution_state(
        conversation,
        execution_status="ended",
        summary=summary,
    )
    conversation.updated_at = datetime.now()
    if existing_orphan_done:
        await db.flush()
        return []

    max_result = await db.execute(
        select(func.max(ConversationTimelineEvent.sequence)).where(
            ConversationTimelineEvent.conversation_id == conversation.conversation_id
        )
    )
    sequence = int(max_result.scalar() or 0) + 1
    events = _build_orphan_running_terminal_events(
        conversation=conversation,
        source_message_id=resolved_source_message_id,
        sequence=sequence,
        summary=summary,
        quality_review_active=await _quality_review_is_active(
            db,
            conversation_id=conversation.conversation_id,
            source_message_id=resolved_source_message_id,
        ),
    )
    persisted = await persist_runtime_events(
        db,
        conversation_id=conversation.conversation_id,
        project_id=conversation.project_id,
        module=conversation.module or "general_ai",
        message_id=resolved_source_message_id,
        events=events,
    )
    _sync_conversation_execution_state(
        conversation,
        execution_status="ended",
        summary=summary,
    )
    conversation.updated_at = datetime.now()
    await db.flush()
    return persisted


@router.get("")
async def list_conversations(
    project_id: Optional[int] = Query(None),
    module: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    execution_status: Optional[str] = Query(None),
    related_entity_type: Optional[str] = Query(None),
    related_entity_id: Optional[str] = Query(None),
    limit: int = Query(80, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询当前用户可见的 AI 对话列表。"""
    # 用户 2026-10-16：`limit` / `offset` 的默认值是 FastAPI 的 `Query(...)` 对象；
    # **直接调用本函数**（单元测试、内部复用）时它不会被框架解析成数字 ⇒ `int(Query)` 会抛错。
    # 这里统一做一次防御性取值（生产路径下 FastAPI 已给好 int，等于直传）。
    def _int_param(value: Any, default: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    limit_value = min(200, max(1, _int_param(limit, 80)))
    offset_value = max(0, _int_param(offset, 0))
    if project_id is not None:
        await verify_project_access(project_id, current_user, db)
        # Project members share the project's conversation history.  The
        # access check above is the visibility boundary; filtering by owner
        # here would hide conversations created by other project members.
        stmt = select(ConversationSession).where(
            ConversationSession.project_id == project_id
        )
    else:
        # 旧版删除项目时 ORM 会先把会话解绑。用运行时固化的项目归属排除
        # 这些历史残留，在分页前过滤，保留真正从无项目入口创建的会话。
        has_project_history = exists().where(
            ConversationTimelineEvent.conversation_id == ConversationSession.conversation_id,
            ConversationTimelineEvent.event_data["project_id"].as_string().regexp_match(r"^[1-9][0-9]*$"),
        )
        stmt = select(ConversationSession).where(
            ConversationSession.owner_user_id == current_user.id,
            ConversationSession.project_id.is_(None),
            ~has_project_history,
        )
    if module:
        stmt = stmt.where(ConversationSession.module == module)
    if status:
        stmt = stmt.where(ConversationSession.status == status)
    if related_entity_type:
        stmt = stmt.where(ConversationSession.related_entity_type == related_entity_type)
    if related_entity_id:
        stmt = stmt.where(ConversationSession.related_entity_id == related_entity_id)
    has_message = exists().where(ConversationMessage.conversation_pk_id == ConversationSession.id)
    stmt = stmt.where(or_(ConversationSession.last_message_at.isnot(None), has_message))
    stmt = stmt.order_by(
        ConversationSession.is_pinned.desc(),
        ConversationSession.is_favorite.desc(),
        ConversationSession.last_message_at.desc().nullslast(),
        ConversationSession.created_at.desc().nullslast(),
        ConversationSession.updated_at.desc().nullslast(),
        # 用户 2026-10-16：会话列表要分页（`offset`）。offset 分页必须**全序**，否则
        # 排序键相同的一批会话在两次请求间可能顺序漂移 ⇒ 翻页出现重复/漏项；id 兜底即可。
        ConversationSession.id.desc(),
    ).offset(offset_value).limit(limit_value)
    normalized_execution_status = _normalize_conversation_runtime_status(execution_status) if execution_status else None
    result = await db.execute(stmt)
    conversations = result.scalars().all()
    
    execution_map = {}
    runtime_status_map: Dict[str, str] = {}
    latest_runtime_event_at_map: Dict[str, datetime] = {}
    message_count_map: Dict[str, int] = {}
    first_user_content_map: Dict[str, str] = {}
    goal_phase_map: Dict[str, str] = {}

    # 列表页只需要每个会话的最新快照和运行态摘要；不要把全部 runtime event
    # 拉到应用层再筛，否则高事件量会话会拖慢工作台首屏。
    if conversations:
        conversation_ids = [conv.conversation_id for conv in conversations]
        goal_result = await db.execute(
            select(ConversationGoal.conversation_id, ConversationGoal.phase).where(
                ConversationGoal.conversation_id.in_(conversation_ids)
            )
        )
        for goal_conversation_id, goal_phase in goal_result.all():
            goal_phase_map[goal_conversation_id] = str(goal_phase or "")
        active_agent_run_map: Dict[str, AIAgentRun] = {}
        active_run_result = await db.execute(
            select(AIAgentRun)
            .where(
                AIAgentRun.conversation_id.in_(conversation_ids),
                AIAgentRun.agent_role == "primary",
                AIAgentRun.parent_agent_run_id.is_(None),
                AIAgentRun.status.not_in(tuple(TERMINAL_STATUSES)),
            )
            .order_by(AIAgentRun.created_at.desc(), AIAgentRun.id.desc())
        )
        for agent_run in active_run_result.scalars().all():
            if not _agent_run_has_live_lease(agent_run):
                continue
            active_agent_run_map.setdefault(agent_run.conversation_id, agent_run)
        terminal_event_map: Dict[str, Dict[str, Any]] = {}
        latest_runtime_event_payload_map: Dict[str, Dict[str, Any]] = {}
        latest_runtime_event_message_id_map: Dict[str, str] = {}
        latest_execution_rank = (
            select(
                ExecutionContextSnapshot.id.label("snapshot_id"),
                func.row_number().over(
                    partition_by=ExecutionContextSnapshot.conversation_id,
                    order_by=(
                        ExecutionContextSnapshot.created_at.desc(),
                        ExecutionContextSnapshot.id.desc(),
                    ),
                ).label("rn"),
            )
            .where(ExecutionContextSnapshot.conversation_id.in_(conversation_ids))
            .subquery()
        )
        execution_result = await db.execute(
            select(ExecutionContextSnapshot)
            .join(latest_execution_rank, ExecutionContextSnapshot.id == latest_execution_rank.c.snapshot_id)
            .where(latest_execution_rank.c.rn == 1)
        )
        for execution in execution_result.scalars().all():
            execution_map[execution.conversation_id] = execution

        latest_terminal_event_rank = (
            select(
                ConversationTimelineEvent.conversation_id.label("conversation_id"),
                ConversationTimelineEvent.message_id.label("message_id"),
                ConversationTimelineEvent.event_data.label("event_data"),
                ConversationTimelineEvent.sequence.label("sequence"),
                func.row_number().over(
                    partition_by=ConversationTimelineEvent.conversation_id,
                    order_by=(
                        ConversationTimelineEvent.sequence.desc(),
                        ConversationTimelineEvent.id.desc(),
                    ),
                ).label("rn"),
            )
            .where(
                ConversationTimelineEvent.conversation_id.in_(conversation_ids),
                ConversationTimelineEvent.event_type.in_(TERMINAL_RUNTIME_EVENT_TYPES),
            )
            .subquery()
        )
        runtime_event_result = await db.execute(
            select(
                latest_terminal_event_rank.c.conversation_id,
                latest_terminal_event_rank.c.message_id,
                latest_terminal_event_rank.c.event_data,
                latest_terminal_event_rank.c.sequence,
            ).where(latest_terminal_event_rank.c.rn == 1)
        )
        for conversation_id, message_id, event_data, sequence in runtime_event_result.all():
            payload = dict(event_data or {}) if isinstance(event_data, dict) else {}
            payload.setdefault("sequence", int(sequence or 0))
            if _runtime_event_is_terminal(event_data):
                status_from_event = _runtime_event_execution_status(payload)
            else:
                status_from_event = None
            if status_from_event:
                terminal_event_map[conversation_id] = {
                    "status": status_from_event,
                    "payload": payload,
                    "message_id": str(message_id or ""),
                }

        latest_event_rank = (
            select(
                ConversationTimelineEvent.conversation_id.label("conversation_id"),
                ConversationTimelineEvent.message_id.label("message_id"),
                ConversationTimelineEvent.event_data.label("event_data"),
                ConversationTimelineEvent.sequence.label("sequence"),
                ConversationTimelineEvent.created_at.label("created_at"),
                func.row_number().over(
                    partition_by=ConversationTimelineEvent.conversation_id,
                    order_by=(
                        ConversationTimelineEvent.sequence.desc(),
                        ConversationTimelineEvent.id.desc(),
                    ),
                ).label("rn"),
            )
            .where(ConversationTimelineEvent.conversation_id.in_(conversation_ids))
            .subquery()
        )
        latest_event_result = await db.execute(
            select(
                latest_event_rank.c.conversation_id,
                latest_event_rank.c.message_id,
                latest_event_rank.c.event_data,
                latest_event_rank.c.sequence,
                latest_event_rank.c.created_at,
            ).where(latest_event_rank.c.rn == 1)
        )
        for conversation_id, message_id, event_data, sequence, latest_event_at in latest_event_result.all():
            latest_runtime_event_at_map[conversation_id] = latest_event_at
            payload = dict(event_data or {}) if isinstance(event_data, dict) else {}
            payload.setdefault("sequence", int(sequence or 0))
            latest_runtime_event_payload_map[conversation_id] = payload
            latest_runtime_event_message_id_map[conversation_id] = str(message_id or "")

        for conversation_id, terminal_snapshot in terminal_event_map.items():
            latest_payload = latest_runtime_event_payload_map.get(conversation_id)
            if _terminal_event_matches_latest_runtime_turn(
                terminal_snapshot.get("payload"),
                terminal_message_id=terminal_snapshot.get("message_id"),
                latest_payload=latest_payload,
                latest_message_id=latest_runtime_event_message_id_map.get(conversation_id),
            ):
                runtime_status_map[conversation_id] = str(terminal_snapshot.get("status") or "")

        conversation_pk_to_id = {conv.id: conv.conversation_id for conv in conversations}
        conversation_pk_ids = list(conversation_pk_to_id.keys())
        message_count_result = await db.execute(
            select(
                ConversationMessage.conversation_pk_id,
                func.count(ConversationMessage.id),
            )
            .where(ConversationMessage.conversation_pk_id.in_(conversation_pk_ids))
            .group_by(ConversationMessage.conversation_pk_id)
        )
        for conversation_pk_id, count in message_count_result.all():
            conversation_id = conversation_pk_to_id.get(conversation_pk_id)
            if conversation_id:
                message_count_map[conversation_id] = int(count or 0)

        malformed_conversation_pk_ids = [
            conversation.id
            for conversation in conversations
            if _is_malformed_conversation_title(conversation.title)
        ]
        if malformed_conversation_pk_ids:
            first_user_message_rank = (
                select(
                    ConversationMessage.conversation_pk_id.label("conversation_pk_id"),
                    ConversationMessage.content.label("content"),
                    func.row_number().over(
                        partition_by=ConversationMessage.conversation_pk_id,
                        order_by=(ConversationMessage.created_at.asc(), ConversationMessage.id.asc()),
                    ).label("rn"),
                )
                .where(
                    ConversationMessage.conversation_pk_id.in_(malformed_conversation_pk_ids),
                    ConversationMessage.role == "user",
                )
                .subquery()
            )
            first_user_message_result = await db.execute(
                select(
                    first_user_message_rank.c.conversation_pk_id,
                    first_user_message_rank.c.content,
                ).where(first_user_message_rank.c.rn == 1)
            )
            for conversation_pk_id, content in first_user_message_result.all():
                conversation_id = conversation_pk_to_id.get(conversation_pk_id)
                if conversation_id:
                    first_user_content_map[conversation_id] = str(content or "")

        # 批量同步执行状态
        runtime_status_changed = False
        for conversation in conversations:
            latest_execution_context = execution_map.get(conversation.conversation_id)
            was_stale_running = _is_stale_running_conversation(conversation)
            latest_runtime_payload = latest_runtime_event_payload_map.get(conversation.conversation_id)
            latest_runtime_source_message_id = latest_runtime_event_message_id_map.get(conversation.conversation_id, "")
            has_open_latest_turn = (
                conversation.conversation_id not in runtime_status_map
                and _runtime_event_indicates_open_turn(latest_runtime_payload)
            )
            active_agent_run = active_agent_run_map.get(conversation.conversation_id)
            if (
                conversation.conversation_id not in runtime_status_map
                and _is_stale_runtime_without_terminal_event(latest_runtime_event_at_map.get(conversation.conversation_id))
                and (
                    _conversation_runtime_is_running(conversation.last_execution_status)
                    or has_open_latest_turn
                )
                and not _agent_run_has_live_lease(active_agent_run)
            ):
                orphan_events = await _reconcile_orphan_running_conversation(
                    db,
                    conversation=conversation,
                    latest_runtime_event_at=latest_runtime_event_at_map.get(conversation.conversation_id),
                    source_message_id=latest_runtime_source_message_id,
                    ignore_previous_terminal_status=has_open_latest_turn,
                )
                if orphan_events:
                    runtime_status_changed = True
                    runtime_status_map[conversation.conversation_id] = "ended"
            elif has_open_latest_turn:
                conversation.last_execution_status = "running"
                conversation.updated_at = datetime.now()
                runtime_status_changed = True
            resolved_status = _resolve_conversation_runtime_status(
                conversation,
                latest_execution_context=latest_execution_context,
                terminal_event_status=runtime_status_map.get(conversation.conversation_id),
                latest_runtime_event_at=latest_runtime_event_at_map.get(conversation.conversation_id),
                active_agent_run=active_agent_run,
            )
            previous_status = _normalize_conversation_runtime_status(conversation.last_execution_status)
            conversation.last_execution_status = resolved_status
            if previous_status != resolved_status:
                conversation.updated_at = datetime.now()
                runtime_status_changed = True
            if resolved_status == "ended" and (previous_status == "running" or was_stale_running):
                conversation.current_summary = conversation.current_summary or "服务重启后本轮执行未返回终态，已停止等待。"
                runtime_status_changed = True
        if runtime_status_changed:
            await db.commit()
    
    if normalized_execution_status:
        conversations = [
            item for item in conversations
            if _normalize_conversation_runtime_status(item.last_execution_status) == normalized_execution_status
        ]
    conversations.sort(
        key=lambda item: (
            0 if item.is_pinned else 1,
            0 if item.is_favorite else 1,
            -(
                item.last_message_at
                or item.created_at
                or item.updated_at
            ).timestamp() if (
                item.last_message_at
                or item.created_at
                or item.updated_at
            ) else 0,
        )
    )
    items = [
        _conversation_response_payload(
            item,
            latest_execution_context=execution_map.get(item.conversation_id) if conversations else None,
            runtime_status=item.last_execution_status,
            message_count=message_count_map.get(item.conversation_id, 0),
            first_user_content=first_user_content_map.get(item.conversation_id),
            goal_phase=goal_phase_map.get(item.conversation_id),
        )
        for item in conversations
    ]
    # 会话级模型绑定：左栏要能看出"这个会话用哪套模型"（只给档案名 + 端点主机名）
    model_bindings = await _conversation_model_bindings(db, conversations)
    for item_payload, item in zip(items, conversations):
        binding = model_bindings.get(item.conversation_id)
        if binding:
            item_payload.update(binding)
    return BaseResponse.ok(
        message="AI 对话列表已查询",
        data={
            "items": items,
            "total": len(items),
            # 用户 2026-10-16：会话列表分页（左栏"加载更多会话"）。
            # `has_more` 用"这一页是否取满"判断，避免再跑一次 count(*)（会话列表是热路径）。
            "offset": offset_value,
            "limit": limit_value,
            "has_more": len(conversations) == limit_value,
        },
    )


@router.post("")
async def create_conversation(
    request: CreateConversationSessionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建 AI 对话会话。"""
    if request.project_id is not None:
        await verify_project_access(request.project_id, current_user, db)

    # 会话绑定专家 Agent（2026-11-02 恢复 Agent 平面）：未知 → 400，越权 → 403，
    # 未发布 → 400。不传 / 传空 = 默认线（未绑定行为与现状一致，零回退）。
    bound_agent_key: Optional[str] = None
    raw_agent_key = str(request.agent_key or "").strip()
    if raw_agent_key:
        # 内置别名（如 `data_governance`）统一成公开键 `builtin:data-governance`
        bound_agent_key = (
            get_agent_profile(raw_agent_key).agent_key
            if is_known_agent_key(raw_agent_key)
            else raw_agent_key
        )
        try:
            bound_agent = await ensure_agent_usable(
                db,
                bound_agent_key,
                user_id=current_user.id,
                project_id=request.project_id,
            )
        except AgentNotFoundError as exc:
            raise BadRequestException(str(exc)) from exc
        except AgentNotPublishedError as exc:
            raise BadRequestException(str(exc)) from exc
        except AgentForbiddenError as exc:
            raise ForbiddenException(str(exc)) from exc
        if bound_agent is not None and bound_agent.agent_key:
            bound_agent_key = str(bound_agent.agent_key)

    conversation = ConversationSession(
        conversation_id=f"conv_{uuid.uuid4().hex[:12]}",
        project_id=request.project_id,
        module=request.module,
        stage=request.stage,
        title=request.title,
        status="active",
        owner_user_id=current_user.id,
        related_entity_type=request.related_entity_type,
        related_entity_id=request.related_entity_id,
        agent_key=bound_agent_key,
        current_summary=request.initial_message,
        is_pinned=False,
        is_favorite=False,
        last_message_at=datetime.now() if request.initial_message else None,
        last_accessed_at=datetime.now(),
    )
    db.add(conversation)
    await db.flush()

    if request.initial_message:
        title_payload = _conversation_title_payload_from_conversation(conversation)
        _apply_immediate_conversation_title(
            conversation,
            user_content=request.initial_message,
            structured_payload=title_payload,
        )
        message = ConversationMessage(
            message_id=f"msg_{uuid.uuid4().hex[:12]}",
            conversation_pk_id=conversation.id,
            role="user",
            message_type="plain",
            content=request.initial_message,
            structured_payload=title_payload or None,
            created_by=current_user.id,
        )
        db.add(message)

    await db.commit()
    await db.refresh(conversation)
    if request.initial_message:
        await _schedule_conversation_title_for_user_message(
            conversation=conversation,
            user_content=request.initial_message,
        )
    return BaseResponse.created(
        message="AI 对话已创建",
        data=ConversationSessionResponse.model_validate(conversation).model_dump(),
    )


@router.post("/context-resources/search")
async def search_context_resources(
    payload: SearchContextResourcesRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """搜索当前项目中可被 @ 引用的结构化资源。"""
    await verify_project_access(payload.project_id, current_user, db)
    data = await search_project_context_resources(
        db,
        project_id=payload.project_id,
        query=payload.query,
        resource_types=payload.resource_types,
        limit_per_type=payload.limit_per_type,
        page=payload.page,
        page_size=payload.page_size,
    )
    return BaseResponse.ok(message="项目上下文资源已查询", data=data)


@router.get("/authorization-envelope/current")
async def get_current_authorization_envelope(
    project_id: Optional[int] = Query(None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取当前用户在指定项目下最近的授权快照。

    注意：这个静态路由必须定义在 ``/{conversation_id}`` 之前，
    否则会被动态路由误匹配成 conversation_id。
    """
    if project_id is not None:
        await verify_project_access(project_id, current_user, db)

    stmt = select(AuthorizationEnvelope).where(AuthorizationEnvelope.user_id == current_user.id)
    if project_id is not None:
        stmt = stmt.where(AuthorizationEnvelope.project_id == project_id)
    stmt = stmt.order_by(AuthorizationEnvelope.created_at.desc())
    result = await db.execute(stmt)
    envelope = result.scalars().first()
    if not envelope:
        envelope = await _ensure_authorization_envelope(
            db,
            current_user=current_user,
            project_id=project_id,
        )
        await db.commit()
        await db.refresh(envelope)
        return BaseResponse.ok(
            message="授权快照缺失，已生成实时授权包",
            data=AuthorizationEnvelopeResponse.model_validate(envelope).model_dump(),
        )
    return BaseResponse.ok(
        message="授权快照已查询",
        data=AuthorizationEnvelopeResponse.model_validate(envelope).model_dump(),
    )


@router.post("/npc-suggestions")
async def suggest_npc_bubbles(
    request: NpcSuggestionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """为全局 3D AI 助手生成轻量引导建议。

    bubble_text 面向用户展示；user_intent 用于预填 AI 工作台输入框。
    """
    if request.project_id is not None:
        await verify_project_access(request.project_id, current_user, db)

    items = await suggest_npc_bubbles_service(db, current_user, request)
    return BaseResponse.ok(message="AI 助手建议已生成", data={"items": items})


@router.get("/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取对话详情。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    access_time = datetime.now()
    original_updated_at = conversation.updated_at
    conversation.last_accessed_at = access_time

    message_result = await db.execute(
        select(ConversationMessage)
        .where(ConversationMessage.conversation_pk_id == conversation.id)
        .order_by(ConversationMessage.created_at.asc(), ConversationMessage.id.asc())
    )
    messages = message_result.scalars().all()  # 一次性获取所有消息
    
    attachment_result = await db.execute(
        select(ConversationAttachment)
        .where(ConversationAttachment.conversation_pk_id == conversation.id)
        .order_by(ConversationAttachment.created_at.asc())
    )
    attachments = attachment_result.scalars().all()
    
    context_item_result = await db.execute(
        select(ConversationContextItem)
        .where(ConversationContextItem.conversation_pk_id == conversation.id)
        .order_by(ConversationContextItem.created_at.asc())
    )
    context_items = context_item_result.scalars().all()
    
    latest_execution_payload = None
    execution_result = await db.execute(
        select(ExecutionContextSnapshot)
        .where(ExecutionContextSnapshot.conversation_id == conversation.conversation_id)
        .order_by(ExecutionContextSnapshot.created_at.desc(), ExecutionContextSnapshot.id.desc())
    )
    latest_execution_context = execution_result.scalars().first()
    terminal_event_status = None
    resolved_execution_status = None
    latest_status_event_result = await db.execute(
        select(ConversationTimelineEvent)
        .where(
            ConversationTimelineEvent.conversation_id == conversation.conversation_id,
            ConversationTimelineEvent.event_type.in_(TERMINAL_RUNTIME_EVENT_TYPES),
        )
        .order_by(ConversationTimelineEvent.sequence.desc(), ConversationTimelineEvent.id.desc())
        .limit(1)
    )
    latest_status_event = latest_status_event_result.scalars().first()
    if latest_status_event:
        if _runtime_event_is_terminal(latest_status_event.event_data):
            terminal_event_status = _runtime_event_execution_status(latest_status_event.event_data)
    latest_runtime_event_at = None
    latest_event_result = await db.execute(
        select(ConversationTimelineEvent)
        .where(ConversationTimelineEvent.conversation_id == conversation.conversation_id)
        .order_by(ConversationTimelineEvent.sequence.desc(), ConversationTimelineEvent.id.desc())
        .limit(1)
    )
    latest_runtime_event = latest_event_result.scalar_one_or_none()
    latest_runtime_event_at = latest_runtime_event.created_at if latest_runtime_event else None
    latest_runtime_payload = (
        dict(latest_runtime_event.event_data or {})
        if latest_runtime_event and isinstance(latest_runtime_event.event_data, dict)
        else {}
    )
    if latest_runtime_event:
        latest_runtime_payload.setdefault("sequence", int(latest_runtime_event.sequence or 0))
    if latest_status_event and not _terminal_event_matches_latest_runtime_turn(
        latest_status_event.event_data,
        terminal_message_id=latest_status_event.message_id,
        latest_payload=latest_runtime_payload,
        latest_message_id=latest_runtime_event.message_id if latest_runtime_event else "",
    ):
        terminal_event_status = None
    has_open_latest_turn = not terminal_event_status and _runtime_event_indicates_open_turn(latest_runtime_payload)
    if (
        not terminal_event_status
        and _is_stale_runtime_without_terminal_event(latest_runtime_event_at)
        and (
            _conversation_runtime_is_running(conversation.last_execution_status)
            or has_open_latest_turn
        )
    ):
        orphan_events = await _reconcile_orphan_running_conversation(
            db,
            conversation=conversation,
            latest_runtime_event_at=latest_runtime_event_at,
            source_message_id=str(latest_runtime_event.message_id or "") if latest_runtime_event else "",
            ignore_previous_terminal_status=has_open_latest_turn,
        )
        if orphan_events:
            terminal_event_status = "ended"
        elif has_open_latest_turn:
            _sync_conversation_execution_state(conversation, execution_status="running")
            conversation.updated_at = datetime.now()
    elif has_open_latest_turn:
        _sync_conversation_execution_state(conversation, execution_status="running")
        conversation.updated_at = datetime.now()

    latest_agent_run = await _latest_primary_agent_run(db, conversation_id=conversation.conversation_id)
    resolved_execution_status = _resolve_conversation_runtime_status(
        conversation,
        latest_execution_context=latest_execution_context,
        terminal_event_status=terminal_event_status,
        latest_runtime_event_at=latest_runtime_event_at,
        active_agent_run=latest_agent_run,
    )
    _sync_conversation_execution_state(
        conversation,
        execution_status=resolved_execution_status,
    )
    if latest_execution_context:
        latest_execution_payload = RuntimeExecutionResponse(
            execution_context=ExecutionContextSnapshotResponse(
                id=latest_execution_context.id,
                conversation_id=latest_execution_context.conversation_id,
                authorization_envelope_id=latest_execution_context.authorization_envelope_id,
                target_module=latest_execution_context.context_summary.get("target_module"),
                target_runtime=latest_execution_context.context_summary.get("target_runtime"),
                risk_level=latest_execution_context.context_summary.get("risk_level", "low"),
                prompt_pack=latest_execution_context.prompt_pack,
                memory_pack=latest_execution_context.memory_pack,
                rule_pack=latest_execution_context.rule_pack,
                skill_pack=latest_execution_context.skill_pack,
                tool_pack=latest_execution_context.tool_pack,
                policy_pack=latest_execution_context.policy_pack,
                context_summary=latest_execution_context.context_summary,
                runtime_id=latest_execution_context.runtime_id,
                runtime_type=latest_execution_context.runtime_type,
                execution_status=latest_execution_context.execution_status,
            ),
            runtime_id=latest_execution_context.runtime_id or "",
            runtime_type=latest_execution_context.runtime_type or "",
            status_url="",
            websocket_path="",
            execution_status=latest_execution_context.execution_status,
            target_module=latest_execution_context.context_summary.get("target_module"),
            target_runtime=latest_execution_context.context_summary.get("target_runtime"),
            risk_level=latest_execution_context.context_summary.get("risk_level", "low"),
            should_execute_now=False,
            decision_summary=latest_execution_context.context_summary.get("decision_summary"),
        )

    knowledge_job_ids: set[int] = set()
    for item in messages:
        structured_payload = item.structured_payload or {}
        execution_context = structured_payload.get("execution_context")
        job_id = execution_context.get("job_id") if isinstance(execution_context, dict) else None
        try:
            if job_id is not None:
                knowledge_job_ids.add(int(job_id))
        except (TypeError, ValueError):
            continue
    knowledge_job_files: dict[int, list[dict]] = {}
    if knowledge_job_ids:
        knowledge_jobs_result = await db.execute(
            select(KnowledgeExtractionJob).where(
                KnowledgeExtractionJob.id.in_(knowledge_job_ids),
                KnowledgeExtractionJob.project_id == conversation.project_id,
            )
        )
        knowledge_job_files = {
            int(job.id): _serialize_knowledge_job_files(job)
            for job in knowledge_jobs_result.scalars().all()
        }

    message_responses = []
    for item in messages:
        response = ConversationMessageResponse.model_validate(item)
        if response.role == "user":
            response.structured_payload = _hydrate_knowledge_message_files(
                response.structured_payload or {},
                knowledge_job_files,
            )
        if response.role in {"ai", "assistant"}:
            response.content = strip_legacy_reasoning_markers(response.content)
        message_responses.append(response)

    try:
        from services.ai_runtime.timeline_store import list_timeline_items

        timeline_replay = await list_timeline_items(
            db,
            conversation_id=conversation.conversation_id,
            after_sequence=0,
            limit=500,
        )
        timeline_items = timeline_replay.get("items") if isinstance(timeline_replay, dict) else []
        if timeline_items:
            source_message = next(
                (item for item in reversed(message_responses) if item.role == "user"),
                None,
            )
            if source_message is not None:
                structured_payload = dict(source_message.structured_payload or {})
                structured_payload["runtime_event_replay"] = {
                    "conversation_id": conversation.conversation_id,
                    "next_sequence": timeline_replay.get("next_sequence"),
                }
                source_message.structured_payload = structured_payload
    except Exception as exc:
        logger.warning("Failed to attach conversation timeline replay: %s", exc)

    payload = ConversationDetailResponse(
        conversation=ConversationSessionResponse(**_conversation_response_payload(
            conversation,
            latest_execution_context=latest_execution_context,
            runtime_status=resolved_execution_status,
        )),
        messages=message_responses,
        attachments=[ConversationAttachmentResponse.model_validate(item) for item in attachments],
        context_items=[ConversationContextItemResponse.model_validate(item) for item in context_items],
        latest_execution=latest_execution_payload,
    )
    conversation.updated_at = original_updated_at
    await db.commit()
    return BaseResponse.ok(message="AI 对话详情已查询", data=payload.model_dump())


@router.get("/{conversation_id}/events")
async def replay_conversation_events(
    conversation_id: str,
    after_sequence: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    message_id: str = Query("", max_length=100),
    view: str = Query("display", pattern="^(display|raw)$"),
    before_sequence: int = Query(0, ge=0),
    tail: bool = Query(False),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """回放 AI Runtime 已持久化的用户可见事件。

    长会话分页（2026-09-30）：`tail=true` 只回放**最近一窗**（首屏用）；
    更早的历史用 `before_sequence=<上一窗 first_sequence>` 继续向上翻页。
    """
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)

    from services.ai_runtime.timeline_store import list_timeline_items

    timeline_replay = await list_timeline_items(
        db,
        conversation_id=conversation.conversation_id,
        message_id=message_id if isinstance(message_id, str) else "",
        after_sequence=after_sequence,
        limit=limit,
        view=view,
        before_sequence=before_sequence,
        tail=tail,
    )
    payload = ConversationRuntimeEventReplayResponse(**timeline_replay)
    return BaseResponse.ok(message="AI 时间线事件已回放", data=payload.model_dump(exclude_none=True))


@router.get("/{conversation_id}/events/stream")
async def stream_conversation_events(
    conversation_id: str,
    after_sequence: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    message_id: str = Query("", max_length=100),
    view: str = Query("display", pattern="^(display|raw)$"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """订阅已持久化的 Runtime timeline 增量事件。

    这是刷新页面和切换会话后的恢复通道，不会重新执行 Harness。
    """
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    return _wrap_sse_stream(
        _follow_persisted_runtime_events(
            conversation_id=conversation.conversation_id,
            source_message_id=message_id if isinstance(message_id, str) else "",
            after_sequence=after_sequence,
            limit=limit,
            view=view,
        )
    )


@router.get("/{conversation_id}/agent-state")
async def get_conversation_agent_state(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """返回 AI 工作台可投影的 Agent 运行状态。

    这里不创建新的前端运行时事实，只把后端已持久化的 timeline、附件、
    context snapshot 投影成 DeepAgents 风格的 state 面板数据。
    """
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)

    event_result = await db.execute(
        select(ConversationTimelineEvent)
        .where(ConversationTimelineEvent.conversation_id == conversation.conversation_id)
        .order_by(ConversationTimelineEvent.sequence.asc(), ConversationTimelineEvent.id.asc())
        .limit(500)
    )
    events = [dict(row.event_data or {}) for row in event_result.scalars().all()]

    # Long conversations can have the latest plan well past the first 500
    # timeline events.  Keep the bounded general projection, but fetch the
    # small, durable plan stream separately so refreshes do not lose it.
    plan_result = await db.execute(
        select(ConversationTimelineEvent)
        .where(
            ConversationTimelineEvent.conversation_id == conversation.conversation_id,
            or_(
                ConversationTimelineEvent.event_data["tool_key"].as_string() == "write_todos",
                ConversationTimelineEvent.event_data["tool_name"].as_string() == "write_todos",
                ConversationTimelineEvent.event_data["display_tool_key"].as_string() == "write_todos",
                ConversationTimelineEvent.event_data["data"]["tool_key"].as_string() == "write_todos",
                ConversationTimelineEvent.event_data["trace"]["tool_key"].as_string() == "write_todos",
                ConversationTimelineEvent.event_data["structured_payload"]["tool_key"].as_string() == "write_todos",
                ConversationTimelineEvent.event_data["structured_payload"]["tool_name"].as_string() == "write_todos",
                ConversationTimelineEvent.event_data["todos"].is_not(None),
                ConversationTimelineEvent.event_data["data"]["todos"].is_not(None),
                ConversationTimelineEvent.event_data["result_payload"]["todos"].is_not(None),
                ConversationTimelineEvent.event_data["structured_payload"]["todos"].is_not(None),
                ConversationTimelineEvent.event_data["data"]["value"]["update"]["todos"].is_not(None),
                ConversationTimelineEvent.event_data["result_payload"]["data"]["value"]["update"]["todos"].is_not(None),
                and_(
                    ConversationTimelineEvent.event_type == "state_patch",
                    or_(
                        ConversationTimelineEvent.event_data["patch"]["todos"].is_not(None),
                        ConversationTimelineEvent.event_data["structured_payload"]["patch"]["todos"].is_not(None),
                    ),
                ),
            ),
        )
        .order_by(ConversationTimelineEvent.sequence.desc(), ConversationTimelineEvent.id.desc())
        .limit(20)
    )
    plan_events = [dict(row.event_data or {}) for row in plan_result.scalars().all()]

    # 长会话的最新终态（error/done）同样可能落在前 500 条窗口之外；单独补取，
    # 与计划流一起并入投影，避免 completion_state 停留在历史轮次的失败上。
    terminal_result = await db.execute(
        select(ConversationTimelineEvent)
        .where(
            ConversationTimelineEvent.conversation_id == conversation.conversation_id,
            ConversationTimelineEvent.event_type.in_(("error", "done")),
        )
        .order_by(ConversationTimelineEvent.sequence.desc(), ConversationTimelineEvent.id.desc())
        .limit(10)
    )
    terminal_events = [dict(row.event_data or {}) for row in terminal_result.scalars().all()]

    # 询问卡状态（waiting_user_input + 后续 state_patch 的 resolved/cancelled）也
    # 可能落在前 500 条窗口之外：长会话会因此把 interrupt 投影成 null，前端一边
    # 因 waiting_user_input 禁用输入框、一边又拿不到可回答的询问卡（conv_76a944f58a34）。
    # 单独补取最近的询问/状态事件并入投影，保证 interrupt 与 runtime_status 同步。
    interrupt_result = await db.execute(
        select(ConversationTimelineEvent)
        .where(
            ConversationTimelineEvent.conversation_id == conversation.conversation_id,
            ConversationTimelineEvent.event_type.in_(("waiting_user_input", "state_patch")),
        )
        .order_by(ConversationTimelineEvent.sequence.desc(), ConversationTimelineEvent.id.desc())
        .limit(20)
    )
    interrupt_events = [dict(row.event_data or {}) for row in interrupt_result.scalars().all()]

    if plan_events or terminal_events or interrupt_events:
        by_event_key = {
            str(event.get("event_id") or f"sequence:{event.get('sequence')}"): event
            for event in events
        }
        for event in [*plan_events, *terminal_events, *interrupt_events]:
            key = str(event.get("event_id") or f"sequence:{event.get('sequence')}")
            by_event_key[key] = event
        events = sorted(
            by_event_key.values(),
            key=lambda event: (
                int(event.get("sequence") or 0),
                str(event.get("event_id") or ""),
            ),
        )

    attachment_result = await db.execute(
        select(ConversationAttachment)
        .where(ConversationAttachment.conversation_pk_id == conversation.id)
        .order_by(ConversationAttachment.created_at.asc())
    )
    attachments = attachment_result.scalars().all()

    execution_result = await db.execute(
        select(ExecutionContextSnapshot)
        .where(ExecutionContextSnapshot.conversation_id == conversation.conversation_id)
        .order_by(ExecutionContextSnapshot.created_at.desc(), ExecutionContextSnapshot.id.desc())
        .limit(1)
    )
    latest_execution = execution_result.scalar_one_or_none()

    # 用户"继续"后，历史轮次的 error/done/计划仍留在时间线里。以最新一轮
    # 主 Agent Run 为作用域投影状态，避免胶囊/询问卡展示历史失败。内联子
    # Agent 与主 Run 共享同一 source_message_id，作用域不受影响。
    latest_run_result = await db.execute(
        select(AIAgentRun)
        .where(
            AIAgentRun.conversation_id == conversation.conversation_id,
            AIAgentRun.agent_role == "primary",
            AIAgentRun.parent_agent_run_id.is_(None),
        )
        .order_by(AIAgentRun.sequence.desc(), AIAgentRun.id.desc())
        .limit(1)
    )
    latest_agent_run = latest_run_result.scalar_one_or_none()

    payload = _build_agent_state_projection(
        conversation=conversation,
        events=events,
        attachments=attachments,
        latest_execution=latest_execution,
        latest_agent_run=latest_agent_run,
    )
    return BaseResponse.ok(message="AI Agent 状态已查询", data=payload)


@router.patch("/{conversation_id}")
async def update_conversation(
    conversation_id: str,
    request: UpdateConversationSessionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新对话元信息。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    if request.title is not None:
        conversation.title = request.title
    if request.status is not None:
        conversation.status = request.status
    if request.current_summary is not None:
        conversation.current_summary = request.current_summary
    if request.is_pinned is not None:
        conversation.is_pinned = request.is_pinned
    if request.is_favorite is not None:
        conversation.is_favorite = request.is_favorite
    conversation.updated_at = datetime.now()
    conversation.last_accessed_at = datetime.now()
    await db.commit()
    await db.refresh(conversation)
    return BaseResponse.ok(
        message="AI 对话已更新",
        data=ConversationSessionResponse.model_validate(conversation).model_dump(),
    )


@router.delete("/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除当前用户可见的 AI 对话。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    await db.execute(
        delete(ConversationBranch).where(
            or_(
                ConversationBranch.source_conversation_pk_id == conversation.id,
                ConversationBranch.target_conversation_pk_id == conversation.id,
            )
        )
    )
    await db.execute(
        delete(ExecutionContextSnapshot).where(
            ExecutionContextSnapshot.conversation_id == conversation.conversation_id
        )
    )
    await db.execute(
        delete(ConversationTimelineEvent).where(
            ConversationTimelineEvent.conversation_id == conversation.conversation_id
        )
    )
    await db.delete(conversation)
    await db.commit()
    return BaseResponse.ok(
        message="AI 对话已删除",
        data={"conversation_id": conversation_id},
    )


# ── Conversation Goal ─────────────────────────────────────────────────────────

# 目标变更在对话流里的措辞（用户侧经 GoalBar / REST 改动时留痕用）
_GOAL_ACTION_MESSAGES = {
    "create": "已设置会话目标",
    "set": "已更新会话目标",
    "pause": "已暂停会话目标",
    "resume": "已恢复会话目标",
    "complete": "已完成会话目标",
    "blocked": "已将会话目标标记为受阻",
    "clear": "已清除会话目标",
}


async def _record_goal_change_message(
    db: AsyncSession,
    conversation,
    *,
    action: str,
    objective: str,
    goal=None,
    previous_objective: str = "",
    current_user: User,
) -> None:
    """把用户侧的目标变更记进对话流（user 消息）。

    目标由 Harness 工具改动时，工具卡片本身就是留痕；但用户经 GoalBar/REST 改动
    时没有任何对话痕迹——对话流看不到，下一轮 Harness 也只能从 system prompt 的
    「当前会话目标」块间接推断。这里补一条 user 消息（沿用「回答 ask 也会写一条
    user 消息」的既有口径），一次补两件事：

    1. 对话流有可见记录（`projectThreadTurns` 把 user 消息渲染成用户侧条目）；
    2. 下一轮 `context_assembly._build_conversation_pack` 的 recent_messages 里能
       直接读到这次变更，`_historical_conversation_messages` 会把它带进模型上下文。

    只记录、不触发执行：改目标不等于让 Agent 立刻开跑（是否续跑由用户下一条消息决定）。
    """
    label = _GOAL_ACTION_MESSAGES.get(action, "已更新会话目标")
    text = f"{label}：{objective}" if objective else label
    blocked_reason = getattr(goal, "blocked_reason", None)
    if action == "blocked" and blocked_reason:
        text = f"{text}（原因：{blocked_reason}）"
    try:
        db.add(
            ConversationMessage(
                message_id=f"msg_goal_{uuid.uuid4().hex[:12]}",
                conversation_pk_id=conversation.id,
                role="user",
                message_type="plain",
                content=text,
                structured_payload={
                    "is_goal_action": True,
                    "goal_action": action,
                    "goal_id": getattr(goal, "goal_id", None),
                    "objective": objective or None,
                    "previous_objective": previous_objective or None,
                    "phase": getattr(goal, "phase", None),
                    "stage": getattr(goal, "stage", None),
                    "blocked_reason": blocked_reason,
                },
                created_by=current_user.id,
                created_at=local_now(),
            )
        )
        await db.commit()
    except Exception:  # pragma: no cover - 留痕失败不能影响目标变更本身
        await db.rollback()
        logger.warning(
            "[conversation_goal] 目标变更留痕写入对话流失败 action=%s conversation=%s",
            action,
            getattr(conversation, "conversation_id", ""),
            exc_info=True,
        )


def _goal_response(goal) -> dict:
    return {
        "goal_id": goal.goal_id,
        "conversation_id": goal.conversation_id,
        "objective": goal.objective,
        "phase": goal.phase,
        "stage": goal.stage,
        "blocked_reason": goal.blocked_reason,
        "max_goal_rounds": goal.max_goal_rounds,
        "rounds_started": goal.rounds_started,
        "revision": goal.revision,
        "created_at": goal.created_at.isoformat() if goal.created_at else None,
        "updated_at": goal.updated_at.isoformat() if goal.updated_at else None,
    }


@router.get("/{conversation_id}/goal")
async def get_conversation_goal(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取当前会话目标。无目标时返回 data: null 不 404。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    result = await db.execute(
        select(ConversationGoal).where(
            ConversationGoal.conversation_id == conversation.conversation_id,
        ).order_by(ConversationGoal.created_at.desc()).limit(1)
    )
    goal = result.scalars().first()
    if goal is None:
        return BaseResponse.ok(message="当前无会话目标", data=None)
    return BaseResponse.ok(message="会话目标已查询", data=_goal_response(goal))


@router.post("/{conversation_id}/goal")
async def create_or_replace_conversation_goal(
    conversation_id: str,
    request: ConversationGoalUpsertRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建或替换会话目标。已存在的 goal 会被替换（仅 completed 允许替换）。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)

    existing = await db.execute(
        select(ConversationGoal).where(
            ConversationGoal.conversation_id == conversation.conversation_id,
        )
    )
    existing_goal = existing.scalars().first()
    if existing_goal and existing_goal.phase != "complete":
        raise ConflictException("当前已有进行中的目标，请先暂停或完成后再创建")
    # 先取旧目标文案：下面会被就地覆盖，提交后再读就只剩新值了
    previous_objective = existing_goal.objective if existing_goal else ""

    if existing_goal:
        # 替换已完成目标：就地更新，避免「删旧 + 插新」在 conversation_id 唯一约束下
        # 因 flush 顺序不定而触发唯一冲突。
        existing_goal.objective = request.objective
        existing_goal.phase = "active"
        existing_goal.stage = request.stage
        existing_goal.blocked_reason = None
        existing_goal.max_goal_rounds = request.max_goal_rounds or 30
        existing_goal.rounds_started = 0
        existing_goal.revision = (existing_goal.revision or 0) + 1
        existing_goal.updated_at = datetime.now()
        new_goal = existing_goal
    else:
        new_goal = ConversationGoal(
            goal_id=f"goal_{uuid.uuid4().hex[:12]}",
            conversation_id=conversation.conversation_id,
            objective=request.objective,
            phase="active",
            stage=request.stage,
            max_goal_rounds=request.max_goal_rounds or 30,
            revision=1,
            created_by=current_user.id,
        )
        db.add(new_goal)
    await db.commit()
    await db.refresh(new_goal)
    await _record_goal_change_message(
        db,
        conversation,
        action="set" if existing_goal else "create",
        objective=new_goal.objective,
        goal=new_goal,
        previous_objective=previous_objective,
        current_user=current_user,
    )
    return BaseResponse.created(message="会话目标已创建", data=_goal_response(new_goal))


@router.patch("/{conversation_id}/goal")
async def update_conversation_goal(
    conversation_id: str,
    request: ConversationGoalUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """编辑会话目标或切换阶段。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    result = await db.execute(
        select(ConversationGoal).where(
            ConversationGoal.conversation_id == conversation.conversation_id,
        )
    )
    goal = result.scalars().first()
    if goal is None:
        raise NotFoundException("当前无会话目标，请先创建")

    action = (request.action or "").strip().lower()
    previous_objective = goal.objective or ""
    if action:
        if action == "pause":
            goal.phase = "paused"
        elif action == "resume":
            goal.phase = "active"
        elif action == "complete":
            goal.phase = "complete"
        elif action == "blocked":
            goal.phase = "blocked"
            if request.blocked_reason is not None:
                goal.blocked_reason = request.blocked_reason
        elif action == "clear":
            await db.delete(goal)
            await db.commit()
            await _record_goal_change_message(
                db,
                conversation,
                action="clear",
                objective=previous_objective,
                goal=None,
                previous_objective=previous_objective,
                current_user=current_user,
            )
            return BaseResponse.ok(message="会话目标已清除", data=None)
    else:
        action = "set"
        if request.objective is not None:
            goal.objective = request.objective
        if request.max_goal_rounds is not None:
            goal.max_goal_rounds = request.max_goal_rounds

    goal.revision = (goal.revision or 0) + 1
    goal.updated_at = datetime.now()
    await db.commit()
    await db.refresh(goal)
    await _record_goal_change_message(
        db,
        conversation,
        action=action,
        objective=goal.objective,
        goal=goal,
        previous_objective=previous_objective,
        current_user=current_user,
    )
    return BaseResponse.ok(message="会话目标已更新", data=_goal_response(goal))


@router.delete("/{conversation_id}/goal")
async def clear_conversation_goal(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """清除当前会话目标。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    result = await db.execute(
        select(ConversationGoal).where(
            ConversationGoal.conversation_id == conversation.conversation_id,
        )
    )
    goal = result.scalars().first()
    if goal is None:
        raise NotFoundException("当前无会话目标")
    cleared_objective = goal.objective or ""
    await db.delete(goal)
    await db.commit()
    await _record_goal_change_message(
        db,
        conversation,
        action="clear",
        objective=cleared_objective,
        goal=None,
        previous_objective=cleared_objective,
        current_user=current_user,
    )
    return BaseResponse.ok(message="会话目标已清除", data=None)


# ── Conversation Queue ────────────────────────────────────────────────────────

def _queue_item_response(item) -> dict:
    return {
        "queue_item_id": item.queue_item_id,
        "conversation_id": item.conversation_id,
        "content": item.content,
        "attachments": item.attachments or [],
        "execution_context": item.execution_context or None,
        "placement": item.placement,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }


@router.get("/{conversation_id}/queue")
async def list_conversation_queue(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出当前会话的排队消息（按创建时间升序）。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    result = await db.execute(
        select(ConversationQueueItem)
        .where(
            ConversationQueueItem.conversation_id == conversation.conversation_id,
            ConversationQueueItem.placement == "queued",
        )
        .order_by(ConversationQueueItem.created_at.asc())
    )
    items = result.scalars().all()
    return BaseResponse.ok(
        message="排队消息已查询",
        data=[_queue_item_response(item) for item in items],
    )


@router.post("/{conversation_id}/queue")
async def enqueue_conversation_item(
    conversation_id: str,
    request: ConversationQueueItemCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """将一条消息加入排队（不立即发送）。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    item = ConversationQueueItem(
        queue_item_id=f"queue_{uuid.uuid4().hex[:12]}",
        conversation_id=conversation.conversation_id,
        content=request.content,
        attachments=request.attachments or [],
        execution_context=request.execution_context or None,
        placement="queued",
        created_by=current_user.id,
    )
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return BaseResponse.created(
        message="消息已排队",
        data=_queue_item_response(item),
    )


@router.patch("/{conversation_id}/queue/{queue_item_id}")
async def update_queued_item(
    conversation_id: str,
    queue_item_id: str,
    request: ConversationQueueItemUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """编辑排队消息的内容。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    result = await db.execute(
        select(ConversationQueueItem).where(
            ConversationQueueItem.queue_item_id == queue_item_id,
            ConversationQueueItem.conversation_id == conversation.conversation_id,
        )
    )
    item = result.scalars().first()
    if item is None:
        raise NotFoundException("排队消息不存在")
    if item.placement != "queued":
        raise ConflictException("该排队消息已被消费，不能编辑")
    if request.content is not None:
        item.content = request.content
    if request.attachments is not None:
        item.attachments = request.attachments
    item.updated_at = datetime.now()
    await db.commit()
    await db.refresh(item)
    return BaseResponse.ok(
        message="排队消息已更新",
        data=_queue_item_response(item),
    )


@router.delete("/{conversation_id}/queue/{queue_item_id}")
async def remove_queued_item(
    conversation_id: str,
    queue_item_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除一条排队消息。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    result = await db.execute(
        select(ConversationQueueItem).where(
            ConversationQueueItem.queue_item_id == queue_item_id,
            ConversationQueueItem.conversation_id == conversation.conversation_id,
        )
    )
    item = result.scalars().first()
    if item is None:
        raise NotFoundException("排队消息不存在")
    await db.delete(item)
    await db.commit()
    return BaseResponse.ok(message="排队消息已删除", data=None)


@router.post("/{conversation_id}/queue/{queue_item_id}/steer")
async def steer_queued_item(
    conversation_id: str,
    queue_item_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """插队发送排队消息：创建用户消息并删除排队项，返回消息 ID 供前端触发 stream。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    result = await db.execute(
        select(ConversationQueueItem).where(
            ConversationQueueItem.queue_item_id == queue_item_id,
            ConversationQueueItem.conversation_id == conversation.conversation_id,
        )
    )
    item = result.scalars().first()
    if item is None:
        raise NotFoundException("排队消息不存在")
    if item.placement != "queued":
        raise ConflictException("该排队消息已被消费")

    message = ConversationMessage(
        message_id=f"msg_{uuid.uuid4().hex[:12]}",
        conversation_pk_id=conversation.id,
        role="user",
        message_type="plain",
        content=item.content,
        structured_payload={
            "execution_context": item.execution_context or None,
            "steered_from_queue_item": queue_item_id,
        },
        created_by=current_user.id,
    )
    db.add(message)
    await db.delete(item)
    conversation.last_message_at = datetime.now()
    conversation.updated_at = datetime.now()
    await db.commit()
    await db.refresh(message)
    return BaseResponse.ok(
        message="排队消息已插话发送",
        data={
            "message_id": message.message_id,
            "execution_context": item.execution_context or None,
        },
    )



@router.post("/{conversation_id}/messages")
async def add_conversation_message(
    conversation_id: str,
    request: CreateConversationMessageRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """新增对话消息。

    AI 回复仍由 /stream 单入口统一生成，避免本端点与 Harness runtime
    产生重复回复；会话标题这类元数据后台补齐，不能阻塞消息入流。
    """
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    if conversation.status == "archived":
        raise BadRequestException("当前对话不可继续追加消息")
    if (
        request.role == "user"
        and _normalize_conversation_runtime_status(
            conversation.last_execution_status
        )
        == "waiting_user_input"
    ):
        raise ConflictException("当前 AI 正在等待回复，请通过当前问题继续")
    active_inject_target: Optional[str] = None
    if request.role == "user":
        active_runs = await _active_primary_harness_runs(
            db,
            conversation_id=conversation.conversation_id,
        )
        if active_runs:
            active_inject_target = (
                str(active_runs[0].source_message_id or "").strip() or None
            )

    conversation_activated = False
    if request.role == "user" and conversation.status != "active":
        conversation.status = "active"
        conversation_activated = True

    message = ConversationMessage(
        message_id=f"msg_{uuid.uuid4().hex[:12]}",
        conversation_pk_id=conversation.id,
        role=request.role,
        message_type=request.message_type,
        content=request.content,
        structured_payload=request.structured_payload,
        is_pinned=request.is_pinned,
        created_by=current_user.id,
    )
    db.add(message)
    conversation.last_message_at = datetime.now()
    conversation.updated_at = datetime.now()
    generated_conversation: Optional[Dict[str, Any]] = None
    if request.role == "user":
        title_changed = _apply_immediate_conversation_title(
            conversation,
            user_content=request.content,
            structured_payload=request.structured_payload,
        )
        if conversation_activated or title_changed:
            generated_conversation = _conversation_response_payload(conversation)
    await db.commit()
    await db.refresh(message)
    if request.role == "user":
        await _schedule_conversation_title_for_user_message(
            conversation=conversation,
            user_content=request.content,
            source_message_id=message.message_id,
            structured_payload=request.structured_payload,
        )
    inject_source_message_id: Optional[str] = None
    if active_inject_target:
        await _persist_stream_inject_signal(
            db,
            conversation=conversation,
            source_message_id=active_inject_target,
            inject_message_id=message.message_id,
            inject_content=request.content,
        )
        inject_source_message_id = active_inject_target

    message_payload = ConversationMessageResponse.model_validate(message).model_dump()
    if generated_conversation:
        message_payload["generated_conversation"] = generated_conversation
    if inject_source_message_id:
        message_payload["injected"] = True
        message_payload["inject_source_message_id"] = inject_source_message_id
    return BaseResponse.created(
        message="对话消息已新增",
        data=message_payload,
    )


@dataclass(frozen=True)
class RetryContinuationPlan:
    """重试时"能不能接着上次继续"的判定结果（用户 2026-09-30）。

    判定依据全部来自既有事实源：失败轮次终态事件上的 `checkpoint_thread_id` /
    `checkpoint_ns`（内核落库）+ checkpointer 上该 thread 是否真有状态。
    没有可复用状态时才退化为整轮重跑，`reason` 用于把这次退化**如实暴露**出去。
    """

    thread_id: str = ""
    checkpoint_ns: str = ""
    has_state: bool = False
    failure_summary: str = ""
    reason: str = "no_terminal_thread"


def _terminal_checkpoint_identity(ctx: Any) -> Dict[str, Any]:
    """终态事件要带的 checkpoint 身份（用户 2026-09-30）。

    模型报错后点重试要**接着上次继续**，前提是能找回失败轮次的 thread；
    终态事件是唯一稳定的落点，所以 API 合成的 done/error 必须带上它。
    """

    if ctx is None:
        return {}
    configurable = dict(
        (getattr(ctx, "langgraph_config", None) or {}).get("configurable") or {}
    )
    thread_id = str(configurable.get("thread_id") or "").strip()
    if not thread_id:
        return {}
    return {
        "checkpoint_thread_id": thread_id,
        "checkpoint_ns": str(configurable.get("checkpoint_ns") or ""),
    }


async def _plan_retry_continuation(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    user_message: ConversationMessage,
) -> RetryContinuationPlan:
    """判断这次"重新请求"是**续跑**还是只能整轮重跑。"""

    terminal = await db.scalar(
        select(ConversationTimelineEvent)
        .where(
            ConversationTimelineEvent.conversation_id == conversation.conversation_id,
            ConversationTimelineEvent.message_id == user_message.message_id,
            ConversationTimelineEvent.event_type.in_(("done", "error")),
        )
        .order_by(ConversationTimelineEvent.sequence.desc())
        .limit(1)
    )
    data = dict(terminal.event_data or {}) if terminal is not None else {}
    thread_id = str(data.get("checkpoint_thread_id") or "").strip()
    checkpoint_ns = str(data.get("checkpoint_ns") or "").strip()
    error = data.get("error") if isinstance(data.get("error"), dict) else {}
    failure_summary = str(
        error.get("message") or data.get("summary") or ""
    ).strip()[:240]
    if not thread_id:
        # 这次失败发生在"终态事件记录 checkpoint 身份"之前（老运行），无从续跑。
        return RetryContinuationPlan(
            reason="no_terminal_thread", failure_summary=failure_summary
        )

    checkpointer = None
    try:
        checkpointer = get_checkpointer()
        if inspect.isawaitable(checkpointer):
            checkpointer = await checkpointer
    except Exception as exc:  # pragma: no cover - 取决于运行时后端
        logger.warning("[retry] checkpointer 不可用：%s", exc)
        checkpointer = None
    if checkpointer is None:
        return RetryContinuationPlan(
            thread_id=thread_id,
            checkpoint_ns=checkpoint_ns,
            failure_summary=failure_summary,
            reason="checkpointer_unavailable",
        )

    snapshot = None
    try:
        # 注意：这里的 checkpointer 是 **saver**（AsyncPostgresSaver），它的 API 是
        # `aget_tuple`/`aget`，**没有** `aget_state`（那是编译后 graph 的方法）——
        # 用错方法会抛 AttributeError 被吞掉，于是每次都误判成"没有可续跑状态"（2026-09-30 真机踩到）。
        # 只按 thread_id 查：`checkpoint_ns` 是 LangGraph 自己管的子图命名空间，
        # 内核配置里那个 profile ns 不会被写进 checkpoints 表（行里是空串）。
        config = {"configurable": {"thread_id": thread_id}}
        for method_name in ("aget_tuple", "aget", "aget_state"):
            method = getattr(checkpointer, method_name, None)
            if not callable(method):
                continue
            snapshot = await method(config)
            if snapshot is not None:
                break
    except Exception as exc:
        logger.warning(
            "[retry] 读取 checkpoint 状态失败 thread=%s err=%s", thread_id, exc
        )
    has_state = _checkpoint_snapshot_has_state(snapshot)
    return RetryContinuationPlan(
        thread_id=thread_id,
        checkpoint_ns=checkpoint_ns,
        has_state=has_state,
        failure_summary=failure_summary,
        reason="resume_from_checkpoint" if has_state else "no_checkpoint_state",
    )


def _checkpoint_snapshot_has_state(snapshot: Any) -> bool:
    """判断 checkpoint 快照里是否有**可续跑的状态**。

    兼容两种形态：saver 的 `CheckpointTuple`（checkpoint/metadata/pending_writes）
    与 graph 的 `StateSnapshot`（values/next）。判据：有 channel 值、有 pending writes、
    或 `metadata.step > 0`（中途失败时 messages 可能落在 blob 里不在这层，但 step 已经涨了）。
    """

    if snapshot is None:
        return False
    checkpoint = getattr(snapshot, "checkpoint", None)
    if isinstance(checkpoint, dict):
        values = checkpoint.get("channel_values")
        metadata = getattr(snapshot, "metadata", None) or {}
        pending_writes = getattr(snapshot, "pending_writes", None) or []
    else:
        values = getattr(snapshot, "values", None)
        metadata = getattr(snapshot, "metadata", None) or {}
        pending_writes = getattr(snapshot, "pending_writes", None) or []
    if isinstance(values, dict) and values:
        return True
    if pending_writes:
        return True
    if isinstance(metadata, dict):
        try:
            if int(metadata.get("step") or 0) > 0:
                return True
        except (TypeError, ValueError):
            pass
    return False


def _retry_continuation_instruction(plan: RetryContinuationPlan) -> str:
    """续跑时发给模型的"用户消息"：是**继续指令**，不是重发原始请求（避免重新理解意图）。"""

    failure_text = f"（失败原因：{plan.failure_summary}）" if plan.failure_summary else ""
    return (
        f"上一次执行在本轮中途因为模型请求失败而中止{failure_text}。"
        "请接着你已经完成的进度继续：不要重新理解意图、不要重新盘点资源、"
        "不要重复已经成功过的读取或写入，只补没做完的步骤，最后照常给出结论。"
    )


@router.post("/{conversation_id}/messages/{message_id}/model-request/retry")
async def retry_conversation_model_request(
    conversation_id: str,
    message_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Re-execute one user message without creating a duplicate chat bubble."""

    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    if conversation.status == "archived":
        raise BadRequestException("当前对话不可继续执行")

    original_message = await db.scalar(
        select(ConversationMessage).where(
            ConversationMessage.conversation_pk_id == conversation.id,
            ConversationMessage.message_id == message_id,
            ConversationMessage.role == "user",
        )
    )
    if original_message is None:
        raise NotFoundException("原用户消息不存在")

    active_runs = await _active_primary_harness_runs(
        db,
        conversation_id=conversation.conversation_id,
    )
    active_task_source = await _active_harness_background_task_source(
        conversation.conversation_id
    )
    if active_runs or active_task_source:
        raise BadRequestException("当前会话已有 AI 任务正在执行，请等待完成后再重新请求")

    # 能不能接着上次继续（用户 2026-09-30）：有可用 checkpoint 就续跑同一执行，
    # 不要再把原始请求当成新一轮重发——那会让模型重新理解意图、重新盘点。
    continuation = await _plan_retry_continuation(
        db,
        conversation=conversation,
        user_message=original_message,
    )
    execution_source_id = f"retry_{uuid.uuid4().hex[:16]}"
    execution_context = _current_message_execution_context(original_message, None)
    # 续跑时给模型的**当前用户消息**就是"继续指令"，不是原始请求——
    # `EntryEventBuilder.from_stream_request(message_content=...)` 会覆盖 request.content，
    # 所以这里必须同时把 message_content 换成继续指令，否则模型看到的还是"重新来一遍"。
    retry_content = (
        _retry_continuation_instruction(continuation)
        if continuation.has_state
        else original_message.content
    )
    stream_request = StreamChatRequest(
        message_id=execution_source_id,
        content=retry_content,
        execution_context=execution_context,
    )
    try:
        entry = EntryEventBuilder.from_stream_request(
            conversation=conversation,
            user=current_user,
            request=stream_request,
            message_content=retry_content,
        )
    except EntryProjectScopeMismatchError as exc:
        raise BadRequestException("消息中的项目范围与当前会话不一致") from exc
    runtime_options = dict(entry.runtime_options or {})
    for stale_key in ("root_trace_id", "agent_run_id", "celery_task_id"):
        runtime_options.pop(stale_key, None)
    runtime_options.update(
        {
            "source_message_id": execution_source_id,
            "parent_message_id": original_message.message_id,
            "retry_of_source_message_id": original_message.message_id,
            "execution_id": execution_source_id,
            "retry_requested_by_user_id": current_user.id,
        }
    )
    if continuation.has_state:
        # 复用失败轮次的 thread（`_checkpoint_thread_id` 认这个键）→ 平台续跑同一执行。
        runtime_options.update(
            {
                "checkpoint_thread_id": continuation.thread_id,
                "checkpoint_ns": continuation.checkpoint_ns,
                "continue_from_checkpoint": True,
                "continue_failure_summary": continuation.failure_summary,
            }
        )
    entry.source_message_id = execution_source_id
    entry.runtime_options = runtime_options
    if continuation.has_state:
        entry.structured_input = dict(entry.structured_input or {})
        entry.structured_input["injected_continuation"] = True
    agent_run_id = await _ensure_agent_run_for_entry(
        db,
        conversation=conversation,
        entry=entry,
        source_message_id=execution_source_id,
    )
    _sync_conversation_execution_state(
        conversation,
        execution_status="running",
        summary=conversation.current_summary,
    )
    conversation.updated_at = datetime.now()
    # 把"这次是续跑还是只能整轮重跑"如实落成事件（用户 2026-09-30：退化不能静默）。
    sequence_result = await db.execute(
        select(func.max(ConversationTimelineEvent.sequence)).where(
            ConversationTimelineEvent.conversation_id == conversation.conversation_id,
        )
    )
    retry_sequence = int(sequence_result.scalar() or 0) + 1
    db.add(
        ConversationTimelineEvent(
            conversation_id=conversation.conversation_id,
            message_id=execution_source_id,
            sequence=retry_sequence,
            event_type="state_patch",
            visibility="user_safe",
            event_data={
                "event_type": "state_patch",
                "conversation_id": conversation.conversation_id,
                "message_id": execution_source_id,
                "source_message_id": execution_source_id,
                "parent_message_id": original_message.message_id,
                "status": "completed",
                "summary": (
                    "已从上次中断处继续执行（沿用上一次的执行进度）"
                    if continuation.has_state
                    else "上次执行状态不可用，本轮已重新执行"
                ),
                "patch": {
                    "retry_continuation": bool(continuation.has_state),
                    "retry_continuation_reason": continuation.reason,
                    "retry_checkpoint_thread_id": continuation.thread_id,
                    "retry_failure_summary": continuation.failure_summary,
                },
            },
        )
    )
    await db.commit()
    logger.info(
        "[retry] conversation=%s message=%s continuation=%s reason=%s thread=%s",
        conversation.conversation_id,
        original_message.message_id,
        continuation.has_state,
        continuation.reason,
        continuation.thread_id,
    )
    await _ensure_harness_background_task(
        conversation_id=conversation.conversation_id,
        source_message_id=execution_source_id,
        entry=entry,
    )

    return BaseResponse.created(
        message=(
            "已从上次中断处继续执行"
            if continuation.has_state
            else "模型请求已重新执行"
        ),
        data={
            "execution_source_id": execution_source_id,
            "source_message_id": execution_source_id,
            "parent_message_id": original_message.message_id,
            "retry_of_source_message_id": original_message.message_id,
            "root_trace_id": str(entry.runtime_options.get("root_trace_id") or ""),
            "agent_run_id": agent_run_id,
            # 前端据此如实提示：续跑 vs 整轮重跑，以及为什么退化。
            "continued_from_checkpoint": bool(continuation.has_state),
            "continuation_reason": continuation.reason,
            "continuation_failure_summary": continuation.failure_summary,
        },
    )


@router.post("/{conversation_id}/messages/partial")
async def persist_partial_assistant_message(
    conversation_id: str,
    request: PersistPartialAssistantMessageRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """保存用户主动停止时已经输出的 AI 部分回复。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    content = (request.content or "").strip()
    if not content:
        raise BadRequestException("没有可保存的 AI 回复内容")

    partial_payload = dict(request.structured_payload or {})
    partial_payload.update({
        "stream_status": "interrupted",
        "interrupted": True,
        "reason": request.reason or "user_stopped",
        "source_message_id": request.source_message_id,
        "stream_message_id": request.stream_message_id,
    })

    message = ConversationMessage(
        message_id=f"msg_{uuid.uuid4().hex[:12]}",
        conversation_pk_id=conversation.id,
        role="assistant",
        message_type="text",
        content=content,
        structured_payload=partial_payload,
        is_pinned=False,
        created_by=None,
    )
    db.add(message)
    conversation.last_message_at = datetime.now()
    conversation.updated_at = datetime.now()
    await db.commit()
    await db.refresh(message)

    return BaseResponse.created(
        message="已保存停止前的 AI 回复",
        data=ConversationMessageResponse.model_validate(message).model_dump(),
    )


@router.post("/{conversation_id}/stream/stop")
async def stop_conversation_stream(
    conversation_id: str,
    request: StopConversationStreamRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """停止当前 AI Workbench 流式执行并持久化中断状态。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    requested_message_id = str(request.message_id or "").strip()
    active_runs = await _active_primary_harness_runs(
        db,
        conversation_id=conversation.conversation_id,
    )
    targets: List[tuple[str, str]] = []
    seen_source_message_ids: set[str] = set()
    for run in active_runs:
        execution_source_id = str(run.source_message_id or "").strip()
        if not execution_source_id or execution_source_id in seen_source_message_ids:
            continue
        seen_source_message_ids.add(execution_source_id)
        targets.append(
            (execution_source_id, str(run.celery_task_id or "").strip())
        )
    if not targets:
        local_source = await _active_harness_background_task_source(
            conversation.conversation_id
        )
        source_message_id = str(local_source or requested_message_id or "").strip()
    else:
        source_message_id = targets[0][0]
    if not targets and not source_message_id:
        msg_result = await db.execute(
            select(ConversationMessage)
            .where(
                ConversationMessage.conversation_pk_id == conversation.id,
                ConversationMessage.role == "user",
            )
            .order_by(ConversationMessage.created_at.desc(), ConversationMessage.id.desc())
            .limit(1)
        )
        latest_user_msg = msg_result.scalars().first()
        source_message_id = latest_user_msg.message_id if latest_user_msg else ""
    if not source_message_id:
        raise BadRequestException("没有可停止的用户消息")
    if not targets:
        targets = [(source_message_id, "")]

    persisted: List[Dict[str, Any]] = []
    cancellations: List[Dict[str, Any]] = []
    for index, (execution_source_id, celery_task_id) in enumerate(targets):
        _ACTIVE_STREAM_CANCEL_REQUESTS.add(
            _stream_cancel_key(conversation.conversation_id, execution_source_id)
        )
        persisted.extend(
            await _persist_stream_cancel_state(
                db,
                conversation=conversation,
                source_message_id=execution_source_id,
                reason=request.reason or "user_stopped",
                partial_content=(request.partial_content or "") if index == 0 else "",
                ask_request_id=str(request.ask_request_id or "").strip(),
            )
        )
        cancellation = await _terminate_harness_execution(
            conversation_id=conversation.conversation_id,
            source_message_id=execution_source_id,
            celery_task_id=celery_task_id,
        )
        cancellations.append(
            {"source_message_id": execution_source_id, **cancellation}
        )

    source_message_id = targets[0][0]
    return BaseResponse.ok(
        message="AI 执行已停止",
        data={
            "conversation_id": conversation.conversation_id,
            "message_id": source_message_id,
            "requested_message_id": requested_message_id or None,
            "execution_source_id": source_message_id,
            "execution_source_ids": [target[0] for target in targets],
            "status": "cancelled",
            "events": persisted,
            "execution_cancellation": cancellations[0],
            "execution_cancellations": cancellations,
        },
    )


@router.post("/{conversation_id}/attachments")
async def add_conversation_attachment(
    conversation_id: str,
    request: AddConversationAttachmentRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """新增对话附件。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    if request.project_id is not None:
        await verify_project_access(request.project_id, current_user, db)

    resolved_project_id = request.project_id or conversation.project_id
    # 传入 file_id 时按已有文件登记（不重新上传）：从 files 表回读真实路径，
    # 让附件能解析到项目文件，供 Harness 上下文装配把文件物化给模型。
    resolved_file_id = str(request.file_id or "").strip() or None
    resolved_object_key = request.object_key
    if resolved_file_id and resolved_project_id is not None:
        from app.models import File

        file_record = await db.scalar(
            select(File).where(
                File.file_id == resolved_file_id,
                File.project_id == resolved_project_id,
                File.is_active.is_(True),
                File.deleted_at.is_(None),
            )
        )
        if file_record is not None:
            resolved_object_key = file_record.file_path or request.object_key

    attachment = ConversationAttachment(
        attachment_id=f"att_{uuid.uuid4().hex[:12]}",
        conversation_pk_id=conversation.id,
        project_id=resolved_project_id,
        uploader_user_id=current_user.id,
        file_id=resolved_file_id,
        file_name=request.file_name,
        file_type=request.file_type,
        object_key=resolved_object_key,
        visibility=request.visibility,
        domain=request.domain,
        is_included_in_context=request.is_included_in_context,
        sensitivity_level=request.sensitivity_level,
        summary=request.summary,
    )
    db.add(attachment)
    conversation.updated_at = datetime.now()
    await db.commit()
    await db.refresh(attachment)
    return BaseResponse.created(
        message="对话附件已新增",
        data=ConversationAttachmentResponse.model_validate(attachment).model_dump(),
    )


@router.post("/{conversation_id}/attachments/upload")
async def upload_conversation_attachment(
    conversation_id: str,
    file: UploadFile = File(...),
    project_id: Optional[int] = Query(default=None),
    visibility: str = Query(default="private"),
    domain: Optional[str] = Query(default=None),
    is_included_in_context: bool = Query(default=True),
    sensitivity_level: str = Query(default="low"),
    summary: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """上传真实附件到 AI Runtime，并直接登记为会话附件。"""
    from services.file_service import file_service
    
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    resolved_project_id = project_id or conversation.project_id
    if resolved_project_id is None:
        raise BadRequestException("上传附件需要 project_id")
    
    # 使用 FileService 统一上传
    file_record = await file_service.upload(
        file=file,
        project_id=resolved_project_id,
        module="ai_runtime",
        entity_type="attachment",
        entity_id=conversation_id,
        current_user=current_user,
        db=db,
        metadata={
            "visibility": visibility,
            "domain": domain,
            "sensitivity_level": sensitivity_level,
            "summary": summary,
            "conversation_id": conversation_id,
        },
    )
    workspace_upload = await _materialize_attachment_in_workspace_uploads(
        project_id=resolved_project_id,
        file_record=file_record,
        conversation_id=conversation_id,
    )
    
    # 创建 ConversationAttachment 记录（关联 file_id）
    attachment = ConversationAttachment(
        attachment_id=f"att_{uuid.uuid4().hex[:12]}",
        conversation_pk_id=conversation.id,
        project_id=resolved_project_id,
        uploader_user_id=current_user.id,
        file_name=file_record.file_name,
        file_type=file_record.file_type,
        object_key=file_record.file_path,
        visibility=visibility,
        domain=domain,
        is_included_in_context=is_included_in_context,
        sensitivity_level=sensitivity_level,
        summary=summary or "已通过 AI Runtime 上传真实附件",
        file_id=file_record.file_id,  # 关联到 files 表
    )
    db.add(attachment)
    await db.flush()
    
    # 如果包含在上下文中，创建 ConversationContextItem
    if is_included_in_context:
        context_item = ConversationContextItem(
            context_item_id=f"ctx_{uuid.uuid4().hex[:12]}",
            conversation_pk_id=conversation.id,
            item_type="attachment",
            source="ai_runtime_upload",
            scope="session",
            visibility=visibility,
            domain=domain,
            related_entity_type="conversation_attachment",
            related_entity_id=attachment.attachment_id,
            normalized_content={
                "attachment_id": attachment.attachment_id,
                "file_name": attachment.file_name,
                "file_type": attachment.file_type,
                "object_key": attachment.object_key,
                "project_id": resolved_project_id,
                "file_id": attachment.file_id,
                "workspace_path": workspace_upload.get("workspace_path"),
                "workspace_object_key": workspace_upload.get("workspace_object_key"),
            },
            is_pinned=True,
            is_active=True,
            created_by=current_user.id,
        )
        db.add(context_item)
    
    conversation.updated_at = datetime.now()
    await db.commit()
    await db.refresh(attachment)

    from services.file_intake_service import build_intake_plan, store_plan

    intake_plan = build_intake_plan(
        file_id=file_record.file_id,
        file_name=file_record.file_name,
        file_type=file_record.file_type or "",
        size_bytes=int(file_record.file_size or 0),
        entry="ai_conversation",
        project_id=resolved_project_id,
    )
    store_plan(file_record, intake_plan)
    await db.commit()

    response_data = _serialize_conversation_attachment_response(attachment, workspace_upload).model_dump()
    response_data["intake_plan"] = intake_plan
    return BaseResponse.created(
        message="对话附件已上传",
        data=response_data,
    )


@router.post("/{conversation_id}/attachments/batch-upload")
async def upload_conversation_attachments_batch(
    conversation_id: str,
    files: List[UploadFile] = File(...),
    project_id: Optional[int] = Query(default=None),
    visibility: str = Query(default="private"),
    domain: Optional[str] = Query(default=None),
    is_included_in_context: bool = Query(default=True),
    sensitivity_level: str = Query(default="low"),
    summary: Optional[str] = Query(default=None),
    source_message_id: Optional[str] = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量上传上下文文件。

    该入口只完成文件入库、workspace 物化、会话上下文登记和 RuntimeEvent 回放；
    不做数据源注册、知识提取或任何业务落库，后续由 Harness Agent 根据用户意图规划。
    """
    from services.file_service import file_service

    if not files:
        raise BadRequestException("请至少上传一个文件")

    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    resolved_project_id = project_id or conversation.project_id
    if resolved_project_id is None:
        raise BadRequestException("上传附件需要 project_id")
    await verify_project_access(resolved_project_id, current_user, db)

    upload_batch_id = f"upload_batch_{uuid.uuid4().hex[:12]}"
    uploaded_items: List[ConversationAttachmentResponse] = []
    failures: List[Dict[str, Any]] = []

    for upload in files:
        try:
            file_record = await file_service.upload(
                file=upload,
                project_id=resolved_project_id,
                module="ai_runtime",
                entity_type="attachment",
                entity_id=conversation_id,
                current_user=current_user,
                db=db,
                metadata={
                    "visibility": visibility,
                    "domain": domain,
                    "sensitivity_level": sensitivity_level,
                    "summary": summary,
                    "conversation_id": conversation_id,
                    "upload_batch_id": upload_batch_id,
                    "source_message_id": source_message_id,
                    "usage": "conversation_context",
                },
            )
            workspace_upload = await _materialize_attachment_in_workspace_uploads(
                project_id=resolved_project_id,
                file_record=file_record,
                conversation_id=conversation_id,
            )
            attachment = ConversationAttachment(
                attachment_id=f"att_{uuid.uuid4().hex[:12]}",
                conversation_pk_id=conversation.id,
                project_id=resolved_project_id,
                uploader_user_id=current_user.id,
                file_name=file_record.file_name,
                file_type=file_record.file_type,
                object_key=file_record.file_path,
                visibility=visibility,
                domain=domain,
                is_included_in_context=is_included_in_context,
                sensitivity_level=sensitivity_level,
                summary=summary or "已加入 AI 工作台上下文",
                file_id=file_record.file_id,
            )
            db.add(attachment)
            await db.flush()

            if is_included_in_context:
                db.add(ConversationContextItem(
                    context_item_id=f"ctx_{uuid.uuid4().hex[:12]}",
                    conversation_pk_id=conversation.id,
                    item_type="attachment",
                    source="ai_runtime_upload",
                    scope="session",
                    visibility=visibility,
                    domain=domain,
                    related_entity_type="conversation_attachment",
                    related_entity_id=attachment.attachment_id,
                    normalized_content={
                        "attachment_id": attachment.attachment_id,
                        "file_name": attachment.file_name,
                        "file_type": attachment.file_type,
                        "object_key": attachment.object_key,
                        "project_id": resolved_project_id,
                        "file_id": attachment.file_id,
                        "workspace_path": workspace_upload.get("workspace_path"),
                        "workspace_object_key": workspace_upload.get("workspace_object_key"),
                        "upload_batch_id": upload_batch_id,
                        "source_message_id": source_message_id,
                        "role": "context_file",
                    },
                    is_pinned=True,
                    is_active=True,
                    created_by=current_user.id,
                ))

            uploaded_items.append(_serialize_conversation_attachment_response(attachment, workspace_upload))
        except Exception as exc:  # noqa: BLE001 - 需要返回批量失败明细
            failures.append({
                "file_name": getattr(upload, "filename", "") or "unknown",
                "error": str(exc),
            })

    if not uploaded_items:
        await db.rollback()
        raise BadRequestException(f"文件上传失败：{failures[0]['error'] if failures else '未知错误'}")

    conversation.updated_at = datetime.now()
    await db.flush()
    uploaded_payloads = [item.model_dump(mode="json") for item in uploaded_items]
    if source_message_id:
        source_message = (
            await db.execute(
                select(ConversationMessage).where(
                    ConversationMessage.conversation_pk_id == conversation.id,
                    ConversationMessage.message_id == source_message_id,
                    ConversationMessage.role == "user",
                )
            )
        ).scalar_one_or_none()
        if source_message is not None:
            structured_payload = dict(source_message.structured_payload or {})
            structured_payload["attachment_batch_id"] = upload_batch_id
            structured_payload["attachments"] = uploaded_payloads
            structured_payload["files"] = uploaded_payloads
            if failures:
                structured_payload["attachment_failures"] = failures
            source_message.structured_payload = structured_payload

    event_payload = {
        "event_id": f"evt_{uuid.uuid4().hex[:12]}",
        "event_type": "attachment_batch_uploaded",
        "visibility": "user_safe",
        "status": "completed",
        "message_id": source_message_id,
        "source_message_id": source_message_id,
        "upload_batch_id": upload_batch_id,
        "summary": f"已将 {len(uploaded_items)} 个文件加入当前会话上下文",
        "display": {
            "title": "文件已加入上下文",
            "summary": f"已上传 {len(uploaded_items)} 个文件。AI 可在后续任务中读取这些文件。",
            "block_kind": "file",
            "presentation_kind": "file",
            "capability_domain": "文件上下文",
            "business_domain": "通用数据治理",
            "metrics": {
                "文件数": len(uploaded_items),
                "失败数": len(failures),
            },
        },
        "files": uploaded_payloads,
        "structured_payload": {
            "upload_batch_id": upload_batch_id,
            "files": uploaded_payloads,
            "failures": failures,
        },
    }
    persisted_resume_events = await persist_runtime_events(
        db,
        conversation_id=conversation.conversation_id,
        project_id=resolved_project_id,
        module=conversation.module or "global_ai_workbench",
        message_id=source_message_id or "",
        events=[event_payload],
    )
    await db.commit()

    return BaseResponse.created(
        message="上下文文件已上传",
        data=ConversationAttachmentBatchUploadResponse(
            upload_batch_id=upload_batch_id,
            conversation_id=conversation.conversation_id,
            project_id=resolved_project_id,
            source_message_id=source_message_id,
            files=uploaded_items,
            success_count=len(uploaded_items),
            failed_count=len(failures),
            failures=failures,
        ).model_dump(),
    )


def _serialize_conversation_attachment_response(
    attachment: ConversationAttachment,
    workspace_upload: Optional[Dict[str, str]] = None,
) -> ConversationAttachmentResponse:
    payload = ConversationAttachmentResponse.model_validate(attachment).model_dump()
    workspace_upload = workspace_upload or {}
    payload["workspace_path"] = workspace_upload.get("workspace_path")
    payload["workspace_object_key"] = workspace_upload.get("workspace_object_key")
    payload["preview_url"] = f"/api/v1/files/{attachment.file_id}/preview" if attachment.file_id else None
    payload["download_url"] = f"/api/v1/files/{attachment.file_id}/download" if attachment.file_id else None
    return ConversationAttachmentResponse(**payload)


@router.get("/artifacts/{artifact_item_id}/preview")
async def preview_runtime_artifact(
    artifact_item_id: int,
    resolution: str = Query("latest", pattern="^(latest|exact)$"),
    render: bool = Query(False, description="返回可在受控预览器中渲染的原始文件内容"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """预览 AI Runtime 可展示产物。"""
    artifact, bundle = await _get_runtime_artifact_or_404(
        db,
        artifact_item_id,
        current_user,
        resolution=resolution,
    )
    content = await object_storage_service.read_bytes(artifact.storage_uri)
    mime_type = artifact.mime_type or "application/octet-stream"
    if render:
        filename = _artifact_filename(artifact)
        # 部分写入器产出的 xlsx 元素名带命名空间前缀 / 关系 Target 用绝对路径，exceljs 读不了：
        # 预览路径归一化，原始产物不动（与 /api/v1/files/{id}/preview 同一套处理）。
        normalized = normalize_ooxml_for_preview(content, str(filename or ""))
        if normalized is not None:
            content = normalized
        headers = {
            "Content-Disposition": _content_disposition("inline", filename),
            "X-Content-Type-Options": "nosniff",
        }
        if mime_type.lower().startswith("text/html"):
            # Quality HTML is rendered in a sandboxed iframe by the client.
            # Keep the direct preview response equally inert for callers that
            # open its URL outside that renderer.
            headers["Content-Security-Policy"] = (
                "sandbox; default-src 'none'; img-src data: blob:; "
                "style-src 'unsafe-inline'; font-src data:; media-src data: blob:; "
                "connect-src 'none'; form-action 'none'; base-uri 'none'"
            )
        return StreamingResponse(
            iter([content]),
            media_type=mime_type,
            headers=headers,
        )
    truncated = len(content) > 200_000
    preview_bytes = content[:200_000]
    preview: Any
    if "json" in mime_type or artifact.storage_uri.endswith(".json"):
        preview = json.loads(preview_bytes.decode("utf-8"))
    elif mime_type.startswith("text/") or artifact.storage_uri.endswith((".txt", ".md", ".csv", ".sql")):
        preview = preview_bytes.decode("utf-8", errors="replace")
    else:
        preview = {
            "mime_type": mime_type,
            "content_size": len(content),
            "message": "该产物为二进制文件，请下载查看",
        }
    inline_summary = artifact.inline_summary or {}
    return BaseResponse.ok(
        message="产物预览已生成",
        data=RuntimeArtifactPreviewResponse(
            artifact_item_id=artifact.id,
            bundle_id=bundle.bundle_id,
            artifact_type=artifact.artifact_type,
            mime_type=mime_type,
            title=inline_summary.get("title") or artifact.artifact_type,
            summary=inline_summary.get("summary"),
            preview=preview,
            truncated=truncated,
            download_url=f"/api/v1/ai/conversations/artifacts/{artifact.id}/download?resolution=exact",
        ).model_dump(),
    )


@router.get("/artifacts/{artifact_item_id}/download")
async def download_runtime_artifact(
    artifact_item_id: int,
    resolution: str = Query("latest", pattern="^(latest|exact)$"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """下载 AI Runtime 产物。"""
    artifact, _bundle = await _get_runtime_artifact_or_404(
        db,
        artifact_item_id,
        current_user,
        resolution=resolution,
    )
    content = await object_storage_service.read_bytes(artifact.storage_uri)
    filename = _artifact_filename(artifact)
    return StreamingResponse(
        iter([content]),
        media_type=artifact.mime_type or "application/octet-stream",
        headers={"Content-Disposition": _content_disposition("attachment", filename)},
    )


async def _get_runtime_artifact_or_404(
    db: AsyncSession,
    artifact_item_id: int,
    current_user: User,
    *,
    resolution: str = "latest",
) -> tuple[ArtifactItem, ArtifactBundle]:
    stmt = (
        select(ArtifactItem, ArtifactBundle)
        .join(ArtifactBundle, ArtifactItem.bundle_id == ArtifactBundle.id)
        .where(ArtifactItem.id == artifact_item_id)
    )
    row = (await db.execute(stmt)).first()
    if not row:
        raise NotFoundException("ArtifactItem", str(artifact_item_id))
    artifact, bundle = row
    await verify_project_access(bundle.project_id, current_user, db)

    if resolution == "exact":
        if bundle.status != "completed":
            raise NotFoundException("ArtifactItem", str(artifact_item_id))
        return artifact, bundle

    latest_stmt = (
        select(ArtifactItem, ArtifactBundle)
        .join(ArtifactBundle, ArtifactItem.bundle_id == ArtifactBundle.id)
        .where(
            ArtifactBundle.project_id == bundle.project_id,
            ArtifactBundle.analysis_run_id == bundle.analysis_run_id,
            ArtifactBundle.bundle_type == bundle.bundle_type,
            ArtifactBundle.status == "completed",
            ArtifactItem.artifact_type == artifact.artifact_type,
            ArtifactItem.is_latest.is_(True),
        )
        .order_by(
            ArtifactBundle.revision.desc(),
            ArtifactBundle.created_at.desc(),
            ArtifactItem.id.desc(),
        )
        .limit(1)
    )
    if bundle.data_source_id is None:
        latest_stmt = latest_stmt.where(ArtifactBundle.data_source_id.is_(None))
    else:
        latest_stmt = latest_stmt.where(ArtifactBundle.data_source_id == bundle.data_source_id)
    latest_row = (await db.execute(latest_stmt)).first()
    return latest_row if latest_row else (artifact, bundle)


def _content_disposition(disposition: str, filename: str) -> str:
    """Build a Content-Disposition header value safe for non-ASCII filenames.

    Starlette encodes header values as latin-1, so a raw Chinese filename in
    ``filename="..."`` raises ``UnicodeEncodeError`` at response construction
    time and turns preview/download into a 500. Emit an ASCII fallback name
    plus an RFC 5987 ``filename*=UTF-8''...`` parameter instead.
    """
    ascii_name = (filename or "artifact").encode("ascii", "ignore").decode("ascii")
    ascii_name = ascii_name.replace('"', "").strip() or "artifact"
    return (
        f'{disposition}; filename="{ascii_name}"; '
        f"filename*=UTF-8''{quote(filename or 'artifact')}"
    )


def _artifact_filename(artifact: ArtifactItem) -> str:
    """Return a persisted deliverable filename without trusting path input."""
    inline_summary = artifact.inline_summary if isinstance(artifact.inline_summary, dict) else {}
    raw_name = str(inline_summary.get("file_name") or "").replace("\\", "/")
    file_name = Path(raw_name).name if raw_name else ""
    file_name = re.sub(r"[\r\n\"]+", "_", file_name).strip(" .")
    if file_name:
        return file_name
    return f"{artifact.artifact_type or 'artifact'}-{artifact.id}{_artifact_extension(artifact)}"


def _artifact_extension(artifact: ArtifactItem) -> str:
    mime_type = artifact.mime_type or ""
    if "json" in mime_type:
        return ".json"
    if "spreadsheetml" in mime_type or "excel" in mime_type:
        return ".xlsx"
    if "html" in mime_type:
        return ".html"
    if mime_type.startswith("text/"):
        return ".txt"
    return ""


def _safe_workspace_upload_name(file_record: Any) -> str:
    """Build a stable workspace upload filename without trusting user path input."""
    original_name = Path(str(getattr(file_record, "file_name", "") or "upload")).name
    sanitized = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "_", original_name).strip("._")
    if not sanitized:
        sanitized = "upload"
    prefix = str(getattr(file_record, "file_id", "") or uuid.uuid4().hex[:12])
    return f"{prefix}_{sanitized}"


async def _materialize_attachment_in_workspace_uploads(
    *,
    project_id: int,
    file_record: Any,
    conversation_id: str = "",
) -> Dict[str, str]:
    """Copy an AI Runtime attachment into **this conversation's** workspace/uploads for ws_* tools.

    FileService stores conversation attachments under ai_runtime/attachment.
    Workspace tools read ``uploads/`` inside the **会话私有**工作区（用户 2026-09-25：
    文件分项目 + 分会话），所以这里复制到本会话的 uploads/ 并记录相对工作区路径。
    会话 id 缺失时退回项目共享工作区（非会话场景）。
    """
    extra_data = dict(getattr(file_record, "extra_data", None) or {})
    existing_workspace_path = extra_data.get("workspace_path")
    workspace_root = resolve_workspace_root(
        project_id, str(conversation_id or "").strip() or None
    )
    if existing_workspace_path:
        existing_target = (workspace_root / existing_workspace_path).resolve()
        if str(existing_target).startswith(str(workspace_root)) and existing_target.exists():
            return {
                "workspace_path": str(PurePosixPath(existing_workspace_path.replace("\\", "/"))),
                "workspace_object_key": existing_target.relative_to(Path(settings.FILE_STORAGE_PATH).resolve()).as_posix(),
            }

    storage_root = Path(settings.FILE_STORAGE_PATH).resolve()
    stored_value = str(getattr(file_record, "file_path", "") or "").replace("\\", "/").strip()
    stored_path = Path(stored_value)
    workspace_uploads_root = (workspace_root / "uploads").resolve()
    source = (stored_path if stored_path.is_absolute() else storage_root / stored_path).resolve()
    if str(source).startswith(str(workspace_uploads_root)) and source.exists():
        workspace_path = source.relative_to(workspace_root).as_posix()
        workspace_object_key = source.relative_to(storage_root).as_posix()
        extra_data.update({
            "workspace_path": workspace_path,
            "workspace_object_key": workspace_object_key,
        })
        file_record.extra_data = extra_data
        return {
            "workspace_path": workspace_path,
            "workspace_object_key": workspace_object_key,
        }
    if not source.exists():
        raise BadRequestException("附件文件不存在，无法写入工作区")

    upload_dir = workspace_uploads_root
    upload_dir.mkdir(parents=True, exist_ok=True)
    target = (upload_dir / _safe_workspace_upload_name(file_record)).resolve()
    if not str(target).startswith(str(upload_dir.resolve())):
        raise BadRequestException("附件文件名不安全，无法写入工作区")

    await asyncio.to_thread(shutil.copyfile, source, target)
    workspace_path = target.relative_to(workspace_root).as_posix()
    workspace_object_key = target.relative_to(storage_root).as_posix()
    extra_data.update({
        "original_storage_object_key": stored_value,
        "workspace_path": workspace_path,
        "workspace_object_key": workspace_object_key,
    })
    file_record.extra_data = extra_data
    file_record.file_path = workspace_object_key
    return {
        "workspace_path": workspace_path,
        "workspace_object_key": workspace_object_key,
    }


@router.post("/{conversation_id}/context-items")
async def add_conversation_context_item(
    conversation_id: str,
    request: CreateConversationContextItemRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """新增结构化上下文项。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    item = ConversationContextItem(
        context_item_id=f"ctx_{uuid.uuid4().hex[:12]}",
        conversation_pk_id=conversation.id,
        item_type=request.item_type,
        source=request.source,
        scope=request.scope,
        visibility=request.visibility,
        domain=request.domain,
        related_entity_type=request.related_entity_type,
        related_entity_id=request.related_entity_id,
        normalized_content=request.normalized_content,
        is_pinned=request.is_pinned,
        is_active=request.is_active,
        created_by=current_user.id,
    )
    db.add(item)
    conversation.updated_at = datetime.now()
    await db.commit()
    await db.refresh(item)
    return BaseResponse.created(
        message="上下文项已新增",
        data=ConversationContextItemResponse.model_validate(item).model_dump(),
    )


@router.post("/{conversation_id}/branch")
async def branch_conversation(
    conversation_id: str,
    request: CreateConversationBranchRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """从当前会话分支出新的对话。"""
    source_conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    target_conversation = ConversationSession(
        conversation_id=f"conv_{uuid.uuid4().hex[:12]}",
        project_id=source_conversation.project_id,
        module=source_conversation.module,
        stage=source_conversation.stage,
        title=request.title or f"{source_conversation.title}-分支",
        status="active",
        owner_user_id=current_user.id,
        related_entity_type=source_conversation.related_entity_type,
        related_entity_id=source_conversation.related_entity_id,
        current_summary=source_conversation.current_summary,
    )
    db.add(target_conversation)
    await db.flush()

    branch = ConversationBranch(
        branch_id=f"br_{uuid.uuid4().hex[:12]}",
        source_conversation_pk_id=source_conversation.id,
        target_conversation_pk_id=target_conversation.id,
        branch_reason=request.branch_reason,
        created_by=current_user.id,
    )
    db.add(branch)
    await db.commit()
    await db.refresh(branch)
    return BaseResponse.created(
        message="对话分支已创建",
        data=ConversationBranchResponse.model_validate(branch).model_dump(),
    )


@router.post("/{conversation_id}/stream")
async def stream_chat(
    conversation_id: str,
    request: StreamChatRequest,
    x_platform_token: str = Header(default=""),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """AI Workbench 单入口流式对话。

    通过 EntryEvent 组装 HarnessSessionContext，进入 HarnessContextAssembler、
    DeepAgentsKernel 和 ToolGateway，并以 RuntimeEvent/SSE 形式输出。
    """
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    # 平台令牌只为本轮工具读取平台本体而保存，内存存储、随令牌过期失效。
    await platform_token_cache.put(conversation.conversation_id, x_platform_token)
    try:
        EntryEventBuilder.assert_project_scope(
            conversation=conversation,
            execution_context=request.execution_context,
        )
    except EntryProjectScopeMismatchError as exc:
        raise BadRequestException("请求中的项目范围与当前会话不一致") from exc
    if (
        _normalize_conversation_runtime_status(
            conversation.last_execution_status
        )
        == "waiting_user_input"
    ):
        # F5：用户在等待回复时发新消息 = 放弃当前问题、切换意图，而非 409 卡死。
        await _abandon_waiting_user_input(db, conversation=conversation)

    # 获取用户消息内容（支持 message_id 引用、直接 content 传入、历史消息回退）
    user_input = ""
    user_msg = None

    if request.message_id:
        msg_result = await db.execute(
            select(ConversationMessage).where(
                ConversationMessage.message_id == request.message_id,
                ConversationMessage.conversation_pk_id == conversation.id,
            )
        )
        user_msg = msg_result.scalars().first()
        user_input = user_msg.content if user_msg else ""

    # message_id 未命中时 fallback 到 content
    if not user_input and request.content:
        user_input = request.content
        user_msg = ConversationMessage(
            message_id=f"msg_{uuid.uuid4().hex[:12]}",
            conversation_pk_id=conversation.id,
            role="user",
            message_type="plain",
            content=request.content,
            created_by=current_user.id,
        )
        db.add(user_msg)
        conversation.last_message_at = datetime.now()
        _apply_immediate_conversation_title(
            conversation,
            user_content=request.content,
            structured_payload={
                "execution_context": request.execution_context or {},
            },
        )
        await db.commit()
        await db.refresh(user_msg)
        await _schedule_conversation_title_for_user_message(
            conversation=conversation,
            user_content=request.content,
            source_message_id=user_msg.message_id,
            structured_payload={
                "execution_context": request.execution_context or {},
            },
        )

    # 最后回退：取最后一条用户消息
    if not user_input:
        msg_result = await db.execute(
            select(ConversationMessage)
            .where(
                ConversationMessage.conversation_pk_id == conversation.id,
                ConversationMessage.role == "user",
            )
            .order_by(ConversationMessage.created_at.desc(), ConversationMessage.id.desc())
            .limit(1)
        )
        user_msg = msg_result.scalars().first()
        user_input = user_msg.content if user_msg else ""

    if not user_input:
        raise BadRequestException("没有可回复的消息内容")

    current_turn_execution_context = _current_message_execution_context(
        user_msg,
        request.execution_context,
    )
    merged_execution_context = dict(current_turn_execution_context)
    if request.message_id:
        merged_execution_context.setdefault("source_message_id", request.message_id)

    # 从会话关联实体注入上下文（如 data_access 会话的 datasource_id）。
    # 项目级入口（execution_context 显式 entity_type=null）不会被单一数据源收窄。
    merged_execution_context = _inject_related_entity_context(
        conversation,
        merged_execution_context,
    )
    request_for_entry = request.model_copy(update={"execution_context": merged_execution_context})
    try:
        entry_event = EntryEventBuilder.from_stream_request(
            conversation=conversation,
            user=current_user,
            request=request_for_entry,
            message_content=user_input,
        )
    except EntryProjectScopeMismatchError as exc:
        raise BadRequestException("消息中的项目范围与当前会话不一致") from exc
    if request.message_id:
        entry_event.runtime_options["source_message_id"] = request.message_id
    source_message_id = _contract_source_message_id(entry_event)
    active_runs = await _active_primary_harness_runs(
        db,
        conversation_id=conversation.conversation_id,
    )
    active_source_message_id = await _active_harness_background_task_source(
        conversation.conversation_id,
    )
    if active_runs or active_source_message_id:
        raise BadRequestException("当前会话已有 AI 任务正在执行，请等待上一轮完成后再继续")
    # 会话级 checkpoint 续接（2026-10-01 修：上下文"每发一条消息就从 0 开始"）。
    #
    # 走到这里已经证明**没有别的轮次在跑**（上面的 active_runs 守卫），所以新一轮必须
    # 接「会话级 thread」，让模型上下文接着上一轮继续累积（对齐 DSH 的会话语义）。
    # 此前这里不指定 thread，assembler 只能看 conversation.last_execution_status —— 而
    # 本轮入队时它**已经被本接口置为 running**（见下面的 _sync_conversation_execution_state），
    # 于是每一轮都被判成"上一轮还在跑"，各起一个 `{conversation_id}:{entry_id}` 新线程，
    # 用户体感就是"每发一条消息上下文从 0 开始"（conv_0d39bfa540e8 实测：382K → 31K）。
    entry_event.runtime_options.setdefault(
        "checkpoint_thread_id", conversation.conversation_id
    )
    await _ensure_agent_run_for_entry(
        db,
        conversation=conversation,
        entry=entry_event,
        source_message_id=source_message_id,
    )
    _sync_conversation_execution_state(
        conversation,
        execution_status="running",
        summary=conversation.current_summary,
    )
    conversation.updated_at = datetime.now()
    await db.commit()
    await _ensure_harness_background_task(
        conversation_id=conversation.conversation_id,
        source_message_id=source_message_id,
        entry=entry_event,
    )
    return _wrap_sse_stream(
        _stream_with_disconnect_cleanup(
            _follow_persisted_runtime_events(
                conversation_id=conversation.conversation_id,
                source_message_id=source_message_id,
                after_sequence=0,
            ),
            conversation_id=conversation.conversation_id,
            source_message_id=source_message_id,
        )
    )

@router.get("/{conversation_id}/usage-stats")
async def get_conversation_usage_stats(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询会话级 Token 用量与上下文占用（AI 对话框底部统计条数据源）。

    只做投影，不写库；口径集中在 `services.ai_runtime.conversation_usage`，
    与执行链弹框同源（`ai_model_usage_ledger` + 模型请求里的上下文预算报告）。
    """
    from services.ai_runtime.conversation_usage import build_conversation_usage

    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    data = await build_conversation_usage(db, conversation_id=conversation.conversation_id)
    data["model_switch"] = await _conversation_model_switch(
        db,
        conversation,
        current_window_tokens=(data.get("context") or {}).get("context_window_tokens"),
    )
    return BaseResponse.ok(message="AI 会话用量统计已返回", data=data)


def _context_window_k(config: Any) -> Optional[int]:
    """档案里声明的上下文窗口（K）。用户看的是这个数（模型卡片/芯片也是它）。"""

    payload = getattr(config, "config", None)
    payload = payload if isinstance(payload, dict) else {}
    try:
        value = int(payload.get("context_window_k") or 0)
    except (TypeError, ValueError):
        return None
    return value or None


async def _conversation_model_switch(
    db: AsyncSession,
    conversation: ConversationSession,
    *,
    current_window_tokens: Any = None,
) -> Optional[Dict[str, Any]]:
    """「本轮实际用哪个模型」与「下一轮会用哪个模型」的对照。

    为什么要这个对照（用户 2026-10-13）：运行中的 agent 在 **run 启动时**就固定了模型，
    会话绑定 / 用户默认之后再改都不会替换正在跑的这一轮。底部模型芯片显示的是**下一轮**
    解析结果，底部统计条的上下文窗口是**本轮实际调用**的档案，两者不同时（用户看到配置
    1000K、实际跑 128K）会被读成"配置有问题"。
    """

    from app.models import LLMConfig
    from app.models.ai_observability import AIModelUsageLedger

    latest_row = (
        await db.execute(
            select(
                AIModelUsageLedger.model_config_id,
                AIModelUsageLedger.model_name,
            )
            .where(AIModelUsageLedger.conversation_id == conversation.conversation_id)
            .order_by(AIModelUsageLedger.id.desc())
            .limit(1)
        )
    ).first()
    current_config_id = (
        int(latest_row.model_config_id)
        if latest_row is not None and latest_row.model_config_id is not None
        else None
    )
    current_model_name = (
        str(latest_row.model_name or "").strip() if latest_row is not None else ""
    )
    if current_config_id is None and not current_model_name:
        return None

    current_config = (
        await db.get(LLMConfig, current_config_id) if current_config_id is not None else None
    )
    # 下一轮：与发送链路同一解析链（会话绑定 → 用户默认 → 平台默认场景档案）。
    next_config_id = await _resolve_effective_model_config_id(db, conversation)
    next_config = await db.get(LLMConfig, int(next_config_id)) if next_config_id else None
    if next_config is None:
        next_config = (
            await db.execute(
                select(LLMConfig)
                .where(
                    LLMConfig.scene == _CONVERSATION_MODEL_SCENE,
                    LLMConfig.is_active == True,  # noqa: E712
                )
                .order_by(LLMConfig.priority.asc(), LLMConfig.id.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
    if next_config is None and current_config is None:
        return None

    def _side(config: Any, *, config_id: Any, model_name: str, window_tokens: Any) -> Dict[str, Any]:
        name = str(
            getattr(config, "model_name", "") or model_name or ""
        ).strip()
        k = _context_window_k(config)
        if k is None and window_tokens:
            try:
                k = max(1, round(int(window_tokens) / 1000))
            except (TypeError, ValueError):
                k = None
        return {
            "config_id": int(config_id) if config_id is not None else None,
            "model_name": name,
            "context_window_k": k,
            "context_window_tokens": int(window_tokens) if window_tokens else (k * 1000 if k else None),
        }

    current = _side(
        current_config,
        config_id=current_config_id if current_config_id is not None else getattr(current_config, "id", None),
        model_name=current_model_name,
        window_tokens=current_window_tokens,
    )
    nxt = _side(
        next_config,
        config_id=getattr(next_config, "id", None),
        model_name="",
        window_tokens=None,
    )
    if not current["model_name"] or not nxt["model_name"]:
        return None
    differs = (
        current["config_id"] != nxt["config_id"]
        if current["config_id"] is not None and nxt["config_id"] is not None
        else current["model_name"] != nxt["model_name"]
    )
    return {"differs": bool(differs), "current": current, "next": nxt}


@router.get("/{conversation_id}/context-summary")
async def get_context_summary(
    conversation_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询当前会话的结构化上下文摘要。"""
    conversation = await _get_conversation_or_404(db, conversation_id, current_user)
    attachments_result = await db.execute(
        select(ConversationAttachment).where(ConversationAttachment.conversation_pk_id == conversation.id)
    )
    context_items_result = await db.execute(
        select(ConversationContextItem).where(
            ConversationContextItem.conversation_pk_id == conversation.id,
            ConversationContextItem.is_active == True,  # noqa: E712
        )
    )
    pinned_items = [
        {
            "context_item_id": item.context_item_id,
            "item_type": item.item_type,
            "domain": item.domain,
        }
        for item in context_items_result.scalars().all()
        if item.is_pinned
    ]
    summary = ConversationContextSummaryResponse(
        conversation_id=conversation.conversation_id,
        active_skill=conversation.module,
        active_rule_domains=_rule_domains_for_stage(conversation.stage),
        memory_summary_count=0,
        attachment_count=len(attachments_result.scalars().all()),
        pinned_context_items=pinned_items,
        current_summary=conversation.current_summary,
    )
    return BaseResponse.ok(message="对话上下文摘要已查询", data=summary.model_dump())


# ============ 跨模块状态共享 API ============

from app.models.ai_runtime import ModuleExecutionRecord


class ModuleExecutionRecordResponse(BaseSchema):
    """跨模块 AI 执行记录响应。"""

    id: int
    record_id: str
    project_id: int
    module: str
    execution_status: str
    runtime_type: Optional[str] = None
    datasource_id: Optional[int] = None
    session_id: Optional[str] = None
    task_id: Optional[str] = None
    conversation_id: Optional[str] = None
    summary: Optional[str] = None
    task_ref: Dict[str, Any] = Field(default_factory=dict)
    artifact_ref: Dict[str, Any] = Field(default_factory=dict)
    jump_target: Dict[str, Any] = Field(default_factory=dict)
    suggested_actions: List[Dict[str, Any]] = Field(default_factory=list)
    should_execute_now: bool = False
    created_at: datetime
    updated_at: Optional[datetime] = None


@router.get("/module-results", tags=["AI Runtime"])
async def list_module_execution_results(
    project_id: int = Query(..., description="项目 ID"),
    module: Optional[str] = Query(None, description="目标模块: data_access / ontology_modeling / mapping_rule_design / knowledge_extraction / data_sync"),
    status: Optional[str] = Query(None, description="执行状态过滤"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询指定项目下各模块的 AI 执行结果列表。

    各模块前端 store 可调用此接口获取 AI 执行状态，实现跨模块状态同步。
    """
    await verify_project_access(project_id, current_user, db)

    stmt = select(ModuleExecutionRecord).where(
        ModuleExecutionRecord.project_id == project_id
    )
    if module:
        stmt = stmt.where(ModuleExecutionRecord.module == module)
    if status:
        stmt = stmt.where(ModuleExecutionRecord.execution_status == status)
    stmt = stmt.order_by(ModuleExecutionRecord.created_at.desc())

    result = await db.execute(stmt)
    records = result.scalars().all()

    items = [
        ModuleExecutionRecordResponse(
            id=r.id,
            record_id=r.record_id,
            project_id=r.project_id,
            module=r.module,
            execution_status=r.execution_status,
            runtime_type=r.runtime_type,
            datasource_id=r.datasource_id,
            session_id=r.session_id,
            task_id=r.task_id,
            conversation_id=r.conversation_id,
            summary=r.summary,
            task_ref=r.task_ref or {},
            artifact_ref=r.artifact_ref or {},
            jump_target=r.jump_target or {},
            suggested_actions=r.suggested_actions or [],
            should_execute_now=r.should_execute_now,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )
        for r in records
    ]
    return BaseResponse.ok(
        message=f"查询到 {len(items)} 条模块执行记录",
        data={"items": [item.model_dump() for item in items], "total": len(items)},
    )


@router.get("/module-results/latest", tags=["AI Runtime"])
async def get_latest_module_execution_result(
    project_id: int = Query(..., description="项目 ID"),
    module: str = Query(..., description="目标模块"),
    datasource_id: Optional[int] = Query(None, description="数据源 ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取项目/模块最近一次 AI 执行结果。

    各模块前端 store 可用此接口获取最新的 AI 执行状态摘要。
    """
    await verify_project_access(project_id, current_user, db)

    stmt = (
        select(ModuleExecutionRecord)
        .where(
            ModuleExecutionRecord.project_id == project_id,
            ModuleExecutionRecord.module == module,
        )
    )
    if datasource_id:
        stmt = stmt.where(ModuleExecutionRecord.datasource_id == datasource_id)
    stmt = stmt.order_by(ModuleExecutionRecord.created_at.desc()).limit(1)

    result = await db.execute(stmt)
    record = result.scalar_one_or_none()

    if not record:
        return BaseResponse.ok(
            message=f"模块 {module} 暂无 AI 执行记录",
            data=None,
        )

    item = ModuleExecutionRecordResponse(
        id=record.id,
        record_id=record.record_id,
        project_id=record.project_id,
        module=record.module,
        execution_status=record.execution_status,
        runtime_type=record.runtime_type,
        datasource_id=record.datasource_id,
        session_id=record.session_id,
        task_id=record.task_id,
        conversation_id=record.conversation_id,
        summary=record.summary,
        task_ref=record.task_ref or {},
        artifact_ref=record.artifact_ref or {},
        jump_target=record.jump_target or {},
        suggested_actions=record.suggested_actions or [],
        should_execute_now=record.should_execute_now,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )
    return BaseResponse.ok(
        message=f"已获取模块 {module} 最新 AI 执行结果",
        data=item.model_dump(),
    )


# ═══════════════════════════════════════════════════════════════
# Phase 1: HarnessAgent 统一管道


def _contract_source_message_id(entry: EntryEvent) -> str:
    options = entry.runtime_options or {}
    structured = entry.structured_input or {}
    return str(
        options.get("source_message_id")
        or structured.get("source_message_id")
        or structured.get("message_id")
        or entry.entry_id
    )


def _build_model_request_timeline_sink(
    *,
    conversation_id: str,
    project_id: Optional[int],
    module: str,
    source_message_id: str,
    parent_message_id: str,
    root_trace_id: str = "",
    agent_run_id: str = "",
):
    """Build a short-transaction sink for user-safe physical model events."""

    allowed_keys = {
        "model_request_id",
        "diagnostic_id",
        "state",
        "phase",
        "attempt",
        "max_attempts",
        "retry_count",
        "max_retries",
        "next_delay_ms",
        "waited_ms",
        "silence_ms",
        "chunk_count",
        "retryable",
    }
    _CONTEXT_COMPACTION_EVENT_KEYS = (
        "pruned_tool_result_count",
        "artifact_count",
        "offloaded_user_message_count",
        "saved_estimated_tokens",
        # 摘要式压缩（DeepAgents SummarizationMiddleware）的明细：压缩了多少条历史、
        # 约多少 token、摘要落在哪个文件、触发原因（阈值/上下文超长）。
        "summarized_message_count",
        "summarized_token_count",
        "summary_path",
        "trigger",
    )

    async def persist_model_request_event(payload: Dict[str, Any]) -> None:
        event_type = str(payload.get("event_type") or "model_request_status").strip()
        if event_type == "context_compaction":
            # 上下文压缩是持久事件，不走 model_request 的 upsert/remove 生命周期：
            # 保留 event_type 与压缩明细，作为独立折叠卡片留在回复旁，供用户确认
            # 「系统已压缩上下文并开启新一轮」。
            safe_event = {
                "event_type": "context_compaction",
                "visibility": "user_safe",
                "source_message_id": source_message_id,
                "parent_message_id": parent_message_id or source_message_id,
            }
            for key in _CONTEXT_COMPACTION_EVENT_KEYS:
                if payload.get(key) is not None:
                    safe_event[key] = payload[key]
        else:
            safe_event = {
                key: payload.get(key)
                for key in allowed_keys
                if payload.get(key) is not None
            }
            reason = payload.get("reason") if isinstance(payload.get("reason"), dict) else {}
            if reason:
                safe_event["reason"] = {
                    "code": str(reason.get("code") or "unknown_model_error"),
                    "summary": str(reason.get("summary") or "模型请求未能完成"),
                }
            # 压缩摘要随 model_request_status 一并落库，前端「生成中」指示器据此
            # 展示用户可见的压缩提示（与 DSH compaction 标记对齐）。
            context_compaction = payload.get("context_compaction")
            if isinstance(context_compaction, dict) and context_compaction:
                safe_event["context_compaction"] = {
                    key: context_compaction[key]
                    for key in _CONTEXT_COMPACTION_EVENT_KEYS
                    if context_compaction.get(key) is not None
                }
            safe_event.update(
                {
                    "event_type": "model_request_status",
                    "visibility": "user_safe",
                    "source_message_id": source_message_id,
                    "parent_message_id": parent_message_id or source_message_id,
                }
            )
        if root_trace_id:
            safe_event["root_trace_id"] = root_trace_id
        if agent_run_id:
            safe_event["agent_run_id"] = agent_run_id
        async with AsyncSessionLocal() as timeline_db:
            await persist_runtime_events(
                timeline_db,
                conversation_id=conversation_id,
                project_id=project_id,
                module=module,
                message_id=source_message_id,
                events=[safe_event],
            )
            await timeline_db.commit()

    return persist_model_request_event


async def _ensure_agent_run_for_entry(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    entry: EntryEvent,
    source_message_id: str,
) -> str:
    """Create the root Trace and primary Agent Run before dispatch."""
    execution_backend = str(settings.AI_RUNTIME_EXECUTION_BACKEND or "local").lower()
    runtime_policy = await get_runtime_policy(db)
    trace, run = await ensure_primary_trace_run(
        db,
        conversation_id=conversation.conversation_id,
        source_message_id=source_message_id,
        project_id=entry.project_id or conversation.project_id,
        turn_id=entry.entry_id,
        execution_id=str((entry.runtime_options or {}).get("execution_id") or entry.entry_id),
        module=entry.module or conversation.module or "general_ai",
        queue_name=settings.CELERY_TASK_DEFAULT_QUEUE,
        execution_mode="background" if execution_backend == "celery" else "inline",
        now=utc_now(),
        queue_timeout_seconds=runtime_policy["queue_timeout_seconds"],
    )
    entry.runtime_options = dict(entry.runtime_options or {})
    entry.runtime_options["agent_run_id"] = run.agent_run_id
    entry.runtime_options["root_trace_id"] = trace.root_trace_id
    await _persist_entry_uploaded_attachments(
        db,
        conversation=conversation,
        entry=entry,
    )
    return run.agent_run_id


def _entry_uploaded_file_refs(entry: EntryEvent) -> list[Dict[str, Any]]:
    """从 entry 里取出「本轮上传的文件」引用。

    `EntryEventBuilder.from_stream_request` 把 execution_context 原样拷进 `structured_input`，
    所以数据接入入口的 `uploaded_file_datasources` 在**顶层**（`params` 里还有一份），
    兼容历史上嵌在 `execution_context` 里的写法。
    """
    structured = entry.structured_input if isinstance(entry.structured_input, dict) else {}
    nested = structured.get("execution_context")
    nested = nested if isinstance(nested, dict) else {}
    structured_params = structured.get("params")
    structured_params = structured_params if isinstance(structured_params, dict) else {}
    nested_params = nested.get("params")
    nested_params = nested_params if isinstance(nested_params, dict) else {}
    candidates: list[Any] = []
    for source in (
        structured.get("uploaded_file_datasources"),
        structured_params.get("uploaded_file_datasources"),
        nested.get("uploaded_file_datasources"),
        nested_params.get("uploaded_file_datasources"),
        structured.get("attachments"),
        structured.get("files"),
        entry.attachments,
    ):
        if isinstance(source, list):
            candidates.extend(item for item in source if isinstance(item, dict))
    refs: list[Dict[str, Any]] = []
    seen: set[str] = set()
    for item in candidates:
        file_id = str(item.get("file_id") or "").strip()
        object_key = str(item.get("object_key") or item.get("file_path") or "").strip()
        key = file_id or object_key
        if not key or key in seen:
            continue
        seen.add(key)
        refs.append({**item, "file_id": file_id, "object_key": object_key})
    return refs


async def _persist_entry_uploaded_attachments(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    entry: EntryEvent,
) -> int:
    """把本轮上传的文件登记成会话附件（幂等）。

    会话 conv_855eff367f33 的教训：附件只挂产生它的那一轮 entry，用户点「继续」后新的一轮
    没有任何附件信息，Agent 只能去工作区翻文件，而工作区里的副本恰好被中断（半份 + 缺一个），
    于是报「只找到了两个 SQL 文件」。登记成会话附件后，后续轮次的 file_context 会带上这些
    文件（含 read_path），Harness 不需要再靠猜。
    """
    refs = _entry_uploaded_file_refs(entry)
    project_id = entry.project_id or conversation.project_id
    if not refs or project_id is None:
        return 0
    file_ids = [ref["file_id"] for ref in refs if ref.get("file_id")]
    existing: set[str] = set()
    if file_ids:
        rows = await db.execute(
            select(ConversationAttachment.file_id).where(
                ConversationAttachment.conversation_pk_id == conversation.id,
                ConversationAttachment.file_id.in_(file_ids),
            )
        )
        existing = {str(value) for value in rows.scalars().all() if value}
    uploader_user_id = entry.user_id or conversation.owner_user_id
    if not uploader_user_id:
        return 0
    created = 0
    for ref in refs:
        file_id = str(ref.get("file_id") or "")
        if file_id and file_id in existing:
            continue
        db.add(
            ConversationAttachment(
                attachment_id=f"att_{uuid.uuid4().hex[:12]}",
                conversation_pk_id=conversation.id,
                project_id=int(project_id),
                uploader_user_id=int(uploader_user_id),
                file_name=str(ref.get("file_name") or ref.get("original_filename") or "上传文件")[:255],
                file_type=str(ref.get("file_type") or "file")[:255],
                object_key=str(ref.get("object_key") or ref.get("file_path") or "")[:255],
                file_id=file_id or None,
                visibility="private",
                domain=entry.module or conversation.module,
                is_included_in_context=True,
                sensitivity_level="low",
                summary="本轮上传的数据文件；后续轮次可继续处理同一批文件",
            )
        )
        created += 1
    if created:
        await db.flush()
        logger.info(
            "会话附件已登记 conversation=%s entry=%s created=%s",
            conversation.conversation_id,
            entry.entry_id,
            created,
        )
    return created


async def _sync_subagent_run(
    db: AsyncSession,
    *,
    event: Dict[str, Any],
    agent_run_id: str,
    root_trace_id: str,
    conversation_id: str,
    source_message_id: str,
) -> None:
    """把 task 工具的 subagent_* 生命周期事件落成子 Agent Run（右侧动态 tab 数据源）。"""
    event_type = str(event.get("event_type") or "")
    subagent_id = str(event.get("subagent_id") or "").strip()
    if not subagent_id or not event_type.startswith("subagent_"):
        return
    subagent_type = str(event.get("subagent_type") or "_general").strip()
    display_payload = (
        event.get("display") if isinstance(event.get("display"), dict) else {}
    )
    # tab 标题用适配器给的短名，不要把委派正文当标题。
    label = str(display_payload.get("subagent_label") or "").strip()
    if not label:
        fallback = str(event.get("summary") or "").strip() or "子代理"
        label = fallback if len(fallback) <= 24 else f"{fallback[:24]}…"
    agent_key = f"subagent:{subagent_id}"
    agent_role = f"subagent:{subagent_type}"

    if event_type == "subagent_started":
        # 子 Run 行必须**立刻**对其他会话可见：可观测采集器用自己的会话查「该 trace
        # 下的同角色子 Run」来给子代理的模型/工具 span 归属，如果这行还压在父回合
        # 未提交的事务里，采集器整轮都查不到，子代理自己的 span 会全部回落成主
        # Agent（右侧子 Agent tab 就没有工具卡片与推理流）。所以委派一开始就用独立
        # 会话落库并提交，与父回合事务彻底解耦。
        async with AsyncSessionLocal() as child_db:
            await create_agent_run(
                child_db,
                conversation_id=conversation_id,
                source_message_id=source_message_id,
                root_trace_id=root_trace_id,
                parent_agent_run_id=agent_run_id,
                agent_key=agent_key,
                agent_role=agent_role,
                display_name=label,
                execution_mode="inline",
                now=utc_now(),
            )
            # inline 子代理不走队列，创建后立即置 running。
            started_values: Dict[str, Any] = {
                "status": "running",
                "stage": "tool_running",
                "claimed_at": utc_now(),
                "last_activity_at": utc_now(),
            }
            # 主 Agent 派发过去的内容：子 Agent tab 要能看到它收到了什么。
            delegation = str(display_payload.get("subagent_delegation") or "").strip()
            if delegation:
                started_values["runtime_metrics"] = {"subagent_delegation": delegation}
            await child_db.execute(
                update(AIAgentRun)
                .where(
                    AIAgentRun.agent_key == agent_key,
                    AIAgentRun.root_trace_id == root_trace_id,
                )
                .values(**started_values)
            )
            await child_db.commit()
        return

    result = await db.execute(
        select(AIAgentRun).where(
            AIAgentRun.agent_key == agent_key,
            AIAgentRun.root_trace_id == root_trace_id,
        )
    )
    child = result.scalars().first()
    if child is not None and child.status not in TERMINAL_STATUSES:
        # 子代理的最终结论随 subagent_completed 一起到达；落到子 Run 的
        # runtime_metrics，供执行链把子 Agent tab 的对话流填出来（否则 tab 是空的）。
        final_text = str(
            event.get("content")
            or event.get("subagent_transcript")
            # 落库路径会剥掉顶层自定义键，display 才是透传的。
            or (event.get("display") or {}).get("subagent_transcript")
            or ""
        ).strip()
        if final_text:
            metrics = dict(child.runtime_metrics or {})
            metrics["subagent_final_text"] = final_text
            child.runtime_metrics = metrics
        status = "succeeded" if event_type == "subagent_completed" else "failed"
        await finish_agent_run(
            db,
            agent_run_id=child.agent_run_id,
            status=status,
            now=utc_now(),
        )
    await db.flush()


def _entry_agent_run_id(entry: EntryEvent) -> str:
    return str((entry.runtime_options or {}).get("agent_run_id") or "").strip()


async def _keep_agent_run_alive(
    *,
    stop_event: asyncio.Event,
    agent_run_id: str,
    worker_id: str,
    attempt: int,
    lease_seconds: Optional[int] = None,
) -> None:
    """Renew ownership while the model is silent or a tool is executing."""
    effective_lease_seconds = int(
        lease_seconds or settings.AI_RUNTIME_RUN_LEASE_SECONDS
    )
    interval = min(15, max(1, effective_lease_seconds // 3))
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
            return
        except asyncio.TimeoutError:
            pass
        async with AsyncSessionLocal() as heartbeat_db:
            renewed = await heartbeat_agent_run_tree(
                heartbeat_db,
                agent_run_id=agent_run_id,
                worker_id=worker_id,
                attempt=attempt,
                lease_seconds=effective_lease_seconds,
            )
            if renewed:
                await heartbeat_db.commit()
            else:
                await heartbeat_db.rollback()
                return


def _normalize_contract_runtime_event(
    event: Dict[str, Any],
    *,
    entry: Optional[EntryEvent],
    source_message_id: str,
    sequence: int,
) -> Dict[str, Any]:
    payload = dict(event or {})
    for deprecated_key in (
        "report_id",
        "datasource_id",
        "refresh_quality_report",
        "refresh_data_access",
        "refresh_ontology",
        "refresh_model",
        "refresh_mapping",
        "refresh_data_mapping",
        "refresh_application",
        "refresh_artifacts",
    ):
        payload.pop(deprecated_key, None)
    payload["event_type"] = str(payload.get("event_type") or payload.get("type") or "runtime_event")
    if payload["event_type"] == "done":
        payload["status"] = "ended"
        payload["execution_status"] = "ended"
        if payload.get("message_id"):
            payload["assistant_message_id"] = str(payload.get("message_id"))
    payload["conversation_id"] = payload.get("conversation_id") or (entry.conversation_id if entry else "")
    payload["source_message_id"] = source_message_id
    entry_runtime_options = (
        entry.runtime_options
        if entry is not None and isinstance(entry.runtime_options, dict)
        else {}
    )
    for key in ("agent_run_id", "root_trace_id"):
        if entry_runtime_options.get(key) and not payload.get(key):
            payload[key] = entry_runtime_options[key]
    payload["parent_message_id"] = str(
        payload.get("parent_message_id")
        or entry_runtime_options.get("parent_message_id")
        or source_message_id
    )
    payload["module"] = payload.get("module") or (entry.module if entry else None) or "general_ai"
    payload["stage"] = payload.get("stage") or (entry.stage if entry else None)
    payload["visibility"] = "user_safe"
    payload["timestamp"] = str(
        payload.get("timestamp")
        or payload.get("event_time")
        or local_now_iso()
    )
    payload["sequence"] = sequence
    if entry and entry.project_id is not None:
        payload["project_id"] = entry.project_id
    return payload


def _contract_assistant_delta(event: Dict[str, Any]) -> str:
    if str(event.get("event_type") or "") != "assistant_message_delta":
        return ""
    for key in ("delta", "content", "text", "assistant_message"):
        value = event.get(key)
        if value is not None:
            return strip_legacy_reasoning_markers(str(value))
    return ""


async def _coalesce_assistant_delta_events(
    events: AsyncIterator[Dict[str, Any]],
    *,
    max_chars: Optional[int] = None,
) -> AsyncIterator[Dict[str, Any]]:
    """Persist readable streaming fragments instead of one row per model token."""

    configured_limit = max_chars
    if configured_limit is None:
        configured_limit = getattr(settings, "AI_RUNTIME_STREAM_DELTA_MAX_CHARS", 128)
    char_limit = max(int(configured_limit or 1), 1)
    pending_event: Optional[Dict[str, Any]] = None
    pending_parts: List[str] = []
    pending_chars = 0

    def flush_pending() -> Optional[Dict[str, Any]]:
        nonlocal pending_event, pending_parts, pending_chars
        if pending_event is None:
            return None
        emitted = dict(pending_event)
        emitted["content"] = "".join(pending_parts)
        for key in ("delta", "text", "assistant_message"):
            emitted.pop(key, None)
        pending_event = None
        pending_parts = []
        pending_chars = 0
        return emitted

    async for event in events:
        if str(event.get("event_type") or "") != "assistant_message_delta":
            pending = flush_pending()
            if pending is not None:
                yield pending
            yield event
            continue

        text_delta = _contract_assistant_delta(event)
        if not text_delta:
            pending = flush_pending()
            if pending is not None:
                yield pending
            yield event
            continue

        if pending_event is None:
            pending_event = dict(event)
        else:
            for key in ("sequence", "timestamp", "event_time"):
                if event.get(key) is not None:
                    pending_event[key] = event[key]
        pending_parts.append(text_delta)
        pending_chars += len(text_delta)
        if pending_chars >= char_limit:
            pending = flush_pending()
            if pending is not None:
                yield pending

    pending = flush_pending()
    if pending is not None:
        yield pending


def _contract_live_display_events(event: Dict[str, Any]) -> List[Dict[str, Any]]:
    """把 raw runtime 事件转换为前端可见 display 事件。"""
    event_type = str(event.get("event_type") or "")
    tool_key = str(event.get("tool_key") or event.get("tool_name") or event.get("name") or "")
    exploration_tools = {
        "ls",
        "glob",
        "grep",
        "read_file",
        "search_file",
    }
    if event_type.startswith("tool_call_") and tool_key in exploration_tools:
        return []
    return _RUNTIME_DISPLAY_PROJECTOR.project([event])


def _is_generic_terminal_summary(value: str) -> bool:
    return value.strip().lower() in {"done", "completed", "success", "finished", "执行完成", "已完成"}


def _contract_done_summary(event: Dict[str, Any], assistant_text: str = "") -> str:
    contract_summary = strip_legacy_reasoning_markers(
        str(event.get("contract_summary") or "")
    ).strip()
    if contract_summary and not _is_generic_terminal_summary(contract_summary):
        return contract_summary
    assistant_text = strip_legacy_reasoning_markers(assistant_text).strip()
    if assistant_text:
        return assistant_text
    error = event.get("error")
    if isinstance(error, dict) and str(error.get("message") or "").strip():
        return strip_legacy_reasoning_markers(str(error.get("message"))).strip()
    for key in ("summary", "message", "content", "final_summary", "assistant_message"):
        value = event.get(key)
        cleaned = strip_legacy_reasoning_markers(str(value or "")).strip()
        if cleaned and not _is_generic_terminal_summary(cleaned):
            return cleaned
    return ""


def _build_quality_review_skip_event(
    *,
    ctx: Any,
    entry: EntryEvent,
    source_message_id: str,
    sequence: int,
    reason: str,
    observed_events: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    terminal_quality_events = {
        "quality_review_evaluated",
        "quality_review_skipped",
    }
    if any(
        str(event.get("event_type") or "") in terminal_quality_events
        for event in (observed_events or [])
        if isinstance(event, dict)
    ):
        return None
    skill_pack = getattr(ctx, "skill_pack", None)
    if not quality_review_required(skill_pack if isinstance(skill_pack, dict) else None):
        return None
    payload = {
        **build_quality_review_skipped_event(reason=reason),
        "event_id": f"evt_quality_skipped_{source_message_id}_{reason}"[:100],
    }
    return _normalize_contract_runtime_event(
        payload,
        entry=entry,
        source_message_id=source_message_id,
        sequence=sequence,
    )


def _terminal_agent_run_outcome(
    done_event: Dict[str, Any],
) -> tuple[str, Optional[str], Optional[str]]:
    """Map a terminal event to the durable Agent Run outcome."""
    error = done_event.get("error") if isinstance(done_event.get("error"), dict) else {}
    if error:
        code = str(error.get("code") or "harness_contract_failed").strip()
        summary = str(
            error.get("message")
            or done_event.get("final_summary")
            or done_event.get("summary")
            or "Harness Agent 执行未完成。"
        ).strip()
        return "failed", code, summary
    return "succeeded", None, None


def _user_safe_harness_failure(exc: Exception) -> tuple[str, Dict[str, Any]]:
    """Return the user-facing message and raw error payload for stream failures."""

    technical_message = str(exc) or exc.__class__.__name__
    lowered = technical_message.lower()
    code = "harness_contract_failed"
    message = technical_message
    retryable = True

    model_timeout_code = str(getattr(exc, "model_timeout_code", "") or "")
    if model_timeout_code == "model_first_token_timeout":
        code = model_timeout_code
        message = "模型在限定时间内没有返回有效响应，本轮执行已停止。"
        retryable = True
    elif model_timeout_code == "model_idle_timeout":
        code = model_timeout_code
        message = "模型输出长时间没有进展，本轮执行已停止。"
        retryable = True

    elif (
        "langgraph-checkpoint-postgres" in lowered
        or "langgraph postgres checkpointer" in lowered
        or "langgraph postgres store" in lowered
    ):
        code = "runtime_state_backend_unavailable"
        message = "AI 工作台运行状态存储初始化失败，请联系管理员检查后端运行环境。"

    error: Dict[str, Any] = {
        "code": code,
        "message": message,
        "retryable": retryable,
    }
    if technical_message and technical_message != message:
        error["technical_message"] = technical_message
    return message, error


def _agent_state_turn_scope(
    events: List[Dict[str, Any]],
    latest_agent_run: Optional[AIAgentRun] = None,
) -> tuple[str, str]:
    """确定状态投影应采信的"最新一轮"作用域（agent_run_id, source_message_id）。

    用户继续对话后，历史轮次的 error/done、中断和计划快照仍留在时间线里，
    但不应继续污染当前轮次的胶囊/询问卡状态；投影只采信最新一轮的事件。
    """
    if latest_agent_run is not None:
        return (
            str(latest_agent_run.agent_run_id or "").strip(),
            str(latest_agent_run.source_message_id or "").strip(),
        )
    # 旧数据可能没有 ai_agent_runs 记录，退回时间线里最大 sequence 事件所属轮次。
    latest_event = events[-1] if events else None
    if isinstance(latest_event, dict):
        return (
            str(latest_event.get("agent_run_id") or "").strip(),
            _runtime_event_source_message_id(latest_event, latest_event.get("message_id")).strip(),
        )
    return "", ""


def _event_in_agent_state_scope(
    event: Dict[str, Any],
    scope: tuple[str, str],
) -> bool:
    """事件是否属于最新一轮执行；无法判定时按属于处理，避免误丢旧数据。"""
    if not isinstance(event, dict):
        return True
    scope_run_id, scope_source = scope
    event_source = _runtime_event_source_message_id(event, event.get("message_id")).strip()
    if scope_source and event_source:
        return event_source == scope_source
    if scope_run_id:
        event_run_id = str(event.get("agent_run_id") or "").strip()
        if event_run_id:
            return event_run_id == scope_run_id
    return True


def _build_agent_state_projection(
    *,
    conversation: ConversationSession,
    events: List[Dict[str, Any]],
    attachments: List[ConversationAttachment],
    latest_execution: Optional[ExecutionContextSnapshot],
    latest_agent_run: Optional[AIAgentRun] = None,
) -> Dict[str, Any]:
    resolved_status = _resolve_conversation_runtime_status(
        conversation,
        latest_execution_context=latest_execution,
        active_agent_run=latest_agent_run,
    )
    projection_events = events
    if resolved_status == "ended":
        try:
            from services.ai_runtime.timeline_store import _close_orphan_running_tools

            projection_events = _close_orphan_running_tools(events)
        except Exception:
            projection_events = events

    todos: list[Dict[str, Any]] = []
    latest_todo_order: tuple[int, int] | None = None
    files: list[Dict[str, Any]] = []
    artifacts: list[Dict[str, Any]] = []
    interrupt: Optional[Dict[str, Any]] = None
    completion_state: Optional[str] = None
    tool_calls: list[Dict[str, Any]] = []
    memory: Optional[Dict[str, Any]] = None

    for attachment in attachments:
        files.append({
            "id": attachment.attachment_id,
            "name": attachment.file_name,
            "source": "attachment",
            "status": "available",
            "file_type": attachment.file_type,
            "created_at": attachment.created_at.isoformat() if attachment.created_at else None,
            "preview_url": f"/api/v1/files/{attachment.file_id}/preview" if attachment.file_id else None,
            "download_url": f"/api/v1/files/{attachment.file_id}/download" if attachment.file_id else None,
        })

    # 用户"继续"后，历史轮次的终态/计划事件不应再污染当前状态投影。
    turn_scope = _agent_state_turn_scope(events, latest_agent_run)

    event_index = -1
    for event in projection_events:
        event_index += 1
        event_type = str(event.get("event_type") or "")
        in_turn_scope = _event_in_agent_state_scope(event, turn_scope)
        if event_type == "error":
            if in_turn_scope:
                completion_state = "failed"
        elif event_type == "done" and in_turn_scope:
            candidate_completion_state = _runtime_completion_state(event)
            # Older runtimes emitted a generic `done/ended` wrapper after an
            # error event. Keep the truthful failure unless the terminal event
            # carries an explicit outcome.
            if not (
                candidate_completion_state == "completed"
                and completion_state == "failed"
                and not str(event.get("completion_state") or "").strip()
            ):
                completion_state = candidate_completion_state
        if event_type in {"tool_call_started", "tool_call_finished", "tool_call_failed", "display_tool_step"}:
            display = event.get("display") if isinstance(event.get("display"), dict) else {}
            tool_calls.append({
                "id": str(event.get("tool_call_id") or event.get("group_id") or event.get("event_id") or ""),
                "tool_key": event.get("tool_key") or event.get("tool_name") or event.get("display_tool_key"),
                "title": display.get("title") or event.get("summary"),
                "summary": display.get("summary") or event.get("summary"),
                "status": event.get("status") or ("failed" if event_type == "tool_call_failed" else "running" if event_type == "tool_call_started" else "completed"),
                "sequence": event.get("sequence"),
                "source_message_id": event.get("source_message_id"),
                "timestamp": event.get("timestamp") or event.get("event_time"),
                "error_message": _agent_state_error_message(event.get("error")),
            })

        if event_type == "waiting_user_input":
            interrupt = {
                "event_id": event.get("event_id"),
                "source_message_id": event.get("source_message_id") or event.get("message_id"),
                "question": event.get("question") or event.get("summary") or "需要你的输入",
                "ask_status": event.get("ask_status") or "pending",
                "param_name": event.get("param_name") or "",
                "param_type": event.get("param_type") or "text",
                "options": event.get("options") if isinstance(event.get("options"), list) else [],
                "status": "waiting",
                "interrupt_id": event.get("interrupt_id") or "",
                "checkpoint_thread_id": event.get("checkpoint_thread_id") or "",
                "checkpoint_ns": event.get("checkpoint_ns") or "",
            }
            if (
                event.get("credential_required") is True
                or event.get("interaction_kind") == "credential_card"
            ):
                interrupt.update({
                    "interaction_kind": "credential_card",
                    "credential_required": True,
                    "draft_id": event.get("draft_id") or "",
                    "credential_endpoint": event.get("credential_endpoint") or "",
                    "fields": event.get("fields") if isinstance(event.get("fields"), list) else [],
                })
            ask_request_id = str(event.get("ask_request_id") or event.get("request_id") or "").strip()
            if ask_request_id:
                interrupt["ask_request_id"] = ask_request_id
            if isinstance(event.get("questions"), list) and event["questions"]:
                interrupt["questions"] = event["questions"]
            if "blocking" in event:
                interrupt["blocking"] = event.get("blocking") is not False
        elif event_type == "state_patch":
            patch = _runtime_event_patch(event)
            interrupt_patch = {
                **event,
                **patch,
            }
            if _patch_targets_interrupt(interrupt_patch, interrupt):
                if "interrupt" in patch:
                    interrupt = patch.get("interrupt")
                elif _is_terminal_ask_status(patch.get("ask_status")):
                    interrupt = None
            # 记忆注入可视化：把 state_patch 里本轮召回的记忆投影到 agent-state，
            # 前端「AI 记忆」浮框据此展示注入了什么记忆。
            if isinstance(patch.get("memory"), dict):
                memory = patch.get("memory")

        todo_found, todo_snapshot = _extract_agent_state_todo_snapshot(event)
        if todo_found and in_turn_scope:
            try:
                event_sequence = int(event.get("sequence") or 0)
            except (TypeError, ValueError):
                event_sequence = 0
            todo_order = (event_sequence, event_index)
            if latest_todo_order is None or todo_order >= latest_todo_order:
                latest_todo_order = todo_order
                # write_todos emits a complete replacement snapshot.  An
                # empty snapshot is meaningful and clears the prior plan.
                todos = todo_snapshot
        files.extend(_extract_agent_state_files(event))
        artifacts.extend(_extract_agent_state_artifacts(event))

    return {
        "conversation_id": conversation.conversation_id,
        "runtime_status": resolved_status,
        "completion_state": completion_state,
        "todos": _dedupe_agent_state_items(todos),
        "files": _dedupe_agent_state_items(files),
        "artifacts": _dedupe_agent_state_items(artifacts),
        "interrupt": interrupt,
        "tool_calls": _dedupe_agent_state_tool_calls(tool_calls)[-20:],
        "memory": memory,
        "checkpoint": {
            "runtime_id": latest_execution.runtime_id if latest_execution else None,
            "runtime_type": latest_execution.runtime_type if latest_execution else None,
            "execution_status": latest_execution.execution_status if latest_execution else resolved_status,
            "latest_sequence": max([int(event.get("sequence") or 0) for event in projection_events] or [0]),
            "has_checkpoint": bool(latest_execution),
        },
    }


async def _latest_unresolved_user_input_interrupt(
    db: AsyncSession,
    *,
    conversation_id: str,
) -> Optional[Dict[str, Any]]:
    result = await db.execute(
        select(ConversationTimelineEvent)
        .where(
            ConversationTimelineEvent.conversation_id == conversation_id,
            ConversationTimelineEvent.event_type.in_((
                "waiting_user_input",
                "state_patch",
            )),
        )
        .order_by(
            ConversationTimelineEvent.sequence.desc(),
            ConversationTimelineEvent.id.desc(),
        )
    )
    terminal_identity: Optional[Dict[str, str]] = None
    terminal_without_identity = False
    pending_replacement: Optional[tuple[Dict[str, Any], Dict[str, Any], Dict[str, str], Any]] = None

    def replacement_payload(
        payload: Dict[str, Any],
        replacement: Dict[str, Any],
        row: Any,
    ) -> Dict[str, Any]:
        replacement = dict(replacement)
        try:
            replacement["questions"] = normalize_ask_questions(
                questions=replacement.get("questions") or payload.get("questions"),
                question=replacement.get("question") or replacement.get("summary") or "需要您的输入",
                param_name=replacement.get("param_name") or payload.get("param_name") or "user_input",
                param_type=replacement.get("param_type") or payload.get("param_type") or "text",
                options=replacement.get("options") or payload.get("options") or [],
                context=replacement.get("context") or payload.get("context") or "",
            )
        except AskContractError:
            replacement["questions"] = []
        return {
            **payload,
            **replacement,
            "event_id": payload.get("event_id"),
            "source_message_id": replacement.get("source_message_id") or payload.get("source_message_id") or row.message_id,
            "ask_request_id": str(replacement.get("ask_request_id") or payload.get("ask_request_id") or "").strip(),
        }

    for row in result.scalars().all():
        payload = row.event_data if isinstance(row.event_data, dict) else {}
        if row.event_type == "state_patch":
            patch = _runtime_event_patch(payload)
            if isinstance(patch.get("interrupt"), dict):
                replacement = dict(patch["interrupt"])
                replacement_identity = _interrupt_identity({**payload, **replacement})
                if (
                    pending_replacement is None
                    and not _is_terminal_ask_status(replacement.get("ask_status"))
                    and any(replacement_identity.values())
                ):
                    # The replacement is newer than the waiting event we have
                    # not reached yet.  Validate its identity when that event
                    # is encountered instead of returning it blindly; a late
                    # replacement from an older interrupt must not win.
                    pending_replacement = (payload, replacement, replacement_identity, row)
                elif (
                    pending_replacement is None
                    and _is_terminal_ask_status(replacement.get("ask_status"))
                ):
                    terminal_identity = replacement_identity
                    terminal_without_identity = not any(terminal_identity.values())
                continue
            if pending_replacement is not None:
                continue
            if (
                (patch.get("interrupt") is None and "interrupt" in patch)
                or _is_terminal_ask_status(patch.get("ask_status"))
            ):
                terminal_identity = _interrupt_identity({**payload, **patch})
                terminal_without_identity = not any(terminal_identity.values())
                pending_replacement = None
            continue
        waiting_identity = _interrupt_identity(payload)
        if terminal_identity and any(terminal_identity.values()):
            if _identities_match(waiting_identity, terminal_identity):
                return None
        elif terminal_without_identity:
            return None
        if pending_replacement is not None:
            replacement_event, replacement, replacement_identity, replacement_row = pending_replacement
            if _identities_match(waiting_identity, replacement_identity):
                return replacement_payload(replacement_event, replacement, replacement_row)
            # This waiting event is newer but belongs to a different request;
            # keep it and ignore the stale replacement.
        questions = payload.get("questions")
        try:
            normalized_questions = normalize_ask_questions(
                questions=questions,
                question=payload.get("question") or payload.get("summary") or "需要您的输入",
                param_name=payload.get("param_name") or "user_input",
                param_type=payload.get("param_type") or "text",
                options=payload.get("options") or [],
                context=payload.get("context") or "",
            )
        except AskContractError:
            normalized_questions = []
        return {
            **payload,
            "event_id": payload.get("event_id"),
            "source_message_id": payload.get("source_message_id") or row.message_id,
            "ask_request_id": str(payload.get("ask_request_id") or "").strip(),
            "questions": normalized_questions,
        }
    if pending_replacement is not None:
        replacement_event, replacement, _identity, replacement_row = pending_replacement
        return replacement_payload(replacement_event, replacement, replacement_row)
    return None


def _runtime_event_patch(event: Any) -> Dict[str, Any]:
    """Unwrap both persisted runtime patch envelopes into one view."""
    if not isinstance(event, dict):
        return {}
    direct = event.get("patch") if isinstance(event.get("patch"), dict) else {}
    structured = event.get("structured_payload")
    nested = structured.get("patch") if isinstance(structured, dict) and isinstance(structured.get("patch"), dict) else {}
    return {**direct, **nested}


def _interrupt_identity(value: Any) -> Dict[str, str]:
    payload = value if isinstance(value, dict) else {}
    return {
        "ask_request_id": str(payload.get("ask_request_id") or payload.get("request_id") or "").strip(),
        "interrupt_id": str(payload.get("interrupt_id") or payload.get("interruptId") or "").strip(),
        "source_message_id": str(payload.get("source_message_id") or payload.get("sourceMessageId") or payload.get("message_id") or "").strip(),
    }


def _identities_match(left: Dict[str, str], right: Dict[str, str]) -> bool:
    # 按「双方都有的最强身份」匹配：interrupt_id（LangGraph 每次 interrupt 唯一）
    # > ask_request_id > source_message_id。resume/cancel 的 state_patch 常不带
    # interrupt_id、只带 ask_request_id，且 source_message_id 可能是 resume 消息而
    # 非原始消息（conv_76a944f58a34 取消询问时 source_message_id 不一致导致 interrupt
    # 没被清掉）；所以不能要求所有可比字段都相等，命中第一个双方共有的身份即可。
    for key in ("interrupt_id", "ask_request_id", "source_message_id"):
        left_value = left.get(key, "")
        right_value = right.get(key, "")
        if left_value and right_value:
            return left_value == right_value
    return False


def _patch_targets_interrupt(patch: Dict[str, Any], current: Optional[Dict[str, Any]]) -> bool:
    if "interrupt" not in patch and not _is_terminal_ask_status(patch.get("ask_status")):
        return False
    replacement = patch.get("interrupt")
    if isinstance(replacement, dict):
        # A replacement carries its identity inside the nested interrupt
        # payload.  Do not accept it unconditionally: a delayed replacement
        # from an earlier ask would otherwise overwrite the currently
        # displayed interrupt.  Keep outer fields as a legacy fallback for
        # runtimes that put the identity on the state-patch envelope.
        nested_identity = _interrupt_identity(replacement)
        envelope_identity = _interrupt_identity(patch)
        patch_identity = {
            key: nested_identity.get(key) or envelope_identity.get(key, "")
            for key in nested_identity
        }
    else:
        patch_identity = _interrupt_identity(patch)
    if not any(patch_identity.values()):
        # An unscoped replacement can initialize an empty projection, but it
        # must not replace an active interrupt whose owner cannot be proven.
        return current is None
    return current is None or _identities_match(_interrupt_identity(current), patch_identity)


def _is_terminal_ask_status(value: Any) -> bool:
    return str(value or "").strip().lower() in {
        "resolved", "answered", "submitted", "cancelled", "canceled", "interrupted", "stopped", "superseded", "timed_out", "expired",
    }


def _runtime_completion_state(event: Dict[str, Any]) -> str:
    # 会话执行终态只有 completed/failed/cancelled。业务校验未通过（blocked）不再
    # 作为会话状态：完成门禁结果由门禁事件与业务数据承载，会话状态与工具解耦。
    raw = str(event.get("completion_state") or "").strip().lower()
    if raw in {"failed", "error", "failure"}:
        return "failed"
    if raw in {"cancelled", "canceled", "interrupted", "stopped"}:
        return "cancelled"
    status = str(event.get("status") or event.get("execution_status") or "").strip().lower()
    if event.get("error") or status in {"failed", "error", "failure"}:
        return "failed"
    if status in {"cancelled", "canceled", "interrupted", "stopped"}:
        return "cancelled"
    return "completed"


def _extract_agent_state_todos(event: Dict[str, Any]) -> list[Dict[str, Any]]:
    _found, rows = _extract_agent_state_todo_snapshot(event)
    return rows


def _extract_agent_state_todo_snapshot(
    event: Dict[str, Any],
) -> tuple[bool, list[Dict[str, Any]]]:
    """Read one complete DeepAgents todo snapshot from a persisted event."""
    if not isinstance(event, dict):
        return False, []

    tool_key = str(
        event.get("tool_key")
        or event.get("tool_name")
        or event.get("display_tool_key")
        or ((event.get("trace") or {}).get("tool_key") if isinstance(event.get("trace"), dict) else "")
        or ""
    ).strip().lower()
    event_type = str(event.get("event_type") or "").strip().lower()
    state_patch = _runtime_event_patch(event)
    has_top_level_todos = isinstance(event.get("todos"), list)
    if tool_key != "write_todos" and event_type != "state_patch" and not has_top_level_todos:
        return False, []
    allow_legacy_items = tool_key == "write_todos" or any(
        key in event for key in ("items", "tasks")
    )
    roots = [
        event,
        event.get("args"),
        event.get("data"),
        event.get("result"),
        event.get("result_payload"),
        event.get("trace"),
        state_patch,
    ]

    def find_candidate(value: Any, seen: set[int]) -> tuple[bool, list[Any] | None]:
        if isinstance(value, list):
            return False, None
        if not isinstance(value, dict):
            return False, None
        marker = id(value)
        if marker in seen:
            return False, None
        seen.add(marker)
        todos = value.get("todos")
        if isinstance(todos, list):
            return True, todos
        if allow_legacy_items:
            for key in ("items", "tasks"):
                candidate = value.get(key)
                if isinstance(candidate, list):
                    return True, candidate
        # DeepAgents Command(update=...) and tool-result envelopes nest the
        # snapshot several levels deep (data.value.update.todos).
        for child in value.values():
            found, candidate = find_candidate(child, seen)
            if found:
                return True, candidate
        return False, None

    raw_snapshot: list[Any] | None = None
    found = False
    for root in roots:
        found, raw_snapshot = find_candidate(root, set())
        if found:
            break
    if not found:
        return False, []

    rows: list[Dict[str, Any]] = []
    for index, item in enumerate(raw_snapshot or []):
        if not isinstance(item, dict):
            continue
        text = str(
            item.get("text")
            or item.get("title")
            or item.get("content")
            or item.get("step")
            or item.get("name")
            or ""
        ).strip()
        if not text:
            continue
        rows.append({
            "id": str(item.get("id") or item.get("key") or f"{event.get('event_id') or 'todo'}:{index}"),
            "text": text,
            "status": str(item.get("status") or item.get("state") or "pending"),
            "source_message_id": event.get("source_message_id"),
        })
    return True, rows


def _agent_state_error_message(error: Any) -> str | None:
    if isinstance(error, dict):
        for key in ("message", "summary", "technical_message"):
            value = error.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
        return None
    if error is not None and str(error).strip():
        return str(error).strip()
    return None


def _extract_agent_state_files(event: Dict[str, Any]) -> list[Dict[str, Any]]:
    rows: list[Dict[str, Any]] = []
    for candidate in (event.get("files"), event.get("attachments")):
        if not isinstance(candidate, list):
            continue
        for index, item in enumerate(candidate):
            if not isinstance(item, dict):
                continue
            name = str(item.get("file_name") or item.get("name") or item.get("path") or "").strip()
            if not name:
                continue
            rows.append({
                "id": str(item.get("file_id") or item.get("attachment_id") or item.get("path") or f"{event.get('event_id')}:file:{index}"),
                "name": name,
                "source": "runtime_event",
                "status": str(item.get("status") or "available"),
                "source_message_id": event.get("source_message_id"),
            })
    return rows


def _extract_agent_state_artifacts(event: Dict[str, Any]) -> list[Dict[str, Any]]:
    rows: list[Dict[str, Any]] = []
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    result = event.get("result") if isinstance(event.get("result"), dict) else {}
    result_data = result.get("data") if isinstance(result.get("data"), dict) else {}
    result_payload = event.get("result_payload") if isinstance(event.get("result_payload"), dict) else {}
    result_payload_data = (
        result_payload.get("data")
        if isinstance(result_payload.get("data"), dict)
        else {}
    )
    candidates = (
        event.get("artifacts"),
        event.get("artifact_refs"),
        data.get("artifacts"),
        data.get("artifact_refs"),
        result_data.get("artifacts"),
        result_data.get("artifact_refs"),
        result_payload_data.get("artifacts"),
        result_payload_data.get("artifact_refs"),
    )
    for candidate in candidates:
        if not isinstance(candidate, list):
            continue
        for index, item in enumerate(candidate):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or item.get("file_name") or item.get("artifact_type") or "").strip()
            if not title:
                continue
            rows.append({
                "id": str(item.get("artifact_id") or item.get("id") or f"{event.get('event_id')}:artifact:{index}"),
                "artifact_id": item.get("artifact_id") or item.get("id"),
                "artifact_group_id": item.get("artifact_group_id") or item.get("bundle_id") or item.get("group_id"),
                "title": title,
                "summary": item.get("summary"),
                "file_name": item.get("file_name") or item.get("name"),
                "artifact_type": item.get("artifact_type"),
                "mime_type": item.get("mime_type") or item.get("mimeType"),
                "content_size": item.get("content_size") or item.get("size"),
                "workspace_path": item.get("workspace_path"),
                "delivery_root": item.get("delivery_root"),
                "artifact_protocol": item.get("artifact_protocol"),
                "status": str(item.get("status") or "available"),
                "preview_url": item.get("preview_url"),
                "download_url": item.get("download_url"),
                "source_message_id": event.get("source_message_id"),
            })
    return rows


def _dedupe_agent_state_items(items: list[Dict[str, Any]]) -> list[Dict[str, Any]]:
    seen: set[str] = set()
    result: list[Dict[str, Any]] = []
    for item in items:
        key = str(item.get("id") or item.get("name") or item.get("title") or item.get("text") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _dedupe_agent_state_tool_calls(items: list[Dict[str, Any]]) -> list[Dict[str, Any]]:
    """Keep the latest event for each tool call so finished states replace started states."""
    by_key: dict[str, Dict[str, Any]] = {}
    order: list[str] = []
    for item in items:
        key = str(item.get("id") or item.get("tool_key") or item.get("title") or "")
        if not key:
            continue
        if key not in by_key:
            order.append(key)
        by_key[key] = item
    return [by_key[key] for key in order]


def _assistant_history_content(done_event: Dict[str, Any], assistant_text: str = "") -> str:
    # 模型请求失败不能产出"AI 回复"（2026-09-30 用户反馈）：失败时 done 事件的
    # final_summary/content 就是 provider 报错原文，之前会被写成一条 assistant 消息 →
    # ① 报错文本以聊天气泡形式永久挂在对话里，重试成功后也不消失；
    # ② `_historical_conversation_messages` 会把它带进下一轮模型上下文，模型会以为
    #    那是自己上一轮的回答。失败态由 model_request 卡片（含"重新请求"）+ 执行链承载，
    #    执行状态/摘要仍照常写会话（见调用点的 _sync_conversation_execution_state）。
    if _done_event_is_model_failure(done_event):
        return ""
    for key in ("contract_summary", "final_summary", "content", "assistant_message"):
        value = done_event.get(key)
        cleaned = strip_legacy_reasoning_markers(str(value or "")).strip()
        if cleaned and not _is_generic_terminal_summary(cleaned):
            return cleaned
    return strip_legacy_reasoning_markers(assistant_text).strip()


def _done_event_is_model_failure(done_event: Dict[str, Any]) -> bool:
    """done 事件是否代表一次**模型请求失败**（而不是平台侧中断/停止提示）。

    判据只看 `error.code` 是否属于模型失败码集合；`stream_interrupted` 由平台中断路径
    复用，但那个路径不经过 `_assistant_history_content`，所以一并按失败处理是安全的。
    """

    error = done_event.get("error")
    if not isinstance(error, dict) or not error:
        return False
    code = str(error.get("code") or "").strip().lower()
    if code not in MODEL_REQUEST_FAILURE_CODES:
        return False
    # completion_state=interrupted 的平台提示（"执行已中断/已停止等待"）保持原有可见性：
    # 那是用户操作或平台重启的说明，不是 provider 失败。
    completion_state = str(done_event.get("completion_state") or "").strip().lower()
    if completion_state in {"interrupted", "stopped", "cancelled"} and code == "stream_interrupted":
        return False
    return True


def _stream_cancel_key(conversation_id: str, source_message_id: str) -> tuple[str, str]:
    return (conversation_id, source_message_id or "")


async def _stream_terminal_state_lock(conversation_id: str, source_message_id: str) -> asyncio.Lock:
    key = _stream_cancel_key(conversation_id, source_message_id)
    async with _STREAM_TERMINAL_STATE_LOCKS_LOCK:
        lock = _STREAM_TERMINAL_STATE_LOCKS.get(key)
        if lock is None:
            lock = asyncio.Lock()
            _STREAM_TERMINAL_STATE_LOCKS[key] = lock
        return lock


async def _acquire_stream_terminal_db_lock(
    db: AsyncSession,
    conversation_id: str,
    source_message_id: str,
) -> None:
    bind = db.get_bind()
    if getattr(getattr(bind, "dialect", None), "name", "") != "postgresql":
        return
    lock_key = zlib.crc32(f"{conversation_id}:{source_message_id or ''}".encode("utf-8"))
    await db.execute(text("SELECT pg_advisory_xact_lock(:lock_key)"), {"lock_key": lock_key})


def _is_stream_cancel_requested(conversation_id: str, source_message_id: str) -> bool:
    return _stream_cancel_key(conversation_id, source_message_id) in _ACTIVE_STREAM_CANCEL_REQUESTS


async def _is_stream_cancel_requested_db(
    db: AsyncSession,
    *,
    conversation_id: str,
    source_message_id: str,
) -> bool:
    if _is_stream_cancel_requested(conversation_id, source_message_id):
        return True
    result = await db.execute(
        select(ConversationTimelineEvent.id)
        .where(
            ConversationTimelineEvent.conversation_id == conversation_id,
            ConversationTimelineEvent.message_id == source_message_id,
            ConversationTimelineEvent.event_type == "stream_stop_requested",
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def _persist_stream_inject_signal(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    source_message_id: str,
    inject_message_id: str,
    inject_content: str,
) -> None:
    """持久化运行中增量注入信号。

    与 ``stream_stop_requested`` 同构：不在 API 层直接打断写库工具，而是把
    信号写进时间线，由正在运行的 turn 在下一个 kernel 事件边界轮询到后
    优雅收尾本轮，并把注入消息作为新一轮继续执行（目标文档 §8.2 增量消息）。
    """
    result = await db.execute(
        select(func.max(ConversationTimelineEvent.sequence)).where(
            ConversationTimelineEvent.conversation_id == conversation.conversation_id,
        )
    )
    sequence = int(result.scalar() or 0) + 1
    db.add(
        ConversationTimelineEvent(
            conversation_id=conversation.conversation_id,
            message_id=source_message_id,
            sequence=sequence,
            event_type="stream_inject_requested",
            event_data={
                "inject_message_id": inject_message_id,
                "inject_content": inject_content,
            },
            visibility="user_safe",
            created_at=local_now(),
        )
    )
    await db.commit()


async def _pending_stream_inject(
    db: AsyncSession,
    *,
    conversation_id: str,
    source_message_id: str,
) -> Optional[Dict[str, Any]]:
    """返回该 run 最早一条未消费的增量注入信号（message_id + content），无则 None。"""
    result = await db.execute(
        select(ConversationTimelineEvent)
        .where(
            ConversationTimelineEvent.conversation_id == conversation_id,
            ConversationTimelineEvent.message_id == source_message_id,
            ConversationTimelineEvent.event_type == "stream_inject_requested",
        )
        .order_by(ConversationTimelineEvent.sequence.asc())
        .limit(1)
    )
    event = result.scalars().first()
    if event is None:
        return None
    return dict(event.event_data or {})


async def _persist_stream_inject_interruption(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    entry: EntryEvent,
    source_message_id: str,
    assistant_parts: List[str],
    inject_signal: Dict[str, Any],
    agent_run_id: Optional[str] = None,
    worker_id: str = "",
    attempt: int = 1,
) -> None:
    """优雅收尾被增量消息打断的 turn：落中断事件、结束 run、标记会话状态。"""
    result = await db.execute(
        select(func.max(ConversationTimelineEvent.sequence)).where(
            ConversationTimelineEvent.conversation_id == conversation.conversation_id,
        )
    )
    sequence = int(result.scalar() or 0) + 1
    partial = "".join(assistant_parts).strip()
    interrupted_event = _normalize_contract_runtime_event(
        {
            "event_type": "turn_interrupted_for_user_message",
            "status": "interrupted",
            "message_id": f"msg_assistant_{entry.entry_id}",
            "summary": "已暂停当前步骤，正在接收你的新消息并继续",
            "content": partial,
        },
        entry=entry,
        source_message_id=source_message_id,
        sequence=sequence,
    )
    await persist_runtime_events(
        db,
        conversation_id=conversation.conversation_id,
        project_id=entry.project_id,
        module=entry.module or conversation.module or "general_ai",
        message_id=source_message_id,
        events=[interrupted_event],
    )
    _sync_conversation_execution_state(
        conversation,
        execution_status="ended",
        summary=partial or "已暂停当前步骤，正在接收你的新消息",
    )
    conversation.last_message_at = datetime.now()
    if agent_run_id:
        await finish_agent_run(
            db,
            agent_run_id=agent_run_id,
            worker_id=worker_id or None,
            attempt=attempt if worker_id else None,
            status="cancelled",
            error_code="turn_injected",
            error_summary="已暂停本轮，正在接收你的新消息并继续",
        )
    await db.commit()


async def _requeue_injected_message_turn(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    entry: EntryEvent,
    source_message_id: str,
    inject_signal: Dict[str, Any],
) -> None:
    """把运行中插入的消息作为新一轮调度，接续被打断的 turn。"""
    inject_message_id = str(inject_signal.get("inject_message_id") or "").strip()
    if not inject_message_id:
        return
    message = await db.scalar(
        select(ConversationMessage).where(
            ConversationMessage.message_id == inject_message_id,
            ConversationMessage.conversation_pk_id == conversation.id,
        )
    )
    if message is None:
        logger.warning(
            "Injected message not found conversation=%s message=%s",
            conversation.conversation_id,
            inject_message_id,
        )
        return
    content = str(message.content or inject_signal.get("inject_content") or "").strip()
    new_entry = EntryEvent(
        entry_id=f"evt_inject_{uuid.uuid4().hex[:12]}",
        conversation_id=conversation.conversation_id,
        source_message_id=inject_message_id,
        project_id=entry.project_id or conversation.project_id,
        user_id=entry.user_id,
        source=entry.source if entry.source in {
            "workbench", "page_action", "system_trigger", "file_trigger", "scheduled_task"
        } else "workbench",
        module=entry.module or conversation.module or "general_ai",
        stage=entry.stage or conversation.stage,
        action=entry.action,
        user_input=content,
        structured_input=dict(entry.structured_input or {}),
        runtime_options={
            "source_message_id": inject_message_id,
            # 用户 2026-10-20（真机 conv_c2cbf8f03226）：`parent_message_id` 是**轮次锚点**
            # （display 投影与前端都按它把事件归到某一轮）。注入接续出来的是**新一轮**，
            # 锚点必须是被注入的那条消息；写成上一轮的 source 会把新轮输出挂进上一轮，
            # 表现为「用户消息渲染在助手工具卡后面、时序错乱」。来源轮次另用
            # `injected_from_source_message_id` 记录，不丢血缘。
            "parent_message_id": inject_message_id,
            "injected_from_source_message_id": source_message_id,
            # 增量注入是"在被注入那一轮里继续"，必须接**那一轮用的 thread**，不能另起
            # 新线程（否则上下文又从 0 开始）。被注入轮若显式记了 thread 就用它，否则
            # 用 assembler 的同一套兜底命名 `{conversation_id}:{entry_id}`。
            "checkpoint_thread_id": str(
                (getattr(entry, "runtime_options", None) or {}).get(
                    "checkpoint_thread_id"
                )
                or f"{conversation.conversation_id}:{getattr(entry, 'entry_id', '')}"
            ),
        },
    )
    new_entry.structured_input["injected_continuation"] = True
    await _ensure_agent_run_for_entry(
        db,
        conversation=conversation,
        entry=new_entry,
        source_message_id=inject_message_id,
    )
    _sync_conversation_execution_state(
        conversation,
        execution_status="running",
        summary=conversation.current_summary,
    )
    conversation.updated_at = datetime.now()
    await db.commit()
    await _ensure_harness_background_task(
        conversation_id=conversation.conversation_id,
        source_message_id=inject_message_id,
        entry=new_entry,
    )


async def _recover_unconsumed_injected_messages(
    *,
    conversation_id: str,
    source_message_id: str,
) -> Optional[str]:
    """收尾被中断的轮次后，把没人消费的增量消息重新调度成新一轮。

    运行中发送的消息是「增量注入」：由正在跑的 turn 在事件边界消费
    （`_pending_stream_inject`）后调用 `_requeue_injected_message_turn` 接续成新一轮。
    若那个 turn 的 Worker 已经死亡（心跳过期 / 进程被杀），注入信号永远没人消费——
    用户看到的就是「发了消息、永远没有回复」（现场 conv_855eff367f33）。
    这里在 run 收尾时兜住：取最后一条未被消费的注入消息，按同一条设计路径重新调度，
    返回被调度的 inject_message_id；没有可调度的返回 None。
    """
    normalized_conversation_id = str(conversation_id or "").strip()
    normalized_source_message_id = str(source_message_id or "").strip()
    if not normalized_conversation_id or not normalized_source_message_id:
        return None
    async with AsyncSessionLocal() as db:
        try:
            conversation = await db.scalar(
                select(ConversationSession).where(
                    ConversationSession.conversation_id == normalized_conversation_id
                )
            )
            if conversation is None:
                return None
            consumed = await db.scalar(
                select(ConversationTimelineEvent.id)
                .where(
                    ConversationTimelineEvent.conversation_id == normalized_conversation_id,
                    ConversationTimelineEvent.message_id == normalized_source_message_id,
                    ConversationTimelineEvent.event_type == "turn_interrupted_for_user_message",
                )
                .limit(1)
            )
            if consumed is not None:
                # 注入已被正常消费（turn 自己收尾并接续了新一轮），不重复调度
                return None
            if await _active_primary_harness_runs(
                db,
                conversation_id=normalized_conversation_id,
            ):
                return None
            inject_events = (
                await db.execute(
                    select(ConversationTimelineEvent)
                    .where(
                        ConversationTimelineEvent.conversation_id == normalized_conversation_id,
                        ConversationTimelineEvent.message_id == normalized_source_message_id,
                        ConversationTimelineEvent.event_type == "stream_inject_requested",
                    )
                    .order_by(
                        ConversationTimelineEvent.sequence.desc(),
                        ConversationTimelineEvent.id.desc(),
                    )
                )
            ).scalars().all()
            for event in inject_events:
                payload = dict(event.event_data or {})
                inject_message_id = str(payload.get("inject_message_id") or "").strip()
                if not inject_message_id:
                    continue
                already_scheduled = await db.scalar(
                    select(AIAgentRun.id)
                    .where(AIAgentRun.source_message_id == inject_message_id)
                    .limit(1)
                )
                if already_scheduled is not None:
                    # 这条注入已经有自己的 run（跑过或正在跑），不重复调度
                    continue
                message = await db.scalar(
                    select(ConversationMessage).where(
                        ConversationMessage.message_id == inject_message_id,
                        ConversationMessage.conversation_pk_id == conversation.id,
                    )
                )
                if message is None:
                    continue
                content = str(message.content or payload.get("inject_content") or "").strip()
                if not content:
                    continue
                recovery_entry = EntryEvent(
                    entry_id=f"evt_inject_recovery_{uuid.uuid4().hex[:12]}",
                    conversation_id=normalized_conversation_id,
                    source_message_id=inject_message_id,
                    project_id=conversation.project_id,
                    user_id=int(message.created_by or conversation.owner_user_id or 0),
                    source="system_trigger",
                    module=conversation.module or "general_ai",
                    stage=conversation.stage,
                    action="injected_continuation_recovery",
                    user_input=content,
                    runtime_options={
                        "source_message_id": inject_message_id,
                        # 同 `_requeue_injected_message_turn`：恢复出来的也是**新一轮**，锚点用被注入的消息，
                        # 否则恢复后的输出会被归到上一轮（用户 2026-10-20 真机时序错乱）。
                        "parent_message_id": inject_message_id,
                        "injected_from_source_message_id": normalized_source_message_id,
                        "injected_continuation_recovered": True,
                    },
                )
                recovery_entry.structured_input["injected_continuation"] = True
                logger.warning(
                    "Recovering unconsumed injected message conversation=%s source_message=%s inject_message=%s",
                    normalized_conversation_id,
                    normalized_source_message_id,
                    inject_message_id,
                )
                await _requeue_injected_message_turn(
                    db,
                    conversation=conversation,
                    entry=recovery_entry,
                    source_message_id=normalized_source_message_id,
                    inject_signal=payload,
                )
                return inject_message_id
            return None
        except Exception:
            await db.rollback()
            logger.exception(
                "Failed to recover unconsumed injected message conversation=%s source_message=%s",
                normalized_conversation_id,
                normalized_source_message_id,
            )
            return None


def _build_stream_cancel_events(
    *,
    conversation: ConversationSession,
    source_message_id: str,
    sequence: int,
    reason: str = "user_stopped",
    partial_content: str = "",
    quality_review_required: bool = False,
    ask_request_id: str = "",
) -> List[Dict[str, Any]]:
    event_suffix = f"{conversation.conversation_id}_{source_message_id or 'latest'}"
    summary = "用户已停止本轮 AI 执行"
    stopped_event = {
        "event_id": f"evt_stop_requested_{event_suffix}"[:100],
        "event_type": "stream_stop_requested",
        "conversation_id": conversation.conversation_id,
        "module": conversation.module or "general_ai",
        "stage": conversation.stage,
        "project_id": conversation.project_id,
        "visibility": "user_safe",
        "status": "cancelled",
        "message_id": source_message_id,
        "source_message_id": source_message_id,
        "reason": reason or "user_stopped",
        "summary": summary,
        "display": {
            "title": "已停止",
            "summary": summary,
            "block_kind": "state",
            "presentation_kind": "state",
        },
    }
    done_event = {
        "event_id": f"evt_stop_done_{event_suffix}"[:100],
        "event_type": "done",
        "conversation_id": conversation.conversation_id,
        "module": conversation.module or "general_ai",
        "stage": conversation.stage,
        "project_id": conversation.project_id,
        "visibility": "user_safe",
        "status": "ended",
        "execution_status": "ended",
        "message_id": f"msg_assistant_stop_{source_message_id or uuid.uuid4().hex[:8]}",
        "source_message_id": source_message_id,
        "reason": reason or "user_stopped",
        "summary": summary,
        "final_summary": partial_content.strip(),
    }
    events: List[Dict[str, Any]] = []
    if quality_review_required:
        quality_event = {
            **build_quality_review_skipped_event(reason="user_cancelled"),
            "event_id": f"evt_quality_skipped_{event_suffix}"[:100],
            "conversation_id": conversation.conversation_id,
            "module": conversation.module or "general_ai",
            "stage": conversation.stage,
            "project_id": conversation.project_id,
            "visibility": "user_safe",
            "message_id": source_message_id,
            "source_message_id": source_message_id,
        }
        events.append(
            _normalize_contract_runtime_event(
                quality_event,
                entry=None,
                source_message_id=source_message_id,
                sequence=sequence,
            )
        )
    next_sequence = sequence + len(events)
    if ask_request_id:
        events.append(
            _normalize_contract_runtime_event(
                {
                    "event_id": f"evt_ask_cancelled_{event_suffix}"[:100],
                    "event_type": "state_patch",
                    "status": "cancelled",
                    "summary": "用户已取消等待中的问题",
                    "patch": {
                        "interrupt": None,
                        "ask_request_id": ask_request_id,
                        "ask_status": "cancelled",
                    },
                },
                entry=None,
                source_message_id=source_message_id,
                sequence=next_sequence,
            )
        )
        next_sequence += 1
    events.extend(
        [
            _normalize_contract_runtime_event(
                stopped_event,
                entry=None,
                source_message_id=source_message_id,
                sequence=next_sequence,
            ),
            _normalize_contract_runtime_event(
                done_event,
                entry=None,
                source_message_id=source_message_id,
                sequence=next_sequence + 1,
            ),
        ]
    )
    return events


def _build_stream_interrupted_events(
    *,
    conversation: ConversationSession,
    source_message_id: str,
    sequence: int,
    reason: str = "client_disconnected",
    partial_content: str = "",
) -> List[Dict[str, Any]]:
    event_suffix = f"{conversation.conversation_id}_{source_message_id or 'latest'}"
    summary = "AI 执行流已中断，当前会话状态已保存。"
    content = partial_content.strip()
    error_event = {
        "event_id": f"evt_stream_interrupted_{event_suffix}"[:100],
        "event_type": "error",
        "conversation_id": conversation.conversation_id,
        "module": conversation.module or "general_ai",
        "stage": conversation.stage,
        "project_id": conversation.project_id,
        "visibility": "user_safe",
        "status": "failed",
        "message_id": source_message_id,
        "source_message_id": source_message_id,
        "reason": reason or "client_disconnected",
        "summary": summary,
        "error": {
            "code": "stream_interrupted",
            "message": summary,
            "retryable": True,
        },
        "display": {
            "title": "执行已中断",
            "summary": summary,
            "block_kind": "state",
            "presentation_kind": "state",
        },
    }
    done_event = {
        "event_id": f"evt_stream_interrupted_done_{event_suffix}"[:100],
        "event_type": "done",
        "conversation_id": conversation.conversation_id,
        "module": conversation.module or "general_ai",
        "stage": conversation.stage,
        "project_id": conversation.project_id,
        "visibility": "user_safe",
        "status": "ended",
        "execution_status": "ended",
        "message_id": f"msg_assistant_interrupted_{source_message_id or uuid.uuid4().hex[:8]}",
        "source_message_id": source_message_id,
        "reason": reason or "client_disconnected",
        "summary": content or summary,
        "final_summary": content or summary,
        "error": {
            "code": "stream_interrupted",
            "message": summary,
            "retryable": True,
        },
    }
    return [
        _normalize_contract_runtime_event(
            error_event,
            entry=None,
            source_message_id=source_message_id,
            sequence=sequence,
        ),
        _normalize_contract_runtime_event(
            done_event,
            entry=None,
            source_message_id=source_message_id,
            sequence=sequence + 1,
        ),
    ]


def _build_orphan_running_terminal_events(
    *,
    conversation: ConversationSession,
    source_message_id: str,
    sequence: int,
    summary: str = "服务重启后本轮执行未返回终态，已停止等待。",
    quality_review_active: bool = False,
) -> List[Dict[str, Any]]:
    event_suffix = f"{conversation.conversation_id}_{source_message_id or 'latest'}"
    events: List[Dict[str, Any]] = []
    if quality_review_active:
        quality_event = {
            **build_quality_review_skipped_event(reason="runtime_interrupted"),
            "event_id": f"evt_quality_interrupted_{event_suffix}"[:100],
        }
        events.append(
            _normalize_contract_runtime_event(
                quality_event,
                entry=None,
                source_message_id=source_message_id,
                sequence=sequence,
            )
        )
        sequence += 1
    state_event = {
        "event_id": f"evt_orphan_running_{event_suffix}"[:100],
        "event_type": "runtime_interrupted",
        "conversation_id": conversation.conversation_id,
        "module": conversation.module or "general_ai",
        "stage": conversation.stage,
        "project_id": conversation.project_id,
        "visibility": "user_safe",
        "status": "interrupted",
        "message_id": source_message_id,
        "source_message_id": source_message_id,
        "reason": "orphan_running_reconciled",
        "summary": summary,
        "display": {
            "title": "执行已停止等待",
            "summary": summary,
            "block_kind": "state",
            "presentation_kind": "state",
        },
    }
    done_event = {
        "event_id": f"evt_orphan_running_done_{event_suffix}"[:100],
        "event_type": "done",
        "conversation_id": conversation.conversation_id,
        "module": conversation.module or "general_ai",
        "stage": conversation.stage,
        "project_id": conversation.project_id,
        "visibility": "user_safe",
        "status": "ended",
        "execution_status": "ended",
        "message_id": f"msg_assistant_orphan_{source_message_id or uuid.uuid4().hex[:8]}",
        "source_message_id": source_message_id,
        "reason": "orphan_running_reconciled",
        "summary": summary,
        "final_summary": summary,
        "completion_state": "interrupted",
        "error": {
            "code": "runtime_restarted",
            "message": summary,
            "retryable": True,
        },
    }
    events.extend([
        _normalize_contract_runtime_event(
            state_event,
            entry=None,
            source_message_id=source_message_id,
            sequence=sequence,
        ),
        _normalize_contract_runtime_event(
            done_event,
            entry=None,
            source_message_id=source_message_id,
            sequence=sequence + 1,
        ),
    ])
    return events


async def _quality_review_required_for_turn(
    db: AsyncSession,
    *,
    conversation_id: str,
    source_message_id: str,
) -> bool:
    snapshot = (
        await db.execute(
            select(ExecutionContextSnapshot)
            .where(
                ExecutionContextSnapshot.conversation_id == conversation_id,
                ExecutionContextSnapshot.runtime_id == source_message_id,
            )
            .order_by(
                ExecutionContextSnapshot.created_at.desc(),
                ExecutionContextSnapshot.id.desc(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return quality_review_required(
        snapshot.skill_pack if snapshot is not None else None
    )


async def _persist_stream_cancel_state(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    source_message_id: str,
    reason: str = "user_stopped",
    partial_content: str = "",
    sequence: Optional[int] = None,
    quality_review_required_override: Optional[bool] = None,
    ask_request_id: str = "",
) -> List[Dict[str, Any]]:
    lock = await _stream_terminal_state_lock(conversation.conversation_id, source_message_id)
    async with lock:
        return await _persist_stream_cancel_state_locked(
            db,
            conversation=conversation,
            source_message_id=source_message_id,
            reason=reason,
            partial_content=partial_content,
            sequence=sequence,
            quality_review_required_override=quality_review_required_override,
            ask_request_id=ask_request_id,
        )


async def _persist_stream_cancel_state_locked(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    source_message_id: str,
    reason: str = "user_stopped",
    partial_content: str = "",
    sequence: Optional[int] = None,
    quality_review_required_override: Optional[bool] = None,
    ask_request_id: str = "",
) -> List[Dict[str, Any]]:
    await _acquire_stream_terminal_db_lock(db, conversation.conversation_id, source_message_id)
    waiting_interrupt = await _latest_unresolved_user_input_interrupt(
        db,
        conversation_id=conversation.conversation_id,
    )
    await _close_cancelled_agent_lifecycle(
        db,
        conversation_id=conversation.conversation_id,
        source_message_id=source_message_id,
    )
    event_suffix = f"{conversation.conversation_id}_{source_message_id or 'latest'}"
    stop_done_event_id = f"evt_stop_done_{event_suffix}"[:100]
    existing_stop = (
        await db.execute(
            select(ConversationTimelineEvent.id).where(
                ConversationTimelineEvent.conversation_id == conversation.conversation_id,
                ConversationTimelineEvent.event_data["event_id"].as_string() == stop_done_event_id,
            )
        )
    ).scalar_one_or_none()
    if existing_stop:
        _sync_conversation_execution_state(
            conversation,
            execution_status="ended",
            summary=partial_content.strip() or "用户已停止本轮 AI 执行",
        )
        conversation.updated_at = datetime.now()
        await db.commit()
        return []
    if sequence is None:
        result = await db.execute(
            select(func.max(ConversationTimelineEvent.sequence)).where(
                ConversationTimelineEvent.conversation_id == conversation.conversation_id,
            )
        )
        sequence = int(result.scalar() or 0) + 1
    required_quality = quality_review_required_override
    if required_quality is None:
        required_quality = await _quality_review_required_for_turn(
            db,
            conversation_id=conversation.conversation_id,
            source_message_id=source_message_id,
        )
    if required_quality:
        existing_quality_terminal = (
            await db.execute(
                select(ConversationTimelineEvent.id)
                .where(
                    ConversationTimelineEvent.conversation_id
                    == conversation.conversation_id,
                    ConversationTimelineEvent.message_id == source_message_id,
                    ConversationTimelineEvent.event_type.in_(
                        ["quality_review_evaluated", "quality_review_skipped"]
                    ),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        required_quality = existing_quality_terminal is None
    events = _build_stream_cancel_events(
        conversation=conversation,
        source_message_id=source_message_id,
        sequence=sequence,
        reason=reason,
        partial_content=partial_content,
        quality_review_required=bool(required_quality),
        ask_request_id=ask_request_id or str((waiting_interrupt or {}).get("ask_request_id") or "").strip(),
    )
    _sync_conversation_execution_state(
        conversation,
        execution_status="ended",
        summary=partial_content.strip() or "用户已停止本轮 AI 执行",
    )
    conversation.updated_at = datetime.now()
    persisted = await persist_runtime_events(
        db,
        conversation_id=conversation.conversation_id,
        project_id=conversation.project_id,
        module=conversation.module or "general_ai",
        message_id=source_message_id,
        events=events,
    )
    await db.commit()
    return persisted


async def _close_cancelled_agent_lifecycle(
    db: AsyncSession,
    *,
    conversation_id: str,
    source_message_id: str,
) -> None:
    run_result = await db.execute(
        select(AIAgentRun)
        .where(
            AIAgentRun.conversation_id == conversation_id,
            AIAgentRun.source_message_id == source_message_id,
            AIAgentRun.agent_role == "primary",
            AIAgentRun.parent_agent_run_id.is_(None),
        )
        .order_by(AIAgentRun.created_at.desc(), AIAgentRun.id.desc())
        .limit(1)
    )
    run = run_result.scalar_one_or_none()
    if run is None:
        return
    await finish_agent_run(
        db,
        agent_run_id=run.agent_run_id,
        status="cancelled",
        error_code="user_stopped",
        error_summary="用户已停止本轮 AI 执行",
    )
    if run.root_trace_id:
        await finish_trace(
            db,
            root_trace_id=run.root_trace_id,
            status="cancelled",
        )


async def _abandon_waiting_user_input(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
) -> None:
    """用户放弃当前 interrupt 问题，切换到新意图（修复 F5）。

    waiting_user_input 状态此前会拒绝任何新 stream 消息，导致「建模触发 ask
    弹卡 → 用户想换一个意图」被 409 卡死。这里把等待回复的 agent run 关闭、
    会话状态转 ended，让新消息能正常开启下一轮。
    """
    waiting = await _latest_unresolved_user_input_interrupt(
        db,
        conversation_id=conversation.conversation_id,
    )
    source_message_id = str((waiting or {}).get("source_message_id") or "").strip()
    await _close_cancelled_agent_lifecycle(
        db,
        conversation_id=conversation.conversation_id,
        source_message_id=source_message_id,
    )
    _sync_conversation_execution_state(
        conversation,
        execution_status="ended",
        summary="用户已放弃当前问题，开始新意图",
    )
    conversation.updated_at = datetime.now()
    await db.commit()


async def _persist_stream_interrupted_state(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    source_message_id: str,
    reason: str = "client_disconnected",
    partial_content: str = "",
    sequence: Optional[int] = None,
) -> List[Dict[str, Any]]:
    lock = await _stream_terminal_state_lock(conversation.conversation_id, source_message_id)
    async with lock:
        return await _persist_stream_interrupted_state_locked(
            db,
            conversation=conversation,
            source_message_id=source_message_id,
            reason=reason,
            partial_content=partial_content,
            sequence=sequence,
        )


async def _persist_stream_interrupted_state_locked(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    source_message_id: str,
    reason: str = "client_disconnected",
    partial_content: str = "",
    sequence: Optional[int] = None,
) -> List[Dict[str, Any]]:
    await _acquire_stream_terminal_db_lock(db, conversation.conversation_id, source_message_id)
    event_suffix = f"{conversation.conversation_id}_{source_message_id or 'latest'}"
    done_event_id = f"evt_stream_interrupted_done_{event_suffix}"[:100]
    existing_done = (
        await db.execute(
            select(ConversationTimelineEvent.id).where(
                ConversationTimelineEvent.conversation_id == conversation.conversation_id,
                ConversationTimelineEvent.event_data["event_id"].as_string() == done_event_id,
            )
        )
    ).scalar_one_or_none()
    summary = partial_content.strip() or "AI 执行流已中断，当前会话状态已保存。"
    if existing_done:
        _sync_conversation_execution_state(
            conversation,
            execution_status="ended",
            summary=summary,
        )
        conversation.updated_at = datetime.now()
        await db.commit()
        return []
    if sequence is None:
        result = await db.execute(
            select(func.max(ConversationTimelineEvent.sequence)).where(
                ConversationTimelineEvent.conversation_id == conversation.conversation_id,
            )
        )
        sequence = int(result.scalar() or 0) + 1
    events = _build_stream_interrupted_events(
        conversation=conversation,
        source_message_id=source_message_id,
        sequence=sequence,
        reason=reason,
        partial_content=partial_content,
    )
    _sync_conversation_execution_state(
        conversation,
        execution_status="ended",
        summary=summary,
    )
    conversation.updated_at = datetime.now()
    persisted = await persist_runtime_events(
        db,
        conversation_id=conversation.conversation_id,
        project_id=conversation.project_id,
        module=conversation.module or "general_ai",
        message_id=source_message_id,
        events=events,
    )
    await db.commit()
    return persisted


async def _persist_stream_interrupted_state_detached(
    *,
    conversation_id: str,
    source_message_id: str,
    reason: str = "client_disconnected",
    partial_content: str = "",
    sequence: Optional[int] = None,
) -> List[Dict[str, Any]]:
    async with AsyncSessionLocal() as detached_db:
        result = await detached_db.execute(
            select(ConversationSession).where(
                ConversationSession.conversation_id == conversation_id
            )
        )
        conversation = result.scalar_one_or_none()
        if not conversation:
            logger.warning(
                "[stream_chat] cannot persist interrupted state: conversation not found conversation=%s source_message=%s",
                conversation_id,
                source_message_id,
            )
            return []
        return await _persist_stream_interrupted_state(
            detached_db,
            conversation=conversation,
            source_message_id=source_message_id,
            reason=reason,
            partial_content=partial_content,
            sequence=sequence,
        )


async def _persist_contract_assistant_message(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    entry: EntryEvent,
    done_event: Dict[str, Any],
    source_message_id: str,
    assistant_text: str,
    runtime_events: List[Dict[str, Any]],
) -> None:
    content = _assistant_history_content(done_event, assistant_text)
    if not content:
        return

    _sync_conversation_execution_state(conversation, execution_status="ended", summary=content)
    conversation.last_message_at = datetime.now()

    message_id = str(done_event.get("assistant_message_id") or done_event.get("message_id") or f"msg_assistant_{entry.entry_id}")
    if message_id == source_message_id:
        message_id = f"msg_assistant_{entry.entry_id}"

    existing = (
        await db.execute(
            select(ConversationMessage).where(
                ConversationMessage.message_id == message_id,
            )
        )
    ).scalar_one_or_none()
    if existing and existing.conversation_pk_id == conversation.id:
        existing.content = content
        existing.structured_payload = {
            **(existing.structured_payload or {}),
            "source_message_id": source_message_id,
            "runtime_event_replay": {
                "conversation_id": conversation.conversation_id,
                "source_message_id": source_message_id,
                "next_sequence": int(done_event.get("sequence") or 0),
            },
            "done_payload": done_event,
        }
        return
    if existing:
        suffix = uuid.uuid4().hex[:8]
        message_id = f"{message_id}_{conversation.conversation_id}_{suffix}"[:100]

    db.add(
        ConversationMessage(
            message_id=message_id,
            conversation_pk_id=conversation.id,
            role="assistant",
            message_type="plain",
            content=content,
            structured_payload={
                "source_message_id": source_message_id,
                "runtime_event_replay": {
                    "conversation_id": conversation.conversation_id,
                    "source_message_id": source_message_id,
                    "next_sequence": int(done_event.get("sequence") or 0),
                },
                "done_payload": done_event,
            },
            created_by=None,
        )
    )


async def _persist_execution_context_contract(
    db: AsyncSession,
    *,
    ctx: Any,
    execution_status: str,
) -> None:
    """Persist the Skill contract selected by the running Harness Agent."""
    snapshot_id = getattr(ctx, "execution_snapshot_id", None)
    if not snapshot_id:
        return
    snapshot = await db.get(ExecutionContextSnapshot, snapshot_id)
    if snapshot is None:
        return
    skill_pack = getattr(ctx, "skill_pack", None)
    tool_pack = getattr(ctx, "tool_pack", None)
    if isinstance(skill_pack, dict):
        snapshot.skill_pack = HarnessContextAssembler._snapshot_skill_pack(skill_pack)
    if isinstance(tool_pack, dict):
        snapshot.tool_pack = HarnessContextAssembler._snapshot_tool_pack(tool_pack)
    snapshot.execution_status = str(execution_status or "ended")
    context_summary = dict(snapshot.context_summary or {})
    if isinstance(skill_pack, dict):
        context_summary["primary_skill_key"] = skill_pack.get("primary_skill_key")
        context_summary["active_skill_keys"] = list(
            skill_pack.get("active_skill_keys") or []
        )
        context_summary["skills"] = list(
            skill_pack.get("active_skill_keys")
            or skill_pack.get("skill_keys")
            or []
        )
    context_summary["execution_status"] = snapshot.execution_status
    snapshot.context_summary = context_summary


async def _agent_run_allows_trace_close(
    db: AsyncSession,
    *,
    agent_run_id: str,
    finish_changed: bool,
) -> bool:
    """Close a locally-held root span after success or an idempotent terminal replay."""
    if finish_changed:
        return True
    status = await db.scalar(
        select(AIAgentRun.status).where(AIAgentRun.agent_run_id == agent_run_id)
    )
    return str(status or "") in TERMINAL_STATUSES


async def _close_observability_trace_best_effort(
    observability_service: Any,
    *,
    root_trace_id: str,
    output: dict[str, Any],
    status: str,
) -> None:
    try:
        await asyncio.wait_for(
            observability_service.end_trace(
                root_trace_id,
                output=output,
                status=status,
            ),
            timeout=2.0,
        )
    except asyncio.TimeoutError:
        logger.warning(
            "AI root trace close timed out after business commit trace=%s",
            root_trace_id,
        )
    except Exception:
        logger.warning(
            "AI root trace close failed after business commit trace=%s",
            root_trace_id,
            exc_info=True,
        )


def _schedule_observability_trace_close(
    observability_service: Any,
    close_request: dict[str, Any] | None,
) -> None:
    if not close_request:
        return
    root_trace_id = str(close_request.get("root_trace_id") or "").strip()
    if not root_trace_id:
        return
    task = asyncio.create_task(
        _close_observability_trace_best_effort(
            observability_service,
            root_trace_id=root_trace_id,
            output=dict(close_request.get("output") or {}),
            status=str(close_request.get("status") or "OK"),
        ),
        name=f"ai-observability-close:{root_trace_id}",
    )
    _ACTIVE_OBSERVABILITY_CLOSE_TASKS.add(task)

    def release(completed: asyncio.Task[Any]) -> None:
        _ACTIVE_OBSERVABILITY_CLOSE_TASKS.discard(completed)
        if completed.cancelled():
            return
        try:
            completed.result()
        except Exception:
            logger.warning(
                "AI root trace close task failed trace=%s",
                root_trace_id,
                exc_info=True,
            )

    task.add_done_callback(release)


async def _stream_via_harness_contract(
    *,
    db: AsyncSession,
    conversation: ConversationSession,
    entry: EntryEvent,
    agent_run_id: Optional[str] = None,
    worker_id: str = "",
    attempt: int = 1,
    run_timeout_marker: Optional[asyncio.Event] = None,
    run_lease_seconds: Optional[int] = None,
):
    perf_start = time.perf_counter()
    source_message_id = _contract_source_message_id(entry)
    last_sequence = 0
    assistant_parts: List[str] = []
    runtime_events: List[Dict[str, Any]] = []
    terminal_emitted = False
    paused_emitted = False
    root_trace_id = str((entry.runtime_options or {}).get("root_trace_id") or "")
    observability_service = get_observability_service()
    root_observability_open = False
    ctx = None
    runtime_options = entry.runtime_options if isinstance(entry.runtime_options, dict) else {}
    parent_message_id = str(
        runtime_options.get("parent_message_id")
        or runtime_options.get("retry_of_source_message_id")
        or source_message_id
    )
    model_request_sink_token = bind_model_request_event_sink(
        _build_model_request_timeline_sink(
            conversation_id=conversation.conversation_id,
            project_id=entry.project_id or conversation.project_id,
            module=entry.module or conversation.module or "general_ai",
            source_message_id=source_message_id,
            parent_message_id=parent_message_id,
            root_trace_id=root_trace_id,
            agent_run_id=agent_run_id or "",
        )
    )

    async def _record_run_stage(stage: str) -> None:
        if not agent_run_id or not worker_id:
            return
        changed = await transition_agent_run_stage(
            db,
            agent_run_id=agent_run_id,
            worker_id=worker_id,
            attempt=attempt,
            stage=stage,
            lease_seconds=(
                run_lease_seconds
                if run_lease_seconds is not None
                else int(settings.AI_RUNTIME_RUN_LEASE_SECONDS)
            ),
        )
        if not changed:
            logger.warning(
                "Agent Run stage update rejected run=%s worker=%s attempt=%s stage=%s",
                agent_run_id,
                worker_id,
                attempt,
                stage,
            )

    async def _finish_run(
        status: str,
        *,
        error_code: Optional[str] = None,
        error_summary: Optional[str] = None,
    ) -> dict[str, Any] | None:
        if not agent_run_id:
            return None
        changed = await finish_agent_run(
            db,
            agent_run_id=agent_run_id,
            worker_id=worker_id or None,
            attempt=attempt if worker_id else None,
            status=status,
            error_code=error_code,
            error_summary=error_summary,
        )
        trace_close_allowed = await _agent_run_allows_trace_close(
            db,
            agent_run_id=agent_run_id,
            finish_changed=changed,
        )
        if trace_close_allowed and root_trace_id:
            await finish_trace(
                db,
                root_trace_id=root_trace_id,
                status=status,
            )
            if root_observability_open:
                return {
                    "root_trace_id": root_trace_id,
                    "output": {
                        "status": status,
                        "assistant_output": "".join(assistant_parts),
                        "error_code": error_code,
                        "error_summary": error_summary,
                    },
                    "status": "OK" if status == "succeeded" else "ERROR",
                }
        return None

    def _schedule_finished_trace(close_request: dict[str, Any] | None) -> None:
        nonlocal root_observability_open
        if not close_request:
            return
        root_observability_open = False
        _schedule_observability_trace_close(
            observability_service,
            close_request,
        )

    try:
        _sync_conversation_execution_state(
            conversation,
            execution_status="running",
            summary=conversation.current_summary,
        )
        conversation.updated_at = datetime.now()
        await db.commit()
        if await _is_stream_cancel_requested_db(
            db,
            conversation_id=conversation.conversation_id,
            source_message_id=source_message_id,
        ):
            raise asyncio.CancelledError()
        assemble_start = time.perf_counter()
        ctx = await HarnessContextAssembler(db).assemble(entry)
        await _record_run_stage("waiting_first_token")
        await db.commit()
        tool_count = len((getattr(ctx, "tool_pack", {}) or {}).get("tool_keys") or []) if isinstance(getattr(ctx, "tool_pack", {}), dict) else 0
        logger.info(
            "[HarnessPerf] api.context_assemble_ms conversation=%s source_message=%s module=%s tool_count=%s ms=%.1f total_ms=%.1f",
            conversation.conversation_id,
            source_message_id,
            entry.module or conversation.module or "general_ai",
            tool_count,
            (time.perf_counter() - assemble_start) * 1000,
            (time.perf_counter() - perf_start) * 1000,
        )
        if await _is_stream_cancel_requested_db(
            db,
            conversation_id=conversation.conversation_id,
            source_message_id=source_message_id,
        ):
            raise asyncio.CancelledError()
        llm_start = time.perf_counter()
        llm_model = await _build_langchain_llm_for_module(
            db,
            entry.module or conversation.module or "general_ai",
            project_id=entry.project_id or conversation.project_id or 0,
            # 生效模型解析链：会话绑定 → 用户默认 → 平台默认（下一轮生效）。
            # 这里先解析成具体档案 id 再交给工厂（工厂对不可用档案自己回退场景默认）。
            model_config_id=await _resolve_effective_model_config_id(db, conversation),
        )
        logger.info(
            "[HarnessPerf] api.llm_create_ms conversation=%s source_message=%s ms=%.1f total_ms=%.1f",
            conversation.conversation_id,
            source_message_id,
            (time.perf_counter() - llm_start) * 1000,
            (time.perf_counter() - perf_start) * 1000,
        )
        if llm_model is None:
            raise RuntimeError(
                "统一 LLM 配置不可用：模型配置可能无法读取、解密或创建客户端，"
                "请在 AI 治理中心运行诊断并检查 default 通用大模型配置。"
            )
        raw_tool_pack = getattr(ctx, "tool_pack", {}) if ctx is not None else {}
        tool_pack = raw_tool_pack if isinstance(raw_tool_pack, dict) else {}
        if root_trace_id and agent_run_id:
            raw_skill_pack = getattr(ctx, "skill_pack", {}) if ctx is not None else {}
            skill_pack = raw_skill_pack if isinstance(raw_skill_pack, dict) else {}
            raw_definitions = tool_pack.get("definitions")
            definitions = raw_definitions if isinstance(raw_definitions, dict) else {}
            trace_tool_definitions = {
                str(tool_key): {
                    "tool_key": definition.get("tool_key") or tool_key,
                    "name": definition.get("display_name") or definition.get("name") or tool_key,
                    "description": definition.get("description") or "",
                    "input_schema": definition.get("input_schema") or {},
                    "output_schema": definition.get("output_schema") or {},
                }
                for tool_key, definition in definitions.items()
                if isinstance(definition, dict)
            }
            root_span_result = await observability_service.start_trace(
                SpanRecord(
                    root_trace_id=root_trace_id,
                    agent_run_id=agent_run_id,
                    span_kind="agent",
                    name="主 Agent",
                    project_id=entry.project_id or conversation.project_id,
                    conversation_id=conversation.conversation_id,
                    turn_id=ctx.turn_id,
                    source_message_id=source_message_id,
                    execution_id=ctx.turn_id,
                    input={
                        "entry": entry.model_dump(mode="json"),
                        "skill_keys": list(
                            skill_pack.get("skill_keys")
                            or skill_pack.get("selected_skill_keys")
                            or []
                        ),
                        "tool_definitions": trace_tool_definitions,
                    },
                    attributes={
                        "module": entry.module or conversation.module or "general_ai",
                        "stage": entry.stage,
                        "tool_count": len(trace_tool_definitions),
                    },
                )
            )
            root_observability_open = root_span_result.status == "available"
            await update_trace_observability(
                db,
                root_trace_id=root_trace_id,
                agent_run_id=agent_run_id,
                observability_status=root_span_result.status,
                mlflow_trace_id=root_span_result.mlflow_trace_id,
                mlflow_span_id=root_span_result.mlflow_span_id,
                span_count_delta=1 if root_observability_open else 0,
            )
            await db.commit()
        state_start = time.perf_counter()
        checkpointer = get_checkpointer()
        if inspect.isawaitable(checkpointer):
            checkpointer = await checkpointer
        runtime_store = get_runtime_store()
        if inspect.isawaitable(runtime_store):
            runtime_store = await runtime_store
        logger.info(
            "[HarnessPerf] api.state_backend_ms conversation=%s source_message=%s checkpointer=%s store=%s ms=%.1f total_ms=%.1f",
            conversation.conversation_id,
            source_message_id,
            type(checkpointer).__name__ if checkpointer is not None else "none",
            type(runtime_store).__name__ if runtime_store is not None else "none",
            (time.perf_counter() - state_start) * 1000,
            (time.perf_counter() - perf_start) * 1000,
        )
        observability_collector = (
            DeepAgentsObservabilityCollector(
                db=db,
                db_session_factory=AsyncSessionLocal,
                observability=observability_service,
                root_trace_id=root_trace_id,
                agent_run_id=agent_run_id,
                project_id=entry.project_id or conversation.project_id,
                conversation_id=conversation.conversation_id,
                turn_id=ctx.turn_id,
                source_message_id=source_message_id,
                # 本轮实际使用的模型档案（会话绑定 → 场景默认）——记账用，
                # 让监测中心能按模型统计用量/速度。
                model_config_id=getattr(llm_model, "data_gov_model_config_id", None),
                quality_max_iterations=int(
                    (skill_pack.get("quality_policy") or {}).get("max_iterations")
                    or QUALITY_REVIEW_DEFAULT_MAX_ITERATIONS
                ),
            )
            if root_trace_id and agent_run_id
            else None
        )

        kernel = DeepAgentsKernel(
            tool_gateway=ToolGateway(
                db=db,
                conversation=conversation,
                definitions=tool_pack.get("definitions") if isinstance(tool_pack.get("definitions"), dict) else {},
                db_session_factory=AsyncSessionLocal,
                audit_session_factory=AsyncSessionLocal,
                db_tool_semaphore=DB_TOOL_SEMAPHORE,
            ),
            model=llm_model,
            event_adapter=DeepAgentsEventAdapter(
                reasoning_enabled=getattr(llm_model, "reasoning_enabled", None)
            ),
            checkpointer=checkpointer,
            store=runtime_store,
            name="data-gov-harness",
            raw_event_sink=(
                observability_collector.handle_event
                if observability_collector is not None
                else None
            ),
        )
        first_kernel_event_logged = False
        first_assistant_delta_logged = False
        # 阶段看门狗按 stage 选超时预算（`trace_lifecycle._expired_run_terminal`），
        # 所以 stage 必须跟着"当前在等模型还是在跑工具"来回切：
        # 只记一次 model_streaming 会让**首次工具调用之后**的整轮都停在 tool_running，
        # 于是模型侧的长响应被按"工具无进展"预算判死并误标成 tool_idle_timeout
        # （真机：70 条 tool_idle_timeout 里 61 条已经拿到过模型 token）。
        # 为避免每个增量都写库，用内存节流：阶段变化必写，同阶段每 >=20s 刷新一次活动时间。
        last_recorded_stage: Optional[str] = None
        last_stage_recorded_at = 0.0
        inject_signal: Optional[Dict[str, Any]] = None
        stream_event_batch_size = max(
            int(getattr(settings, "AI_RUNTIME_STREAM_EVENT_BATCH_SIZE", 4) or 1),
            1,
        )
        pending_assistant_events: list[Dict[str, Any]] = []
        stream_control_poll_interval = max(
            float(
                getattr(
                    settings,
                    "AI_RUNTIME_STREAM_CONTROL_POLL_INTERVAL_SECONDS",
                    0.1,
                )
                or 0
            ),
            0.0,
        )
        last_stream_control_poll_at = 0.0
        pending_inject_signal: Optional[Dict[str, Any]] = None

        async def _flush_assistant_event_batch() -> list[Dict[str, Any]]:
            """Persist consecutive assistant deltas in one transaction batch."""

            nonlocal last_sequence
            if not pending_assistant_events:
                return []
            batch = pending_assistant_events[:]
            pending_assistant_events.clear()
            persisted_batch = await persist_runtime_events(
                db,
                conversation_id=conversation.conversation_id,
                project_id=entry.project_id,
                module=entry.module or conversation.module or "general_ai",
                message_id=source_message_id,
                events=batch,
            )
            emitted_batch = persisted_batch or batch
            for emitted in emitted_batch:
                try:
                    last_sequence = int(emitted.get("sequence") or last_sequence)
                except (TypeError, ValueError):
                    pass
                runtime_events.append(emitted)
                delta = _contract_assistant_delta(emitted)
                if delta:
                    assistant_parts.append(delta)
            await db.commit()
            return emitted_batch

        async for event in _coalesce_assistant_delta_events(kernel.stream(ctx)):
            trace_close_request: dict[str, Any] | None = None
            if not first_kernel_event_logged:
                first_kernel_event_logged = True
                logger.info(
                    "[HarnessPerf] api.first_kernel_event_ms conversation=%s source_message=%s event_type=%s ms=%.1f",
                    conversation.conversation_id,
                    source_message_id,
                    event.get("event_type"),
                    (time.perf_counter() - perf_start) * 1000,
                )
            if not first_assistant_delta_logged and str(event.get("event_type") or "") == "assistant_message_delta":
                first_assistant_delta_logged = True
                await _record_run_stage("model_streaming")
                logger.info(
                    "[HarnessPerf] api.first_assistant_delta_ms conversation=%s source_message=%s ms=%.1f",
                    conversation.conversation_id,
                    source_message_id,
                    (time.perf_counter() - perf_start) * 1000,
                )
            now = time.monotonic()
            if _is_stream_cancel_requested(
                conversation.conversation_id,
                source_message_id,
            ):
                for emitted in await _flush_assistant_event_batch():
                    for display_event in _contract_live_display_events(emitted):
                        yield _sse_event(
                            str(display_event.get("event_type") or emitted["event_type"]),
                            display_event,
                        )
                raise asyncio.CancelledError()
            should_poll_stream_control = (
                stream_control_poll_interval <= 0
                or now - last_stream_control_poll_at >= stream_control_poll_interval
                or str(event.get("event_type") or "")
                in {"waiting_user_input", "done", "error"}
            )
            if should_poll_stream_control:
                last_stream_control_poll_at = now
                if await _is_stream_cancel_requested_db(
                    db,
                    conversation_id=conversation.conversation_id,
                    source_message_id=source_message_id,
                ):
                    for emitted in await _flush_assistant_event_batch():
                        for display_event in _contract_live_display_events(emitted):
                            yield _sse_event(
                                str(display_event.get("event_type") or emitted["event_type"]),
                                display_event,
                            )
                    raise asyncio.CancelledError()
                pending_inject_signal = await _pending_stream_inject(
                    db,
                    conversation_id=conversation.conversation_id,
                    source_message_id=source_message_id,
                )
            inject_signal = pending_inject_signal
            if inject_signal:
                for emitted in await _flush_assistant_event_batch():
                    for display_event in _contract_live_display_events(emitted):
                        yield _sse_event(
                            str(display_event.get("event_type") or emitted["event_type"]),
                            display_event,
                        )
                break
            event_type = str(event.get("event_type") or "")
            runtime_stage = _agent_run_stage_for_runtime_event(event)
            if _should_record_run_stage(
                last_recorded_stage,
                runtime_stage,
                seconds_since_last_record=time.monotonic() - last_stage_recorded_at,
            ):
                await _record_run_stage(runtime_stage)
                last_recorded_stage = runtime_stage
                last_stage_recorded_at = time.monotonic()
            requested_sequence = 0
            try:
                requested_sequence = int(event.get("sequence") or 0)
            except (TypeError, ValueError):
                requested_sequence = 0
            sequence = requested_sequence if requested_sequence > last_sequence else last_sequence + 1
            normalized = _normalize_contract_runtime_event(
                event,
                entry=entry,
                source_message_id=source_message_id,
                sequence=sequence,
            )
            if str(normalized.get("event_type") or "") == "done":
                for emitted in await _flush_assistant_event_batch():
                    for display_event in _contract_live_display_events(emitted):
                        yield _sse_event(
                            str(display_event.get("event_type") or emitted["event_type"]),
                            display_event,
                        )
            full_done_event = dict(normalized)
            if str(normalized.get("event_type") or "") == "done":
                final_content = _contract_done_summary(normalized, "".join(assistant_parts))
                if final_content:
                    full_done_event["final_summary"] = final_content
                    full_done_event["content"] = final_content
                if final_content:
                    normalized.pop("final_summary", None)
                    normalized.pop("content", None)
                    normalized["summary"] = "执行完成"
            if str(normalized.get("event_type") or "") == "assistant_message_delta":
                pending_assistant_events.append(normalized)
                if len(pending_assistant_events) >= stream_event_batch_size:
                    for emitted in await _flush_assistant_event_batch():
                        for display_event in _contract_live_display_events(emitted):
                            yield _sse_event(
                                str(display_event.get("event_type") or emitted["event_type"]),
                                display_event,
                            )
                continue
            for emitted in await _flush_assistant_event_batch():
                for display_event in _contract_live_display_events(emitted):
                    yield _sse_event(
                        str(display_event.get("event_type") or emitted["event_type"]),
                        display_event,
                    )
            last_sequence = sequence
            if str(normalized.get("event_type") or "").startswith("subagent_"):
                await _sync_subagent_run(
                    db,
                    event=normalized,
                    agent_run_id=agent_run_id,
                    root_trace_id=root_trace_id,
                    conversation_id=conversation.conversation_id,
                    source_message_id=source_message_id,
                )
            persisted = await persist_runtime_events(
                db,
                conversation_id=conversation.conversation_id,
                project_id=entry.project_id,
                module=entry.module or conversation.module or "general_ai",
                message_id=source_message_id,
                events=[normalized],
            )
            emitted = persisted[0] if persisted else normalized
            try:
                last_sequence = int(emitted.get("sequence") or last_sequence)
            except (TypeError, ValueError):
                pass
            runtime_events.append(emitted)
            delta = _contract_assistant_delta(emitted)
            if delta:
                assistant_parts.append(delta)
            if emitted["event_type"] == "waiting_user_input":
                paused_emitted = True
                _sync_conversation_execution_state(
                    conversation,
                    execution_status="waiting_user_input",
                    summary=str(
                        emitted.get("question")
                        or emitted.get("summary")
                        or conversation.current_summary
                        or "等待用户输入"
                    ),
                )
                conversation.last_message_at = datetime.now()
                if ctx is not None:
                    await _persist_execution_context_contract(
                        db,
                        ctx=ctx,
                        execution_status="waiting_user_input",
                    )
                if agent_run_id and worker_id:
                    suspended = await suspend_agent_run_for_user_input(
                        db,
                        agent_run_id=agent_run_id,
                        worker_id=worker_id,
                        attempt=attempt,
                    )
                    if not suspended:
                        logger.warning(
                            "Agent Run suspend rejected run=%s worker=%s attempt=%s",
                            agent_run_id,
                            worker_id,
                            attempt,
                        )
                    elif root_trace_id:
                        await mark_trace_waiting_for_user_input(
                            db,
                            root_trace_id=root_trace_id,
                        )
                if root_observability_open and root_trace_id:
                    trace_close_request = {
                        "root_trace_id": root_trace_id,
                        "output": {
                            "status": "waiting_user_input",
                            "assistant_output": "".join(assistant_parts),
                            "interrupt_id": emitted.get("interrupt_id"),
                        },
                        "status": "OK",
                    }
            if emitted["event_type"] == "done":
                terminal_emitted = True
                _ACTIVE_STREAM_CANCEL_REQUESTS.discard(_stream_cancel_key(conversation.conversation_id, source_message_id))
                _sync_conversation_execution_state(
                    conversation,
                    execution_status=emitted.get("status") or emitted.get("execution_status") or "ended",
                    summary=_contract_done_summary(full_done_event, "".join(assistant_parts)) or None,
                )
                conversation.last_message_at = datetime.now()
                await _persist_execution_context_contract(
                    db,
                    ctx=ctx,
                    execution_status=str(
                        emitted.get("status")
                        or emitted.get("execution_status")
                        or "ended"
                    ),
                )
                await _persist_contract_assistant_message(
                    db,
                    conversation=conversation,
                    entry=entry,
                    done_event=full_done_event,
                    source_message_id=source_message_id,
                    assistant_text="".join(assistant_parts),
                    runtime_events=runtime_events,
                )
                run_status, run_error_code, run_error_summary = _terminal_agent_run_outcome(
                    full_done_event
                )
                trace_close_request = await _finish_run(
                    run_status,
                    error_code=run_error_code,
                    error_summary=run_error_summary,
                )
            await db.commit()
            _schedule_finished_trace(trace_close_request)
            for display_event in _contract_live_display_events(emitted):
                yield _sse_event(str(display_event.get("event_type") or emitted["event_type"]), display_event)
        for emitted in await _flush_assistant_event_batch():
            for display_event in _contract_live_display_events(emitted):
                yield _sse_event(
                    str(display_event.get("event_type") or emitted["event_type"]),
                    display_event,
                )
        if inject_signal:
            await _persist_stream_inject_interruption(
                db,
                conversation=conversation,
                entry=entry,
                source_message_id=source_message_id,
                assistant_parts=assistant_parts,
                inject_signal=inject_signal,
                agent_run_id=agent_run_id,
                worker_id=worker_id,
                attempt=attempt,
            )
            await _requeue_injected_message_turn(
                db,
                conversation=conversation,
                entry=entry,
                source_message_id=source_message_id,
                inject_signal=inject_signal,
            )
            return
        if paused_emitted:
            return
        if not terminal_emitted:
            last_error_event = next(
                (
                    event for event in reversed(runtime_events)
                    if str(event.get("event_type") or "") == "error"
                ),
                None,
            )
            last_error_payload = (
                last_error_event.get("error")
                if isinstance(last_error_event, dict) and isinstance(last_error_event.get("error"), dict)
                else {}
            )
            summary = str(last_error_payload.get("message") or "").strip()
            if not summary and isinstance(last_error_event, dict):
                summary = str(last_error_event.get("summary") or "").strip()
            if not summary:
                summary = "Harness Agent 未返回终态事件，本轮已结束等待。"
            error_code = str(last_error_payload.get("code") or "missing_terminal_event")
            quality_skip = _build_quality_review_skip_event(
                ctx=ctx,
                entry=entry,
                source_message_id=source_message_id,
                sequence=last_sequence + 1,
                reason="missing_terminal_event",
                observed_events=runtime_events,
            )
            normalized_done = _normalize_contract_runtime_event(
                {
                    "event_type": "done",
                    "status": "ended",
                    "message_id": f"msg_assistant_{entry.entry_id}",
                    "final_summary": summary,
                    "content": summary,
                    "summary": summary,
                    "error": {
                        "code": error_code,
                        "message": summary,
                        "retryable": bool(last_error_payload.get("retryable", True)),
                    },
                    **_terminal_checkpoint_identity(ctx),
                },
                entry=entry,
                source_message_id=source_message_id,
                sequence=last_sequence + (2 if quality_skip is not None else 1),
            )
            _sync_conversation_execution_state(
                conversation,
                execution_status="ended",
                summary=summary,
            )
            persisted = await persist_runtime_events(
                db,
                conversation_id=conversation.conversation_id,
                project_id=entry.project_id,
                module=entry.module or conversation.module or "general_ai",
                message_id=source_message_id,
                events=[
                    *([quality_skip] if quality_skip is not None else []),
                    normalized_done,
                ],
            )
            if quality_skip is not None and len(persisted) >= 2:
                emitted_quality_skip, emitted_done = persisted[:2]
                runtime_events.append(emitted_quality_skip)
            else:
                emitted_quality_skip = quality_skip
                emitted_done = persisted[-1] if persisted else normalized_done
            runtime_events.append(emitted_done)
            await _persist_execution_context_contract(
                db,
                ctx=ctx,
                execution_status="ended",
            )
            await _persist_contract_assistant_message(
                db,
                conversation=conversation,
                entry=entry,
                done_event=emitted_done,
                source_message_id=source_message_id,
                assistant_text="".join(assistant_parts) or summary,
                runtime_events=runtime_events,
            )
            trace_close_request = await _finish_run(
                "failed",
                error_code=error_code,
                error_summary=summary,
            )
            await db.commit()
            _schedule_finished_trace(trace_close_request)
            if emitted_quality_skip is not None:
                for display_event in _contract_live_display_events(
                    emitted_quality_skip
                ):
                    yield _sse_event(
                        str(display_event.get("event_type") or "quality_review_skipped"),
                        display_event,
                    )
            for display_event in _contract_live_display_events(emitted_done):
                yield _sse_event(str(display_event.get("event_type") or "done"), display_event)
    except asyncio.CancelledError:
        if run_timeout_marker is not None and run_timeout_marker.is_set():
            return
        try:
            trace_close_request: dict[str, Any] | None = None
            if await _is_stream_cancel_requested_db(
                db,
                conversation_id=conversation.conversation_id,
                source_message_id=source_message_id,
            ):
                await _persist_stream_cancel_state(
                    db,
                    conversation=conversation,
                    source_message_id=source_message_id,
                    reason="user_stopped",
                    partial_content="".join(assistant_parts),
                    sequence=last_sequence + 1,
                    quality_review_required_override=quality_review_required(
                        ctx.skill_pack if ctx is not None else None
                    ),
                )
                if ctx is not None:
                    await _persist_execution_context_contract(
                        db,
                        ctx=ctx,
                        execution_status="cancelled",
                    )
                trace_close_request = await _finish_run(
                    "cancelled",
                    error_code="user_stopped",
                    error_summary="用户已停止本轮 AI 执行",
                )
            else:
                await _persist_stream_interrupted_state_detached(
                    conversation_id=conversation.conversation_id,
                    source_message_id=source_message_id,
                    reason="client_disconnected",
                    partial_content="".join(assistant_parts),
                    sequence=last_sequence + 1,
                )
                if ctx is not None:
                    await _persist_execution_context_contract(
                        db,
                        ctx=ctx,
                        execution_status="interrupted",
                    )
                trace_close_request = await _finish_run(
                    "failed",
                    error_code="client_disconnected",
                    error_summary="AI 执行流已中断",
                )
            await db.commit()
            _schedule_finished_trace(trace_close_request)
        except Exception as exc:
            logger.error(
                "[stream_chat] failed to persist cancelled stream state conversation=%s source_message=%s: %s",
                conversation.conversation_id,
                source_message_id,
                exc,
                exc_info=True,
            )
            await db.rollback()
        finally:
            _ACTIVE_STREAM_CANCEL_REQUESTS.discard(_stream_cancel_key(conversation.conversation_id, source_message_id))
        return
    except GeneratorExit:
        try:
            await _persist_stream_interrupted_state_detached(
                conversation_id=conversation.conversation_id,
                source_message_id=source_message_id,
                reason="client_disconnected",
                partial_content="".join(assistant_parts),
                sequence=last_sequence + 1,
            )
        except Exception as exc:
            logger.error(
                "[stream_chat] failed to persist generator-close stream state conversation=%s source_message=%s: %s",
                conversation.conversation_id,
                source_message_id,
                exc,
                exc_info=True,
            )
            await db.rollback()
        finally:
            _ACTIVE_STREAM_CANCEL_REQUESTS.discard(_stream_cancel_key(conversation.conversation_id, source_message_id))
        raise
    except Exception as exc:
        logger.error("[stream_chat] Harness contract path failed: %s", exc, exc_info=True)
        error_message, error_payload = _user_safe_harness_failure(exc)
        quality_skip = _build_quality_review_skip_event(
            ctx=ctx,
            entry=entry,
            source_message_id=source_message_id,
            sequence=last_sequence + 1,
            reason="system_error",
            observed_events=runtime_events,
        )
        error_sequence = last_sequence + (2 if quality_skip is not None else 1)
        # 失败轮次也要留下 checkpoint 身份（用户 2026-09-30）：这条路径是 API 层**合成**终态事件
        # （异常直接抛出内核，没走内核的事件循环），不补的话重试端找不到 thread，只能整轮重跑。
        failure_checkpoint = _terminal_checkpoint_identity(ctx)
        normalized_error = _normalize_contract_runtime_event(
            {
                "event_type": "error",
                "error": error_payload,
                "summary": error_message,
                **failure_checkpoint,
            },
            entry=entry,
            source_message_id=source_message_id,
            sequence=error_sequence,
        )
        normalized_done = _normalize_contract_runtime_event(
            {
                "event_type": "done",
                "status": "ended",
                "message_id": f"msg_assistant_{entry.entry_id}",
                "final_summary": error_message,
                "content": error_message,
                "summary": error_message,
                "error": error_payload,
                **failure_checkpoint,
            },
            entry=entry,
            source_message_id=source_message_id,
            sequence=error_sequence + 1,
        )
        try:
            _sync_conversation_execution_state(
                conversation,
                execution_status="ended",
                summary=error_message,
            )
            if ctx is not None:
                await _persist_execution_context_contract(
                    db,
                    ctx=ctx,
                    execution_status="failed",
                )
            failure_events = [
                *([quality_skip] if quality_skip is not None else []),
                normalized_error,
                normalized_done,
            ]
            persisted = await persist_runtime_events(
                db,
                conversation_id=conversation.conversation_id,
                project_id=entry.project_id,
                module=entry.module or conversation.module or "general_ai",
                message_id=source_message_id,
                events=failure_events,
            )
            if len(persisted) == len(failure_events):
                failure_events = list(persisted)
                if quality_skip is not None:
                    quality_skip, normalized_error, normalized_done = failure_events
                else:
                    normalized_error, normalized_done = failure_events
            await _persist_contract_assistant_message(
                db,
                conversation=conversation,
                entry=entry,
                done_event=normalized_done,
                source_message_id=source_message_id,
                assistant_text=error_message,
                runtime_events=failure_events,
            )
            trace_close_request = await _finish_run(
                "failed",
                error_code=str(error_payload.get("code") or "harness_failed"),
                error_summary=error_message,
            )
            await db.commit()
            _schedule_finished_trace(trace_close_request)
        except Exception:
            await db.rollback()
        if quality_skip is not None:
            for display_event in _contract_live_display_events(quality_skip):
                yield _sse_event(
                    str(display_event.get("event_type") or "quality_review_skipped"),
                    display_event,
                )
        for display_event in _contract_live_display_events(normalized_error):
            yield _sse_event(str(display_event.get("event_type") or "error"), display_event)
        for display_event in _contract_live_display_events(normalized_done):
            yield _sse_event(str(display_event.get("event_type") or "done"), display_event)
    finally:
        reset_model_request_event_sink(model_request_sink_token)


def _sse_event(event_type: str, payload: Dict[str, Any]) -> str:
    return f"event: {event_type}\ndata: {json.dumps(_runtime_json_safe(payload), ensure_ascii=False)}\n\n"


def _sse_heartbeat() -> str:
    return ": keep-alive\n\n"


async def _with_sse_heartbeat(generator, interval_seconds: float = 15.0) -> AsyncIterator[str]:
    """Forward SSE events while emitting comments during long model/tool silences."""
    queue: asyncio.Queue[Any] = asyncio.Queue()
    sentinel = object()

    async def produce() -> None:
        try:
            async for item in generator:
                await queue.put(item)
        except Exception as exc:  # noqa: BLE001 - propagate through the stream consumer
            await queue.put(exc)
        finally:
            await queue.put(sentinel)

    task = asyncio.create_task(produce())
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=interval_seconds)
            except asyncio.TimeoutError:
                yield _sse_heartbeat()
                continue
            if item is sentinel:
                break
            if isinstance(item, Exception):
                raise item
            yield item
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


def _wrap_sse_stream(generator):
    """将 async generator 包装为 SSE StreamingResponse。"""
    return StreamingResponse(
        _with_sse_heartbeat(generator),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def _cleanup_abandoned_stream(
    conversation_id: str,
    source_message_id: str,
) -> None:
    """SSE 客户端断连（非主动 stop）时，终止残留执行并补中断终态。

    修复 F2：用户断网/关闭页面后，后端 Celery 任务此前会继续跑完，且会话
    runtime_status 残留 running、被「已有任务执行中」锁死，直到任务自然结束
    + lease 过期。这里复用 stop_stream 的清理链路，让断连语义对齐「主动中断」。
    """
    if not conversation_id:
        return
    try:
        celery_task_id = ""
        should_cleanup = False
        async with AsyncSessionLocal() as db:
            conversation_result = await db.execute(
                select(ConversationSession).where(
                    ConversationSession.conversation_id == conversation_id
                )
            )
            conversation = conversation_result.scalar_one_or_none()
            if conversation is None:
                return
            if not _conversation_runtime_is_running(conversation.last_execution_status):
                # 已经结束/等待回复，无需清理。
                return
            active_run = await _latest_primary_agent_run(
                db,
                conversation_id=conversation_id,
                source_message_id=source_message_id,
            )
            if active_run is not None and str(active_run.status or "").lower() in {
                "queued",
                "running",
            }:
                celery_task_id = str(active_run.celery_task_id or "")
                should_cleanup = True
        if should_cleanup:
            await _terminate_harness_execution(
                conversation_id=conversation_id,
                source_message_id=source_message_id,
                celery_task_id=celery_task_id,
            )
            # 与 local 路径（_stream_via_harness_contract 的 GeneratorExit）保持一致：
            # 断连补 client_disconnected 中断终态，让会话可继续。
            await _persist_stream_interrupted_state_detached(
                conversation_id=conversation_id,
                source_message_id=source_message_id,
                reason="client_disconnected",
            )
    except Exception:
        logger.exception(
            "Failed to cleanup abandoned stream conversation=%s source_message=%s",
            conversation_id,
            source_message_id,
        )


async def _stream_with_disconnect_cleanup(
    generator,
    *,
    conversation_id: str,
    source_message_id: str,
):
    """在 SSE 流被客户端断开（GeneratorExit）时清理残留执行。"""
    try:
        async for item in generator:
            yield item
    except GeneratorExit:
        await _cleanup_abandoned_stream(conversation_id, source_message_id)
        raise


def _background_task_key(conversation_id: str, source_message_id: str) -> tuple[str, str]:
    return (conversation_id, source_message_id or "")


async def _active_primary_harness_runs(
    db: AsyncSession,
    *,
    conversation_id: str,
) -> List[AIAgentRun]:
    result = await db.execute(
        select(AIAgentRun)
        .where(
            AIAgentRun.conversation_id == conversation_id,
            AIAgentRun.agent_role == "primary",
            AIAgentRun.parent_agent_run_id.is_(None),
            AIAgentRun.status.not_in(TERMINAL_STATUSES),
        )
        .order_by(AIAgentRun.created_at.desc(), AIAgentRun.id.desc())
    )
    # A non-terminal row is not sufficient evidence that a worker is still
    # executing.  Worker leases and deadlines are the durable liveness
    # contract; expired rows must not block a new user turn.
    active_runs: List[AIAgentRun] = []
    for run in result.scalars().all():
        if _agent_run_has_live_lease(run):
            active_runs.append(run)
            continue
        # A blocked synchronous tool can delay the in-loop heartbeat. If the
        # broker still reports the physical Celery task as executing, keep the
        # conversation fenced so a second "continue" cannot start a duplicate
        # full-file scan.
        if (
            str(run.status or "").lower() == "running"
            and _celery_task_has_live_worker_state(str(run.celery_task_id or ""))
        ):
            active_runs.append(run)
    return active_runs


def _celery_task_has_live_worker_state(celery_task_id: str) -> bool:
    task_id = str(celery_task_id or "").strip()
    if not task_id:
        return False
    try:
        from services.tasks.celery_app import celery_app

        if celery_app is None:
            return False
        state = str(celery_app.AsyncResult(task_id).state or "").upper()
        return state in {"RECEIVED", "STARTED", "RETRY", "PROGRESS"}
    except Exception:
        logger.debug("Unable to inspect Celery task state task=%s", task_id, exc_info=True)
        return False


def _revoke_celery_harness_task(celery_task_id: str) -> bool:
    from services.tasks.celery_app import celery_app

    if celery_app is None or not celery_task_id:
        return False
    celery_app.control.revoke(
        celery_task_id,
        terminate=True,
        signal="SIGTERM",
    )
    return True


async def _terminate_harness_execution(
    *,
    conversation_id: str,
    source_message_id: str,
    celery_task_id: str = "",
) -> Dict[str, Any]:
    """Propagate a persisted user cancellation to the physical execution."""
    key = _background_task_key(conversation_id, source_message_id)
    local_cancel_requested = False
    async with _ACTIVE_HARNESS_BACKGROUND_TASKS_LOCK:
        task = _ACTIVE_HARNESS_BACKGROUND_TASKS.get(key)
        if task is not None and not task.done():
            local_cancel_requested = task.cancel()

    celery_revoke_requested = False
    celery_revoke_error = ""
    if celery_task_id:
        try:
            celery_revoke_requested = await asyncio.to_thread(
                _revoke_celery_harness_task,
                celery_task_id,
            )
        except Exception as exc:
            celery_revoke_error = str(exc)[:500]
            logger.exception(
                "Failed to revoke Harness Celery task conversation=%s source_message=%s task_id=%s",
                conversation_id,
                source_message_id,
                celery_task_id,
            )
    return {
        "local_task_cancel_requested": local_cancel_requested,
        "celery_task_revoke_requested": celery_revoke_requested,
        **(
            {"celery_task_revoke_error": celery_revoke_error}
            if celery_revoke_error
            else {}
        ),
    }


async def _active_harness_background_task_source(
    conversation_id: str,
    *,
    exclude_source_message_id: str = "",
) -> Optional[str]:
    async with _ACTIVE_HARNESS_BACKGROUND_TASKS_LOCK:
        for active_conversation_id, active_source_message_id in _ACTIVE_HARNESS_BACKGROUND_TASKS:
            if active_conversation_id != conversation_id:
                continue
            if active_source_message_id == (exclude_source_message_id or ""):
                continue
            task = _ACTIVE_HARNESS_BACKGROUND_TASKS.get((active_conversation_id, active_source_message_id))
            if task and not task.done():
                return active_source_message_id
    return None


def _harness_execution_semaphore() -> Optional[asyncio.Semaphore]:
    """Return the per-process Harness execution limiter, if enabled.

    并发上限优先取运行时性能调度（管理员页面动态调整，无需重启），
    未配置时回退 settings 基线；上限变化时自动重建信号量并即时生效。
    """
    global _HARNESS_EXECUTION_SEMAPHORE, _HARNESS_EXECUTION_SEMAPHORE_LIMIT

    try:
        from services.runtime_performance import sync_effective

        limit = int(
            sync_effective(
                "ai_runtime_max_concurrent_executions",
                getattr(settings, "AI_RUNTIME_MAX_CONCURRENT_EXECUTIONS", 0) or 0,
            )
            or 0
        )
    except (TypeError, ValueError):
        limit = 0
    if limit <= 0:
        return None
    if _HARNESS_EXECUTION_SEMAPHORE is None or _HARNESS_EXECUTION_SEMAPHORE_LIMIT != limit:
        _HARNESS_EXECUTION_SEMAPHORE = asyncio.Semaphore(limit)
        _HARNESS_EXECUTION_SEMAPHORE_LIMIT = limit
    return _HARNESS_EXECUTION_SEMAPHORE


async def _execute_harness_background_task(
    *,
    conversation_id: str,
    entry: EntryEvent,
    worker_id: str,
    run_timeout_marker: Optional[asyncio.Event] = None,
    runtime_policy: Optional[Dict[str, int]] = None,
) -> None:
    async with AsyncSessionLocal() as task_db:
        result = await task_db.execute(
            select(ConversationSession).where(ConversationSession.conversation_id == conversation_id)
        )
        conversation = result.scalar_one_or_none()
        if conversation is None:
            logger.warning("Harness background task skipped; conversation missing: %s", conversation_id)
            return
        runtime_policy = runtime_policy or await get_runtime_policy(task_db)
        lease_seconds = runtime_lease_seconds(runtime_policy)
        agent_run_id = _entry_agent_run_id(entry)
        attempt = 1
        if agent_run_id:
            claimed = await claim_agent_run(
                task_db,
                agent_run_id=agent_run_id,
                worker_id=worker_id,
                lease_seconds=lease_seconds,
                run_timeout_seconds=runtime_policy["run_timeout_seconds"],
            )
            if claimed is None:
                logger.warning(
                    "Harness task skipped because Agent Run cannot be claimed run=%s worker=%s",
                    agent_run_id,
                    worker_id,
                )
                await task_db.rollback()
                return
            attempt = int(claimed.attempt or 1)
            if claimed.root_trace_id:
                await mark_trace_running(
                    task_db,
                    root_trace_id=claimed.root_trace_id,
                )
            await task_db.commit()
        heartbeat_stop = asyncio.Event()
        heartbeat_task: Optional[asyncio.Task] = None
        if agent_run_id:
            heartbeat_task = asyncio.create_task(
                _keep_agent_run_alive(
                    stop_event=heartbeat_stop,
                    agent_run_id=agent_run_id,
                    worker_id=worker_id,
                    attempt=attempt,
                    lease_seconds=lease_seconds,
                )
            )
        try:
            from services.platform_model_runtime import (
                is_platform_model_mode,
                platform_domain_scope,
                resolve_project_domain_id,
            )

            domain_id = (
                await resolve_project_domain_id(
                    task_db,
                    entry.project_id or conversation.project_id,
                )
                if is_platform_model_mode()
                else None
            )
            with platform_domain_scope(domain_id):
                async for _ignored in _stream_via_harness_contract(
                    db=task_db,
                    conversation=conversation,
                    entry=entry,
                    agent_run_id=agent_run_id or None,
                    worker_id=worker_id,
                    attempt=attempt,
                    run_timeout_marker=run_timeout_marker,
                    run_lease_seconds=lease_seconds,
                ):
                    # Live clients subscribe to persisted timeline events. The direct
                    # generator output is intentionally ignored so a browser refresh
                    # cannot cancel the Harness run.
                    pass
        finally:
            heartbeat_stop.set()
            if heartbeat_task is not None:
                await heartbeat_task


async def _run_harness_background_task(
    *,
    conversation_id: str,
    source_message_id: str,
    entry: EntryEvent,
    worker_id: Optional[str] = None,
) -> None:
    """Run Harness independently from the client's SSE connection."""
    key = _background_task_key(conversation_id, source_message_id)
    resolved_worker_id = worker_id or f"local:{socket.gethostname()}:{os.getpid()}"
    run_timeout_marker = asyncio.Event()
    execution_task: Optional[asyncio.Task] = None
    try:
        async with AsyncSessionLocal() as policy_db:
            runtime_policy = await get_runtime_policy(policy_db)
        run_timeout_seconds = runtime_policy["run_timeout_seconds"]

        async def _execute() -> None:
            semaphore = _harness_execution_semaphore()
            if semaphore is None:
                await _execute_harness_background_task(
                    conversation_id=conversation_id,
                    entry=entry,
                    worker_id=resolved_worker_id,
                    run_timeout_marker=run_timeout_marker,
                    runtime_policy=runtime_policy,
                )
                return
            logger.info(
                "Harness background task waiting for execution slot conversation=%s source_message=%s limit=%s",
                conversation_id,
                source_message_id,
                _HARNESS_EXECUTION_SEMAPHORE_LIMIT,
            )
            async with semaphore:
                logger.info(
                    "Harness background task acquired execution slot conversation=%s source_message=%s",
                    conversation_id,
                    source_message_id,
                )
                await _execute_harness_background_task(
                    conversation_id=conversation_id,
                    entry=entry,
                    worker_id=resolved_worker_id,
                    run_timeout_marker=run_timeout_marker,
                    runtime_policy=runtime_policy,
                )

        execution_task = asyncio.create_task(_execute())
        done, _pending = await asyncio.wait(
            {execution_task},
            timeout=max(int(run_timeout_seconds), 1),
        )
        if _pending:
            run_timeout_marker.set()
            execution_task.cancel()
            try:
                await execution_task
            except asyncio.CancelledError:
                pass
            timeout_error = TimeoutError("AI 执行超过整轮时限，已停止本轮任务")
            await _persist_background_task_failure(
                conversation_id=conversation_id,
                source_message_id=source_message_id,
                entry=entry,
                error=timeout_error,
                error_code="agent_run_timeout",
                agent_run_id=_entry_agent_run_id(entry) or None,
                worker_id=resolved_worker_id,
            )
        else:
            await execution_task
    except asyncio.CancelledError:
        if execution_task is not None and not execution_task.done():
            execution_task.cancel()
            await asyncio.gather(execution_task, return_exceptions=True)
        async with AsyncSessionLocal() as cancel_db:
            user_cancelled = await _is_stream_cancel_requested_db(
                cancel_db,
                conversation_id=conversation_id,
                source_message_id=source_message_id,
            )
        if user_cancelled:
            logger.info(
                "Harness background task stopped by user conversation=%s source_message=%s",
                conversation_id,
                source_message_id,
            )
            return
        try:
            await _persist_stream_interrupted_state_detached(
                conversation_id=conversation_id,
                source_message_id=source_message_id,
                reason="service_shutdown",
            )
            await _persist_background_task_failure(
                conversation_id=conversation_id,
                source_message_id=source_message_id,
                entry=entry,
                error=RuntimeError("AI Worker 已停止，本轮执行未完成。"),
                error_code="worker_shutdown",
                agent_run_id=_entry_agent_run_id(entry) or None,
                worker_id=resolved_worker_id,
            )
        except Exception:
            logger.exception(
                "Failed to persist Harness cancellation conversation=%s source_message=%s",
                conversation_id,
                source_message_id,
            )
        raise
    except Exception as exc:
        logger.error(
            "Harness background task failed conversation=%s source_message=%s: %s",
            conversation_id,
            source_message_id,
            exc,
            exc_info=True,
        )
        await _persist_background_task_failure(
            conversation_id=conversation_id,
            source_message_id=source_message_id,
            entry=entry,
            error=exc,
            agent_run_id=_entry_agent_run_id(entry) or None,
            worker_id=resolved_worker_id,
        )
    finally:
        async with _ACTIVE_HARNESS_BACKGROUND_TASKS_LOCK:
            task = _ACTIVE_HARNESS_BACKGROUND_TASKS.get(key)
            if task is asyncio.current_task():
                _ACTIVE_HARNESS_BACKGROUND_TASKS.pop(key, None)


async def _turn_has_visible_terminal_event(
    db: AsyncSession,
    *,
    conversation_id: str,
    source_message_id: str,
) -> bool:
    """该轮是否已经有用户可见的终态事件（done/error）。

    判断「这轮要不要补终态」不能只看会话的 `last_execution_status`：启动清理、会话详情
    侧的 orphan 收尾、SSE 断开都会把会话提前置为 `ended`，而**这一轮在界面上可能从未
    出现过任何终态**（典型：Worker 心跳过期，见 docs/lessons/bugs.md「重新部署杀掉在途
    AI Worker 任务」）。只看会话状态会让失败终态被静默丢弃，用户看到的就是「发了消息、
    永远没有回复」。
    """
    normalized_source_message_id = str(source_message_id or "").strip()
    if not normalized_source_message_id:
        return False
    result = await db.execute(
        select(ConversationTimelineEvent.id)
        .where(
            ConversationTimelineEvent.conversation_id == conversation_id,
            ConversationTimelineEvent.message_id == normalized_source_message_id,
            ConversationTimelineEvent.event_type.in_(TERMINAL_RUNTIME_EVENT_TYPES),
        )
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def _persist_background_task_failure(
    *,
    conversation_id: str,
    source_message_id: str,
    entry: EntryEvent,
    error: Exception,
    error_code: Optional[str] = None,
    agent_run_id: Optional[str] = None,
    worker_id: Optional[str] = None,
) -> None:
    """Close a detached Harness run if the background wrapper fails."""
    summary = str(error) or error.__class__.__name__
    resolved_error_code = error_code or "harness_background_failed"
    async with AsyncSessionLocal() as failure_db:
        try:
            result = await failure_db.execute(
                select(ConversationSession).where(ConversationSession.conversation_id == conversation_id)
            )
            conversation = result.scalar_one_or_none()
            if conversation is None:
                return
            # 会话状态不是 running 时不能直接静默收尾：本轮可能一个可见终态都没落过
            # （Worker 心跳过期/被重启），那种情况下用户界面里永远是「没有回复」。
            if (
                not _conversation_runtime_is_running(conversation.last_execution_status)
                and await _turn_has_visible_terminal_event(
                    failure_db,
                    conversation_id=conversation.conversation_id,
                    source_message_id=source_message_id,
                )
            ):
                if agent_run_id:
                    await finish_agent_run(
                        failure_db,
                        agent_run_id=agent_run_id,
                        worker_id=worker_id,
                        status="timed_out" if resolved_error_code == "agent_run_timeout" else "failed",
                        error_code=resolved_error_code,
                        error_summary=summary,
                    )
                    await failure_db.commit()
                return
            max_result = await failure_db.execute(
                select(func.max(ConversationTimelineEvent.sequence)).where(
                    ConversationTimelineEvent.conversation_id == conversation_id
                )
            )
            next_sequence = int(max_result.scalar() or 0) + 1
            runtime_events: List[Dict[str, Any]] = []
            if await _quality_review_is_active(
                failure_db,
                conversation_id=conversation_id,
                source_message_id=source_message_id,
            ):
                quality_reason = (
                    "runtime_interrupted"
                    if resolved_error_code in {"worker_restarted", "worker_shutdown", "runtime_restarted"}
                    else "system_error"
                )
                runtime_events.append(
                    _normalize_contract_runtime_event(
                        {
                            **build_quality_review_skipped_event(reason=quality_reason),
                            "event_id": f"evt_quality_skipped_{source_message_id}_{quality_reason}"[:100],
                        },
                        entry=entry,
                        source_message_id=source_message_id,
                        sequence=next_sequence,
                    )
                )
                next_sequence += 1
            normalized_error = _normalize_contract_runtime_event(
                {
                    "event_type": "error",
                    "error": {
                        "code": resolved_error_code,
                        "message": summary,
                        "retryable": True,
                    },
                    "summary": summary,
                },
                entry=entry,
                source_message_id=source_message_id,
                sequence=next_sequence,
            )
            normalized_done = _normalize_contract_runtime_event(
                {
                    "event_type": "done",
                    "status": "ended",
                    "message_id": f"msg_assistant_{entry.entry_id}",
                    "final_summary": summary,
                    "content": summary,
                    "summary": summary,
                    "error": {
                        "code": resolved_error_code,
                        "message": summary,
                        "retryable": True,
                    },
                },
                entry=entry,
                source_message_id=source_message_id,
                sequence=next_sequence + 1,
            )
            runtime_events.extend([normalized_error, normalized_done])
            _sync_conversation_execution_state(
                conversation,
                execution_status="ended",
                summary=summary,
            )
            persisted = await persist_runtime_events(
                failure_db,
                conversation_id=conversation.conversation_id,
                project_id=entry.project_id,
                module=entry.module or conversation.module or "general_ai",
                message_id=source_message_id,
                events=runtime_events,
            )
            done_event = next(
                (
                    item for item in reversed(persisted)
                    if str(item.get("event_type") or "") == "done"
                ),
                normalized_done,
            )
            await _persist_contract_assistant_message(
                failure_db,
                conversation=conversation,
                entry=entry,
                done_event=done_event,
                source_message_id=source_message_id,
                assistant_text=summary,
                runtime_events=persisted or runtime_events,
            )
            if agent_run_id:
                await finish_agent_run(
                    failure_db,
                    agent_run_id=agent_run_id,
                    worker_id=worker_id,
                    status="timed_out" if resolved_error_code == "agent_run_timeout" else "failed",
                    error_code=resolved_error_code,
                    error_summary=summary,
                )
            await failure_db.commit()
        except Exception:
            await failure_db.rollback()
            logger.exception(
                "Failed to persist Harness background failure conversation=%s source_message=%s",
                conversation_id,
                source_message_id,
            )


async def _persist_subagent_task_failure(
    *,
    conversation_id: str,
    source_message_id: str,
    entry: EntryEvent,
    agent_run_id: str,
    parent_agent_run_id: str,
    agent_key: str,
    agent_role: str,
    display_name: str,
    status: str,
    error_code: str,
    error_summary: str,
) -> None:
    """Persist a child-run terminal event without changing the root conversation."""
    event_type = "subagent_cancelled" if status == "cancelled" else "subagent_failed"
    async with AsyncSessionLocal() as failure_db:
        try:
            conversation = await failure_db.scalar(
                select(ConversationSession).where(
                    ConversationSession.conversation_id == conversation_id
                )
            )
            if conversation is None:
                return
            runtime_event = _normalize_contract_runtime_event(
                {
                    "event_type": event_type,
                    "event_id": f"evt_{event_type}_{agent_run_id[-24:]}",
                    "agent_run_id": agent_run_id,
                    "parent_agent_run_id": parent_agent_run_id,
                    "agent_key": agent_key,
                    "agent_role": agent_role,
                    "name": display_name,
                    "display_name": display_name,
                    "status": status,
                    "error": {
                        "code": error_code,
                        "message": error_summary,
                        "retryable": True,
                    },
                    "summary": error_summary,
                },
                entry=entry,
                source_message_id=source_message_id,
                sequence=0,
            )
            await persist_runtime_events(
                failure_db,
                conversation_id=conversation.conversation_id,
                project_id=entry.project_id,
                module=entry.module or conversation.module or "general_ai",
                message_id=source_message_id,
                events=[runtime_event],
            )
            await failure_db.commit()
        except Exception:
            await failure_db.rollback()
            logger.exception(
                "Failed to persist child Agent failure conversation=%s run=%s",
                conversation_id,
                agent_run_id,
            )


async def _ensure_harness_background_task(
    *,
    conversation_id: str,
    source_message_id: str,
    entry: EntryEvent,
) -> None:
    agent_run_id = _entry_agent_run_id(entry)
    execution_backend = str(getattr(settings, "AI_RUNTIME_EXECUTION_BACKEND", "local") or "local").lower()
    if execution_backend == "celery":
        try:
            from services.tasks.celery_app import celery_app, is_celery_runtime_available

            queue_name = str(getattr(celery_app.conf, "task_default_queue", "") or settings.CELERY_TASK_DEFAULT_QUEUE) if celery_app is not None else settings.CELERY_TASK_DEFAULT_QUEUE
            if celery_app is not None and is_celery_runtime_available(queue_name):
                async with AsyncSessionLocal() as policy_db:
                    runtime_policy = await get_runtime_policy(policy_db)
                celery_task_options = runtime_celery_task_options(runtime_policy)
                async_result = celery_app.send_task(
                    "datagov.ai_runtime.execute_harness",
                    args=[entry.model_dump(mode="json")],
                    queue=queue_name,
                    **celery_task_options,
                )
                if agent_run_id:
                    async with AsyncSessionLocal() as run_db:
                        await assign_agent_run_celery_task(
                            run_db,
                            agent_run_id=agent_run_id,
                            celery_task_id=str(async_result.id),
                            queue_name=queue_name,
                        )
                        await run_db.commit()
                logger.info(
                    "Harness execution queued via Celery conversation=%s source_message=%s task_id=%s queue=%s",
                    conversation_id,
                    source_message_id,
                    async_result.id,
                    queue_name,
                )
                return
            raise RuntimeError(f"AI Worker 不可用或未订阅队列 {queue_name}")
        except Exception:
            logger.exception(
                "Failed to queue Harness execution via Celery conversation=%s source_message=%s",
                conversation_id,
                source_message_id,
            )
            await _persist_background_task_failure(
                conversation_id=conversation_id,
                source_message_id=source_message_id,
                entry=entry,
                error=RuntimeError("AI Worker 当前不可用，任务未开始执行。请检查部署中的 ai-worker 和目标队列后重试。"),
                error_code="ai_worker_unavailable",
                agent_run_id=agent_run_id or None,
            )
            return

    key = _background_task_key(conversation_id, source_message_id)
    previous_paused_task: Optional[asyncio.Task] = None
    async with _ACTIVE_HARNESS_BACKGROUND_TASKS_LOCK:
        existing = _ACTIVE_HARNESS_BACKGROUND_TASKS.get(key)
        if existing and not existing.done():
            if "resume" not in (entry.runtime_options or {}):
                return
            previous_paused_task = existing

    if previous_paused_task is not None:
        await asyncio.gather(previous_paused_task, return_exceptions=True)

    async with _ACTIVE_HARNESS_BACKGROUND_TASKS_LOCK:
        existing = _ACTIVE_HARNESS_BACKGROUND_TASKS.get(key)
        if (
            previous_paused_task is not None
            and existing is previous_paused_task
            and existing.done()
        ):
            _ACTIVE_HARNESS_BACKGROUND_TASKS.pop(key, None)
            existing = None
        if existing and not existing.done():
            return
        _ACTIVE_HARNESS_BACKGROUND_TASKS[key] = asyncio.create_task(
            _run_harness_background_task(
                conversation_id=conversation_id,
                source_message_id=source_message_id,
                entry=entry,
            ),
            name=f"harness:{conversation_id}:{source_message_id or 'latest'}",
        )


async def _follow_persisted_runtime_events(
    *,
    conversation_id: str,
    source_message_id: str = "",
    after_sequence: int = 0,
    view: str = "display",
    limit: int = 100,
    poll_interval_seconds: float = 0.8,
):
    """SSE subscription over persisted timeline events.

    This is deliberately read-only: reconnecting clients only replay and follow
    facts already written by the Harness runtime.
    """
    from services.ai_runtime.timeline_store import list_timeline_items

    next_sequence = max(0, int(after_sequence or 0))
    subscription_start_sequence = next_sequence
    emitted_runtime_stage = ""
    emitted_conversation_title = ""
    emitted_projection_version = ""
    while True:
        terminal = False
        has_more = False
        items: List[Dict[str, Any]] = []
        seen_current_message_event = False
        current_message_has_terminal = False
        current_message_waiting = False
        current_terminal_payload: Optional[Dict[str, Any]] = None
        runtime_stage_event: Optional[Dict[str, Any]] = None
        conversation_title_event: Optional[Dict[str, Any]] = None
        projection_version_event: Optional[Dict[str, Any]] = None
        expired_run_error: Optional[tuple[str, str, str]] = None
        async with AsyncSessionLocal() as stream_db:
            replay = await list_timeline_items(
                stream_db,
                conversation_id=conversation_id,
                message_id=source_message_id,
                after_sequence=next_sequence,
                limit=limit,
                view=view,
            )
            items = replay.get("items") if isinstance(replay, dict) else []
            if isinstance(replay, dict):
                has_more = bool(replay.get("has_more"))
                replay_title = str(replay.get("conversation_title") or "").strip()
                if replay_title and replay_title != emitted_conversation_title:
                    emitted_conversation_title = replay_title
                    conversation_title_event = {
                        "event_id": f"evt_conversation_title_{conversation_id}_{uuid.uuid4().hex[:8]}",
                        "event_type": "conversation_title_updated",
                        "conversation_id": conversation_id,
                        "source_message_id": source_message_id,
                        "message_id": source_message_id,
                        "conversation_title": replay_title,
                        "status": "completed",
                        "visibility": "user_safe",
                        "timestamp": local_now().isoformat(),
                    }
                replay_version = str(replay.get("projection_version") or "").strip()
                if replay_version and replay_version != emitted_projection_version:
                    emitted_projection_version = replay_version
                    projection_version_event = {
                        "event_id": f"evt_projection_contract_{conversation_id}_{uuid.uuid4().hex[:8]}",
                        "event_type": "projection_contract",
                        "conversation_id": conversation_id,
                        "source_message_id": source_message_id,
                        "message_id": source_message_id,
                        "projection_version": replay_version,
                        "status": "completed",
                        "visibility": "user_safe",
                        "timestamp": local_now().isoformat(),
                    }
                try:
                    next_sequence = max(next_sequence, int(replay.get("next_sequence") or next_sequence))
                except (TypeError, ValueError):
                    pass
            status_result = await stream_db.execute(
                select(ConversationSession.last_execution_status).where(
                    ConversationSession.conversation_id == conversation_id
                )
            )
            raw_status = _normalize_conversation_runtime_status(str(status_result.scalar_one_or_none() or ""))
            if source_message_id:
                run_result = await stream_db.execute(
                    select(AIAgentRun)
                    .where(
                        AIAgentRun.conversation_id == conversation_id,
                        AIAgentRun.source_message_id == source_message_id,
                        AIAgentRun.agent_role == "primary",
                        AIAgentRun.parent_agent_run_id.is_(None),
                    )
                    .order_by(AIAgentRun.created_at.desc(), AIAgentRun.id.desc())
                    .limit(1)
                )
                run = run_result.scalar_one_or_none()
                current_time = utc_now()
                if run is not None and run.status == "queued" and run.queue_deadline_at and run.queue_deadline_at < current_time:
                    expired_run_error = (
                        "agent_run_queue_timeout",
                        "AI 任务排队超过允许时长，尚未被 Worker 执行。请检查 ai-worker 和目标队列后重试。",
                        run.agent_run_id,
                    )
                elif run is not None and run.status == "running" and run.deadline_at and run.deadline_at < current_time:
                    expired_run_error = (
                        "agent_run_timeout",
                        "AI 执行超过整轮时限，已停止本轮任务。请缩小任务范围后重试。",
                        run.agent_run_id,
                    )
                if run is not None and run.status not in {
                    "succeeded",
                    "failed",
                    "timed_out",
                    "cancelled",
                    "waiting_user_input",
                }:
                    stage_key = str(run.stage or "queued")
                    if stage_key != emitted_runtime_stage:
                        runtime_stage_event = {
                            "event_id": f"runtime_stage_{run.agent_run_id}_{stage_key}"[:100],
                            "event_type": "runtime_stage",
                            "conversation_id": conversation_id,
                            "source_message_id": source_message_id,
                            "message_id": source_message_id,
                            "project_id": run.project_id,
                            "runtime_stage": stage_key,
                            "status": run.status,
                            "visibility": "user_safe",
                            "timestamp": (run.last_activity_at or run.queued_at or local_now()).isoformat(),
                        }
                        emitted_runtime_stage = stage_key
            if source_message_id:
                terminal_result = await stream_db.execute(
                    select(ConversationTimelineEvent.event_data)
                    .where(
                        ConversationTimelineEvent.conversation_id == conversation_id,
                        ConversationTimelineEvent.message_id == source_message_id,
                        ConversationTimelineEvent.sequence >= subscription_start_sequence,
                        # 恢复复用原消息 ID。已回复事件覆盖此前的等待边界，
                        # 即使订阅游标恰好还停在旧的等待事件上。
                        or_(
                            ConversationTimelineEvent.event_type.in_((
                                *TERMINAL_RUNTIME_EVENT_TYPES,
                                "waiting_user_input",
                            )),
                            and_(
                                ConversationTimelineEvent.event_type == "state_patch",
                                ConversationTimelineEvent.event_data["patch"]["ask_status"].as_string() == "resolved",
                            ),
                        ),
                    )
                    .order_by(ConversationTimelineEvent.sequence.desc(), ConversationTimelineEvent.id.desc())
                    .limit(1)
                )
                raw_terminal_payload = terminal_result.scalar_one_or_none()
                current_terminal_payload = raw_terminal_payload if isinstance(raw_terminal_payload, dict) else None
                current_message_has_terminal = _runtime_event_is_terminal(current_terminal_payload)
                current_message_waiting = _runtime_event_indicates_waiting_user_input(
                    current_terminal_payload
                )
                latest_message_event_result = await stream_db.execute(
                    select(ConversationTimelineEvent.created_at)
                    .where(
                        ConversationTimelineEvent.conversation_id == conversation_id,
                        ConversationTimelineEvent.message_id == source_message_id,
                    )
                    .order_by(ConversationTimelineEvent.sequence.desc(), ConversationTimelineEvent.id.desc())
                    .limit(1)
                )
                latest_message_event_at = latest_message_event_result.scalar_one_or_none()
                seen_current_message_event = latest_message_event_at is not None
                if current_message_has_terminal or current_message_waiting:
                    terminal = True
                elif seen_current_message_event:
                    terminal = False
                    if _is_stale_runtime_without_terminal_event(latest_message_event_at):
                        conversation_result = await stream_db.execute(
                            select(ConversationSession).where(
                                ConversationSession.conversation_id == conversation_id
                            )
                        )
                        conversation = conversation_result.scalar_one_or_none()
                        if conversation:
                            orphan_events = await _reconcile_orphan_running_conversation(
                                stream_db,
                                conversation=conversation,
                                latest_runtime_event_at=latest_message_event_at,
                                source_message_id=source_message_id,
                                ignore_previous_terminal_status=True,
                            )
                            await stream_db.commit()
                            if orphan_events:
                                replay = await list_timeline_items(
                                    stream_db,
                                    conversation_id=conversation_id,
                                    message_id=source_message_id,
                                    after_sequence=next_sequence,
                                    limit=limit,
                                    view=view,
                                )
                                items = replay.get("items") if isinstance(replay, dict) else []
                                if isinstance(replay, dict):
                                    has_more = bool(replay.get("has_more"))
                                    try:
                                        next_sequence = max(next_sequence, int(replay.get("next_sequence") or next_sequence))
                                    except (TypeError, ValueError):
                                        pass
                                terminal = True
                else:
                    # A source-scoped subscription belongs to the new turn. The
                    # conversation-level status can still describe the prior turn
                    # until this turn persists its first event.
                    terminal = False
            else:
                latest_run = await _latest_primary_agent_run(stream_db, conversation_id=conversation_id)
                terminal = raw_status in {"ended", "waiting_user_input"} and not _agent_run_has_live_lease(latest_run)
            if (
                not terminal
                and not source_message_id
                and raw_status == "running"
                and not seen_current_message_event
            ):
                conversation_result = await stream_db.execute(
                    select(ConversationSession).where(
                        ConversationSession.conversation_id == conversation_id
                    )
                )
                conversation = conversation_result.scalar_one_or_none()
                latest_event_result = await stream_db.execute(
                    select(ConversationTimelineEvent.created_at)
                    .where(ConversationTimelineEvent.conversation_id == conversation_id)
                    .order_by(ConversationTimelineEvent.created_at.desc(), ConversationTimelineEvent.id.desc())
                    .limit(1)
                )
                latest_event_at = latest_event_result.scalar_one_or_none()
                if conversation and _is_stale_runtime_without_terminal_event(latest_event_at):
                    orphan_events = await _reconcile_orphan_running_conversation(
                        stream_db,
                        conversation=conversation,
                        latest_runtime_event_at=latest_event_at,
                        source_message_id=source_message_id,
                    )
                    await stream_db.commit()
                    if orphan_events:
                        replay = await list_timeline_items(
                            stream_db,
                            conversation_id=conversation_id,
                            message_id=source_message_id,
                            after_sequence=next_sequence,
                            limit=limit,
                            view=view,
                        )
                        items = replay.get("items") if isinstance(replay, dict) else []
                        if isinstance(replay, dict):
                            has_more = bool(replay.get("has_more"))
                            try:
                                next_sequence = max(next_sequence, int(replay.get("next_sequence") or next_sequence))
                            except (TypeError, ValueError):
                                pass
                        terminal = True

        if expired_run_error is not None:
            error_code, error_summary, agent_run_id = expired_run_error
            await _persist_background_task_failure(
                conversation_id=conversation_id,
                source_message_id=source_message_id,
                entry=EntryEvent(
                    entry_id=f"evt_recovery_{source_message_id or uuid.uuid4().hex[:8]}",
                    conversation_id=conversation_id,
                    project_id=None,
                    user_id=0,
                    source="system_trigger",
                    module="general_ai",
                    action="recover",
                    user_input="",
                    runtime_options={"source_message_id": source_message_id},
                ),
                error=RuntimeError(error_summary),
                error_code=error_code,
                agent_run_id=agent_run_id,
            )
            continue

        # The projection contract must precede the first projected item so a
        # client can validate its cached projection before consuming it.
        if projection_version_event is not None:
            yield _sse_event("projection_contract", projection_version_event)

        for item in items or []:
            event_type = str(item.get("event_type") or "runtime_event")
            yield _sse_event(event_type, item)

        # Keep the metadata event after the page's runtime items. A terminal
        # page must still deliver its done/error event first; the title event
        # is a projection hint, not part of the execution lifecycle.
        if conversation_title_event is not None:
            yield _sse_event("conversation_title_updated", conversation_title_event)

        if runtime_stage_event is not None:
            display_events = (
                [runtime_stage_event]
                if view == "raw"
                else _RUNTIME_DISPLAY_PROJECTOR.project([runtime_stage_event])
            )
            for display_event in display_events:
                yield _sse_event(str(display_event.get("event_type") or "runtime_stage"), display_event)

        if terminal:
            # A completed run can produce more than one replay page. Do not close
            # the SSE connection merely because a terminal event exists in the
            # database; close only after the page containing the terminal event
            # has been emitted. Otherwise clients can receive a clean EOF before
            # seeing the final done/error event under high event volume.
            emitted_terminal = any(
                str(item.get("event_type") or "") in TERMINAL_RUNTIME_EVENT_TYPES
                for item in items or []
            )
            if has_more and not emitted_terminal:
                continue
            if (
                source_message_id
                and current_message_has_terminal
                and current_terminal_payload
                and not emitted_terminal
            ):
                terminal_events = (
                    [current_terminal_payload]
                    if view == "raw"
                    else _RUNTIME_DISPLAY_PROJECTOR.project([current_terminal_payload])
                )
                for terminal_item in terminal_events or [current_terminal_payload]:
                    terminal_type = str(terminal_item.get("event_type") or current_terminal_payload.get("event_type") or "done")
                    yield _sse_event(terminal_type, terminal_item)
            break
        if not items:
            yield _sse_heartbeat()
            await asyncio.sleep(poll_interval_seconds)


@router.post("/{conversation_id}/resume")
async def resume_conversation(
    conversation_id: str,
    request: ResumeConversationRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """使用 LangGraph Command(resume=...) 恢复被 interrupt 的 Harness 执行。"""

    request_payload = (
        request.model_dump(exclude_none=True)
        if hasattr(request, "model_dump")
        else dict(request or {})
    )

    # ASK answers use the same project access rules as chat messages. Lock the
    # conversation before reading the pending ASK so only one answer resumes it.
    conversation = await _get_conversation_or_404(
        db, conversation_id, current_user, for_update=True,
    )

    waiting_interrupt = await _latest_unresolved_user_input_interrupt(
        db,
        conversation_id=conversation.conversation_id,
    )
    if waiting_interrupt is None:
        raise ConflictException("当前会话没有等待回复的 AI 请求")
    expected_ask_request_id = str(
        waiting_interrupt.get("ask_request_id") or ""
    ).strip()
    requested_ask_request_id = str(
        request_payload.get("ask_request_id") or request_payload.get("request_id") or ""
    ).strip()
    if expected_ask_request_id and requested_ask_request_id != expected_ask_request_id:
        raise ConflictException("当前回复对应的 AI 问题已失效，请刷新会话后重试")
    expected_interrupt_id = str(
        waiting_interrupt.get("interrupt_id") or ""
    ).strip()
    requested_interrupt_id = str(request_payload.get("interrupt_id") or "").strip()
    if (
        expected_interrupt_id
        and requested_interrupt_id
        and requested_interrupt_id != expected_interrupt_id
    ):
        raise ConflictException("当前回复对应的 AI 请求已失效，请刷新会话后重试")

    questions = waiting_interrupt.get("questions") or []
    structured_answer = request_payload.get("answer")
    param_name = request_payload.get("param_name", "")
    user_input = request_payload.get("user_input")
    resume_payload = request_payload.get("resume")
    credential_ref = str(request_payload.get("credential_ref") or "").strip()
    credential_interrupt = waiting_interrupt.get("credential_required") is True
    credential_resume = credential_interrupt or bool(credential_ref)
    normalized_answer = None
    if credential_resume:
        if not credential_interrupt:
            raise BadRequestException("当前 AI 请求不是安全凭据卡请求")
        if not credential_ref:
            raise BadRequestException("安全凭据卡恢复缺少 credential_ref")
        if structured_answer is not None or user_input is not None:
            raise BadRequestException("安全凭据卡恢复不能携带普通用户输入")
        if isinstance(resume_payload, dict) and set(resume_payload) - {"credential_ref"}:
            raise BadRequestException("安全凭据卡恢复只能携带 credential_ref")
        resume_payload = {"credential_ref": credential_ref}
        param_name = ""
    elif structured_answer is not None:
        if not questions:
            raise ConflictException("等待回复的 AI 请求缺少结构化问题定义")
        try:
            normalized_answer = normalize_ask_answer(structured_answer, questions)
        except AskContractError as exc:
            raise BadRequestException(str(exc)) from exc
        resume_payload = normalized_answer
        user_input = answer_to_user_input(normalized_answer)
    elif resume_payload is None:
        # legacy 自由文本回复（user_input）到选择题：用权威 normalize_ask_answer
        # 校验是否命中选项，未命中直接 400 提示，而不是把它当答案传给 interrupt
        # 后再让工具内部 normalize_ask_answer 失败 → 「已回复 → 重新问」循环
        # （conv_76a944f58a34 用户在文件处理选择题里输入「继续」被当成回答内容）。
        if questions and user_input is not None:
            try:
                normalized_answer = normalize_ask_answer(
                    {"user_input": user_input},
                    questions,
                )
                resume_payload = normalized_answer
                user_input = answer_to_user_input(normalized_answer)
            except AskContractError as exc:
                raise BadRequestException(str(exc)) from exc
        else:
            resume_payload = {param_name: user_input} if param_name else user_input
    source_message_id = str(
        waiting_interrupt.get("source_message_id")
        or request_payload.get("source_message_id")
        or request_payload.get("message_id")
        or f"msg_resume_{uuid.uuid4().hex[:8]}"
    )
    resume_message_id = f"msg_resume_{uuid.uuid4().hex[:12]}"

    logger.info(
        f"[resume_conversation] Resuming conversation {conversation_id}, "
        f"ask_request_id={expected_ask_request_id or requested_ask_request_id}, "
        f"param_name={param_name}, structured={normalized_answer is not None}"
    )

    answer_message_content = (
        "API 认证信息已安全保存，继续探测"
        if credential_resume
        else answer_to_message(normalized_answer, questions)
        if normalized_answer is not None
        else str(user_input if user_input is not None else resume_payload)
    )
    redacted_answer = (
        redact_ask_answer(normalized_answer, questions)
        if normalized_answer is not None
        else None
    )
    user_response_message = ConversationMessage(
        conversation_pk_id=conversation.id,
        role="user",
        message_type="plain",
        message_id=resume_message_id,
        content=answer_message_content,
        structured_payload={
            "ask_request_id": expected_ask_request_id or requested_ask_request_id,
            "answer": redacted_answer,
            "questions": questions if normalized_answer is not None else None,
            "param_name": param_name,
            "credential_ref": credential_ref if credential_resume else None,
            "user_input": (
                answer_to_user_input(redacted_answer)
                if redacted_answer is not None
                else None if credential_resume else user_input
            ),
            "resume": redacted_answer if redacted_answer is not None else resume_payload,
            "is_resume_input": True,
            "source_message_id": source_message_id,
            "interrupt_id": expected_interrupt_id,
        },
        created_by=current_user.id,
        created_at=local_now(),
    )
    db.add(user_response_message)
    await db.flush()
    checkpoint_thread_id = str(
        waiting_interrupt.get("checkpoint_thread_id") or ""
    ).strip()
    checkpoint_ns = str(waiting_interrupt.get("checkpoint_ns") or "").strip()
    if not checkpoint_thread_id:
        raise ConflictException("等待回复的 AI 请求缺少可恢复 checkpoint")

    primary_run = await _latest_primary_agent_run(
        db,
        conversation_id=conversation.conversation_id,
        source_message_id=source_message_id,
    )
    if primary_run is None or str(primary_run.status or "") != "waiting_user_input":
        raise ConflictException("当前 AI 请求不在可恢复状态")
    runtime_policy = await get_runtime_policy(db)
    resumed_run = await requeue_agent_run_after_user_input(
        db,
        agent_run_id=primary_run.agent_run_id,
        queue_timeout_seconds=runtime_policy["queue_timeout_seconds"],
    )
    if resumed_run is None:
        raise ConflictException("当前 AI 请求已被其他回复恢复，请刷新会话")
    if resumed_run.root_trace_id:
        await requeue_trace_after_user_input(
            db,
            root_trace_id=resumed_run.root_trace_id,
        )

    _sync_conversation_execution_state(
        conversation,
        execution_status="running",
        summary=conversation.current_summary,
    )
    conversation.updated_at = datetime.now()
    await db.flush()

    # 恢复执行必须沿用原 turn_id：EntryEventBuilder 用 entry_id 作为 turn_id，
    # SkillToolExposureMiddleware 靠 state.skill_activation_turn_id == turn_id
    # 恢复上一轮激活的 Skill 契约。若 resume 生成新 entry_id（新 turn_id），
    # 契约门控会失配，挂起型工具（request_api_credentials / commit_api_source_draft）
    # 恢复后报「not allowed by an active Skill contract」，导致提交步骤卡死。
    original_turn_id = str(resumed_run.turn_id or primary_run.turn_id or "").strip()
    entry = EntryEvent(
        entry_id=(original_turn_id or f"evt_resume_{uuid.uuid4().hex[:12]}"),
        conversation_id=conversation_id,
        project_id=conversation.project_id,
        user_id=current_user.id,
        source=(
            waiting_interrupt.get("resume_source")
            if waiting_interrupt.get("resume_source")
            in {"workbench", "page_action", "system_trigger", "file_trigger"}
            else "workbench"
        ),
        module=str(
            waiting_interrupt.get("resume_module")
            or conversation.module
            or "general_ai"
        ),
        stage=waiting_interrupt.get("resume_stage") or conversation.stage,
        action=(
            waiting_interrupt.get("resume_action")
            if "resume_action" in waiting_interrupt
            else "resume"
        ),
        user_input=(
            "API 认证信息已安全保存"
            if credential_resume
            else answer_json(redacted_answer)
            if normalized_answer is not None
            else str(user_input if user_input is not None else resume_payload)
        ),
        structured_input={
            # Secret answers are consumed by the interrupted Tool through the
            # private runtime resume payload below.  Do not put their raw
            # values into the next Harness context envelope.
            "resume": redacted_answer if redacted_answer is not None else resume_payload,
            "answer": redacted_answer,
            "ask_request_id": expected_ask_request_id or requested_ask_request_id,
            "param_name": param_name,
            "credential_ref": credential_ref if credential_resume else None,
            "attachments": request_payload.get("attachments") or [],
        },
        runtime_options={
            "resume": (
                {expected_interrupt_id: resume_payload}
                if expected_interrupt_id
                else resume_payload
            ),
            "source_message_id": source_message_id,
            "agent_run_id": resumed_run.agent_run_id,
            "root_trace_id": resumed_run.root_trace_id,
            "checkpoint_thread_id": checkpoint_thread_id,
            "checkpoint_ns": checkpoint_ns,
            "interrupt_id": expected_interrupt_id,
        },
    )
    max_result = await db.execute(
        select(func.max(ConversationTimelineEvent.sequence)).where(
            ConversationTimelineEvent.conversation_id == conversation.conversation_id
        )
    )
    resume_event = _normalize_contract_runtime_event(
        {
            "event_type": "state_patch",
            "event_id": f"evt_resume_{uuid.uuid4().hex[:12]}",
            "status": "running",
            "summary": "已收到用户回复，继续处理",
            "patch": {
                "interrupt": None,
                "ask_request_id": expected_ask_request_id or requested_ask_request_id,
                "ask_status": "resolved",
                "answer": redacted_answer,
                "answer_content": (
                    answer_to_message(redacted_answer, questions)
                    if redacted_answer is not None
                    else answer_message_content
                ),
            },
        },
        entry=entry,
        source_message_id=source_message_id,
        sequence=int(max_result.scalar_one_or_none() or 0) + 1,
    )
    persisted_resume_events = await persist_runtime_events(
        db,
        conversation_id=conversation.conversation_id,
        project_id=conversation.project_id,
        module=conversation.module or "general_ai",
        message_id=source_message_id,
        events=[resume_event],
    )
    resume_after_sequence = int(
        (
            persisted_resume_events[0].get("sequence")
            if persisted_resume_events
            else resume_event.get("sequence")
        )
        or 0
    )
    await db.commit()
    await _ensure_harness_background_task(
        conversation_id=conversation.conversation_id,
        source_message_id=source_message_id,
        entry=entry,
    )
    # Include the durable resolved patch in the resume stream. The client may
    # already have a preceding event, and its projection is idempotent by
    # event identity; skipping this boundary event leaves the ask card stuck
    # in its local submission state until a later full replay.
    return _wrap_sse_stream(
        _follow_persisted_runtime_events(
            conversation_id=conversation.conversation_id,
            source_message_id=source_message_id,
            after_sequence=max(0, resume_after_sequence - 1),
        )
    )


# ===========================================================================
# 会话模型切换留痕 + 用户级默认模型（2026-10-08 P1）
# ===========================================================================
# 设计事实源：`docs/superpowers/specs/2026-10-08-大模型分层与运行策略分离设计.md` §6 P1
#   ① 执行链 timeline 增加"模型已切换"事件；
#   ② 用户级默认模型偏好（多网关场景下每个用户默认走自己那套）。
#
# 生效模型解析链（本次新增中间那一层）：
#   会话绑定（`conversation_sessions.model_config_id`）→ 用户默认 → 平台默认场景档案
# 会话列的语义**保持不变**：`NULL = 跟随默认`——只是"默认"现在可能由用户自己定。

_USER_DEFAULT_MODEL_PREFERENCE_KEY = "ai_runtime.default_model_config_id"


async def _user_default_model_config_id(db: AsyncSession, user_id: Any) -> Optional[int]:
    """读取用户级默认模型的档案 id（未设置 / 非法值 → None）。

    存放位置：`users.settings` —— 平台**既有**的用户偏好 JSON 位
    （`GET/PUT /v1/auth/settings`），因此不新建表、也不需要 alembic 迁移。
    为什么不用 `system_settings`：那张表是全局 KV（`key` 唯一、无 scope 列），
    按用户拆 key 会让"系统设置"页里冒出一堆与管理员无关的行；`users.settings`
    本来就是"每个用户自己的设置"。
    """
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return None
    settings_json = (
        await db.execute(select(User.settings).where(User.id == uid))
    ).scalar_one_or_none()
    if not isinstance(settings_json, dict):
        return None
    try:
        value = int(settings_json.get(_USER_DEFAULT_MODEL_PREFERENCE_KEY))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


async def _set_user_default_model_config_id(
    db: AsyncSession,
    user_id: Any,
    model_config_id: Optional[int],
) -> None:
    """写入 / 清空用户级默认模型（只动 `users.settings` 里自己那一个键）。"""
    user = await db.get(User, int(user_id))
    if user is None:
        raise NotFoundException("User", user_id)
    # JSON 列必须**整体重新赋值**才会被 SQLAlchemy 记为变更（原地改 dict 不算）。
    settings_json = dict(user.settings or {})
    if model_config_id is None:
        settings_json.pop(_USER_DEFAULT_MODEL_PREFERENCE_KEY, None)
    else:
        settings_json[_USER_DEFAULT_MODEL_PREFERENCE_KEY] = int(model_config_id)
    user.settings = settings_json


async def _user_default_model_config(db: AsyncSession, user_id: Any) -> Optional[Any]:
    """用户默认模型的**档案对象**（只认通用场景；档案被删 / 改了场景 → 视为未设置）。

    与候选池同一判据（`scene == "default"`）。指向不可用档案时**不报错**，自动回退
    平台默认——和"会话绑定失效回退"是同一条不变量：一次误设置不能让会话不可用。
    """
    config_id = await _user_default_model_config_id(db, user_id)
    if config_id is None:
        return None
    from app.models import LLMConfig

    config = (
        await db.execute(select(LLMConfig).where(LLMConfig.id == config_id))
    ).scalar_one_or_none()
    if config is None or str(getattr(config, "scene", "") or "") != _CONVERSATION_MODEL_SCENE:
        return None
    return config


async def _platform_default_model_config(db: AsyncSession) -> Optional[Any]:
    """平台默认 = 通用场景里 `is_active` 的那条档案（与候选池同一判据）。"""
    from app.models import LLMConfig

    return (
        await db.execute(
            select(LLMConfig)
            .where(
                LLMConfig.scene == _CONVERSATION_MODEL_SCENE,
                LLMConfig.is_active.is_(True),
            )
            .order_by(LLMConfig.priority.asc(), LLMConfig.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _model_config_provider(db: AsyncSession, config: Any) -> Optional[Any]:
    """档案所在连接（用于文案里的"连接名 · 主机名"；没有连接时返回 None）。"""
    provider_id = getattr(config, "provider_id", None) if config is not None else None
    if provider_id is None:
        return None
    from app.models import LLMProvider

    return (
        await db.execute(select(LLMProvider).where(LLMProvider.id == int(provider_id)))
    ).scalar_one_or_none()


async def _resolve_effective_model_config_id(
    db: AsyncSession,
    conversation: ConversationSession,
) -> Optional[int]:
    """解析"这个会话下一轮用哪条档案"，把 id 交给 `llm_factory`。

    链：会话绑定 → 用户默认（会话归属用户）→ None（= 平台默认场景档案）。
    档案不可用（删除 / 停用 / embedding）时由 `llm_factory._get_cached_config`
    自己回退场景默认，所以这里可以做"只返回偏好 id"的轻量实现（不额外查档案）。
    """
    bound_id = getattr(conversation, "model_config_id", None)
    if bound_id is not None:
        try:
            return int(bound_id)
        except (TypeError, ValueError):
            return None
    return await _user_default_model_config_id(
        db, getattr(conversation, "owner_user_id", None)
    )


def _conversation_model_switch_summary(
    *,
    bound_config: Any = None,
    provider: Any = None,
    default_config: Any = None,
    default_is_user_level: bool = False,
) -> str:
    """生成"模型已切换"的用户可见文案。

    **只出现主机名**，不出现完整 URL、不出现任何密钥（与候选卡片同一口径）。
    """

    def _label(config: Any) -> str:
        return str(
            getattr(config, "name", "") or getattr(config, "model_name", "") or ""
        ).strip() or "未命名模型"

    def _detail(config: Any, connection: Any) -> str:
        connection_name = str(getattr(connection, "name", "") or "").strip()
        host = _endpoint_host(
            getattr(connection, "base_url", None)
            if connection is not None
            else getattr(config, "base_url", None)
        )
        return " · ".join(part for part in (connection_name, host) if part)

    if bound_config is not None:
        detail = _detail(bound_config, provider)
        suffix = f"（{detail}）" if detail else ""
        return f"本会话模型已切换为「{_label(bound_config)}」{suffix}，下一轮生效"
    if default_config is None:
        return "本会话模型已恢复为跟随默认（当前没有可用的通用大模型档案）"
    detail = _detail(default_config, provider)
    suffix = f"（{detail}）" if detail else ""
    if default_is_user_level:
        # 用户自己设过默认模型时"恢复为平台默认"是假话：NULL 会解析到**他的**默认模型。
        return f"本会话模型已恢复为跟随默认，即你的默认模型「{_label(default_config)}」{suffix}"
    return f"本会话模型已恢复为平台默认「{_label(default_config)}」"


async def _record_conversation_model_switch(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    bound_config: Any = None,
) -> Optional[Dict[str, Any]]:
    """把"本会话用了哪条模型"落成一条**用户可见的时间线事件**（切换后看得出来）。

    复用现有事件类型（**不新造展示管线**）：`turn_interrupted_for_user_message`。
    选它的三条理由必须同时成立，缺一条就会"静默不显示"或产生副作用：

    1. 在 `runtime_event_catalog.VISIBLE_RUNTIME_EVENTS` 里 → 投影器不会把它丢掉；
    2. 在 `SSE_CANONICAL_EVENT_TYPES` / 前端 `CANONICAL_EVENT_TYPES` 里 → 前端会渲染
       （前端对不在集里的 `event_type` 直接 `return null`）；
    3. **不在** `_runtime_event_indicates_open_turn` 的集合里 → 它不会让会话被判成
       "还有一轮没结束"。`display_tool_step` / `runtime_interrupted` / `artifact_created`
       都在那个集合里：一旦用它们做提示，会话会被 reconcile 成"仍运行中"，甚至被补一条
       "执行未完成"（真机级 BUG）。

    前端把它渲染成**中性 state 卡片**（`display.title` / `display.summary` 由本事件给出），
    落在"最近一条用户消息所属的那一轮"的过程区。

    语义债：该事件类型的字面意思是"本轮被用户的新消息打断"，与"模型已切换"不同。
    真正干净的做法是新增 `model_switched` 这类事件类型，但那要同时改
    `services/ai_runtime/runtime_event_catalog.py`、`runtime_display_projector.py`、
    `frontend/src/api/runtimeEventCatalog.js`（生成物）、
    `frontend/src/utils/runtimeEvents.js` 四处（平台口径：后端发射 + 投影/白名单 + 前端渲染）。
    这些文件不在本次允许改动的范围内，所以按"优先复用"先落地留痕；后续若要独立事件类型，
    把这四处一起换掉即可（本函数是唯一发射点）。
    """
    # 锚到最近一条用户消息所属的"轮"：用户切换完立刻能在当前轮的过程区看到它。
    source_message_id = str(
        (
            await db.execute(
                select(ConversationMessage.message_id)
                .where(
                    ConversationMessage.conversation_pk_id == conversation.id,
                    ConversationMessage.role == "user",
                )
                .order_by(ConversationMessage.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        or ""
    )
    default_is_user_level = False
    if bound_config is not None:
        provider = await _model_config_provider(db, bound_config)
        default_config = None
        title = "模型已切换"
    else:
        # 解绑 = NULL = 跟随默认；而"默认"可能是**用户自己的**默认模型，
        # 文案必须说清实际会走哪条，否则用户以为回到了平台默认。
        default_config = await _user_default_model_config(
            db, getattr(conversation, "owner_user_id", None)
        )
        default_is_user_level = default_config is not None
        if default_config is None:
            default_config = await _platform_default_model_config(db)
        provider = await _model_config_provider(db, default_config)
        title = "已恢复跟随默认"
    summary = _conversation_model_switch_summary(
        bound_config=bound_config,
        provider=provider,
        default_config=default_config,
        default_is_user_level=default_is_user_level,
    )
    notice_event = _normalize_contract_runtime_event(
        {
            "event_type": "turn_interrupted_for_user_message",
            "event_id": f"evt_model_switch_{conversation.conversation_id}_{uuid.uuid4().hex[:8]}",
            "status": "completed",
            "summary": summary,
            "display": {
                "title": title,
                "summary": summary,
                "block_kind": "state",
                "presentation_kind": "state",
            },
            "model_config_id": int(bound_config.id) if bound_config is not None else None,
        },
        entry=None,
        source_message_id=source_message_id,
        sequence=0,
    )
    persisted = await persist_runtime_events(
        db,
        conversation_id=conversation.conversation_id,
        project_id=conversation.project_id,
        module=conversation.module or "general_ai",
        # message_id 用**合成 id**，绝不能撞上用户消息 id：`_recover_unconsumed_injected_messages`
        # 按 (message_id, event_type) 判定"注入消息已被消费"，撞上会让真实的注入恢复被跳过。
        message_id=f"msg_model_switch_{uuid.uuid4().hex[:12]}",
        events=[notice_event],
    )
    await db.commit()
    return persisted[0] if persisted else None


async def _model_preference_payload(
    db: AsyncSession,
    config: Any,
    *,
    preference_id: Optional[int] = None,
) -> Dict[str, Any]:
    """用户默认模型的载荷（与候选卡片同一口径：给主机名，不给完整 URL / 密钥）。"""
    provider = await _model_config_provider(db, config)
    return {
        "model_config_id": int(config.id) if config is not None else None,
        "model_label": (
            str(getattr(config, "name", "") or getattr(config, "model_name", "") or "")
            if config is not None
            else ""
        ),
        "model_name": str(getattr(config, "model_name", "") or "") if config is not None else "",
        "connection_name": str(getattr(provider, "name", "") or ""),
        "endpoint_host": _endpoint_host(
            getattr(provider, "base_url", None)
            if provider is not None
            else (getattr(config, "base_url", None) if config is not None else None)
        ),
        # 偏好指向的档案已被删除 / 不再是通用场景：前端应提示"该模型已不可用"，
        # 同时按解析链它已经自动回退到平台默认。
        "missing": preference_id is not None and config is None,
    }


class ModelPreferenceUpdate(BaseModel):
    """用户级默认模型更新（null = 清空，回到"跟随平台默认"）。"""

    model_config_id: Optional[int] = Field(
        None,
        description="llm_configs.id（必须是 scene=default 的通用大模型）；传 null 表示清空",
    )


# URL 契约是 `GET/PUT /v1/ai/model-preference`，**不在** `/ai/conversations` 前缀下；
# 而本模块的 `router` 前缀在构造期就固定为 `/ai/conversations`（FastAPI 的
# `add_api_route` 一律用 `self.prefix + path` 拼路径，没有"按路由覆盖前缀"的开关）。
# 因此这里按平台既有做法把子路由的 `APIRoute` 并进 `router.routes`：`app/main.py`
# 的 `include_router(ai_runtime_router, prefix=API_V1_PREFIX)` 会遍历该列表，
# 最终路径就是 `/api/v1/ai/model-preference`，无需改动其它文件。
model_preference_router = APIRouter(prefix="/ai", tags=["AI Runtime"])


@model_preference_router.get("/model-preference")
async def get_model_preference(
    project_id: Optional[int] = Query(None, description="当前项目 ID（融合模式下用于核验域归属）"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """读取当前登录用户自己的默认模型（未设置 = 跟随平台默认）。"""
    from services.platform_model_runtime import (
        PlatformModelError,
        build_platform_model_payload,
        is_platform_model_mode,
        resolve_verified_domain_id,
        user_can_manage_platform_models,
    )

    if is_platform_model_mode():
        try:
            domain_id = await resolve_verified_domain_id(
                db,
                project_id=project_id,
                user=current_user,
            )
        except PlatformModelError:
            domain_id = None
        return BaseResponse.ok(
            message="用户默认模型已返回",
            data=await build_platform_model_payload(
                domain_id,
                can_manage_models=user_can_manage_platform_models(current_user),
            ),
        )

    preference_id = await _user_default_model_config_id(db, current_user.id)
    config = await _user_default_model_config(db, current_user.id)
    return BaseResponse.ok(
        message="用户默认模型已返回",
        data=await _model_preference_payload(db, config, preference_id=preference_id),
    )


@model_preference_router.put("/model-preference")
async def update_model_preference(
    payload: ModelPreferenceUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """设置 / 清空**当前登录用户本人**的默认模型。

    权限口径：这是用户自己的偏好（不是平台配置），所以只要求登录用户本人，
    **不要求** `system.user.manage`（那是改全局默认/运行策略才需要的）。
    """
    from app.models import LLMConfig
    from services.platform_model_runtime import is_platform_model_mode

    if is_platform_model_mode():
        raise ForbiddenException(
            "融合部署模式下模型由平台按域统一管理，请在平台「系统设置 → 模型配置」中维护"
        )

    config = None
    if payload.model_config_id is not None:
        config = (
            await db.execute(select(LLMConfig).where(LLMConfig.id == int(payload.model_config_id)))
        ).scalar_one_or_none()
        if config is None:
            raise NotFoundException("LLMConfig", payload.model_config_id)
        if str(config.scene or "") != _CONVERSATION_MODEL_SCENE:
            raise BadRequestException(
                "只能把「通用大模型」设为你自己的默认模型；向量嵌入模型不能对话，轻量模型是平台内部角色"
            )
    await _set_user_default_model_config_id(
        db,
        current_user.id,
        int(config.id) if config is not None else None,
    )
    await db.commit()
    logger.info(
        "User default model updated: user=%s model_config_id=%s",
        current_user.id,
        int(config.id) if config is not None else None,
    )
    resolved = await _user_default_model_config(db, current_user.id)
    return BaseResponse.ok(
        message="用户默认模型已更新",
        data=await _model_preference_payload(
            db,
            resolved,
            preference_id=int(resolved.id) if resolved is not None else None,
        ),
    )


# 并进本模块的 `router`，让 `app/main.py` 里既有的 include_router 一起带上这两个端点。
router.routes.extend(model_preference_router.routes)



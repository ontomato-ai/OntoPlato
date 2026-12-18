"""Conversation title helpers for the unified AI runtime."""
from __future__ import annotations

import asyncio
from datetime import datetime
import re
from typing import Any, Dict, Optional
import uuid

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import AsyncSessionLocal
from app.log_config import get_logger
from app.models.ai_runtime import ConversationMessage, ConversationSession
from services.ai_runtime.event_store import persist_runtime_events
from services.ai_runtime.intent_markers import (
    TITLE_FALLBACK_LABEL,
    TITLE_MODULE_CLASSIFICATION_RULES,
)
from services.ai_runtime.llm_factory import build_langchain_llm_for_module
from services.tasks.celery_app import celery_app

logger = get_logger(__name__)

CONVERSATION_TITLE_TASK_NAME = "datagov.ai_runtime.generate_conversation_title"

_ACTIVE_TITLE_BACKGROUND_TASKS: dict[str, asyncio.Task] = {}
_ACTIVE_TITLE_BACKGROUND_TASKS_LOCK = asyncio.Lock()

_LEGACY_AUTO_GENERATED_TITLES = {
    "【数据接入】LLM结构化同步状态查询",
    "【AI工作台】LLM结构化同步状态查询",
    "【数据同步】数据同步状态查询",
    "【AI工作台】数据同步状态查询",
}

_LEGACY_AUTO_GENERATED_TITLE_PATTERN = re.compile(
    r"^.+\s*-\s*\d+\s*个(?:文档|文件|数据源|表|对象)$"
)

_LEGACY_SCHEDULED_TITLE_PATTERN = re.compile(
    r"^[\[【]定时任务[\]】]\s*.+$"
)

_SERIALIZED_INTERNAL_BLOCK_PATTERN = re.compile(
    r"[\[{].{0,80}['\"]type['\"]\s*:\s*['\"](?:think|thinking|reasoning|analysis|reasoning_content)",
    re.IGNORECASE,
)


def is_default_conversation_title(title: Optional[str]) -> bool:
    text = str(title or "").strip()
    return text in {"", "新对话", "未命名会话", "未命名对话"}


def fallback_conversation_title_from_user_content(
    content: Any,
    structured_payload: Optional[Dict[str, Any]] = None,
) -> str:
    text = re.sub(r"\s+", " ", str(content or "")).strip()
    if not text:
        return "新对话"
    first_sentence = re.split(r"[。！？!?；;，,]", text, maxsplit=1)[0].strip()
    summary = clean_conversation_title_summary(first_sentence or text)
    return summary or "新对话"


def clean_conversation_title_summary(value: Any) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    text = re.sub(r"^(请帮我|麻烦你|请你|帮我|请|我想|我要|我需要|麻烦|现在|可以|我刚|刚才|刚刚)?", "", text).strip()
    text = re.sub(r"^(上传了|上传|发了|提交了|导入了|接入了)", "", text).strip()
    text = re.sub(r"^(处理|完成|进行|执行|开始|帮忙)", "", text).strip()
    text = re.sub(r"\.(xlsx|xls|csv|json|parquet|pdf|docx?|txt|md|zip|sql)\b", "", text, flags=re.IGNORECASE)
    text = re.sub(r"(这个|这些|本轮|当前)?(文件|数据源|文档)$", "", text).strip()
    text = text.strip("，,。.!！?？；;：: ")
    if not text:
        return ""
    return normalize_conversation_title_suggestion(text, max_length=20)


def format_conversation_title_with_prefix(
    summary: Any,
    structured_payload: Optional[Dict[str, Any]] = None,
) -> str:
    summary_text = normalize_conversation_title_suggestion(summary, max_length=20)
    if not summary_text:
        return ""
    prefix = conversation_title_prefix_from_context(structured_payload)
    title = f"【{prefix}】{summary_text}" if prefix else summary_text
    return normalize_conversation_title_suggestion(title, max_length=36)


def conversation_title_payload_from_conversation(
    conversation: Optional[ConversationSession],
    structured_payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = dict(structured_payload or {}) if isinstance(structured_payload, dict) else {}
    page_context = payload.get("page_context") if isinstance(payload.get("page_context"), dict) else {}
    execution_context = payload.get("execution_context") if isinstance(payload.get("execution_context"), dict) else {}
    module = getattr(conversation, "module", None)
    if module:
        page_context = {**page_context, "module": page_context.get("module") or module}
        execution_context = {**execution_context, "module": execution_context.get("module") or module}
    if page_context:
        payload["page_context"] = page_context
    if execution_context:
        payload["execution_context"] = execution_context
    return payload


def conversation_title_prefix_from_context(structured_payload: Optional[Dict[str, Any]] = None) -> str:
    payload = structured_payload if isinstance(structured_payload, dict) else {}
    page_context = payload.get("page_context") if isinstance(payload.get("page_context"), dict) else {}
    execution_context = payload.get("execution_context") if isinstance(payload.get("execution_context"), dict) else {}
    values = " ".join(
        str(value or "").lower()
        for value in [
            page_context.get("module"),
            page_context.get("route_name"),
            page_context.get("routeName"),
            page_context.get("route_path"),
            page_context.get("routePath"),
            page_context.get("entity_type"),
            page_context.get("entityType"),
            execution_context.get("module"),
            execution_context.get("action"),
            execution_context.get("source"),
            execution_context.get("route_name"),
            execution_context.get("routeName"),
            execution_context.get("route_path"),
            execution_context.get("routePath"),
            execution_context.get("entity_type"),
            execution_context.get("entityType"),
            execution_context.get("tool_key"),
            execution_context.get("skill_key"),
        ]
    )
    for label, markers in TITLE_MODULE_CLASSIFICATION_RULES:
        if any(token in values for token in markers):
            return label
    return TITLE_FALLBACK_LABEL


def conversation_title_can_be_replaced_by_ai(
    title: Optional[str],
    user_content: Any,
    structured_payload: Optional[Dict[str, Any]] = None,
) -> bool:
    text = str(title or "").strip()
    raw_text = re.sub(r"\s+", " ", str(user_content or "")).strip()
    legacy_first_sentence = normalize_conversation_title_suggestion(
        re.split(r"[。！？!?；;]", raw_text, maxsplit=1)[0].strip() if raw_text else "",
    )
    return (
        is_default_conversation_title(text)
        or is_malformed_conversation_title(text)
        or text in _LEGACY_AUTO_GENERATED_TITLES
        or bool(_LEGACY_AUTO_GENERATED_TITLE_PATTERN.match(text))
        or bool(_LEGACY_SCHEDULED_TITLE_PATTERN.match(text))
        or (legacy_first_sentence and text == legacy_first_sentence)
        or text == fallback_conversation_title_from_user_content(user_content)
        or text == fallback_conversation_title_from_user_content(user_content, structured_payload)
        or text == format_conversation_title_with_prefix(
            clean_conversation_title_summary(legacy_first_sentence or raw_text),
            structured_payload,
        )
    )


def is_malformed_conversation_title(title: Any) -> bool:
    return bool(_SERIALIZED_INTERNAL_BLOCK_PATTERN.search(str(title or "")))


def normalize_conversation_title_suggestion(value: Any, max_length: int = 28) -> str:
    if isinstance(value, str) and is_malformed_conversation_title(value):
        return ""
    text = re.sub(r"\s+", " ", _visible_title_text(value)).strip()
    text = text.strip("\"'“”‘’`「」『』《》")
    if not text:
        return ""
    return text[:max_length]


def _visible_title_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return "".join(_visible_title_text(item) for item in value)

    block_type = str(_read_title_block_value(value, "type") or "").strip().lower()
    if block_type in {"think", "thinking", "reasoning", "analysis", "reasoning_content"}:
        return ""
    if block_type and block_type not in {"text", "output_text", "input_text", "markdown"}:
        return ""

    for key in ("text", "content", "output_text", "input_text"):
        content = _read_title_block_value(value, key)
        if content is not None and content is not value:
            visible = _visible_title_text(content)
            if visible:
                return visible
    return str(value) if isinstance(value, (int, float, bool)) else ""


def _read_title_block_value(value: Any, key: str) -> Any:
    if isinstance(value, dict):
        return value.get(key)
    return getattr(value, key, None)


async def suggest_conversation_title(
    llm_model: Any,
    *,
    user_content: str,
    assistant_text: str,
    structured_payload: Optional[Dict[str, Any]] = None,
) -> str:
    source_text = f"第一条用户消息：{str(user_content or '').strip()}".strip()
    if not llm_model or not source_text:
        return ""
    response = await llm_model.ainvoke([
        {
            "role": "system",
            "content": (
                "你负责为 AI 工作台会话生成短标题。"
                "只根据第一条用户消息判断标题，不要参考页面、TAB、路由、当前模块或执行上下文。"
                "只输出标题本身，不要解释。标题使用中文。"
                # 用户 2026-09-30：**去掉【分类】前缀要求** —— 左栏会话列表很窄，
                # 再加一个 4 字分类前缀会把标题挤成几个字；只保留语义摘要本身。
                "标题要短，用一句话概括用户要处理的主要任务；"
                "**不要添加任何分类前缀、方括号或【】标记**，直接输出摘要，例如：识别客户订单模型、查询数据同步状态。"
                "不要包含换行、引号、句号，不要臆造对话中没有的信息。"
                "如果用户是在询问状态、进度、是否完成或是否成功，标题只能描述查询意图，"
                "不得包含已完成、未完成、尚未完成、失败、成功等未经工具确认的状态结论。"
            ),
        },
        {"role": "user", "content": source_text[:4000]},
    ])
    title = normalize_conversation_title_suggestion(getattr(response, "content", response), max_length=20)
    return title


def apply_immediate_conversation_title(
    conversation: ConversationSession,
    *,
    user_content: str,
    structured_payload: Optional[Dict[str, Any]] = None,
) -> bool:
    if not is_default_conversation_title(conversation.title):
        return False
    title_payload = conversation_title_payload_from_conversation(conversation, structured_payload)
    title = fallback_conversation_title_from_user_content(user_content, title_payload)
    if not title or title == str(conversation.title or "").strip():
        return False
    conversation.title = title
    conversation.updated_at = datetime.now()
    return True


async def ensure_conversation_title_after_user_message(
    db: AsyncSession,
    *,
    conversation: ConversationSession,
    user_content: str,
    structured_payload: Optional[Dict[str, Any]] = None,
) -> bool:
    """Generate the conversation title immediately after the first user message is saved."""
    first_message_result = await db.execute(
        select(ConversationMessage)
        .where(
            ConversationMessage.conversation_pk_id == conversation.id,
            ConversationMessage.role == "user",
        )
        .order_by(ConversationMessage.created_at.asc(), ConversationMessage.id.asc())
        .limit(1)
    )
    first_message = first_message_result.scalar_one_or_none()
    first_user_content = str(getattr(first_message, "content", None) or user_content or "").strip()
    first_payload = getattr(first_message, "structured_payload", None)
    if not isinstance(first_payload, dict):
        first_payload = structured_payload
    if not conversation_title_can_be_replaced_by_ai(
        conversation.title,
        first_user_content,
        first_payload,
    ):
        return False
    title_before_generation = conversation.title
    from services.platform_model_runtime import PlatformModelError

    try:
        llm_model = await build_langchain_llm_for_module(
            db,
            conversation.module or "general_ai",
            project_id=conversation.project_id or 0,
            model_scene="lightweight",
        )
    except PlatformModelError as exc:
        logger.info(
            "Skipping AI title generation because platform model is unavailable: %s",
            exc,
        )
        llm_model = None
    suggested_title = await suggest_conversation_title(
        llm_model,
        user_content=first_user_content,
        assistant_text="",
        structured_payload=first_payload,
    )
    if not suggested_title:
        suggested_title = fallback_conversation_title_from_user_content(first_user_content)
    if not suggested_title or suggested_title == str(title_before_generation or "").strip():
        return False
    update_result = await db.execute(
        update(ConversationSession)
        .where(
            ConversationSession.id == conversation.id,
            ConversationSession.title == title_before_generation,
        )
        .values(title=suggested_title, updated_at=datetime.now())
        .execution_options(synchronize_session="fetch")
    )
    if int(getattr(update_result, "rowcount", 0) or 0) != 1:
        return False
    conversation.title = suggested_title
    return True


async def run_conversation_title_generation(
    *,
    conversation_id: str,
    user_content: str,
    source_message_id: str = "",
    structured_payload: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Generate and persist one title; safe to retry because user titles are protected."""
    async with AsyncSessionLocal() as title_db:
        result = await title_db.execute(
            select(ConversationSession).where(ConversationSession.conversation_id == conversation_id)
        )
        conversation = result.scalar_one_or_none()
        if conversation is None:
            return {"conversation_id": conversation_id, "status": "skipped", "reason": "not_found"}
        if await ensure_conversation_title_after_user_message(
            title_db,
            conversation=conversation,
            user_content=user_content,
            structured_payload=structured_payload,
        ):
            event = {
                "event_type": "conversation_title_updated",
                "conversation_title": conversation.title,
                "summary": "会话标题已生成",
                "event_id": f"evt_title_{uuid.uuid4().hex[:16]}",
                "visibility": "user_safe",
                "source_message_id": source_message_id or None,
            }
            await persist_runtime_events(
                title_db,
                conversation_id=conversation.conversation_id,
                project_id=conversation.project_id,
                module=conversation.module or "general_ai",
                message_id=source_message_id,
                events=[event],
            )
            await title_db.commit()
            return {
                "conversation_id": conversation_id,
                "status": "updated",
                "conversation_title": conversation.title,
            }
        await title_db.rollback()
        return {"conversation_id": conversation_id, "status": "skipped", "reason": "not_replaceable"}


async def _run_conversation_title_background_task(
    *,
    conversation_id: str,
    user_content: str,
    source_message_id: str = "",
    structured_payload: Optional[Dict[str, Any]] = None,
) -> None:
    try:
        await run_conversation_title_generation(
            conversation_id=conversation_id,
            user_content=user_content,
            source_message_id=source_message_id,
            structured_payload=structured_payload,
        )
    except Exception as exc:
        logger.warning(
            "[AI Runtime] background conversation title generation failed conversation=%s: %s",
            conversation_id,
            exc,
        )
    finally:
        async with _ACTIVE_TITLE_BACKGROUND_TASKS_LOCK:
            task = _ACTIVE_TITLE_BACKGROUND_TASKS.get(conversation_id)
            if task is asyncio.current_task():
                _ACTIVE_TITLE_BACKGROUND_TASKS.pop(conversation_id, None)


async def schedule_conversation_title_generation(
    *,
    conversation_id: str,
    user_content: str,
    source_message_id: str = "",
    structured_payload: Optional[Dict[str, Any]] = None,
) -> None:
    if not str(user_content or "").strip():
        return
    task_payload = {
        "conversation_id": conversation_id,
        "user_content": user_content,
        "source_message_id": source_message_id,
        "structured_payload": structured_payload,
    }
    if str(settings.AI_RUNTIME_EXECUTION_BACKEND or "local").strip().lower() == "celery":
        if celery_app is None:
            logger.error(
                "[AI Runtime] conversation title task was not submitted because Celery is unavailable "
                "conversation=%s",
                conversation_id,
            )
            return
        try:
            submitted_task = await asyncio.to_thread(
                celery_app.send_task,
                CONVERSATION_TITLE_TASK_NAME,
                kwargs=task_payload,
                queue=celery_app.conf.task_default_queue,
            )
            logger.info(
                "[AI Runtime] conversation title task submitted conversation=%s task_id=%s queue=%s",
                conversation_id,
                str(getattr(submitted_task, "id", "") or "-"),
                celery_app.conf.task_default_queue,
            )
        except Exception:
            logger.exception(
                "[AI Runtime] conversation title task submission failed conversation=%s",
                conversation_id,
            )
        return
    async with _ACTIVE_TITLE_BACKGROUND_TASKS_LOCK:
        existing = _ACTIVE_TITLE_BACKGROUND_TASKS.get(conversation_id)
        if existing and not existing.done():
            return
        _ACTIVE_TITLE_BACKGROUND_TASKS[conversation_id] = asyncio.create_task(
            _run_conversation_title_background_task(
                conversation_id=conversation_id,
                user_content=user_content,
                source_message_id=source_message_id,
                structured_payload=structured_payload,
            ),
            name=f"conversation-title:{conversation_id}",
        )


async def schedule_conversation_title_for_user_message(
    *,
    conversation: Any,
    user_content: str,
    source_message_id: str = "",
    structured_payload: Optional[Dict[str, Any]] = None,
) -> None:
    """Single title-scheduling entry shared by every conversation entry point.

    Payload derivation lives here once: callers either pass the message
    payload explicitly or fall back to the conversation-derived payload, so
    create / add-message / stream cannot drift apart.
    """
    payload = (
        dict(structured_payload)
        if structured_payload is not None
        else conversation_title_payload_from_conversation(conversation)
    )
    await schedule_conversation_title_generation(
        conversation_id=str(getattr(conversation, "conversation_id", "") or ""),
        user_content=user_content,
        source_message_id=source_message_id or "",
        structured_payload=payload or {},
    )

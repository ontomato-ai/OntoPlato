"""Persistent runtime event store for AI workbench replay."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from dataclasses import asdict, is_dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_runtime import ConversationSession, ConversationTimelineEvent
from app.time_utils import local_now, local_now_iso


RUNTIME_EVENT_STAGE = "ai_runtime"
MAX_TIMELINE_SEQUENCE = 2_147_483_647
MAX_TIMELINE_STRING_LENGTH = 4000
MAX_TIMELINE_CONTEXT_STRING_LENGTH = 1200
MAX_TIMELINE_COLLECTION_ITEMS = 80
MAX_TIMELINE_DEPTH = 8
SENSITIVE_LARGE_KEYS = {
    "args",
    "input",
    "raw",
    "raw_response",
    "content",
    "delta",
    "text",
    "value",
}
SENSITIVE_PARENT_KEYS = {
    "args",
    "input",
    "raw",
    "raw_response",
    "result_payload",
    "data",
    "content",
}
USER_VISIBLE_TEXT_KEYS = {
    "assistant_message",
    "content",
    "contract_summary",
    "delta",
    "final_summary",
    "message",
    "summary",
}
ASSISTANT_TEXT_SUBTREE_KEYS = {
    "assistant_message",
    "content",
    "delta",
    "summary",
}
PRESERVED_USER_OUTPUT_TEXT_KEYS = ASSISTANT_TEXT_SUBTREE_KEYS | USER_VISIBLE_TEXT_KEYS


def _json_safe(value: Any) -> Any:
    return _timeline_json_safe(value)


def _timeline_json_safe(
    value: Any,
    *,
    key: str = "",
    depth: int = 0,
    large_context: bool = False,
    preserve_assistant_text: bool = False,
    assistant_text_subtree: bool = False,
) -> Any:
    if depth > MAX_TIMELINE_DEPTH:
        return {"truncated": True, "reason": "max_depth"}
    if depth == 0 and isinstance(value, Mapping):
        preserve_assistant_text = (
            str(value.get("event_type") or value.get("type") or "").strip()
            in {"assistant_message_delta", "done"}
        )
    current_assistant_text_subtree = (
        assistant_text_subtree
        or (
            preserve_assistant_text
            and depth == 1
            and key in PRESERVED_USER_OUTPUT_TEXT_KEYS
        )
    )
    current_large_context = large_context or (
        key in SENSITIVE_PARENT_KEYS and not current_assistant_text_subtree
    )
    if is_dataclass(value):
        return _timeline_json_safe(
            asdict(value),
            key=key,
            depth=depth + 1,
            large_context=current_large_context,
            preserve_assistant_text=preserve_assistant_text,
            assistant_text_subtree=current_assistant_text_subtree,
        )
    if isinstance(value, Mapping):
        return {
            str(item_key): _timeline_json_safe(
                item,
                key=str(item_key),
                depth=depth + 1,
                large_context=current_large_context,
                preserve_assistant_text=preserve_assistant_text,
                assistant_text_subtree=current_assistant_text_subtree,
            )
            for item_key, item in value.items()
        }
    if isinstance(value, dict):
        return {
            str(item_key): _timeline_json_safe(
                item,
                key=str(item_key),
                depth=depth + 1,
                large_context=current_large_context,
                preserve_assistant_text=preserve_assistant_text,
                assistant_text_subtree=current_assistant_text_subtree,
            )
            for item_key, item in value.items()
        }
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        clipped = items[:MAX_TIMELINE_COLLECTION_ITEMS]
        result = [
            _timeline_json_safe(
                item,
                key=key,
                depth=depth + 1,
                large_context=current_large_context,
                preserve_assistant_text=preserve_assistant_text,
                assistant_text_subtree=current_assistant_text_subtree,
            )
            for item in clipped
        ]
        if len(items) > len(clipped):
            result.append({"truncated": True, "omitted_count": len(items) - len(clipped)})
        return result
    if isinstance(value, Decimal):
        # Match Pydantic's Decimal JSON mode: exact text, never IEEE754 rounding.
        # The source field schema retains the numeric type independently.
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if hasattr(value, "model_dump"):
        try:
            return _timeline_json_safe(
                value.model_dump(),
                key=key,
                depth=depth + 1,
                large_context=current_large_context,
                preserve_assistant_text=preserve_assistant_text,
                assistant_text_subtree=current_assistant_text_subtree,
            )
        except Exception:
            pass
    if hasattr(value, "dict"):
        try:
            return _timeline_json_safe(
                value.dict(),
                key=key,
                depth=depth + 1,
                large_context=current_large_context,
                preserve_assistant_text=preserve_assistant_text,
                assistant_text_subtree=current_assistant_text_subtree,
            )
        except Exception:
            pass
    if hasattr(value, "__dict__") and value.__class__.__module__.startswith(("langgraph", "langchain", "deepagents")):
        return {
            "type": value.__class__.__name__,
            "repr": str(value),
        }
    if isinstance(value, str):
        return _timeline_safe_string(
            value,
            key=key,
            large_context=current_large_context,
            preserve_full_text=current_assistant_text_subtree,
        )
    if value is None or isinstance(value, (int, float, bool)):
        return value
    if hasattr(value, "__dict__"):
        return {
            "type": value.__class__.__name__,
            "repr": str(value),
        }
    return value


def _timeline_safe_string(
    value: str,
    *,
    key: str = "",
    large_context: bool = False,
    preserve_full_text: bool = False,
) -> Any:
    text = value.replace("\x00", "")
    has_control = any((ord(ch) < 32 and ch not in "\r\n\t") for ch in text)
    looks_binary = (
        text.startswith("PK\x03\x04")
        or text.startswith("\ufffd")
        or sum(1 for ch in text[:512] if ord(ch) < 32 and ch not in "\r\n\t") >= 3
    )
    if looks_binary or has_control:
        return {
            "truncated": True,
            "reason": "binary_or_control_text",
            "length": len(value),
            "preview": _plain_preview(text),
        }
    if preserve_full_text:
        return text
    length_limit = MAX_TIMELINE_CONTEXT_STRING_LENGTH if large_context or key in SENSITIVE_LARGE_KEYS else MAX_TIMELINE_STRING_LENGTH
    if len(text) > length_limit:
        if key in USER_VISIBLE_TEXT_KEYS and not large_context:
            return _plain_preview(text, limit=length_limit) + "\n\n[内容过长，已截断]"
        return {
            "truncated": True,
            "reason": "large_text",
            "length": len(text),
            "preview": _plain_preview(text),
        }
    return text


def _plain_preview(text: str, limit: int = 500) -> str:
    return "".join(ch if ch in "\r\n\t" or ord(ch) >= 32 else " " for ch in text[:limit])


def _event_sequence(event: Dict[str, Any], fallback: int) -> int:
    value = event.get("sequence")
    if value is None:
        value = event.get("step_index")
    try:
        sequence = int(value)
    except (TypeError, ValueError):
        return fallback
    if sequence < 0 or sequence > MAX_TIMELINE_SEQUENCE:
        return fallback
    return sequence


def _event_timestamp(event: Dict[str, Any]) -> str:
    value = event.get("timestamp") or event.get("event_time") or event.get("created_at")
    if isinstance(value, datetime):
        return value.isoformat()
    if value:
        return str(value)
    return local_now_iso()


def _normalize_runtime_event(
    event: Dict[str, Any],
    *,
    conversation_id: str,
    project_id: Optional[int],
    module: str,
    message_id: str,
    sequence: int,
) -> Dict[str, Any]:
    payload = dict(event or {})
    payload["conversation_id"] = conversation_id
    payload["module"] = module
    payload["source_message_id"] = str(
        payload.get("source_message_id") or message_id or payload.get("message_id") or ""
    )
    payload["parent_message_id"] = str(
        payload.get("parent_message_id") or payload.get("source_message_id") or message_id or ""
    )
    if not payload.get("message_id"):
        payload["message_id"] = message_id
    payload["sequence"] = sequence
    payload["timestamp"] = _event_timestamp(payload)
    payload.setdefault("visibility", "user_safe")
    payload.setdefault("event_type", payload.get("type") or "runtime_event")
    payload.setdefault("event_id", f"evt_{uuid.uuid4().hex[:16]}")
    if project_id is not None:
        payload["project_id"] = project_id
    return _json_safe(payload)


def _runtime_event_to_timeline_data(payload: Dict[str, Any]) -> Dict[str, Any]:
    """把 Harness Runtime 事件按新协议原样写入时间线表。"""
    event_type = str(payload.get("event_type") or payload.get("type") or "runtime_event")
    data = dict(payload)
    data["event_type"] = event_type
    return _json_safe(data)


def _execution_status_from_event(payload: Dict[str, Any]) -> Optional[str]:
    event_type = str(payload.get("event_type") or payload.get("type") or "")
    if event_type == "error":
        return "ended"
    if event_type != "done":
        return None
    return "ended"


async def persist_runtime_events(
    db: AsyncSession,
    *,
    conversation_id: str,
    project_id: Optional[int] = None,
    module: str = "default",
    message_id: str = "",
    events: Iterable[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Append user-safe runtime events to conversation_timeline_events."""

    visible_events = [
        event
        for event in events
        if isinstance(event, dict)
        and event.get("visibility") in (None, "user_safe")
    ]
    if not visible_events:
        return []

    persisted: List[Dict[str, Any]] = []
    result = await db.execute(
        select(func.max(ConversationTimelineEvent.sequence)).where(
            ConversationTimelineEvent.conversation_id == conversation_id,
        )
    )
    max_sequence = int(result.scalar_one_or_none() or 0)

    explicit_base_ids = {
        str(event.get("event_id"))[:92]
        for event in visible_events
        if str(event.get("event_id") or "").strip()
    }
    existing_ids: set[str] = set()
    if explicit_base_ids:
        event_id_column = ConversationTimelineEvent.event_data["event_id"].as_string()
        collision_predicates = []
        for base_event_id in explicit_base_ids:
            collision_predicates.extend(
                (
                    event_id_column == base_event_id,
                    event_id_column.startswith(f"{base_event_id}:", autoescape=True),
                )
            )
        existing_result = await db.execute(
            select(event_id_column).where(
                ConversationTimelineEvent.conversation_id == conversation_id,
                or_(*collision_predicates),
            )
        )
        existing_ids = {
            str(value)
            for value in existing_result.scalars().all()
            if str(value or "").strip()
        }
    batch_ids = set()
    next_sequence = max_sequence
    for event in visible_events:
        requested_sequence = _event_sequence(event, fallback=0)
        sequence = requested_sequence if requested_sequence > next_sequence else next_sequence + 1
        if sequence > MAX_TIMELINE_SEQUENCE:
            sequence = next_sequence + 1
        next_sequence = sequence
        payload = _normalize_runtime_event(
            event,
            conversation_id=conversation_id,
            project_id=project_id,
            module=module,
            message_id=message_id,
            sequence=sequence,
        )
        base_event_id = str(payload["event_id"])[:92]
        event_id = base_event_id
        suffix = 1
        while event_id in existing_ids or event_id in batch_ids:
            suffix += 1
            event_id = f"{base_event_id}:{suffix}"[:100]
        payload["event_id"] = event_id
        batch_ids.add(event_id)
        db.add(
            ConversationTimelineEvent(
                conversation_id=conversation_id,
                message_id=message_id or None,
                sequence=sequence,
                event_type=str(payload.get("event_type") or "runtime_event")[:120],
                event_data=_runtime_event_to_timeline_data(payload),
                visibility=str(payload.get("visibility") or "user_safe")[:20],
            )
        )
        persisted.append(payload)
    if persisted:
        terminal_status = None
        terminal_summary = None
        for payload in persisted:
            status = _execution_status_from_event(payload)
            if status:
                terminal_status = status
                terminal_summary = (
                    payload.get("contract_summary")
                    or payload.get("final_summary")
                    or payload.get("assistant_message")
                    or payload.get("summary")
                    or payload.get("message")
                    or payload.get("content")
                )
        if terminal_status:
            values = {
                "last_execution_status": terminal_status,
                "last_message_at": local_now(),
                "updated_at": local_now(),
            }
            if terminal_summary:
                values["current_summary"] = str(terminal_summary)
            await db.execute(
                update(ConversationSession)
                .where(ConversationSession.conversation_id == conversation_id)
                .values(**values)
            )
        await db.flush()
    return persisted

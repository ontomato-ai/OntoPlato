"""Timeline events persistence for conversation_timeline_events table."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_agent_run import AIAgentRun
from app.models.ai_runtime import ConversationSession
from services.ai_runtime.run_lifecycle import TERMINAL_STATUSES
from app.models.ai_runtime import ConversationTimelineEvent
from services.ai_runtime.runtime_display_projector import (
    RuntimeDisplayProjector,
    sanitize_user_visible_runtime_payload,
)
from services.ai_runtime.runtime_event_catalog import PROJECTION_VERSION, VISIBLE_RUNTIME_EVENTS
from services.ai_runtime.runtime_event_log import (
    close_orphan_running_tools as _log_close_orphan_running_tools,
    sanitize_legacy_assistant_stream_items as _log_sanitize_legacy_assistant_stream_items,
)


_DISPLAY_PROJECTOR = RuntimeDisplayProjector()


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    return value


async def list_timeline_items(
    db: AsyncSession,
    *,
    conversation_id: str,
    message_id: str = "",
    after_sequence: int = 0,
    limit: int = 200,
    view: str = "display",
    before_sequence: int = 0,
    tail: bool = False,
) -> Dict[str, Any]:
    """查询 TimelineItem 列表。

    Args:
        db: 数据库会话
        conversation_id: 对话 ID
        message_id: 消息 ID（可选）
        after_sequence: 只返回 sequence > after_sequence 的事件
        limit: 最大返回数量
        view: display / raw
        before_sequence: 只返回 sequence < before_sequence 的事件（向上翻页用；0 = 不限）
        tail: True 时返回**最近一窗**（长会话首屏只加载最近记录，2026-09-30 用户要求）

    Returns:
        包含 items 和分页信息的字典；`has_earlier` 表示本窗之前还有更早事件，
        `first_sequence` 是本窗最旧事件的 sequence（供前端继续向上翻页）。
    """
    capped_limit = max(1, min(int(limit or 200), 500))
    # 直接调用 endpoint 函数（契约测试常见）时，FastAPI 的 Query(...) 默认值会原样传进来，
    # 不能直接参与比较；统一归一成 int > 0 / bool，缺省按"不启用"处理。
    def _as_int(value: Any, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    after_sequence = _as_int(after_sequence)
    before_sequence = _as_int(before_sequence)
    tail = bool(tail) if isinstance(tail, bool) else _as_int(tail) > 0

    filters = [
        ConversationTimelineEvent.conversation_id == conversation_id,
    ]
    if message_id:
        filters.append(ConversationTimelineEvent.message_id == message_id)
    if after_sequence > 0:
        filters.append(ConversationTimelineEvent.sequence > after_sequence)
    if before_sequence > 0:
        filters.append(ConversationTimelineEvent.sequence < before_sequence)

    # 向上翻页（tail 最近一窗 / before_sequence 更早一窗）都要"紧邻边界的最近 limit 条"：
    # 倒序取窗口再翻回升序；顺序窗口才是 after_sequence 的向前翻页。
    descending_window = bool(tail or before_sequence > 0)
    if descending_window:
        result = await db.execute(
            select(ConversationTimelineEvent)
            .where(*filters)
            .order_by(ConversationTimelineEvent.sequence.desc())
            .limit(capped_limit)
        )
        rows = list(reversed(result.scalars().all()))
    else:
        result = await db.execute(
            select(ConversationTimelineEvent)
            .where(*filters)
            .order_by(ConversationTimelineEvent.sequence.asc())
            .limit(capped_limit)
        )
        rows = result.scalars().all()

    # Title generation is persisted as a metadata event and intentionally does
    # not become a chat bubble. Return the current session title alongside the
    # replay page so reconnecting clients can project it into their list/header
    # even when the title task finishes after the model stream has ended.
    title_result = await db.execute(
        select(ConversationSession.title).where(
            ConversationSession.conversation_id == conversation_id
        )
    )
    conversation_title = str(title_result.scalar_one_or_none() or "").strip()

    raw_items: List[Dict[str, Any]] = []
    for row in rows:
        event_data = dict(row.event_data or {})
        event_data.setdefault("event_type", row.event_type)
        event_data.setdefault("conversation_id", row.conversation_id)
        event_data.setdefault("message_id", row.message_id)
        event_data.setdefault("source_message_id", row.message_id)
        event_data.setdefault("parent_message_id", event_data.get("source_message_id") or row.message_id)
        event_data["sequence"] = row.sequence
        event_data.setdefault("visibility", row.visibility)
        event_data.setdefault("created_at", row.created_at.isoformat() if row.created_at else None)
        event_data.setdefault("timestamp", row.created_at.isoformat() if row.created_at else None)
        raw_items.append(event_data)

    raw_next_sequence = after_sequence
    if raw_items:
        raw_next_sequence = max(int(item.get("sequence") or raw_next_sequence) for item in raw_items)

    normalized_view = str(view or "display").lower()
    if normalized_view not in {"display", "raw"}:
        normalized_view = "display"
    safe_raw_items = _sanitize_legacy_assistant_stream_items(raw_items)
    if normalized_view == "raw":
        items = [sanitize_user_visible_runtime_payload(item) for item in safe_raw_items]
    else:
        display_source_items = await _close_terminal_turn_tools(db, conversation_id, safe_raw_items)
        items = _DISPLAY_PROJECTOR.project(display_source_items)

    next_sequence = after_sequence
    if normalized_view == "raw":
        next_sequence = raw_next_sequence
    elif raw_items:
        next_sequence = raw_next_sequence
    elif items:
        next_sequence = max(int(item.get("sequence") or next_sequence) for item in items)

    first_sequence = 0
    if raw_items:
        first_sequence = min(int(item.get("sequence") or 0) for item in raw_items)
    # 用户 2026-09-30：原实现用"本页是否填满"来**猜**前面还有更早的事件（注释写着省一次查询），
    # 但当会话事件数**恰好等于一页**时会误判为"还有更早" —— 真机表现：
    # conv_e998635116c9 / conv_bf9273598bbe 明明默认已把内容加载完，却仍显示「加载更早的记录」按钮。
    # 改为**真实存在性判断**：是否存在比本窗最旧 sequence 更早的事件（按 sequence 索引，代价极小）。
    # 用户 2026-09-30：「还有更早」的口径必须是**还有更早的轮次（消息）**，而不是"还有更早的事件"。
    # 轮次由消息锚定；一条消息会拆成很多条事件（增量/工具/元数据），首屏窗口常常**从某条消息的中途**开始，
    # 此时更早的事件其实属于**已经在屏幕上的那条消息**，点「加载更早」看不到任何新内容
    # （真机：conv_e998635116c9 共 457 条事件、首屏 187 条，但可见轮次只有 8 个且已全部显示）。
    # 判据：本窗最旧事件所属的 message_id 是否等于会话最早事件的 message_id —— 不同才说明前面还有更早的消息/轮次。
    #
    # 用户 2026-10-16（真机 conv_22158315e9c3，会话 1537 条事件 / 12 条消息，回显只剩最后 2 个轮次）：
    # 原实现拿"**会话最早事件**的 message_id"做比较，并用 `bool(oldest_message_id)` 兜底 ——
    # 而这条会话最早的事件是 `attachment_batch_uploaded`（用户一次性上传 49 个附件）这类
    # **message_id 为空**的管线事件 ⇒ 判据直接为假、`has_earlier` 永远是 False
    # ⇒ 前端永远不会再点"加载更早"，前面 5 个轮次根本加载不到（表现为"回显丢了很多信息"）。
    #
    # 改成**同口径比较**：看"本窗之前是否还有属于**别的轮次**的事件"（不是只看紧邻的那一条）。
    #  · 本窗最旧事件取它的 message_id；为空就顺延到窗内第一条非空 message_id；
    #  · 再查本窗之前（sequence < first_sequence）是否存在 message_id **不同**的事件 ⇒ 还有更早的轮次；
    #  · 只看紧邻一条会漏：窗口常常从最后一轮的中途开始，紧邻那条同属最后一轮，
    #    但更远处其实还有别的轮次（真机 conv_22158315e9c3：窗口在 msg_40738cd66179 中间，
    #    前面还有 msg_e4411163e08f / msg_e648f934a74a / msg_895d0ce269f0 三个轮次没加载）。
    has_earlier = False
    if descending_window and raw_items and first_sequence > 0:
        window_first_message_id = next(
            (
                str(item.get("message_id") or "").strip()
                for item in raw_items
                if str(item.get("message_id") or "").strip()
            ),
            "",
        )
        if window_first_message_id:
            earlier_probe = await db.execute(
                select(ConversationTimelineEvent.id)
                .where(
                    ConversationTimelineEvent.conversation_id == conversation_id,
                    ConversationTimelineEvent.sequence < first_sequence,
                    ConversationTimelineEvent.message_id.isnot(None),
                    ConversationTimelineEvent.message_id != "",
                    ConversationTimelineEvent.message_id != window_first_message_id,
                )
                .limit(1)
            )
            has_earlier = earlier_probe.scalar_one_or_none() is not None
        else:
            # 窗内全是 message_id 为空的管线事件：只要有更早的事件就允许继续往前翻（宁多给一次按钮）
            earliest_probe = await db.execute(
                select(ConversationTimelineEvent.id)
                .where(
                    ConversationTimelineEvent.conversation_id == conversation_id,
                    ConversationTimelineEvent.sequence < first_sequence,
                )
                .limit(1)
            )
            has_earlier = earliest_probe.scalar_one_or_none() is not None
    if descending_window:
        # 向上取窗时窗口之后没有更新的东西：向前翻页语义下 has_more 必须是 False，
        # 否则前端 replay 循环会把它当成"还有更多"继续往后拉。
        has_more = False
    else:
        has_more = len(raw_items) == capped_limit

    return {
        "conversation_id": conversation_id,
        "message_id": message_id or None,
        "conversation_title": conversation_title or None,
        # P1-3: every page is stamped with the display-projection version so
        # clients can detect a projection-contract change and re-derive their
        # cached projection instead of merging stale local items.
        "projection_version": PROJECTION_VERSION,
        "items": items,
        "next_sequence": next_sequence,
        "has_more": has_more,
        "has_earlier": has_earlier,
        "first_sequence": first_sequence,
        "view": normalized_view,
    }


async def _close_terminal_turn_tools(
    db: AsyncSession, conversation_id: str, items: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    # 查询本页工具所属轮次的事实。会话摘要可能描述另一轮，不能据此补写工具终态。
    starts = {
        str(item.get("source_message_id") or item.get("message_id") or ""): int(item.get("sequence") or 0)
        for item in items
        if item.get("event_type") == "tool_call_started" and item.get("tool_call_id")
    }
    starts.pop("", None)
    if not starts:
        return items

    events = await db.execute(
        select(ConversationTimelineEvent.event_type, ConversationTimelineEvent.message_id,
               ConversationTimelineEvent.sequence, ConversationTimelineEvent.event_data["tool_call_id"].as_string())
        .where(
            ConversationTimelineEvent.conversation_id == conversation_id,
            ConversationTimelineEvent.message_id.in_(starts),
            ConversationTimelineEvent.event_type.in_(("done", "error", "tool_call_finished", "tool_call_failed")),
        )
    )
    terminal_sources = set()
    finished_calls = set()
    for event_type, source, sequence, call_id in events.all():
        if event_type in {"done", "error"} and sequence > starts[source]:
            terminal_sources.add(source)
        elif call_id:
            finished_calls.add((source, call_id))

    runs = await db.execute(
        select(AIAgentRun.source_message_id, AIAgentRun.status)
        .where(AIAgentRun.conversation_id == conversation_id,
               AIAgentRun.source_message_id.in_(starts),
               AIAgentRun.agent_role == "primary", AIAgentRun.parent_agent_run_id.is_(None))
        .order_by(AIAgentRun.id.desc())
    )
    latest_status = {}
    for source, status in runs.all():
        latest_status.setdefault(source, status)
    for source, status in latest_status.items():
        if status not in TERMINAL_STATUSES:
            terminal_sources.discard(source)
        elif status in {"cancelled", "failed", "timed_out"}:
            terminal_sources.add(source)
    return _close_orphan_running_tools(
        items, terminal_source_message_ids=terminal_sources, finished_tool_calls=finished_calls,
    )


def _sanitize_legacy_assistant_stream_items(
    items: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Thin adapter over the shared log substrate (runtime_event_log)."""
    return _log_sanitize_legacy_assistant_stream_items(items)


def _close_orphan_running_tools(
    items: List[Dict[str, Any]], *, terminal_source_message_ids: Optional[set[str]] = None,
    finished_tool_calls: Optional[set[tuple[str, str]]] = None,
) -> List[Dict[str, Any]]:
    return _log_close_orphan_running_tools(
        items, terminal_source_message_ids=terminal_source_message_ids,
        finished_tool_calls=finished_tool_calls,
    )





"""Single runtime event log substrate (P0-1).

One conversation owns exactly one append-only log: the
conversation_timeline_events table.  The write path is
event_store.persist_runtime_events; the replay/read path is
timeline_store.list_timeline_items.  Both stores remain thin adapters so
existing call sites and contract tests keep working, while the pure
derivations, orphan handling and invariant checks shared by replay, model
history cross-checks and tests live here once.

Derivation rules:

* assistant text is DERIVED from assistant_message_delta events ordered by
  sequence — never stored as a parallel copy;
* tool lifecycle is DERIVED from tool_call_started/finished/failed pairs;
* display items are DERIVED by RuntimeDisplayProjector, not persisted twice.

Invariants:

* sequences are monotonic and unique per conversation;
* every assistant_message_delta emitted between the first and last delta of
  one source message is present in the log (no gaps) — a streamed delta that
  never reaches the log is a model-visible fact that replay could not
  reconstruct, which this check makes fail loudly;
* a conversation carries at most one terminal (done/error) event.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Set

from services.ai_runtime.message_content import split_legacy_reasoning_stream_buffer
from services.ai_runtime.runtime_event_catalog import (
    EVENT_TYPE_TEXT_KEY,
    REQUIRED_PAYLOAD_KEYS,
    TERMINAL_RUNTIME_EVENT_TYPES,
)


# Invariant violation codes emitted by validate_log_invariants.
INVARIANT_CODE_SEQUENCE_DUPLICATE = "sequence_duplicate"
INVARIANT_CODE_SEQUENCE_NOT_MONOTONIC = "sequence_not_monotonic"
INVARIANT_CODE_ASSISTANT_DELTA_GAP = "assistant_delta_gap"
INVARIANT_CODE_MULTIPLE_TERMINAL = "multiple_terminal_events"
INVARIANT_CODE_MISSING_REQUIRED_KEY = "missing_required_payload_key"
INVARIANT_CODE_UNKNOWN_EVENT_TYPE = "unknown_event_type"


async def append_runtime_events(
    db: Any,
    *,
    conversation_id: str,
    project_id: Optional[int] = None,
    module: str = "default",
    message_id: str = "",
    events: Iterable[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Append events to the conversation log (single write path).

    Delegates to event_store.persist_runtime_events, which remains the only
    implementation of the append.  This facade is the one entry point future
    call sites should import so the writer stays swappable without touching
    the store adapter.
    """
    from services.ai_runtime.event_store import persist_runtime_events

    return await persist_runtime_events(
        db,
        conversation_id=conversation_id,
        project_id=project_id,
        module=module,
        message_id=message_id,
        events=events,
    )


async def read_timeline_items(
    db: Any,
    *,
    conversation_id: str,
    message_id: str = "",
    after_sequence: int = 0,
    limit: int = 200,
    view: str = "display",
) -> Dict[str, Any]:
    """Read the projected timeline derived from the conversation log.

    Delegates to timeline_store.list_timeline_items, which remains the only
    implementation of the read.  Imported lazily so this module stays free of
    a module-level cycle with the store adapters.
    """
    from services.ai_runtime.timeline_store import list_timeline_items

    return await list_timeline_items(
        db,
        conversation_id=conversation_id,
        message_id=message_id,
        after_sequence=after_sequence,
        limit=limit,
        view=view,
    )


def sanitize_legacy_assistant_stream_items(
    items: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Strip legacy reasoning markers from persisted assistant stream items.

    Single implementation shared by timeline_store and replay paths.  The
    marker split is stateful across one stream key, exactly as the historical
    timeline store behaved.
    """
    cleaned: List[Dict[str, Any]] = []
    marker_buffer = ""
    stream_key = ""
    for item in items:
        if str(item.get("event_type") or "") != "assistant_message_delta":
            cleaned.append(item)
            continue
        item_stream_key = str(
            item.get("source_message_id") or item.get("message_id") or ""
        )
        if stream_key and item_stream_key != stream_key:
            marker_buffer = ""
        stream_key = item_stream_key
        text = next(
            (
                str(item.get(key))
                for key in ("delta", "content", "summary")
                if item.get(key) is not None
            ),
            "",
        )
        marker_buffer += text
        visible, marker_buffer = split_legacy_reasoning_stream_buffer(marker_buffer)
        if not visible:
            continue
        patched = dict(item)
        for key in ("delta", "content", "summary"):
            if key in patched:
                patched[key] = visible
        cleaned.append(patched)
    return cleaned


def close_orphan_running_tools(
    items: List[Dict[str, Any]], *, terminal_source_message_ids: Optional[set[str]] = None,
    finished_tool_calls: Optional[set[tuple[str, str]]] = None,
) -> List[Dict[str, Any]]:
    """Close orphan tools for terminal turns, even if a later turn is running.

    Without source IDs, retain legacy behavior and close all open tools when the
    whole conversation is terminal. With IDs, only close tools belonging to the
    explicitly terminal messages; do not affect tools from a later live turn.
    """
    terminal_sources = {str(value or "").strip() for value in (terminal_source_message_ids or set()) if str(value or "").strip()}
    terminal_ids = {
        (str(item.get("source_message_id") or item.get("message_id") or "").strip(), str(item.get("tool_call_id") or ""))
        for item in items
        if str(item.get("event_type") or "") in {"tool_call_finished", "tool_call_failed"}
        and item.get("tool_call_id")
    }
    terminal_ids.update(finished_tool_calls or set())
    closed: List[Dict[str, Any]] = []
    for item in items:
        source_message_id = str(item.get("source_message_id") or item.get("message_id") or "").strip()
        close_this_item = terminal_source_message_ids is None or source_message_id in terminal_sources
        if (
            close_this_item
            and str(item.get("event_type") or "") == "tool_call_started"
            and item.get("tool_call_id")
            and (source_message_id, str(item.get("tool_call_id"))) not in terminal_ids
        ):
            patched = dict(item)
            summary = "工具执行已中断，未返回完成结果。"
            patched.update(
                {
                    "event_type": "tool_call_failed",
                    "status": "failed",
                    "success": False,
                    "summary": summary,
                    "error": {
                        "code": "tool_call_interrupted",
                        "message": summary,
                        "retryable": True,
                    },
                }
            )
            display = patched.get("display") if isinstance(patched.get("display"), dict) else {}
            patched["display"] = {
                **display,
                "status_text": "失败",
                "summary": summary,
            }
            closed.append(patched)
            continue
        closed.append(item)
    return closed


def _event_text(event: Dict[str, Any]) -> str:
    from services.ai_runtime.runtime_event_catalog import EVENT_TYPE_PAYLOAD_HINTS

    hints = EVENT_TYPE_PAYLOAD_HINTS.get(str(event.get("event_type") or "")) or {}
    keys = hints.get(EVENT_TYPE_TEXT_KEY) or ("delta", "content", "summary")
    for key in keys:
        value = event.get(key)
        if value is not None and str(value):
            return str(value)
    return ""


def derive_assistant_text(
    events: Iterable[Dict[str, Any]],
    *,
    source_message_id: Optional[str] = None,
) -> str:
    """Derive one assistant message's text from its persisted delta events.

    The message text is a projection of the log, not a stored copy.  Deltas
    are ordered by sequence (persisted order for equal sequences).
    """
    deltas = [
        (event.get("sequence") or 0, _event_text(event))
        for event in events
        if isinstance(event, dict)
        and str(event.get("event_type") or "") == "assistant_message_delta"
        and (
            source_message_id is None
            or str(
                event.get("source_message_id") or event.get("message_id") or ""
            )
            == source_message_id
        )
    ]
    deltas.sort(key=lambda pair: pair[0])
    return "".join(text for _, text in deltas)


def derive_assistant_texts(
    events: Iterable[Dict[str, Any]],
) -> Dict[str, str]:
    """Derive every assistant message's text keyed by source message id."""
    by_message: Dict[str, List[Dict[str, Any]]] = {}
    for event in events:
        if not isinstance(event, dict):
            continue
        if str(event.get("event_type") or "") != "assistant_message_delta":
            continue
        key = str(
            event.get("source_message_id") or event.get("message_id") or ""
        )
        by_message.setdefault(key, []).append(event)
    return {
        key: derive_assistant_text(message_events)
        for key, message_events in by_message.items()
    }


def derive_open_tool_calls(
    events: Iterable[Dict[str, Any]],
) -> Set[str]:
    """Tool call ids that started but never reached finished/failed."""
    started: Set[str] = set()
    closed: Set[str] = set()
    for event in events:
        if not isinstance(event, dict):
            continue
        event_type = str(event.get("event_type") or "")
        call_id = str(event.get("tool_call_id") or "")
        if not call_id:
            continue
        if event_type == "tool_call_started":
            started.add(call_id)
        elif event_type in {"tool_call_finished", "tool_call_failed"}:
            closed.add(call_id)
    return started - closed


def coerce_runtime_event(
    event: Dict[str, Any],
) -> Dict[str, Any]:
    """Normalize one raw runtime event against the catalog contract.

    Returns a copy with a defaulted event_type.  Raises ValueError for an
    unknown event type or a missing required payload key so callers fail
    loudly instead of persisting an un-replayable event.
    """
    from services.ai_runtime.runtime_event_catalog import (
        RAW_RUNTIME_EVENT_TYPES,
        DISPLAY_RUNTIME_EVENTS,
    )

    if not isinstance(event, dict):
        raise ValueError("runtime event must be a dict")
    normalized = dict(event)
    event_type = str(
        normalized.get("event_type") or normalized.get("type") or ""
    ).strip()
    if not event_type:
        event_type = "runtime_event"
    if event_type not in RAW_RUNTIME_EVENT_TYPES and event_type not in DISPLAY_RUNTIME_EVENTS:
        raise ValueError(f"unknown runtime event type: {event_type!r}")
    normalized["event_type"] = event_type
    required = REQUIRED_PAYLOAD_KEYS.get(event_type) or ()
    missing = [key for key in required if not normalized.get(key)]
    if missing:
        raise ValueError(
            f"runtime event {event_type} missing required payload keys: {', '.join(missing)}"
        )
    return normalized


def validate_log_invariants(
    events: Iterable[Dict[str, Any]],
    *,
    conversation_id: str = "",
) -> List[Dict[str, str]]:
    """Check the append-only log invariants and return every violation.

    Violation records carry a stable code plus a human-readable message.
    An empty list means the log slice satisfies all invariants.  This is the
    'model-visible means logged' gate: gaps between assistant deltas of one
    source message are reported so a streamed fact that never reached the log
    cannot pass silently.
    """
    violations: List[Dict[str, str]] = []
    normalized: List[Dict[str, Any]] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        try:
            normalized.append(coerce_runtime_event(event))
        except ValueError as exc:
            violations.append(
                {
                    "code": INVARIANT_CODE_UNKNOWN_EVENT_TYPE,
                    "message": str(exc),
                }
            )

    # Per-conversation monotonic unique sequences.
    seen_sequences: Dict[int, str] = {}
    last_sequence: Optional[int] = None
    delta_sequences: Dict[str, List[int]] = {}
    terminal_count = 0
    for event in normalized:
        sequence = event.get("sequence")
        if isinstance(sequence, int):
            if sequence in seen_sequences:
                violations.append(
                    {
                        "code": INVARIANT_CODE_SEQUENCE_DUPLICATE,
                        "message": (
                            f"duplicate sequence {sequence} in conversation "
                            f"{conversation_id or '-'}"
                        ),
                    }
                )
            seen_sequences[sequence] = str(event.get("event_id") or "")
            if last_sequence is not None and sequence <= last_sequence:
                violations.append(
                    {
                        "code": INVARIANT_CODE_SEQUENCE_NOT_MONOTONIC,
                        "message": (
                            f"sequence {sequence} after {last_sequence} is not "
                            f"monotonic in conversation {conversation_id or '-'}"
                        ),
                    }
                )
            last_sequence = sequence
        event_type = str(event.get("event_type") or "")
        if event_type == "assistant_message_delta":
            message_key = str(
                event.get("source_message_id") or event.get("message_id") or ""
            )
            if isinstance(sequence, int):
                delta_sequences.setdefault(message_key, []).append(sequence)
        if event_type in TERMINAL_RUNTIME_EVENT_TYPES:
            terminal_count += 1

    # A delta streamed to the model must be reconstructable from the log:
    # the first-to-last delta range of one source message may not have gaps.
    for message_key, sequences in delta_sequences.items():
        ordered = sorted(set(sequences))
        if len(ordered) < 2:
            continue
        expected = len(range(ordered[0], ordered[-1] + 1))
        if len(ordered) != expected:
            missing = [
                value
                for value in range(ordered[0], ordered[-1] + 1)
                if value not in set(ordered)
            ]
            violations.append(
                {
                    "code": INVARIANT_CODE_ASSISTANT_DELTA_GAP,
                    "message": (
                        f"assistant delta gap for message {message_key or '-'}: "
                        f"missing sequences {missing[:5]}"
                    ),
                }
            )

    if terminal_count > 1:
        violations.append(
            {
                "code": INVARIANT_CODE_MULTIPLE_TERMINAL,
                "message": (
                    f"{terminal_count} terminal events in conversation "
                    f"{conversation_id or '-'}; expected at most one"
                ),
            }
        )
    return violations

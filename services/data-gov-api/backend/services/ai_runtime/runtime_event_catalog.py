"""Runtime event vocabulary — the single fact source for the Harness event contract.

Backend emitters (kernel, contract stream, projector), the SSE/replay API, the
frontend normalizer and SDK type generators all read this module.  No consumer
keeps its own copy of these sets.

Layers:

* RAW_RUNTIME_EVENT_TYPES   — events the Harness contract emits before display
  projection (assistant deltas, tool calls, quality/completion gates, control
  signals, terminal done/error).
* VISIBLE_RUNTIME_EVENTS    — the raw subset the projector passes through to
  users unchanged (kept as an explicit contract; behavior must not drift from
  the projector).
* DISPLAY_RUNTIME_EVENTS    — projection outputs (display_* kinds).
* SSE_CANONICAL_EVENT_TYPES — the SSE contract surface the frontend consumes.
  It is derived from the two projector sets plus the five context/state events
  the frontend renders, minus internal-only raw signals (runtime_stage,
  tool_retry_exhausted, model_request_status, display_process_group).
* TERMINAL_RUNTIME_EVENT_TYPES — the log's terminal vocabulary; a conversation
  is finished only after one of these is appended.
"""

from __future__ import annotations

from typing import Any, Dict, FrozenSet, Tuple

# ---------------------------------------------------------------------------
# Raw Harness event vocabulary
# ---------------------------------------------------------------------------

RAW_RUNTIME_EVENT_TYPES: FrozenSet[str] = frozenset(
    {
        "assistant_message_delta",
        "assistant_reasoning_delta",
        "assistant_reasoning_completed",
        "artifact_created",
        "attachment_batch_uploaded",
        "business_progress",
        "context_compaction",
        "context_snapshot_created",
        "conversation_title_updated",
        "done",
        "error",
        "memory_maintenance",
        "model_request_status",
        "ontology_progress",
        "quality_agent_activity_changed",
        "quality_review_evaluated",
        "quality_review_skipped",
        "runtime_interrupted",
        "runtime_stage",
        "skill_context_selected",
        "state_patch",
        "stream_stop_requested",
        "subagent_started",
        "subagent_progress",
        "subagent_completed",
        "subagent_failed",
        "subagent_cancelled",
        "tool_call_started",
        "tool_call_finished",
        "tool_call_failed",
        "tool_execution_update",
        "tool_retry_exhausted",
        "turn_interrupted_for_user_message",
        "waiting_user_input",
        # Synthesized once per SSE stream (never persisted): carries the
        # display-projection version a client must match before trusting its
        # locally cached projection.
        "projection_contract",
    }
)

# ---------------------------------------------------------------------------
# Projector contract sets
# ---------------------------------------------------------------------------

VISIBLE_RUNTIME_EVENTS: FrozenSet[str] = frozenset(
    {
        "assistant_message_delta",
        "assistant_reasoning_delta",
        "assistant_reasoning_completed",
        "artifact_created",
        "waiting_user_input",
        "context_compaction",
        "context_snapshot_created",  # Skill 加载显示
        "subagent_started",
        "subagent_progress",
        "subagent_completed",
        "subagent_failed",
        "subagent_cancelled",
        "runtime_stage",
        "tool_retry_exhausted",
        "quality_agent_activity_changed",
        "quality_review_evaluated",
        "quality_review_skipped",
        "turn_interrupted_for_user_message",
        "model_request_status",
        "error",
        "done",
    }
)

DISPLAY_RUNTIME_EVENTS: FrozenSet[str] = frozenset(
    {
        "display_process_group",
        "display_tool_step",
        "display_artifact",
        "display_file_context",
        "display_error",
        "display_model_request",
    }
)

# ---------------------------------------------------------------------------
# SSE contract surface
# ---------------------------------------------------------------------------

_SSE_CONTRACT_ONLY_RAW_EVENTS: FrozenSet[str] = frozenset(
    {
        "context_snapshot_created",
        "skill_context_selected",
        "state_patch",
        "memory_maintenance",
        "ontology_progress",
    }
)

_SSE_INTERNAL_ONLY_EVENTS: FrozenSet[str] = frozenset(
    {
        "runtime_stage",
        "tool_retry_exhausted",
        "model_request_status",
        "display_process_group",
    }
)

SSE_CANONICAL_EVENT_TYPES: FrozenSet[str] = frozenset(
    (VISIBLE_RUNTIME_EVENTS | DISPLAY_RUNTIME_EVENTS | _SSE_CONTRACT_ONLY_RAW_EVENTS)
    - _SSE_INTERNAL_ONLY_EVENTS
)

TERMINAL_RUNTIME_EVENT_TYPES: Tuple[str, ...] = ("done", "error")

# Version of the display projection contract (P1-3).  The timeline read path
# stamps every page/stream with this value; the frontend must discard any
# locally stored projection whose version differs and re-derive it from the
# server.  Bump whenever the projector's output rules change.
PROJECTION_VERSION = "display-v4"

# ---------------------------------------------------------------------------
# Builtin tool keys the frontend renders as internal steps
# ---------------------------------------------------------------------------

BUILTIN_RUNTIME_TOOL_KEYS: FrozenSet[str] = frozenset(
    {
        "ls",
        "glob",
        "grep",
        "search_file",
        "read_file",
        "write_file",
        "edit_file",
        "execute",
        "shell",
        "bash",
        "python",
    }
)

MEMORY_RUNTIME_TOOL_KEYS: FrozenSet[str] = frozenset(
    {
        "retain",
        "recall",
        "search_memory",
    }
)

# ---------------------------------------------------------------------------
# Payload hints — the SDK-type seed for derivation and validation
# ---------------------------------------------------------------------------

EVENT_TYPE_PAYLOAD_HINTS: Dict[str, Dict[str, Any]] = {
    "assistant_message_delta": {
        "text_keys": ("delta", "content", "summary"),
        "identity_keys": ("source_message_id", "message_id"),
    },
    "assistant_reasoning_delta": {
        "text_keys": ("delta", "content"),
    },
    "assistant_reasoning_completed": {
        "text_keys": ("summary", "delta", "content"),
    },
    "tool_call_started": {
        "text_keys": ("summary",),
        "identity_keys": ("tool_call_id", "tool_key", "tool_name"),
    },
    "tool_call_finished": {
        "text_keys": ("summary",),
        "identity_keys": ("tool_call_id", "tool_key", "tool_name"),
    },
    "tool_call_failed": {
        "text_keys": ("summary", "message"),
        "identity_keys": ("tool_call_id", "tool_key", "tool_name"),
    },
    "tool_execution_update": {
        "text_keys": ("summary", "message"),
        "identity_keys": ("tool_call_id", "tool_key"),
    },
    "tool_retry_exhausted": {
        "text_keys": ("summary",),
        "identity_keys": ("tool_key",),
    },
    "display_tool_step": {
        "text_keys": ("summary", "title"),
        "identity_keys": ("tool_key", "tool_call_id"),
    },
    "display_artifact": {
        "identity_keys": ("artifact_id", "artifact_group_id"),
    },
    "display_file_context": {
        "identity_keys": ("file_id",),
    },
    "display_error": {
        "text_keys": ("message", "summary"),
    },
    "display_model_request": {
        "identity_keys": ("request_id",),
    },
    "context_snapshot_created": {
        "identity_keys": ("snapshot_id",),
    },
    "state_patch": {},
    "ontology_progress": {
        "identity_keys": ("tool_key", "tool_name"),
        "list_keys": ("business_refresh_events",),
    },
    "business_progress": {
        "identity_keys": ("tool_key", "tool_name"),
        "list_keys": ("business_refresh_events",),
    },
    "skill_context_selected": {
        "identity_keys": ("skill_key",),
    },
    "memory_maintenance": {
        "text_keys": ("summary",),
    },
    "model_request_status": {
        "identity_keys": ("request_id", "source_message_id"),
    },
    "quality_agent_activity_changed": {
        "text_keys": ("summary",),
    },
    "quality_review_evaluated": {
        "text_keys": ("summary",),
    },
    "quality_review_skipped": {
        "text_keys": ("reason", "summary"),
    },
    "subagent_started": {
        "text_keys": ("summary",),
        "identity_keys": ("subagent_id",),
    },
    "subagent_progress": {
        "text_keys": ("summary",),
        "identity_keys": ("subagent_id",),
    },
    "subagent_completed": {
        "text_keys": ("summary",),
        "identity_keys": ("subagent_id",),
    },
    "subagent_failed": {
        "text_keys": ("summary", "message"),
        "identity_keys": ("subagent_id",),
    },
    "subagent_cancelled": {
        "text_keys": ("summary",),
        "identity_keys": ("subagent_id",),
    },
    "waiting_user_input": {
        "identity_keys": ("ask_request_id", "interrupt_id", "param_name"),
        "text_keys": ("question", "message", "context"),
    },
    "turn_interrupted_for_user_message": {
        "text_keys": ("summary", "content"),
    },
    "projection_contract": {
        "identity_keys": ("projection_version",),
        "text_keys": ("projection_version",),
    },
    "stream_stop_requested": {},
    "runtime_interrupted": {
        "text_keys": ("summary",),
    },
    "runtime_stage": {
        "text_keys": ("stage",),
    },
    "conversation_title_updated": {
        "text_keys": ("title",),
    },
    "attachment_batch_uploaded": {
        "identity_keys": ("batch_id",),
    },
    "artifact_created": {
        "identity_keys": ("artifact_id", "artifact_group_id"),
    },
    "done": {
        "text_keys": (
            "final_summary",
            "assistant_message",
            "contract_summary",
            "summary",
            "message",
        ),
    },
    "error": {
        "text_keys": ("message", "error_message", "summary"),
    },
}

# Required payload keys enforced by runtime_event_log.coerce_runtime_event.
REQUIRED_PAYLOAD_KEYS: Dict[str, Tuple[str, ...]] = {
    "tool_call_started": ("tool_call_id",),
    "tool_call_finished": ("tool_call_id",),
    "tool_call_failed": ("tool_call_id",),
}

EVENT_TYPE_TEXT_KEY = "text_keys"
EVENT_TYPE_IDENTITY_KEY = "identity_keys"

// 本文件由 backend/scripts/build_runtime_contract.py 生成，勿手改。
// Regenerate: cd backend && python scripts/build_runtime_contract.py
// Single fact source: backend/services/ai_runtime/runtime_event_catalog.py

export const PROJECTION_VERSION = "display-v4"

export const RAW_RUNTIME_EVENT_TYPES = Object.freeze([
  'artifact_created',
  'assistant_message_delta',
  'assistant_reasoning_completed',
  'assistant_reasoning_delta',
  'attachment_batch_uploaded',
  'business_progress',
  'context_compaction',
  'context_snapshot_created',
  'conversation_title_updated',
  'done',
  'error',
  'memory_maintenance',
  'model_request_status',
  'ontology_progress',
  'projection_contract',
  'quality_agent_activity_changed',
  'quality_review_evaluated',
  'quality_review_skipped',
  'runtime_interrupted',
  'runtime_stage',
  'skill_context_selected',
  'state_patch',
  'stream_stop_requested',
  'subagent_cancelled',
  'subagent_completed',
  'subagent_failed',
  'subagent_progress',
  'subagent_started',
  'tool_call_failed',
  'tool_call_finished',
  'tool_call_started',
  'tool_execution_update',
  'tool_retry_exhausted',
  'turn_interrupted_for_user_message',
  'waiting_user_input'
])

export const VISIBLE_RUNTIME_EVENTS = Object.freeze([
  'artifact_created',
  'assistant_message_delta',
  'assistant_reasoning_completed',
  'assistant_reasoning_delta',
  'context_compaction',
  'context_snapshot_created',
  'done',
  'error',
  'model_request_status',
  'quality_agent_activity_changed',
  'quality_review_evaluated',
  'quality_review_skipped',
  'runtime_stage',
  'subagent_cancelled',
  'subagent_completed',
  'subagent_failed',
  'subagent_progress',
  'subagent_started',
  'tool_retry_exhausted',
  'turn_interrupted_for_user_message',
  'waiting_user_input'
])

export const DISPLAY_RUNTIME_EVENTS = Object.freeze([
  'display_artifact',
  'display_error',
  'display_file_context',
  'display_model_request',
  'display_process_group',
  'display_tool_step'
])

export const CANONICAL_EVENT_TYPES = Object.freeze([
  'artifact_created',
  'assistant_message_delta',
  'assistant_reasoning_completed',
  'assistant_reasoning_delta',
  'context_compaction',
  'context_snapshot_created',
  'display_artifact',
  'display_error',
  'display_file_context',
  'display_model_request',
  'display_tool_step',
  'done',
  'error',
  'memory_maintenance',
  'ontology_progress',
  'quality_agent_activity_changed',
  'quality_review_evaluated',
  'quality_review_skipped',
  'skill_context_selected',
  'state_patch',
  'subagent_cancelled',
  'subagent_completed',
  'subagent_failed',
  'subagent_progress',
  'subagent_started',
  'turn_interrupted_for_user_message',
  'waiting_user_input'
])

export const TERMINAL_RUNTIME_EVENT_TYPES = Object.freeze([
  'done',
  'error'
])

export const BUILTIN_RUNTIME_TOOL_KEYS = Object.freeze([
  'bash',
  'edit_file',
  'execute',
  'glob',
  'grep',
  'ls',
  'python',
  'read_file',
  'search_file',
  'shell',
  'write_file'
])

export const MEMORY_RUNTIME_TOOL_KEYS = Object.freeze([
  'recall',
  'retain',
  'search_memory'
])

export const EVENT_TYPE_PAYLOAD_HINTS = Object.freeze({
  "artifact_created": {
    "identity_keys": [
      "artifact_id",
      "artifact_group_id"
    ]
  },
  "assistant_message_delta": {
    "identity_keys": [
      "source_message_id",
      "message_id"
    ],
    "text_keys": [
      "delta",
      "content",
      "summary"
    ]
  },
  "assistant_reasoning_completed": {
    "text_keys": [
      "summary",
      "delta",
      "content"
    ]
  },
  "assistant_reasoning_delta": {
    "text_keys": [
      "delta",
      "content"
    ]
  },
  "attachment_batch_uploaded": {
    "identity_keys": [
      "batch_id"
    ]
  },
  "business_progress": {
    "identity_keys": [
      "tool_key",
      "tool_name"
    ],
    "list_keys": [
      "business_refresh_events"
    ]
  },
  "context_snapshot_created": {
    "identity_keys": [
      "snapshot_id"
    ]
  },
  "conversation_title_updated": {
    "text_keys": [
      "title"
    ]
  },
  "display_artifact": {
    "identity_keys": [
      "artifact_id",
      "artifact_group_id"
    ]
  },
  "display_error": {
    "text_keys": [
      "message",
      "summary"
    ]
  },
  "display_file_context": {
    "identity_keys": [
      "file_id"
    ]
  },
  "display_model_request": {
    "identity_keys": [
      "request_id"
    ]
  },
  "display_tool_step": {
    "identity_keys": [
      "tool_key",
      "tool_call_id"
    ],
    "text_keys": [
      "summary",
      "title"
    ]
  },
  "done": {
    "text_keys": [
      "final_summary",
      "assistant_message",
      "contract_summary",
      "summary",
      "message"
    ]
  },
  "error": {
    "text_keys": [
      "message",
      "error_message",
      "summary"
    ]
  },
  "memory_maintenance": {
    "text_keys": [
      "summary"
    ]
  },
  "model_request_status": {
    "identity_keys": [
      "request_id",
      "source_message_id"
    ]
  },
  "ontology_progress": {
    "identity_keys": [
      "tool_key",
      "tool_name"
    ],
    "list_keys": [
      "business_refresh_events"
    ]
  },
  "projection_contract": {
    "identity_keys": [
      "projection_version"
    ],
    "text_keys": [
      "projection_version"
    ]
  },
  "quality_agent_activity_changed": {
    "text_keys": [
      "summary"
    ]
  },
  "quality_review_evaluated": {
    "text_keys": [
      "summary"
    ]
  },
  "quality_review_skipped": {
    "text_keys": [
      "reason",
      "summary"
    ]
  },
  "runtime_interrupted": {
    "text_keys": [
      "summary"
    ]
  },
  "runtime_stage": {
    "text_keys": [
      "stage"
    ]
  },
  "skill_context_selected": {
    "identity_keys": [
      "skill_key"
    ]
  },
  "state_patch": {},
  "stream_stop_requested": {},
  "subagent_cancelled": {
    "identity_keys": [
      "subagent_id"
    ],
    "text_keys": [
      "summary"
    ]
  },
  "subagent_completed": {
    "identity_keys": [
      "subagent_id"
    ],
    "text_keys": [
      "summary"
    ]
  },
  "subagent_failed": {
    "identity_keys": [
      "subagent_id"
    ],
    "text_keys": [
      "summary",
      "message"
    ]
  },
  "subagent_progress": {
    "identity_keys": [
      "subagent_id"
    ],
    "text_keys": [
      "summary"
    ]
  },
  "subagent_started": {
    "identity_keys": [
      "subagent_id"
    ],
    "text_keys": [
      "summary"
    ]
  },
  "tool_call_failed": {
    "identity_keys": [
      "tool_call_id",
      "tool_key",
      "tool_name"
    ],
    "text_keys": [
      "summary",
      "message"
    ]
  },
  "tool_call_finished": {
    "identity_keys": [
      "tool_call_id",
      "tool_key",
      "tool_name"
    ],
    "text_keys": [
      "summary"
    ]
  },
  "tool_call_started": {
    "identity_keys": [
      "tool_call_id",
      "tool_key",
      "tool_name"
    ],
    "text_keys": [
      "summary"
    ]
  },
  "tool_execution_update": {
    "identity_keys": [
      "tool_call_id",
      "tool_key"
    ],
    "text_keys": [
      "summary",
      "message"
    ]
  },
  "tool_retry_exhausted": {
    "identity_keys": [
      "tool_key"
    ],
    "text_keys": [
      "summary"
    ]
  },
  "turn_interrupted_for_user_message": {
    "text_keys": [
      "summary",
      "content"
    ]
  },
  "waiting_user_input": {
    "identity_keys": [
      "ask_request_id",
      "interrupt_id",
      "param_name"
    ],
    "text_keys": [
      "question",
      "message",
      "context"
    ]
  }
})

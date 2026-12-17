"""Builtin tool display compaction — the backend half of the single projection.

P1-3c: the display projection belongs to the backend.  These pure functions
port the historical frontend compaction (compactBuiltinToolTitle /
compactBuiltinToolSummary and their helpers in
frontend/src/utils/runtimeEvents.js) so the projector emits the FINAL
title/summary for builtin tool steps.  The frontend renders precomputed
display payloads verbatim instead of re-deriving them.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from services.ai_runtime.runtime_event_catalog import (
    BUILTIN_RUNTIME_TOOL_KEYS,
    MEMORY_RUNTIME_TOOL_KEYS,
)

BUILTIN_PRESENTATION_KINDS = frozenset({"file_read", "file_write", "code_execution"})

# Port of the frontend shouldFilterInternalMessage patterns.  Content matching
# any of these must never become a user-visible assistant bubble; the display
# projection drops it while the raw view keeps it for transcripts/monitoring.
INTERNAL_MESSAGE_PATTERNS = [
    re.compile(r"工具、能力、模型.*不应直接显示"),
    re.compile(r"^system:", re.IGNORECASE),
    re.compile(r"^internal:", re.IGNORECASE),
    re.compile(r"\[内部指令\]"),
    re.compile(r"\[INTERNAL\]", re.IGNORECASE),
    re.compile(r"已匹配.*能力"),
    re.compile(r"已匹配.*规则"),
    re.compile(r"命中.*skill", re.IGNORECASE),
    re.compile(r"命中.*rule", re.IGNORECASE),
    re.compile(r"matched.*skill", re.IGNORECASE),
    re.compile(r"matched.*rule", re.IGNORECASE),
]


def looks_internal_message(content: Any) -> bool:
    text = str(content or "")
    if not text:
        return False
    return any(pattern.search(text) for pattern in INTERNAL_MESSAGE_PATTERNS)

_TEXT_KEYS = ("text", "content", "delta", "message", "assistant_message", "response", "reply")


def runtime_text_value(value: Any, *, allow_truncated_preview: bool = True) -> str:
    """Port of frontend runtimeTextValue."""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        return "".join(
            text
            for item in value
            if (text := runtime_text_value(item, allow_truncated_preview=allow_truncated_preview))
        )
    if not isinstance(value, dict):
        return ""
    for key in _TEXT_KEYS:
        text = runtime_text_value(
            value.get(key),
            allow_truncated_preview=allow_truncated_preview,
        )
        if text:
            return text
    if (
        allow_truncated_preview
        and value.get("truncated") is True
        and isinstance(value.get("preview"), str)
    ):
        return value["preview"]
    return ""


def first_text_value(*values: Any) -> str:
    """Port of frontend firstTextValue."""
    for value in values:
        text = runtime_text_value(value)
        if text:
            return text
    return ""


def looks_like_file_content(value: Any) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    return len(text) > 120 or "\n" in text or bool(re.match(r"^\d+\s*\t", text))


def normalize_tool_key(event: Dict[str, Any]) -> str:
    for key in ("tool_key", "tool_name", "name", "display_tool_key"):
        value = event.get(key)
        if value:
            return str(value).strip()
    return ""


def is_builtin_runtime_tool_event(event: Dict[str, Any], display: Dict[str, Any]) -> bool:
    tool_key = normalize_tool_key(event)
    presentation_kind = str(
        display.get("presentation_kind") or event.get("presentation_kind") or ""
    ).strip()
    return (
        tool_key in BUILTIN_RUNTIME_TOOL_KEYS
        or tool_key in MEMORY_RUNTIME_TOOL_KEYS
        or presentation_kind in BUILTIN_PRESENTATION_KINDS
    )


def is_read_file_event(event: Dict[str, Any], display: Dict[str, Any]) -> bool:
    presentation_kind = str(
        display.get("presentation_kind") or event.get("presentation_kind") or ""
    ).strip()
    title = str(display.get("title") or event.get("title") or "").strip()
    tool_key = normalize_tool_key(event)
    return presentation_kind == "file_read" or tool_key == "read_file" or title == "读取文件"


def _mapping(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _first_item(value: Any) -> Dict[str, Any]:
    if isinstance(value, list) and value:
        first = value[0]
        return first if isinstance(first, dict) else {}
    return {}


def read_file_path_from_event(event: Dict[str, Any]) -> Optional[str]:
    args = _mapping(event.get("args"))
    input_payload = _mapping(event.get("input"))
    result_payload = _mapping(event.get("result_payload"))
    result_data = _mapping(result_payload.get("data"))
    data_payload = _mapping(event.get("data"))
    files_item = _first_item(event.get("files"))
    attachments_item = _first_item(event.get("attachments"))
    candidates = [
        args.get("file_path"),
        args.get("path"),
        input_payload.get("file_path"),
        input_payload.get("path"),
        result_payload.get("file_path"),
        result_payload.get("path"),
        result_data.get("file_path"),
        result_data.get("path"),
        data_payload.get("file_path"),
        data_payload.get("path"),
        files_item.get("file_name"),
        attachments_item.get("file_name"),
    ]
    for value in candidates:
        if value is not None and str(value).strip():
            return value
    return None


def file_name_from_path(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    parts = [part for part in re.split(r"[\\/]+", text) if part]
    return parts[-1] if parts else text


def neutral_tool_completion_summary(display: Dict[str, Any], event: Dict[str, Any]) -> str:
    title = str(display.get("title") or event.get("title") or "").strip()
    if title and title != "内部步骤":
        return f"{title}已结束"
    return "内部步骤已结束"


def compact_builtin_tool_title(event: Dict[str, Any], display: Dict[str, Any]) -> str:
    tool_key = normalize_tool_key(event)
    title = str(display.get("title") or event.get("title") or "").strip()
    if tool_key == "retain":
        return "保存记忆"
    if tool_key in {"recall", "search_memory"}:
        return "读取记忆"
    if tool_key == "read_file" or title == "读取文件":
        return "读取文件"
    if tool_key in {"write_file", "edit_file"} or title == "写入文件":
        return "更新文件"
    if tool_key in {"ls", "glob"} or title == "列出文件":
        return "查看文件"
    if tool_key in {"grep", "search_file"}:
        return "搜索文件"
    if tool_key in {"execute", "shell", "bash", "python"}:
        return "执行命令"
    return title or "内部步骤"


def compact_read_file_summary(event: Dict[str, Any], display: Dict[str, Any]) -> str:
    raw_summary = first_text_value(
        display.get("summary"),
        event.get("summary"),
        event.get("message"),
    ).strip()
    status = str(event.get("status") or "").strip()
    if status == "running":
        if raw_summary and not looks_like_file_content(raw_summary):
            return raw_summary
        return "正在读取文件"
    if status in {"failed", "error"}:
        return "读取文件步骤已结束"
    file_name = file_name_from_path(read_file_path_from_event(event))
    if file_name:
        return f"已读取文件：{file_name}"
    if raw_summary and not looks_like_file_content(raw_summary):
        return raw_summary
    return "文件内容已读取"


def compact_builtin_tool_summary(event: Dict[str, Any], display: Dict[str, Any]) -> str:
    if is_read_file_event(event, display):
        return compact_read_file_summary(event, display)
    tool_key = normalize_tool_key(event)
    status = str(event.get("status") or "").strip()
    raw_summary = first_text_value(
        display.get("summary"),
        event.get("summary"),
        event.get("message"),
    ).strip()
    if tool_key in MEMORY_RUNTIME_TOOL_KEYS:
        if status == "running":
            return "正在保存记忆" if tool_key == "retain" else "正在读取记忆"
        if status in {"failed", "error"}:
            return "记忆步骤已结束" if tool_key == "retain" else "记忆读取步骤已结束"
        if tool_key == "retain":
            return "记忆已保存"
        return "记忆已读取"
    if status in {"failed", "error"} and raw_summary and not looks_like_file_content(raw_summary):
        return neutral_tool_completion_summary(display, event)
    if tool_key in {"ls", "glob"}:
        if status == "running":
            return "正在查看文件"
        if status in {"failed", "error"}:
            return "查看文件步骤已结束"
        return "文件列表已查看"
    if tool_key in {"grep", "search_file"}:
        if status == "running":
            return "正在搜索文件"
        if status in {"failed", "error"}:
            return "搜索文件步骤已结束"
        return "文件搜索完成"
    if tool_key in {"write_file", "edit_file"}:
        if status == "running":
            return "正在更新文件"
        if status in {"failed", "error"}:
            return "更新文件步骤已结束"
        return "文件已更新"
    if tool_key in {"execute", "shell", "bash", "python"}:
        if status == "running":
            return "正在执行命令"
        if status in {"failed", "error"}:
            return "命令执行已结束"
        return "命令执行完成"
    return "内部步骤已完成"


def finalize_builtin_tool_display(
    event: Dict[str, Any],
    display: Dict[str, Any],
) -> Dict[str, Any]:
    """Apply the builtin compaction and mark the display as precomputed.

    Returns the same dict, mutated.  Non-builtin tool steps are left as-is so
    business tool cards keep their adapter-returned display payload
    presentation.  The
    projector's workspace-command branch (presentation_kind == "command")
    owns its own title/summary and is exempt from the builtin compaction.
    """
    if display.get("presentation_kind") == "command":
        return display
    if not is_builtin_runtime_tool_event(event, display):
        return display
    display["title"] = compact_builtin_tool_title(event, display)
    display["summary"] = compact_builtin_tool_summary(event, display)
    # P1-3c: the frontend renders this payload verbatim instead of re-deriving
    # the builtin title/summary.
    display["precomputed"] = True
    return display

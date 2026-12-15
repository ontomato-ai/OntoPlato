"""Standard ToolResult payload helpers.

The adapter contract remains ``(payload, status, success)`` for compatibility,
but ontology and AI-workbench tools should place this structure in ``payload``.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from dataclasses import dataclass, field

from pydantic import BaseModel, Field


TERMINAL_SUCCESS_STATUSES = {"success", "completed", "ok"}
NON_ERROR_WAITING_STATUSES = {"waiting_confirmation", "pending_confirmation", "waiting_user_input"}

# pydantic v2 的枚举校验原文形如：
#   Input should be 'a', 'b' or 'c' [type=enum, input_value='x', input_type=str]
# 合法取值就在这句里。我们只把这几个取值捞出来回显，不泄漏其余内部细节。
_ENUM_CLAUSE_RE = re.compile(
    r"input should be ((?:\s*'[^']+'\s*(?:,|or)?)+)",
    re.IGNORECASE,
)
_ENUM_VALUE_RE = re.compile(r"'([^']+)'")
_MAX_ECHOED_ENUM_VALUES = 12


def _allowed_enum_values_hint(raw_text: str) -> str:
    """从 pydantic 枚举校验原文里提取合法取值，拼成一句短提示（取不到就返回空串）。"""
    match = _ENUM_CLAUSE_RE.search(str(raw_text or ""))
    if not match:
        return ""
    values: List[str] = []
    for value in _ENUM_VALUE_RE.findall(match.group(1)):
        text = str(value).strip()
        if text and text not in values:
            values.append(text)
    # 单个取值不算「枚举」误用，硬塞提示没意义
    if len(values) < 2:
        return ""
    shown = values[:_MAX_ECHOED_ENUM_VALUES]
    suffix = " 等" if len(values) > len(shown) else ""
    return f" 可选值：{'、'.join(shown)}{suffix}。"


def sanitize_tool_error_message(error: Any, *, tool_key: str = "") -> Dict[str, Any]:
    """Return a user-safe Chinese error message while preserving raw detail."""

    if isinstance(error, dict):
        raw_message = error.get("technical_message") or error.get("message") or error.get("detail") or error.get("error") or str(error)
        code = str(error.get("code") or "tool_error")
    else:
        raw_message = str(error or "")
        code = "tool_error"

    text = str(raw_message or "").strip()
    lowered = text.lower()
    if (
        "validation error" in lowered
        or "field required" in lowered
        or "input should be" in lowered
        or "type=" in lowered and "pydantic" in lowered
    ):
        # 枚举写错是模型**能自己纠正**的错误：回显合法取值，别让它在「请按工具说明」
        # 上反复试探（conv_8d827fdae62a 为此浪费了 49 秒 + 325 条增量）。
        message = "工具参数格式不符合要求，请按工具说明传入结构化 JSON。"
        message += _allowed_enum_values_hint(text)
        code = "tool_validation_error"
    elif "uniqueviolationerror" in lowered or "duplicate key value" in lowered or "unique constraint" in lowered:
        message = "写入数据存在重复键，系统已拒绝本次重复写入。"
        code = "tool_duplicate_key"
    elif "sqlalchemy" in lowered or "asyncpg" in lowered or "integrityerror" in lowered:
        message = "平台数据写入失败，请检查本次写入的数据是否完整、唯一且符合约束。"
        code = "tool_persistence_error"
    elif text:
        message = text if len(text) <= 160 and ("\n" not in text) else "工具执行失败，详情可展开查看。"
    else:
        message = "工具执行失败，详情可展开查看。"

    result = {"code": code, "message": message}
    if text and text != message:
        result["technical_message"] = text
    if tool_key:
        result["tool_key"] = tool_key
    return result


@dataclass
class ToolResult:
    """Standard tool result structure for interaction tools."""
    success: bool
    payload: Dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    display: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    retryable: bool = False


def _is_success_status(status: str) -> bool:
    normalized = (status or "").lower()
    return normalized in TERMINAL_SUCCESS_STATUSES or normalized in NON_ERROR_WAITING_STATUSES


def build_tool_result(
    *,
    status: str,
    summary: str,
    data: Optional[Dict[str, Any]] = None,
    artifacts: Optional[List[Dict[str, Any]]] = None,
    model_patch: Optional[Dict[str, Any]] = None,
    mapping_updates: Optional[List[Dict[str, Any]]] = None,
    confirmation_items: Optional[List[Dict[str, Any]]] = None,
    action_links: Optional[List[Dict[str, Any]]] = None,
    retryable: bool = False,
    error: Optional[str] = None,
    success: Optional[bool] = None,
    display: Optional[Dict[str, Any]] = None,
    streaming_content: str = "",
) -> Dict[str, Any]:
    """Build the standard payload returned by governed platform tools.

    Protocol convergence (single result contract): the payload uses the v2
    shape directly (version "v2" plus the ToolResultV2 field names), so every
    adapter now produces one protocol.  The historical v1-only fields
    (model_patch / mapping_updates / streaming_content) have no readers; they
    are folded into data when non-empty so no caller information is lost.
    error stays raw here and is normalized once by normalize_tool_result_v2.
    """

    resolved_success = _is_success_status(status) if success is None else bool(success)
    resolved_data = dict(data or {})
    if model_patch:
        resolved_data["model_patch"] = model_patch
    if mapping_updates:
        resolved_data["mapping_updates"] = mapping_updates
    if streaming_content:
        resolved_data["streaming_content"] = streaming_content
    return {
        "version": "v2",
        "status": status,
        "success": resolved_success,
        "summary": summary,
        "data": resolved_data,
        "artifacts": artifacts or [],
        "files": [],
        "confirmation_items": confirmation_items or [],
        "action_links": action_links or [],
        "display": display or {},
        "error": error,
        "metrics": {},
        "retryable": bool(retryable),
    }


def is_tool_result_payload(payload: Any) -> bool:
    """Return True when payload follows the standard result shape.

    Accepts the current v2 shape and the historical v1 shape so legacy
    persisted payloads are never re-wrapped.
    """

    if not isinstance(payload, dict):
        return False
    if payload.get("version") == "v2":
        return {
            "status",
            "success",
            "summary",
            "data",
        }.issubset(payload.keys())
    required = {
        "tool_result_version",
        "status",
        "success",
        "summary",
        "data",
        "artifacts",
        "model_patch",
        "mapping_updates",
        "confirmation_items",
        "action_links",
        "retryable",
        "error",
    }
    return required.issubset(payload.keys()) and payload.get("tool_result_version") == "v1"


def wrap_legacy_tool_payload(
    payload: Dict[str, Any],
    *,
    status: str,
    success: bool,
    default_summary: str,
    retryable: Optional[bool] = None,
) -> Dict[str, Any]:
    """Wrap a legacy adapter payload without losing its original fields."""

    if is_tool_result_payload(payload):
        return payload

    error = payload.get("error") if isinstance(payload, dict) else None
    summary = (
        payload.get("summary")
        or payload.get("message")
        or error
        or default_summary
    )
    resolved_retryable = bool(retryable) if retryable is not None else not success
    action_links = payload.get("action_links") if isinstance(payload, dict) else None
    display = payload.get("display") if isinstance(payload, dict) else None
    sc = payload.get("streaming_content") if isinstance(payload, dict) else ""
    return build_tool_result(
        status=status,
        success=success,
        summary=str(summary),
        data=payload if isinstance(payload, dict) else {"value": payload},
        action_links=action_links if isinstance(action_links, list) else None,
        retryable=resolved_retryable,
        error=error,
        display=display if isinstance(display, dict) else None,
        streaming_content=str(sc) if sc else "",
    )


class ToolResultV2(BaseModel):
    """AI Runtime v2 统一工具结果契约。"""

    version: str = "v2"
    tool_key: str
    status: str
    success: bool
    summary: str = ""
    data: Dict[str, Any] = Field(default_factory=dict)
    artifacts: List[Dict[str, Any]] = Field(default_factory=list)
    files: List[Dict[str, Any]] = Field(default_factory=list)
    confirmation_items: List[Dict[str, Any]] = Field(default_factory=list)
    action_links: List[Dict[str, Any]] = Field(default_factory=list)
    display: Dict[str, Any] = Field(default_factory=dict)
    error: Optional[Dict[str, Any]] = None
    metrics: Dict[str, Any] = Field(default_factory=dict)
    retryable: bool = False


def _error_dict(error: Any, *, default_code: str = "tool_error") -> Optional[Dict[str, Any]]:
    if error is None or error == "":
        return None
    if isinstance(error, dict):
        sanitized = sanitize_tool_error_message(error)
        return {
            **error,
            "code": str(sanitized.get("code") or error.get("code") or default_code),
            "message": str(sanitized.get("message") or ""),
            **({"technical_message": sanitized["technical_message"]} if sanitized.get("technical_message") else {}),
        }
    sanitized = sanitize_tool_error_message(error)
    return {
        "code": str(sanitized.get("code") or default_code),
        "message": str(sanitized.get("message") or ""),
        **({"technical_message": sanitized["technical_message"]} if sanitized.get("technical_message") else {}),
    }


def _list_of_dicts(value: Any) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _structured_validation_error(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    issues = _list_of_dicts(payload.get("validation_issues"))
    blocking = [
        issue
        for issue in issues
        if str(issue.get("severity") or "error").strip().lower() == "error"
    ]
    if not blocking:
        return None
    first = blocking[0]
    code = str(first.get("code") or "validation_failed").strip()
    message = str(first.get("message") or "工具业务校验未通过。").strip()
    return {
        "code": code,
        "message": message,
        "deterministic": not bool(payload.get("retryable", False)),
        "issue_count": len(blocking),
    }


def _normalize_mapping(
    *,
    tool_key: str,
    payload: Dict[str, Any],
    status: Optional[str] = None,
    success: Optional[bool] = None,
    default_summary: str = "",
) -> ToolResultV2:
    resolved_status = str(status or payload.get("status") or "").strip()
    if not resolved_status:
        resolved_status = (
            "failed"
            if payload.get("error") or payload.get("success") is False
            else "completed"
        )

    resolved_success = (
        bool(success)
        if success is not None
        else bool(payload.get("success"))
        if "success" in payload
        else _is_success_status(resolved_status)
    )
    error = payload.get("error")
    if not resolved_success and not error:
        error = _structured_validation_error(payload)
    if error:
        resolved_success = False
        if resolved_status in TERMINAL_SUCCESS_STATUSES:
            resolved_status = "failed"

    summary = (
        payload.get("summary")
        or payload.get("message")
        or (
            str(error.get("message") or "")
            if isinstance(error, dict)
            else str(error)
            if error
            else ""
        )
        or default_summary
    )
    sanitized_error = sanitize_tool_error_message(error, tool_key=tool_key) if error else None
    if error and (not payload.get("summary") and not payload.get("message") or str(summary) == str(error)):
        summary = sanitized_error.get("message") if sanitized_error else summary
    data = payload.get("data")
    if not isinstance(data, dict):
        data = payload

    return ToolResultV2(
        tool_key=tool_key,
        status=resolved_status,
        success=resolved_success,
        summary=str(summary or ""),
        data=data,
        artifacts=_list_of_dicts(payload.get("artifacts")),
        files=_list_of_dicts(payload.get("files")),
        confirmation_items=_list_of_dicts(payload.get("confirmation_items")),
        action_links=_list_of_dicts(payload.get("action_links")),
        display=payload.get("display") if isinstance(payload.get("display"), dict) else {},
        error=_error_dict(error),
        metrics=payload.get("metrics") if isinstance(payload.get("metrics"), dict) else {},
        retryable=bool(payload.get("retryable", False)),
    )


def normalize_tool_result_v2(
    *,
    tool_key: str,
    raw_result: Any,
    default_summary: str = "",
) -> ToolResultV2:
    """将当前和历史 adapter 返回值统一归一为 ToolResultV2。"""

    if isinstance(raw_result, ToolResultV2):
        return raw_result

    if isinstance(raw_result, tuple) and len(raw_result) == 3:
        payload, status, success = raw_result
        if isinstance(payload, ToolResultV2):
            return payload
        if isinstance(payload, dict):
            return _normalize_mapping(
                tool_key=tool_key,
                payload=payload,
                status=str(status),
                success=bool(success),
                default_summary=default_summary,
            )
        return ToolResultV2(
            tool_key=tool_key,
            status=str(status or ("completed" if success else "failed")),
            success=bool(success),
            summary=default_summary,
            data={"value": payload},
            error=None if success else _error_dict(payload),
            retryable=not bool(success),
        )

    if is_tool_result_payload(raw_result):
        return _normalize_mapping(
            tool_key=tool_key,
            payload=raw_result,
            default_summary=default_summary,
        )

    if isinstance(raw_result, dict):
        return _normalize_mapping(
            tool_key=tool_key,
            payload=raw_result,
            default_summary=default_summary,
        )

    return ToolResultV2(
        tool_key=tool_key,
        status="completed",
        success=True,
        summary=default_summary,
        data={"value": raw_result},
    )

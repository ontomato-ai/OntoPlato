"""Structured human-input contract shared by Harness tools and resume API."""

from __future__ import annotations

import json
from typing import Any, Iterable
from uuid import uuid4


class AskContractError(ValueError):
    """Raised when a human-input request or answer violates its contract."""


MAX_ASK_QUESTIONS = 8


def _text(value: Any) -> str:
    return str(value or "").strip()


def _bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return _text(value).lower() in {"1", "true", "yes", "y", "on"}


def _is_multiple(input_kind: str, value: Any = None) -> bool:
    return _bool(value) or input_kind in {"multiple_choice", "multi_choice", "multiselect", "multi_select"}


def _normalize_options(options: Any) -> list[dict[str, str]]:
    if options is None:
        return []
    if not isinstance(options, list):
        raise AskContractError("options 必须是数组")
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in options:
        if isinstance(raw, dict):
            value = _text(raw.get("value") or raw.get("id") or raw.get("label"))
            label = _text(raw.get("label") or raw.get("value") or raw.get("id"))
            description = _text(raw.get("description") or raw.get("help"))
            recommended = _bool(raw.get("recommended"))
        else:
            value = label = _text(raw)
            description = ""
            recommended = False
        if not value or value in seen:
            if not value:
                raise AskContractError("选项必须包含非空 value 或 label")
            continue
        seen.add(value)
        item = {"value": value, "label": label}
        if description:
            item["description"] = description
        if recommended:
            item["recommended"] = True
        result.append(item)
    return result


def normalize_ask_questions(
    *,
    question: str = "",
    param_name: str = "",
    param_type: str = "text",
    options: Any = None,
    context: str = "",
    questions: Any = None,
) -> list[dict[str, Any]]:
    """Normalize legacy single-question and structured batch requests."""

    if questions is None:
        raw_questions: list[Any] = [{
            "id": _text(param_name) or "user_input",
            "question": question,
            "input_kind": param_type,
            "options": options,
            "detail": context,
        }]
    elif isinstance(questions, list):
        raw_questions = questions
    else:
        raise AskContractError("questions 必须是数组")

    if not raw_questions or len(raw_questions) > MAX_ASK_QUESTIONS:
        raise AskContractError(f"questions 数量必须在 1 到 {MAX_ASK_QUESTIONS} 之间")

    normalized: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_questions):
        if not isinstance(raw, dict):
            raise AskContractError("每个问题必须是对象")
        question_id = _text(raw.get("id") or raw.get("param_name")) or f"question_{index + 1}"
        if question_id in seen_ids:
            raise AskContractError(f"问题 id 重复: {question_id}")
        seen_ids.add(question_id)
        question_text = _text(raw.get("question") or raw.get("prompt") or raw.get("message"))
        if not question_text:
            raise AskContractError(f"问题 {question_id} 缺少 question")
        input_kind = _text(raw.get("input_kind") or raw.get("param_type") or "text").lower()
        if input_kind == "multi_select":
            input_kind = "multiple_choice"
        if input_kind == "single_select":
            input_kind = "single_choice"
        item: dict[str, Any] = {
            "id": question_id,
            "header": _text(raw.get("header") or raw.get("title")) or question_id,
            "question": question_text,
            "input_kind": input_kind,
            "multi_select": _is_multiple(input_kind, raw.get("multi_select") or raw.get("multiple")),
            "required": _bool(raw.get("required"), True),
            "is_secret": _bool(raw.get("is_secret") or raw.get("secret")),
            "options": _normalize_options(raw.get("options")),
        }
        # 「让用户传文件」的开关必须显式放行：前端 ASK 卡片只在 accept_files=true（或
        # input_kind=file）时渲染上传区。以前这里只白名单了固定几个键，模型即便写了
        # accept_files 也会被静默丢掉（conv_855eff367f33 最后那次 ask 因此只能让用户打字/跳过，
        # 而当时缺的正是第三个文件）。
        if _bool(raw.get("accept_files")) or input_kind == "file":
            item["accept_files"] = True
        detail = _text(raw.get("detail") or raw.get("context") or raw.get("reason"))
        if detail:
            item["detail"] = detail
        normalized.append(item)
    return normalized


def build_user_input_request(
    *,
    questions: Any = None,
    question: str = "",
    param_name: str = "",
    param_type: str = "text",
    options: Any = None,
    context: str = "",
    ask_request_id: str | None = None,
    blocking: bool = True,
) -> dict[str, Any]:
    normalized = normalize_ask_questions(
        questions=questions,
        question=question,
        param_name=param_name,
        param_type=param_type,
        options=options,
        context=context,
    )
    request_id = _text(ask_request_id) or f"ask_req_{uuid4().hex}"
    first = normalized[0]
    request: dict[str, Any] = {
        "type": "user_input_required",
        "schema_version": 1,
        "ask_request_id": request_id,
        "blocking": bool(blocking),
        "questions": normalized,
        # Legacy top-level fields remain in the event so older projections can
        # still display the request while newer clients consume questions[].
        "question": first["question"] if len(normalized) == 1 else "请完成以下问题",
        "param_name": first["id"] if len(normalized) == 1 else "",
        "param_type": first["input_kind"] if len(normalized) == 1 else "question_batch",
        "options": first["options"] if len(normalized) == 1 else [],
        "context": first.get("detail", "") if len(normalized) == 1 else context,
    }
    return request


def _question_map(questions: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {str(item["id"]): item for item in questions}


def _normalize_answer_item(
    raw: Any,
    question: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise AskContractError(f"问题 {question['id']} 的回答必须是对象")
    question_id = _text(raw.get("id"))
    if question_id != question["id"]:
        raise AskContractError(f"问题回答 id 不匹配: {question_id or '<empty>'}")
    selected = raw.get("selected", [])
    if selected is None:
        selected = []
    if not isinstance(selected, list):
        selected = [selected]
    selected_values = [_text(value) for value in selected if _text(value)]
    allowed = {str(option["value"]): option for option in question.get("options", [])}
    if allowed:
        option_values = list(allowed)
        selected_values = [
            option_values[int(value) - 1]
            if value.isdigit() and 1 <= int(value) <= len(option_values)
            else value
            for value in selected_values
        ]
        unknown = [value for value in selected_values if value not in allowed]
        if unknown:
            raise AskContractError(f"问题 {question['id']} 包含未知选项: {unknown[0]}")
    if not question.get("multi_select") and len(selected_values) > 1:
        raise AskContractError(f"问题 {question['id']} 只能选择一个选项")
    custom = _text(raw.get("custom") or raw.get("text") or raw.get("user_input"))
    files = _normalize_answer_files(raw.get("files"))
    skipped = _bool(raw.get("skipped"))
    if skipped and (question.get("required") is True and not custom and not selected_values):
        # Explicit skip is allowed as an answer to a blocking ask. The required
        # flag describes normal completion, not whether the user may decline.
        skipped = True
    if not skipped and not selected_values and not custom and not files:
        raise AskContractError(f"问题 {question['id']} 缺少回答")
    result: dict[str, Any] = {"id": question["id"], "selected": selected_values}
    if custom:
        result["custom"] = custom
    if files:
        # 用户用「上传文件」回答时，正文可能是空的：文件本身就是回答。
        # 这里保留文件名/大小/类型做留痕，真正的文件内容作为本轮附件单独上传。
        result["files"] = files
    if skipped:
        result["skipped"] = True
    return result


def _normalize_answer_files(value: Any) -> list[dict[str, Any]]:
    """把回答里的文件元数据归一化（只留可展示/可审计字段）。"""
    if not isinstance(value, list):
        return []
    items: list[dict[str, Any]] = []
    for raw in value:
        if not isinstance(raw, dict):
            continue
        name = _text(raw.get("name") or raw.get("file_name"))
        if not name:
            continue
        item: dict[str, Any] = {"name": name}
        try:
            size = int(raw.get("size"))
        except (TypeError, ValueError):
            size = None
        if size is not None and size >= 0:
            item["size"] = size
        file_type = _text(raw.get("type") or raw.get("mime_type"))
        if file_type:
            item["type"] = file_type
        items.append(item)
    return items


def normalize_ask_answer(
    answer: Any,
    questions: list[dict[str, Any]],
    *,
    allow_legacy: bool = True,
) -> dict[str, list[dict[str, Any]]]:
    """Validate a structured answer and normalize legacy one-question values."""

    question_by_id = _question_map(questions)
    raw_items: Any = answer.get("answers") if isinstance(answer, dict) and "answers" in answer else None
    if raw_items is None and allow_legacy and len(questions) == 1:
        raw_value = answer.get("user_input") if isinstance(answer, dict) and "user_input" in answer else answer
        question = questions[0]
        if question.get("multi_select") and isinstance(raw_value, list):
            raw_items = [{"id": question["id"], "selected": raw_value}]
        elif question.get("input_kind") in {"single_choice", "multiple_choice"}:
            raw_items = [{"id": question["id"], "selected": [raw_value]}]
        else:
            raw_items = [{"id": question["id"], "selected": [], "custom": raw_value}]
    if not isinstance(raw_items, list):
        raise AskContractError("answer.answers 必须是数组")

    normalized: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_item in raw_items:
        question_id = _text(raw_item.get("id")) if isinstance(raw_item, dict) else ""
        if question_id not in question_by_id:
            raise AskContractError(f"回答引用未知问题: {question_id or '<empty>'}")
        if question_id in seen:
            raise AskContractError(f"问题回答重复: {question_id}")
        seen.add(question_id)
        normalized.append(_normalize_answer_item(raw_item, question_by_id[question_id]))

    missing = [question_id for question_id in question_by_id if question_id not in seen]
    if missing:
        raise AskContractError(f"缺少问题回答: {missing[0]}")
    return {"answers": normalized}


def answer_to_user_input(answer: dict[str, Any]) -> Any:
    """Expose a legacy-compatible scalar while retaining the structured answer."""

    items = answer.get("answers") if isinstance(answer, dict) else []
    if not isinstance(items, list):
        return answer
    if len(items) == 1:
        item = items[0]
        if item.get("custom"):
            return item["custom"]
        selected = item.get("selected") or []
        if selected:
            return selected[0] if len(selected) == 1 else selected
        file_names = [
            str(entry.get("name"))
            for entry in (item.get("files") or [])
            if isinstance(entry, dict) and entry.get("name")
        ]
        if file_names:
            return "、".join(file_names)
        return selected
    return answer


def answer_to_message(
    answer: dict[str, Any],
    questions: list[dict[str, Any]],
    *,
    mask_secret: bool = True,
) -> str:
    by_id = _question_map(questions)
    lines: list[str] = []
    for item in answer.get("answers", []):
        question = by_id.get(str(item.get("id")), {})
        label = _text(question.get("header") or question.get("id"))
        if item.get("skipped"):
            value = "已跳过"
        else:
            if mask_secret and question.get("is_secret"):
                values = ["******"] if item.get("selected") or item.get("custom") else []
            else:
                values = [*item.get("selected", [])]
                if item.get("custom"):
                    values.append(str(item["custom"]))
                file_names = [
                    str(entry.get("name"))
                    for entry in (item.get("files") or [])
                    if isinstance(entry, dict) and entry.get("name")
                ]
                if file_names:
                    values.append("已上传：" + "、".join(file_names))
            value = "、".join(values)
        lines.append(f"{label}: {value}")
    return "\n".join(lines)


def redact_ask_answer(answer: dict[str, Any], questions: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Mask secret answers before placing them in durable user history."""

    secret_ids = {
        str(question.get("id"))
        for question in questions
        if question.get("is_secret") is True
    }
    redacted: list[dict[str, Any]] = []
    for raw in answer.get("answers", []):
        item = dict(raw)
        if str(item.get("id")) in secret_ids:
            if item.get("selected"):
                item["selected"] = ["******"]
            if item.get("custom"):
                item["custom"] = "******"
        redacted.append(item)
    return {"answers": redacted}


def answer_json(answer: dict[str, Any]) -> str:
    return json.dumps(answer, ensure_ascii=False, separators=(",", ":"))

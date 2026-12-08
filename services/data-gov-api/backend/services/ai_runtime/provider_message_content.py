"""Normalize LangChain message content before provider serialization."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.messages import BaseMessage


_TEXT_BLOCK_TYPES = {"text", "input_text", "output_text"}

#: 严格 OpenAI 兼容网关里「只允许一条、且必须位于最前」的角色。
_SYSTEM_ROLES = {"system", "developer"}


def sanitize_langchain_messages(
    messages: Sequence[BaseMessage],
) -> list[BaseMessage]:
    """Return message copies without invalid empty or scalar content blocks."""

    sanitized: list[BaseMessage] = []
    for message in messages:
        content = message.content
        normalized = _normalize_content(content)
        if normalized is content:
            sanitized.append(message)
        else:
            sanitized.append(message.model_copy(update={"content": normalized}))
    return sanitized


def _normalize_content(content: Any) -> Any:
    if not isinstance(content, list):
        return content

    blocks: list[Any] = []
    for block in content:
        if isinstance(block, str):
            if block.strip():
                blocks.append({"type": "text", "text": block})
            continue
        if not isinstance(block, dict):
            blocks.append(block)
            continue

        normalized = dict(block)
        block_type = str(normalized.get("type") or "").strip().lower()
        text = normalized.get("text")
        if not block_type and isinstance(text, str):
            normalized["type"] = "text"
            block_type = "text"
        if (
            block_type in _TEXT_BLOCK_TYPES
            and isinstance(text, str)
            and not text.strip()
        ):
            continue
        blocks.append(normalized)

    return blocks or ""


def merge_system_messages(
    messages: Sequence[Mapping[str, Any]],
    *,
    separator: str = "\n\n",
) -> list[dict[str, Any]]:
    """把多条 system 消息合并成一条并置于最前。

    背景（2026-10-30）：Harness 每轮会在 user 消息前放多条 system（历史对话参考、
    上下文信封、续跑指令），OpenAI 官方端点接受这种写法，但严格兼容网关
    （如 SiliconFlow 的 Qwen 端点）直接 400：
    `"messages" in request are illegal: System message must be at the beginning...`。
    合并只改**序列化形状**，不丢内容：所有 system 正文按原顺序用空行拼接成一条。

    传入/返回都是 OpenAI 风格的 message dict（``role``/``content``）；没有 system
    消息时原样返回入参（同一个 list，调用方可以据此判断"没改动"）。
    """

    system_texts: list[str] = []
    rest: list[dict[str, Any]] = []
    for message in messages:
        role = str(message.get("role") or "").strip().lower()
        if role in _SYSTEM_ROLES:
            text = message_text(message.get("content")).strip()
            if text:
                system_texts.append(text)
            continue
        rest.append(dict(message))

    if not system_texts:
        return list(messages)
    # 已经只有一条 system 且本就在最前：形状合法，保持原引用（省一次拷贝与 diff 噪声）。
    if len(system_texts) == 1 and len(rest) == len(messages) - 1:
        first = messages[0]
        if str(first.get("role") or "").strip().lower() in _SYSTEM_ROLES:
            return list(messages)
    merged = {"role": "system", "content": separator.join(system_texts)}
    return [merged, *rest]


def message_text(content: Any) -> str:
    """把 message content（字符串或 text block 列表）拍平成纯文本。"""

    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return str(content)
    pieces: list[str] = []
    for block in content:
        if isinstance(block, str):
            pieces.append(block)
            continue
        if not isinstance(block, dict):
            continue
        block_type = str(block.get("type") or "").strip().lower()
        text = block.get("text")
        if isinstance(text, str) and (not block_type or block_type in _TEXT_BLOCK_TYPES):
            pieces.append(text)
    return "\n".join(piece for piece in pieces if piece)

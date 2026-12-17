"""发布门禁共享的确定性 M3 技术身份辅助。"""

from __future__ import annotations

import hashlib
import re
from typing import Any


M3_IDENTIFIER_MAX_LENGTH = 64
M3_RESERVED_WORDS = {
    "keys",
    "indexs",
    "values",
    "order",
    "group",
    "select",
    "insert",
    "update",
    "delete",
    "create",
    "drop",
    "from",
    "to",
    "by",
    "with",
    "as",
    "where",
    "limit",
    "offset",
    "and",
    "or",
    "not",
    "null",
    "true",
    "false",
    "is",
}


def normalize_m3_identifier(value: Any, *, fallback: str = "item") -> str:
    """规范化单个 M3 标识，并稳定处理长度上限。"""
    raw = str(value or "").strip()
    normalized = re.sub(r"[^0-9A-Za-z_\u4e00-\u9fff]+", "_", raw)
    normalized = normalized.strip("_").lower() or fallback
    if normalized[0].isdigit():
        normalized = f"t_{normalized}"
    if normalized in M3_RESERVED_WORDS:
        normalized = f"f_{normalized}"
    return _bounded_identifier(normalized)


def normalize_m3_class_name(value: Any, *, fallback: str = "class") -> str:
    text = str(value or "").strip()
    if "/" in text:
        text = text.rsplit("/", 1)[-1]
    if "." in text:
        text = text.rsplit(".", 1)[-1]
    return normalize_m3_identifier(text, fallback=fallback)


def m3_scoped_identifier(namespace: Any, local_name: Any, *, fallback: str) -> str:
    """生成带命名空间前缀、稳定截断的 M3 标识。"""
    ns = normalize_m3_identifier(namespace, fallback="default")
    local = normalize_m3_identifier(local_name, fallback=fallback)
    return _bounded_identifier(f"{ns}_{local}")


def m3_class_nickname(namespace: Any, class_name: Any) -> str:
    return m3_scoped_identifier(
        namespace,
        normalize_m3_class_name(class_name),
        fallback="class",
    )


def m3_relation_name(namespace: Any, relationship_key: Any) -> str:
    return m3_scoped_identifier(namespace, relationship_key, fallback="relation")


def _bounded_identifier(value: str) -> str:
    if len(value) <= M3_IDENTIFIER_MAX_LENGTH:
        return value
    digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:10]
    prefix_length = M3_IDENTIFIER_MAX_LENGTH - len(digest) - 1
    prefix = value[:prefix_length].rstrip("_") or "item"
    return f"{prefix}_{digest}"

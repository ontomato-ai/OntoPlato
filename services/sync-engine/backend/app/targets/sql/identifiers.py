"""Safe, deterministic SQL identifiers."""

from __future__ import annotations

import re
from functools import lru_cache


_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def safe_identifier(value: str, *, fallback: str = "item") -> str:
    raw = str(value or "").strip()
    return _normalized_identifier(raw, fallback)


@lru_cache(maxsize=2048)
def _normalized_identifier(raw: str, fallback: str) -> str:
    if not raw:
        raise ValueError("SQL 标识符不能为空")
    if not re.fullmatch(r"[A-Za-z0-9_]+", raw):
        raise ValueError(f"SQL 标识符不安全：{raw}")
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", raw)
    words = words.strip("_").lower()
    if not words:
        words = fallback
    if words[0].isdigit():
        words = f"_{words}"
    if not _IDENTIFIER.fullmatch(words):
        raise ValueError(f"SQL 标识符不安全：{raw}")
    return words


__all__ = ["safe_identifier"]

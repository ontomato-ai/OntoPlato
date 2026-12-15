"""Normalize legacy internal model markers at user-visible boundaries."""

from __future__ import annotations

import re


_REASONING_KINDS = (
    "thinking",
    "reasoning",
    "redacted_thinking",
    "analysis",
)
_REASONING_KIND_PATTERN = r"(?:thinking|reasoning|redacted_thinking|analysis)"
_BRACKETED_REASONING_MARKER = re.compile(
    rf"(?im)^[ \t]*\[{_REASONING_KIND_PATTERN}[ \t]+content omitted before model call:"
    rf"[ \t]*(?:{_REASONING_KIND_PATTERN})?[ \t]*\][ \t]*(?:\r?\n)?"
)
_PLAIN_REASONING_MARKER = re.compile(
    rf"(?im)^[ \t]*(?:{_REASONING_KIND_PATTERN})?{_REASONING_KIND_PATTERN}"
    rf"[ \t]+content omitted before model call:[ \t]*"
    rf"(?:{_REASONING_KIND_PATTERN})?[ \t]*(?:\r?\n|$)"
)
_MARKER_CANDIDATES = tuple(
    candidate
    for kind in _REASONING_KINDS
    for candidate in (
        f"[{kind} content omitted before model call: {kind}]",
        f"[{kind} content omitted before model call:]",
        f"{kind} content omitted before model call: {kind}",
        f"{kind} content omitted before model call:",
        f"{kind}{kind} content omitted before model call: {kind}",
        f"{kind}{kind} content omitted before model call:",
    )
)


def strip_legacy_reasoning_markers(value: str) -> str:
    """Remove only placeholders emitted by the former model-call middleware."""

    text = str(value or "")
    if "content omitted before model call" not in text.lower():
        return text
    cleaned = _BRACKETED_REASONING_MARKER.sub("", text)
    cleaned = _PLAIN_REASONING_MARKER.sub("", cleaned)
    if cleaned == text:
        return text
    return cleaned.strip()


def split_legacy_reasoning_stream_buffer(value: str) -> tuple[str, str]:
    """Return safe complete text and a possible trailing marker fragment."""

    cleaned = strip_legacy_reasoning_markers(str(value or ""))
    if not cleaned:
        return "", ""
    line_start = cleaned.rfind("\n") + 1
    candidate = cleaned[line_start:].lstrip(" \t").lower()
    if candidate and any(marker.startswith(candidate) for marker in _MARKER_CANDIDATES):
        return cleaned[:line_start], cleaned[line_start:]
    return cleaned, ""


def is_legacy_reasoning_marker_fragment(value: str) -> bool:
    """Whether the complete value is a prefix of a known legacy marker."""

    candidate = str(value or "").strip().lower()
    return bool(
        candidate
        and any(marker.startswith(candidate) for marker in _MARKER_CANDIDATES)
    )

"""Shared credential redaction for the Python model gateway.

Loads the single authoritative redaction policy from packages/contracts/src/service-logging-format.json
and applies the same rules as Java ServiceLogFormat and Node @ontomato/service-logging.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

_CONTRACT_PATH = Path(__file__).resolve().parents[2] / "contracts" / "src" / "service-logging-format.json"
_REDACTION = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))["redaction"]

REDACTION_REPLACEMENT: str = _REDACTION["replacement"]
_CREDENTIAL_EXACT_KEYS = frozenset(
    item.lower() for item in (*_REDACTION["credentialHeaders"], *_REDACTION["credentialKeys"])
)
_CREDENTIAL_KEY_SUFFIXES = tuple(item.lower() for item in _REDACTION["credentialKeySuffixes"])
_CREDENTIAL_QUERY_PARAMS = frozenset(item.lower() for item in _REDACTION["credentialQueryParams"])

_CAMEL_BOUNDARY_1 = re.compile(r"([a-z0-9])([A-Z])")
_CAMEL_BOUNDARY_2 = re.compile(r"([A-Z]+)([A-Z][a-z])")
_TUPLE_SINGLE = re.compile(r"(\(\s*b?')([A-Za-z0-9_.-]+)('\s*,\s*b?')(?:\\.|[^'\\\r\n])*('\s*\))")
_TUPLE_DOUBLE = re.compile(r'(\(\s*b?")([A-Za-z0-9_.-]+)("\s*,\s*b?")(?:\\.|[^"\\\r\n])*("\s*\))')
_QUOTED_KEY_DOUBLE_VAL = re.compile(r'(["\'])([A-Za-z0-9_.-]+)\1([ \t]*:[ \t]*)"(?:\\.|[^"\\\r\n])*"')
_QUOTED_KEY_SINGLE_VAL = re.compile(r'(["\'])([A-Za-z0-9_.-]+)\1([ \t]*:[ \t]*)\'(?:\\.|[^\'\\\r\n])*\'')
_UNQUOTED_KEY_DOUBLE_VAL = re.compile(
    r'(^|[\s,{\[(\r\n])([A-Za-z0-9_.-]+)([ \t]*[:=][ \t]*)"(?:\\.|[^"\\\r\n])*"(?:[ \t]*,[ \t]*"(?:\\.|[^"\\\r\n])*")*'
)
_UNQUOTED_KEY_SINGLE_VAL = re.compile(
    r"(^|[\s,{\[(\r\n])([A-Za-z0-9_.-]+)([ \t]*[:=][ \t]*)'(?:\\.|[^'\\\r\n])*'(?:[ \t]*,[ \t]*'(?:\\.|[^'\\\r\n])*')*"
)
_BRACKET_LIST_VAL = re.compile(r'(^|[\s,{\[(\r\n])(["\']?)([A-Za-z0-9_.-]+)\2([ \t]*[:=][ \t]*)\[([^\]\r\n]*)\]')
_URL_USERINFO = re.compile(
    r"((?:https?|wss?|postgres(?:ql)?|jdbc:[a-z0-9]+|mysql|mariadb|mongodb(?:\+srv)?|redis|amqp|bolt|clickhouse)://[^/\s:@]+:)([^/\s@]+)(@)",
    re.IGNORECASE,
)
_QUERY_PARAM = re.compile(r"""([?&])([A-Za-z0-9_.-]+)=([^&\s"'\]})#]+)""")
_HEADER_LINE = re.compile(r'(^[ \t]*|(?:>>|<<)[ \t]*"?)([A-Za-z0-9_.-]+)(:[ \t]*)([^\r\n]+)', re.MULTILINE)
_COMMA_NEXT_FIELD = re.compile(r",[ \t]*[A-Za-z0-9_.-]+[ \t]*[:=]")
_INLINE_HEADER = re.compile(
    r"""([\s,{(\[;])([A-Za-z0-9_.-]+)(:[ \t]+)((?:(?:Bearer|Basic|Digest|Token)[ \t]+)?[^\s,;\r\n"'\[\])}]+(?:;[ \t]*[A-Za-z0-9_.-]+=[^\s,;\r\n"'\[\])}]+)*)"""
)
_INLINE_KV = re.compile(
    r"""(^|[\s,{(\[;&])([A-Za-z0-9_.-]+)(=)((?:(?:Bearer|Basic|Digest|Token)[ \t]+)?[^\s,;\r\n"'\[\])}]+)"""
)
_STANDALONE_BEARER = re.compile(r"\b(Bearer)([ \t]+)([A-Za-z0-9._~+/=-]{8,})")
_STANDALONE_JWT = re.compile(r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_-])")


def _normalize_key(name: str) -> str:
    dashed = _CAMEL_BOUNDARY_2.sub(r"\1-\2", _CAMEL_BOUNDARY_1.sub(r"\1-\2", name))
    return dashed.replace("_", "-").replace(".", "-").lower()


def is_sensitive_key(name: str) -> bool:
    if not name:
        return False
    normalized = _normalize_key(name)
    if normalized in _CREDENTIAL_EXACT_KEYS:
        return True
    return any(normalized.endswith(suffix) for suffix in _CREDENTIAL_KEY_SUFFIXES)


def _is_sensitive_query_param(name: str) -> bool:
    return bool(name) and (name.lower() in _CREDENTIAL_QUERY_PARAMS or is_sensitive_key(name))


def redact_sensitive_text(value: str) -> str:
    """Redact credential headers, credential config keys, URL passwords, query tokens and bearer tokens."""
    if not value:
        return value
    text = _TUPLE_SINGLE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACTION_REPLACEMENT}{m.group(4)}"
        if is_sensitive_key(m.group(2)) else m.group(0),
        value,
    )
    text = _TUPLE_DOUBLE.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACTION_REPLACEMENT}{m.group(4)}"
        if is_sensitive_key(m.group(2)) else m.group(0),
        text,
    )
    text = _QUOTED_KEY_DOUBLE_VAL.sub(
        lambda m: f'{m.group(1)}{m.group(2)}{m.group(1)}{m.group(3)}"{REDACTION_REPLACEMENT}"'
        if is_sensitive_key(m.group(2)) else m.group(0),
        text,
    )
    text = _QUOTED_KEY_SINGLE_VAL.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(1)}{m.group(3)}'{REDACTION_REPLACEMENT}'"
        if is_sensitive_key(m.group(2)) else m.group(0),
        text,
    )
    text = _UNQUOTED_KEY_DOUBLE_VAL.sub(
        lambda m: f'{m.group(1)}{m.group(2)}{m.group(3)}"{REDACTION_REPLACEMENT}"'
        if is_sensitive_key(m.group(2)) else m.group(0),
        text,
    )
    text = _UNQUOTED_KEY_SINGLE_VAL.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}'{REDACTION_REPLACEMENT}'"
        if is_sensitive_key(m.group(2)) else m.group(0),
        text,
    )

    def _replace_bracket(m: re.Match[str]) -> str:
        if not is_sensitive_key(m.group(3)):
            return m.group(0)
        inner = m.group(5).strip()
        if inner.startswith('"'):
            wrapped = f'"{REDACTION_REPLACEMENT}"'
        elif inner.startswith("'"):
            wrapped = f"'{REDACTION_REPLACEMENT}'"
        else:
            wrapped = REDACTION_REPLACEMENT
        return f"{m.group(1)}{m.group(2)}{m.group(3)}{m.group(2)}{m.group(4)}[{wrapped}]"

    text = _BRACKET_LIST_VAL.sub(_replace_bracket, text)
    text = _URL_USERINFO.sub(lambda m: f"{m.group(1)}{REDACTION_REPLACEMENT}{m.group(3)}", text)
    text = _QUERY_PARAM.sub(
        lambda m: f"{m.group(1)}{m.group(2)}={REDACTION_REPLACEMENT}"
        if _is_sensitive_query_param(m.group(2)) else m.group(0),
        text,
    )

    def _replace_header_line(m: re.Match[str]) -> str:
        if not is_sensitive_key(m.group(2)):
            return m.group(0)
        raw = m.group(4)
        trimmed = raw.strip()
        if not trimmed or trimmed.startswith(('"', "'", "[")):
            return m.group(0)
        suffix = ""
        if m.group(1).endswith('"'):
            if raw.endswith('[\\r][\\n]"'):
                suffix = '[\\r][\\n]"'
            elif raw.endswith('"'):
                suffix = '"'
        else:
            nxt = _COMMA_NEXT_FIELD.search(raw)
            if nxt:
                suffix = raw[nxt.start():]
        return f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACTION_REPLACEMENT}{suffix}"

    text = _HEADER_LINE.sub(_replace_header_line, text)
    text = _INLINE_HEADER.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACTION_REPLACEMENT}"
        if is_sensitive_key(m.group(2)) else m.group(0),
        text,
    )
    text = _INLINE_KV.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACTION_REPLACEMENT}"
        if is_sensitive_key(m.group(2)) else m.group(0),
        text,
    )
    text = _STANDALONE_BEARER.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTION_REPLACEMENT}", text)
    text = _STANDALONE_JWT.sub(REDACTION_REPLACEMENT, text)
    return text


class RedactingFormatter(logging.Formatter):
    """Apply the shared credential redaction policy to formatted log lines and tracebacks."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_sensitive_text(super().format(record))

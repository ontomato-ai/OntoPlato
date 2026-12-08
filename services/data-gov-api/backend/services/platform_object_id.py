"""Platform object identity v2. Keep this module identical in both execution planes."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache

ALGORITHM = "object_id_v2"
UID_PATTERN = re.compile(r"objtype_[0-9a-f]{32}\Z")
_FIELD_TOKEN = re.compile(r"\{([^{}.,()]+)\.([^{},()]+)\}")


def platform_identity_rule(rule: dict, uid: str) -> dict:
    """Compile the ordered declared inputs. The server owns both UID and expression."""
    if not UID_PATTERN.fullmatch(uid):
        raise ValueError("invalid platform object type UID")
    table = str(rule.get("primary_source_table") or "").strip()
    # Older identity rules persisted the source components as ``source_columns``.
    # Keep that alias valid; otherwise a rule with a table and fields can survive
    # storage but compile to an empty expression and be reported as "missing".
    fields = [
        str(field).strip()
        for field in (rule.get("source_key_fields") or rule.get("source_columns") or [])
        if str(field or "").strip()
    ]
    if fields and not rule.get("source_key_fields"):
        # Persist the canonical spelling for consumers of the compiled rule.
        rule = {**rule, "source_key_fields": fields}
    source_constants = rule.get("source_constants") if isinstance(rule.get("source_constants"), dict) else {}
    constant_fields = sorted(str(field).strip() for field in source_constants if str(field).strip())
    tokens = ["{" + table + "." + field + "}" for field in constant_fields + fields]
    if table and fields and not all(_FIELD_TOKEN.fullmatch(token) for token in tokens):
        raise ValueError("对象身份来源字段不能表示为确定性字段引用")
    expression = f"{ALGORITHM}({{{uid}}},{','.join(tokens)})" if table and tokens else ""
    return {**rule, "object_type_uid": uid, "object_id_algorithm": ALGORITHM, "id_expression": expression}


@lru_cache(maxsize=1024)
def parse_platform_identity_expression(expression: str) -> tuple[str, tuple[tuple[str, str], ...]] | None:
    if not expression.startswith(ALGORITHM + "(") or not expression.endswith(")"):
        return None
    parts = expression[len(ALGORITHM) + 1:-1].split(",")
    if len(parts) < 2 or not re.fullmatch(r"\{objtype_[0-9a-f]{32}\}", parts[0]):
        return None
    fields = [_FIELD_TOKEN.fullmatch(part) for part in parts[1:]]
    if not all(fields):
        return None
    return parts[0][1:-1], tuple(match.groups() for match in fields)


def _atom(value):
    if isinstance(value, str):
        return ["text", value] if value.strip() else None
    if isinstance(value, bool):
        return ["bool", value]
    if isinstance(value, (int, float, Decimal)):
        number = Decimal(str(value))
        if not number.is_finite():
            return None
        fixed = format(number, "f") if number else "0"
        return ["number", fixed.rstrip("0").rstrip(".") if "." in fixed else fixed]
    if isinstance(value, (datetime, date)):
        # Persisted source rows use ISO wire text while direct DB readers may
        # retain date objects. Both execution planes must hash the same atom.
        return ["text", value.isoformat()]
    return None


def render_platform_id(expression: str, rows: Mapping) -> str | None:
    parsed = parse_platform_identity_expression(expression)
    if not parsed:
        return None
    uid, fields = parsed
    values = []
    for table, field in fields:
        row = rows.get(table)
        atom = _atom(row.get(field)) if isinstance(row, Mapping) else None
        if atom is None:
            return None
        values.append(atom)
    data = json.dumps([ALGORITHM, uid, values], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()

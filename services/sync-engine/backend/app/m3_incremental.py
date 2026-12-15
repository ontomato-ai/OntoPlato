from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Mapping


SUPPORTED_M3_TYPES = {
    "varchar",
    "text",
    "int",
    "bigint",
    "double",
    "float",
    "boolean",
    "date",
    "timestamp",
}

M3_TYPE_ALIASES = {
    "string": "varchar",
    "char": "varchar",
    "integer": "int",
    "smallint": "int",
    "long": "bigint",
    "number": "double",
    "decimal": "double",
    "numeric": "double",
    "bool": "boolean",
    "datetime": "timestamp",
}

_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_INTEGER_PATTERN = re.compile(r"^[+-]?\d+$")
_INT_RANGES = {
    "int": (-(2**31), 2**31 - 1),
    "bigint": (-(2**63), 2**63 - 1),
}


class M3ValueError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
















def normalize_m3_type(raw_type: Any) -> str:
    text = str(raw_type or "varchar").strip().lower().split("(", 1)[0]
    normalized = M3_TYPE_ALIASES.get(text, text)
    if normalized not in SUPPORTED_M3_TYPES:
        raise M3ValueError("unsupported_m3_type", f"M3 type is not supported: {raw_type}")
    return normalized


def _normalize_integer(value: Any, m3_type: str) -> int:
    if isinstance(value, bool):
        raise M3ValueError("invalid_integer", "Boolean values cannot be used as integers")
    text = str(value).strip()
    if not _INTEGER_PATTERN.fullmatch(text):
        raise M3ValueError("invalid_integer", f"Invalid {m3_type} value")
    number = int(text)
    lower, upper = _INT_RANGES[m3_type]
    if number < lower or number > upper:
        raise M3ValueError("integer_out_of_range", f"{m3_type} value is out of range")
    return number


def _normalize_float(value: Any) -> float:
    if isinstance(value, bool):
        raise M3ValueError("invalid_number", "Boolean values cannot be used as numbers")
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise M3ValueError("invalid_number", "Invalid floating-point value") from exc
    if not math.isfinite(number):
        raise M3ValueError("non_finite_number", "NaN and Infinity are not supported")
    return number


def _normalize_boolean(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value in (0, 1):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "t", "yes", "y", "是"}:
        return True
    if text in {"0", "false", "f", "no", "n", "否"}:
        return False
    raise M3ValueError("invalid_boolean", "Invalid boolean value")


def _normalize_date(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    try:
        return date.fromisoformat(text).isoformat()
    except (TypeError, ValueError):
        try:
            return _parse_timestamp(text).date().isoformat()
        except M3ValueError as exc:
            raise M3ValueError("invalid_date", "Date must use ISO YYYY-MM-DD format") from exc


def _parse_timestamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except (TypeError, ValueError) as exc:
        raise M3ValueError("invalid_timestamp", "Timestamp must use ISO format") from exc


def _normalize_timestamp(value: Any) -> str:
    return _parse_timestamp(value).isoformat(sep=" ")


def normalize_m3_scalar(value: Any, raw_type: Any) -> Any:
    m3_type = normalize_m3_type(raw_type)
    if value is None:
        return None
    if m3_type in {"varchar", "text"}:
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return str(value)
    if m3_type in {"int", "bigint"}:
        return _normalize_integer(value, m3_type)
    if m3_type in {"double", "float"}:
        return _normalize_float(value)
    if m3_type == "boolean":
        return _normalize_boolean(value)
    if m3_type == "date":
        return _normalize_date(value)
    if m3_type == "timestamp":
        return _normalize_timestamp(value)
    raise M3ValueError("unsupported_m3_type", f"M3 type is not supported: {raw_type}")


def m3_strict_literal(value: Any, raw_type: Any) -> str:
    normalized_type = normalize_m3_type(raw_type)
    normalized = normalize_m3_scalar(value, normalized_type)
    if normalized is None:
        return "NULL"
    if normalized_type == "boolean":
        return "true" if normalized else "false"
    if normalized_type in {"int", "bigint", "double", "float"}:
        return str(normalized)
    return "'" + str(normalized).replace("'", "''") + "'"






















def _identifier(value: str) -> str:
    text = str(value or "").strip()
    if not _IDENTIFIER_PATTERN.fullmatch(text):
        raise ValueError(f"Invalid M3 identifier: {value}")
    return text.lower()






def build_rename_field_mql(namespace: str, class_name: str, old_name: str, new_name: str) -> str:
    return (
        f"alter class /{_identifier(namespace)}/{_identifier(class_name)} rename "
        f"{_identifier(old_name)} {_identifier(new_name)}"
    )




def build_delete_object_mql(namespace: str, class_name: str, object_id: str) -> str:
    escaped_id = str(object_id).replace("'", "''")
    return f"delete from /{_identifier(namespace)}/{_identifier(class_name)} where id='{escaped_id}'"


def build_object_upsert_mql(
    namespace: str,
    class_name: str,
    values: Mapping[str, Any],
    column_types: Mapping[str, Any],
) -> str:
    if "id" not in values or not str(values.get("id") or "").strip():
        raise ValueError("Object upsert requires a stable id")
    columns = ["id", *sorted(key for key in values if key != "id")]
    names = [_identifier(column) for column in columns]
    literals = [m3_strict_literal(values[column], column_types.get(column, "varchar")) for column in columns]
    return (
        f"insert into /{_identifier(namespace)}/{_identifier(class_name)}({','.join(names)}) "
        f"values({','.join(literals)})"
    )





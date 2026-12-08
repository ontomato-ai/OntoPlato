"""JSON attribute text that keeps exact numeric tokens across staging."""
from __future__ import annotations

from decimal import Decimal
import json
from typing import Any


def exact_json_text(value: Any) -> str:
    # This only runs for a JSON attribute, never for the staging values envelope:
    # decimal scalar attributes intentionally retain their separate type contract.
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("JSON 数值不接受 NaN 或 Infinity")
        return str(value)
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("JSON 对象的字段名必须是字符串")
        return "{" + ",".join(json.dumps(key, ensure_ascii=False) + ":" + exact_json_text(item)
                              for key, item in value.items()) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(exact_json_text(item) for item in value) + "]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False)

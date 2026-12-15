"""Typed source-values/v2 wire values; JSON pointers retain exact scalar types."""
from __future__ import annotations

import base64
import math
import hashlib
import json
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any


def encode_wire_value(value: Any) -> tuple[Any, dict[str, str]]:
    types: dict[str, str] = {}

    def encode(item: Any, path: str) -> Any:
        if isinstance(item, Decimal):
            if not item.is_finite():
                raise ValueError(f"source_non_finite_value: {path}")
            types[path] = "decimal"
            return str(item)
        if isinstance(item, int) and not isinstance(item, bool) and abs(item) > 2**53 - 1:
            types[path] = "integer"
            return str(item)
        if isinstance(item, (bytes, bytearray, memoryview)):
            types[path] = "bytes-base64"
            return base64.b64encode(item).decode("ascii")
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError(f"source_non_finite_value: {path}")
        if isinstance(item, dict):
            return {str(key): encode(child, path + "/" + str(key).replace("~", "~0").replace("/", "~1"))
                    for key, child in item.items()}
        if isinstance(item, (list, tuple)):
            return [encode(child, path + "/" + str(index)) for index, child in enumerate(item)]
        if isinstance(item, (datetime, date, time)):
            types[path] = "datetime" if isinstance(item, datetime) else "time" if isinstance(item, time) else "date"
            return item.isoformat()
        if item is None or isinstance(item, (str, bool, int, float)):
            return item
        raise ValueError(f"source_wire_type_unsupported: {path}: {type(item).__name__}")

    return encode(value, ""), types


def decode_wire_value(value: Any, types: dict[str, str] | None = None) -> Any:
    remaining = dict(types or {})

    def decode(item: Any, path: str) -> Any:
        kind = remaining.pop(path, None)
        if kind:
            if not isinstance(item, str):
                raise ValueError(f"source_wire_type_invalid: {path}")
            if kind == "decimal":
                result = Decimal(item)
                if not result.is_finite():
                    raise ValueError(f"source_non_finite_value: {path}")
                return result
            if kind == "integer":
                return int(item)
            if kind in {"datetime", "date", "time"}:
                return {"datetime": datetime, "date": date, "time": time}[kind].fromisoformat(item)
            if kind == "bytes-base64":
                return base64.b64decode(item, validate=True)
            raise ValueError(f"source_wire_type_unsupported: {path}: {kind}")
        if isinstance(item, dict):
            return {key: decode(child, path + "/" + str(key).replace("~", "~0").replace("/", "~1"))
                    for key, child in item.items()}
        if isinstance(item, list):
            return [decode(child, path + "/" + str(index)) for index, child in enumerate(item)]
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError(f"source_non_finite_value: {path}")
        return item

    result = decode(value, "")
    if remaining:
        raise ValueError(f"source_wire_path_missing: {next(iter(remaining))}")
    return result


def decode_persisted_row(value: Any, source_row_ref: dict | None = None) -> dict:
    payload = dict(value or {})
    metadata = (source_row_ref or {}).get("typed_values")
    if metadata is None:
        return payload
    if not isinstance(metadata, dict) or metadata.get("contract") != "typed-values/v1" or not isinstance(metadata.get("types"), dict):
        raise ValueError("typed_values_contract_invalid")
    synthetic_key = payload.pop("__datagov_row_key", None)
    # psycopg 的旧 JSON loader 使用 Decimal；无标记 JSON number 原本是 float，
    # 新侧车行需恢复该 JSON 语义才能校验跨服务摘要，精确 Decimal 始终有文本标记。
    def json_numbers(item):
        if isinstance(item, Decimal):
            return float(item)
        if isinstance(item, dict):
            return {key: json_numbers(child) for key, child in item.items()}
        if isinstance(item, list):
            return [json_numbers(child) for child in item]
        return item
    result = decode_wire_value(json_numbers(payload), metadata["types"])
    if metadata.get("hash") is not None:
        encoded, types = encode_wire_value(result)
        canonical = json.dumps({"contract": "typed-values/v1", "value": encoded, "types": types},
                               ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        digest = "typed-values/v1:sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        if metadata["hash"] != digest:
            raise ValueError("typed_values_hash_mismatch")
    if synthetic_key is not None:
        result["__datagov_row_key"] = synthetic_key
    return result

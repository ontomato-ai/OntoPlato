"""来源值显式类型封套；类型侧车不占用用户 JSON 字段，不猜测旧值。"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

from services.source_wire_values import decode_wire_value, encode_wire_value

TYPED_VALUES_CONTRACT = "typed-values/v1"


def encode_typed(value: Any) -> dict[str, Any]:
    payload, types = encode_wire_value(value)
    return {"contract": TYPED_VALUES_CONTRACT, "value": payload, "types": types}


def decode_typed(envelope: Mapping[str, Any]) -> Any:
    if envelope.get("contract") != TYPED_VALUES_CONTRACT or "value" not in envelope:
        raise ValueError("typed_values_contract_invalid")
    types = envelope.get("types")
    if not isinstance(types, dict):
        raise ValueError("typed_values_types_invalid")
    return decode_wire_value(envelope["value"], types)


def typed_value_hash(value: Any) -> str:
    payload = json.dumps(encode_typed(value), ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
    return TYPED_VALUES_CONTRACT + ":sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def encode_persisted_row(row: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    envelope = encode_typed(dict(row))
    return envelope["value"], {"contract": TYPED_VALUES_CONTRACT,
                                "types": envelope["types"], "hash": typed_value_hash(dict(row))}


def decode_persisted_row(row: Any, source_row_ref: Mapping[str, Any] | None = None) -> dict[str, Any]:
    payload = dict(row or {})
    metadata = (source_row_ref or {}).get("typed_values")
    if metadata is None:
        return payload
    if not isinstance(metadata, dict):
        raise ValueError("typed_values_metadata_invalid")
    result = decode_typed({**metadata, "value": payload})
    if metadata.get("hash") is not None and metadata["hash"] != typed_value_hash(result):
        raise ValueError("typed_values_hash_mismatch")
    return result

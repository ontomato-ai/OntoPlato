"""Lossless JSON transport for source-values/v2 (types use RFC 6901 pointers)."""
from __future__ import annotations

import base64
import math
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, Mapping
from uuid import UUID

WIRE_CONTRACT = "source-values/v2"


class SourceWireValueError(ValueError):
    def __init__(self, message: str, *, path: str, code: str = "source_wire_value_invalid"):
        super().__init__(f"{message} (path={path or '/'})")
        self.path = path
        self.code = code


def _pointer(parent: str, key: Any) -> str:
    return parent + "/" + str(key).replace("~", "~0").replace("/", "~1")


def encode_wire_value(value: Any) -> tuple[Any, dict[str, str]]:
    types: dict[str, str] = {}

    def walk(item: Any, path: str) -> Any:
        if item is None or isinstance(item, (bool, str)):
            return item
        if isinstance(item, int):
            if abs(item) > 2**53 - 1:
                types[path] = "integer"
                return str(item)
            return item
        # numpy 标量只在来源边界解包，普通日志 JSON 语义保持不变。
        scalar = getattr(item, "item", None)
        if callable(scalar):
            return walk(scalar(), path)
        if isinstance(item, Decimal):
            if not item.is_finite():
                raise SourceWireValueError("来源包含非有限数值", path=path, code="source_non_finite_value")
            types[path] = "decimal"
            return str(item)
        if isinstance(item, float):
            if not math.isfinite(item):
                raise SourceWireValueError("来源包含非有限数值", path=path, code="source_non_finite_value")
            return item
        if isinstance(item, (bytes, bytearray, memoryview)):
            types[path] = "bytes-base64"
            return base64.b64encode(bytes(item)).decode("ascii")
        if isinstance(item, (datetime, date, time)):
            types[path] = "datetime" if isinstance(item, datetime) else "time" if isinstance(item, time) else "date"
            return item.isoformat()
        if isinstance(item, UUID):
            return str(item)
        if isinstance(item, Mapping):
            return {str(key): walk(child, _pointer(path, key)) for key, child in item.items()}
        if isinstance(item, (list, tuple)):
            return [walk(child, _pointer(path, index)) for index, child in enumerate(item)]
        raise SourceWireValueError(
            f"来源值类型无法无损传输: {type(item).__name__}", path=path,
            code="source_wire_type_unsupported",
        )

    return walk(value, ""), types


def decode_wire_value(value: Any, types: Mapping[str, str] | None = None) -> Any:
    declared = dict(types or {})

    def walk(item: Any, path: str) -> Any:
        kind = declared.pop(path, None)
        if kind and not isinstance(item, str):
            raise SourceWireValueError("带类型标记的来源值必须为文本", path=path, code="source_wire_type_invalid")
        if kind == "decimal":
            number = Decimal(str(item))
            if not number.is_finite():
                raise SourceWireValueError("来源包含非有限数值", path=path, code="source_non_finite_value")
            return number
        if kind == "integer":
            return int(item)
        if kind in {"datetime", "date", "time"}:
            return {"datetime": datetime, "date": date, "time": time}[kind].fromisoformat(item)
        if kind == "bytes-base64":
            return base64.b64decode(str(item), validate=True)
        if kind:
            raise SourceWireValueError(f"未知来源值类型: {kind}", path=path)
        if isinstance(item, dict):
            return {str(key): walk(child, _pointer(path, key)) for key, child in item.items()}
        if isinstance(item, list):
            return [walk(child, _pointer(path, index)) for index, child in enumerate(item)]
        if isinstance(item, float) and not math.isfinite(item):
            raise SourceWireValueError("来源包含非有限数值", path=path, code="source_non_finite_value")
        return item

    result = walk(value, "")
    if declared:
        raise SourceWireValueError("来源类型标记引用了不存在的路径", path=next(iter(declared)), code="source_wire_path_missing")
    return result

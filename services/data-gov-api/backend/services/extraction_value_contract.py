"""Portable JSON value contract used by the modeling and sync service images."""
import math
from decimal import Decimal

_TYPES = {"string", "integer", "number", "boolean", "null", "object", "array"}


def validate_shape(schema, depth=0):
    if depth > 12 or not isinstance(schema, dict):
        raise ValueError("value_schema 需要有限层级的 JSON 类型声明")
    kind = schema.get("type")
    if not isinstance(kind, str) or kind not in _TYPES:
        raise ValueError("value_schema.type 需要明确的 JSON 类型")
    keywords = {"type", "nullable", "enum"}
    if "nullable" in schema and type(schema["nullable"]) is not bool:
        raise ValueError("nullable 必须为布尔值")
    if "enum" in schema and (not isinstance(schema["enum"], list) or not schema["enum"]):
        raise ValueError("enum 需要非空候选数组")
    if kind == "array":
        keywords.update(("items", "minItems", "maxItems"))
        validate_shape(schema.get("items"), depth + 1)
        for key in ("minItems", "maxItems"):
            if key in schema and (type(schema[key]) is not int or schema[key] < 0):
                raise ValueError(f"{key} 需要非负整数")
        if schema.get("minItems", 0) > schema.get("maxItems", math.inf):
            raise ValueError("minItems 不得超过 maxItems")
    if kind == "object":
        keywords.update(("properties", "required"))
        props = schema.get("properties")
        required = schema.get("required", [])
        if not isinstance(props, dict) or not 1 <= len(props) <= 64 or not all(isinstance(k, str) and k for k in props):
            raise ValueError("对象需要声明成员字段 properties")
        if not isinstance(required, list) or not all(isinstance(k, str) and k in props for k in required):
            raise ValueError("required 必须引用已声明的字段")
        for child in props.values():
            validate_shape(child, depth + 1)
    if set(schema) - keywords:
        raise ValueError(f"未知类型参数 {sorted(set(schema) - keywords)}")


def value_paths(value, schema, path=""):
    """Validate one native JSON value and yield its evidence-bearing JSON Pointers."""
    kind = schema["type"]
    if value is None and schema.get("nullable"):
        yield path
        return
    matches = {"string": isinstance(value, str), "integer": type(value) is int,
               "number": type(value) in (int, float, Decimal), "boolean": type(value) is bool,
               "object": isinstance(value, dict), "array": isinstance(value, list), "null": value is None}
    if not matches[kind] or (type(value) is float and not math.isfinite(value)) or (isinstance(value, Decimal) and not value.is_finite()):
        raise ValueError(f"{path or '/'} 应为 {kind}")
    if "enum" in schema and not any(type(v) is type(value) and v == value for v in schema["enum"]):
        raise ValueError(f"{path or '/'} 超出枚举")
    if kind == "array":
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", math.inf):
            raise ValueError(f"{path or '/'} 数组长度超出契约")
        for index, item in enumerate(value):
            yield from value_paths(item, schema["items"], f"{path}/{index}")
    if kind == "object":
        props = schema["properties"]
        if set(value) - props.keys() or set(schema.get("required", [])) - value.keys():
            raise ValueError(f"{path or '/'} 含未声明的字段或缺少必填字段")
        for name, item in value.items():
            token = name.replace("~", "~0").replace("/", "~1")
            yield from value_paths(item, props[name], f"{path}/{token}")
    if kind not in {"array", "object"} or not value:
        yield path


def validate_field_shape(field):
    schema = field.get("value_schema")
    if schema is not None:
        validate_shape(schema)
        kind = {"list": "array", "json": "object", "varchar": "string", "text": "string",
                "decimal": "number", "float": "number", "int": "integer", "bool": "boolean"}.get(field["type"], field["type"])
        if kind != schema["type"]:
            raise ValueError("value_schema.type 与输出字段类型不一致")

"""Deterministic ontology attribute constraint and generation contracts."""

from __future__ import annotations

from datetime import date, datetime
from numbers import Real
import re
from math import isfinite
from typing import Any

from services.field_type_contract import canonical_governance_type


ATTRIBUTE_CONTRACT_VERSION = "attribute_contract/v1"
_STRING_TYPES = {"varchar", "text"}
# decimal 与 double 同属数值族：decimal 保留定点/标度语义（DB 的 NUMERIC/DECIMAL、
# 货币列），发布层（M3/SmartQA）统一投影为 double。
_NUMERIC_TYPES = {"int", "bigint", "double", "decimal"}
_TEMPORAL_TYPES = {"date", "timestamp"}
_SUPPORTED_TYPES = _STRING_TYPES | _NUMERIC_TYPES | _TEMPORAL_TYPES | {"boolean"}


def _object(value: Any, field: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{field} 必须是对象")
    return dict(value)


def _number(value: Any, field: str) -> float | int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{field} 必须是数字")
    return value


def _temporal(value: Any, data_type: str, field: str) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    try:
        if data_type == "date":
            date.fromisoformat(text)
        else:
            datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} 必须是 ISO {data_type} 值") from exc
    return text


def _normalize_enum(value: Any) -> list[Any] | None:
    if value is None:
        return None
    raw_values = value.get("values") if isinstance(value, dict) else value
    if not isinstance(raw_values, list) or not raw_values:
        raise ValueError("enum 必须是非空数组或包含 values 的对象")
    result: list[Any] = []
    for item in raw_values:
        if isinstance(item, (dict, list)):
            raise ValueError("enum 值必须是标量")
        if item not in result:
            result.append(item)
    return result


def _validate_enum_types(values: list[Any] | None, data_type: str) -> None:
    if values is None:
        return
    for item in values:
        valid = (
            isinstance(item, str)
            if data_type in _STRING_TYPES | _TEMPORAL_TYPES
            else isinstance(item, bool)
            if data_type == "boolean"
            else isinstance(item, int) and not isinstance(item, bool)
            if data_type in {"int", "bigint"}
            else isinstance(item, Real) and not isinstance(item, bool)
            if data_type in {"double", "decimal"}
            else False
        )
        if not valid:
            raise ValueError(f"enum 值类型与属性类型 {data_type} 不一致")
        if data_type in _TEMPORAL_TYPES:
            _temporal(item, data_type, "enum")


class UnsupportedValueDomainError(ValueError):
    def __init__(self, index: int):
        self.path = f"attributes[{index}].value_domain"
        super().__init__(
            f"{self.path} 不受支持。允许值使用 constraint_spec.enum，"
            "编码含义使用 constraint_spec.enum_dictionary，数据转换使用字段映射规则。"
        )


def _normalize_enum_dictionary(value: Any, data_type: str, allowed: list[Any] | None) -> dict[str, Any] | None:
    if value is None:
        return None
    field = "constraint_spec.enum_dictionary"
    spec = _object(value, field)
    if set(spec) - {"items", "completeness"} or spec.get("completeness") not in ("confirmed", "observed"):
        raise ValueError(f"{field} 需要 items 以及 confirmed 或 observed 的 completeness")
    items = spec.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError(f"{field}.items 必须是非空数组，清除请传 null")
    entries = []
    seen = set()
    for index, item in enumerate(items):
        path = f"{field}.items[{index}]"
        entry = _object(item, path)
        code, label = entry.get("value"), entry.get("label")
        if set(entry) - {"value", "label", "evidence_refs"} or not isinstance(label, str) or not label.strip():
            raise ValueError(f"{path} 需要合法 value 和非空 label")
        _validate_enum_types([code], data_type)
        if (isinstance(code, str) and not code.strip()) or (isinstance(code, float) and not isfinite(code)):
            raise ValueError(f"{path}.value 必须是非空有限值")
        if code in seen or (allowed is not None and code not in allowed):
            raise ValueError(f"{path}.value 重复或超出枚举允许值")
        seen.add(code)
        refs = entry.get("evidence_refs")
        if refs is not None and not isinstance(refs, list):
            raise ValueError(f"{path}.evidence_refs 必须是数组")
        entries.append({"value": code, "label": label.strip(), **({"evidence_refs": refs} if refs else {})})
    if spec["completeness"] == "confirmed" and allowed is not None and seen != set(allowed):
        raise ValueError(f"{field} 的完整值域必须覆盖所有枚举允许值")
    return {"completeness": spec["completeness"], "items": entries}


def normalize_attribute_contract(
    data_type: Any,
    constraint_spec: Any = None,
    generation_spec: Any = None,
    *,
    required: bool | None = None,
) -> dict[str, dict[str, Any]]:
    """Normalize and reject contradictory attribute contracts."""

    canonical_type = canonical_governance_type(data_type)
    if canonical_type not in _SUPPORTED_TYPES:
        raise ValueError(f"不支持的本体属性类型: {data_type}")

    constraints = _object(constraint_spec, "constraint_spec")
    version = str(constraints.get("schema_version") or ATTRIBUTE_CONTRACT_VERSION).strip()
    if version != ATTRIBUTE_CONTRACT_VERSION:
        raise ValueError(f"不支持的 constraint_spec.schema_version: {version}")

    physical = _object(constraints.get("physical"), "constraint_spec.physical")
    role = physical.get("postgresql_write_role")
    if role is not None:
        allowed = {"stable_uuid": _STRING_TYPES, "sync_revision": {"int", "bigint"},
                   "logical_delete": {"boolean"}, "write_origin": _STRING_TYPES}
        if not isinstance(role, str) or canonical_type not in allowed.get(role, set()):
            raise ValueError("PostgreSQL 同步维护方式与属性类型不匹配")
    length_keys = {"min_length", "max_length"}
    if canonical_type not in _STRING_TYPES and length_keys.intersection(physical):
        raise ValueError("min_length/max_length 只适用于字符串属性")
    for key in length_keys:
        if key in physical and (
            isinstance(physical[key], bool)
            or not isinstance(physical[key], int)
            or physical[key] < 0
        ):
            raise ValueError(f"physical.{key} 必须是非负整数")
    if physical.get("min_length") is not None and physical.get("max_length") is not None:
        if physical["min_length"] > physical["max_length"]:
            raise ValueError("physical.min_length 不能大于 max_length")

    range_spec = _object(constraints.get("range"), "constraint_spec.range")
    if range_spec and canonical_type not in _NUMERIC_TYPES | _TEMPORAL_TYPES:
        raise ValueError("range 只适用于数值或日期时间属性")
    if canonical_type in _NUMERIC_TYPES:
        minimum = _number(range_spec.get("min"), "range.min")
        maximum = _number(range_spec.get("max"), "range.max")
    elif canonical_type in _TEMPORAL_TYPES:
        minimum = _temporal(range_spec.get("min"), canonical_type, "range.min")
        maximum = _temporal(range_spec.get("max"), canonical_type, "range.max")
    else:
        minimum = maximum = None
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ValueError("range.min 不能大于 range.max")
    normalized_range = {}
    if range_spec:
        normalized_range = {
            "min": minimum,
            "max": maximum,
            "min_inclusive": bool(range_spec.get("min_inclusive", True)),
            "max_inclusive": bool(range_spec.get("max_inclusive", True)),
        }

    format_spec = _object(constraints.get("format"), "constraint_spec.format")
    if format_spec and canonical_type not in _STRING_TYPES:
        raise ValueError("format 只适用于字符串属性")
    if format_spec:
        kind = str(format_spec.get("kind") or "regex").strip()
        if kind != "regex":
            raise ValueError("首版 format.kind 仅支持 regex")
        pattern = str(format_spec.get("pattern") or "")
        if not pattern:
            raise ValueError("format.pattern 不能为空")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError("format.pattern 不是有效正则表达式") from exc
        format_spec = {"kind": kind, "pattern": pattern}

    enum_values = _normalize_enum(constraints.get("enum"))
    _validate_enum_types(enum_values, canonical_type)
    enum_dictionary = _normalize_enum_dictionary(constraints.get("enum_dictionary"), canonical_type, enum_values)
    null_policy = _object(constraints.get("null_policy"), "constraint_spec.null_policy")
    if required is not None and "allowed" in null_policy:
        expected_allowed = not required
        if bool(null_policy["allowed"]) is not expected_allowed:
            raise ValueError("required 与 null_policy.allowed 定义不一致")
    if required is not None:
        null_policy["allowed"] = not required
    cardinality = _object(constraints.get("cardinality"), "constraint_spec.cardinality")
    # Imported data dictionaries supply provenance and the evidence used by the mapping compiler.
    dictionary_keys = ("maintenance", "business_rule", "enum_options_text", "declared_type",
                       "design_source", "required_mode", "source_sheet", "source_workbook")
    normalized_constraints = {
        **{key: constraints[key] for key in dictionary_keys if isinstance(constraints.get(key), str)},
        "schema_version": ATTRIBUTE_CONTRACT_VERSION,
        **({"semantic_type": str(constraints["semantic_type"]).strip()} if constraints.get("semantic_type") else {}),
        **({"physical": physical} if physical else {}),
        **({"range": normalized_range} if normalized_range else {}),
        **({"format": format_spec} if format_spec else {}),
        **({"enum": enum_values} if enum_values is not None else {}),
        **({"enum_dictionary": enum_dictionary} if enum_dictionary is not None else {}),
        **({"cardinality": {**cardinality, "unique": bool(cardinality.get("unique", False))}} if cardinality else {}),
        **({"null_policy": {**null_policy, "allowed": bool(null_policy.get("allowed", True))}} if null_policy else {}),
        **({"provenance": list(constraints["provenance"])} if isinstance(constraints.get("provenance"), list) else {}),
    }

    generation = _object(generation_spec, "generation_spec")
    generation_version = str(generation.get("schema_version") or ATTRIBUTE_CONTRACT_VERSION).strip()
    if generation and generation_version != ATTRIBUTE_CONTRACT_VERSION:
        raise ValueError(f"不支持的 generation_spec.schema_version: {generation_version}")
    if "null_rate" in generation:
        null_rate = _number(generation["null_rate"], "generation_spec.null_rate")
        if null_rate is None or not 0 <= null_rate <= 1:
            raise ValueError("generation_spec.null_rate 必须在 0 到 1 之间")
        if normalized_constraints.get("null_policy", {}).get("allowed") is False and null_rate > 0:
            raise ValueError("禁止空值的属性不能配置大于 0 的 null_rate")
    normalized_generation = (
        {"schema_version": ATTRIBUTE_CONTRACT_VERSION, **generation}
        if generation
        else {}
    )
    return {
        "data_type": canonical_type,
        "constraint_spec": normalized_constraints,
        "generation_spec": normalized_generation,
    }


def validate_attribute_value(
    value: Any,
    data_type: Any,
    constraint_spec: Any,
) -> list[dict[str, Any]]:
    """Return deterministic validation issues for one attribute value."""

    contract = normalize_attribute_contract(data_type, constraint_spec, {})
    canonical_type = contract["data_type"]
    constraints = contract["constraint_spec"]
    issues: list[dict[str, Any]] = []
    if value is None:
        if constraints.get("null_policy", {}).get("allowed") is False:
            issues.append({"code": "null_not_allowed", "message": "属性值不能为空"})
        return issues

    if canonical_type in _STRING_TYPES:
        if not isinstance(value, str):
            return [{"code": "type_mismatch", "message": "属性值必须是字符串"}]
        physical = constraints.get("physical") or {}
        if physical.get("min_length") is not None and len(value) < physical["min_length"]:
            issues.append({"code": "min_length", "message": "属性值短于最小长度"})
        if physical.get("max_length") is not None and len(value) > physical["max_length"]:
            issues.append({"code": "max_length", "message": "属性值超过最大长度"})
        pattern = (constraints.get("format") or {}).get("pattern")
        if pattern and re.fullmatch(pattern, value) is None:
            issues.append({"code": "pattern", "message": "属性值不符合格式约束"})
    elif canonical_type in {"int", "bigint"}:
        if isinstance(value, bool) or not isinstance(value, int):
            return [{"code": "type_mismatch", "message": "属性值必须是整数"}]
    elif canonical_type == "double":
        if isinstance(value, bool) or not isinstance(value, Real):
            return [{"code": "type_mismatch", "message": "属性值必须是数值"}]
    elif canonical_type == "boolean":
        if not isinstance(value, bool):
            return [{"code": "type_mismatch", "message": "属性值必须是布尔值"}]
    elif canonical_type in _TEMPORAL_TYPES:
        try:
            _temporal(value, canonical_type, "value")
        except ValueError:
            return [{"code": "type_mismatch", "message": f"属性值必须是 ISO {canonical_type}"}]

    enum_values = constraints.get("enum")
    if enum_values is not None and value not in enum_values:
        issues.append({"code": "enum", "message": "属性值不在允许值域内"})
    range_spec = constraints.get("range") or {}
    comparable = str(value) if canonical_type in _TEMPORAL_TYPES else value
    minimum = range_spec.get("min")
    maximum = range_spec.get("max")
    if minimum is not None and (
        comparable < minimum
        or (comparable == minimum and not range_spec.get("min_inclusive", True))
    ):
        issues.append({"code": "minimum", "message": "属性值低于允许下限"})
    if maximum is not None and (
        comparable > maximum
        or (comparable == maximum and not range_spec.get("max_inclusive", True))
    ):
        issues.append({"code": "maximum", "message": "属性值高于允许上限"})
    return issues

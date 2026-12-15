"""Structural operator parameters shared by authoring, compile and sample trial run.

The data-sync service carries the same contract in pipeline/operator_contract.py.
Validate configuration before inspecting a row: NULL/empty inputs cannot prove
that an unsupported opcode configuration is executable.
"""
from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
import math
from typing import Any

MAPPING_OPERATOR_CONTRACT_VERSION = "mapping-operator-params/v1"

CAST_ALIASES = {
    **dict.fromkeys(("string", "str", "char", "varchar", "text", "enum"), "string"),
    **dict.fromkeys(("integer", "int", "smallint", "long", "bigint"), "integer"),
    **dict.fromkeys(("decimal", "number", "numeric", "float", "double", "real"), "decimal"),
    **dict.fromkeys(("boolean", "bool"), "boolean"),
    **dict.fromkeys(("datetime", "timestamp", "timestamptz"), "datetime"),
    "date": "date", "time": "time",
}
_LOOKUP_FIELDS = {"table", "match_field", "match_fields", "return_field"}


def _lookup_descriptor(value: Any) -> bool:
    return isinstance(value, Mapping) and (
        len(_LOOKUP_FIELDS.intersection(value)) >= 2
        or "datasource_id" in value and "table" in value
    )


_CLASSIFY_TYPES = {"integer", "decimal", "string", "boolean"}
_CLASSIFY_POLICIES = {"fail", "default", "null"}
_CLASSIFY_BOUND_FLAGS = {"include_min": "min", "include_max": "max"}


def _classify_key(value: Any, value_type: str) -> Any:
    if value_type == "decimal" and type(value) in (int, float, Decimal):
        number = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
        if number.is_finite():
            return number
    if type(value) is {"integer": int, "string": str, "boolean": bool}.get(value_type):
        return value
    raise ValueError(f"classify 需要 {value_type} 类型的有限标量")


def _classify_interval(case: Mapping[str, Any], value_type: str) -> tuple[Any, Any, bool, bool]:
    if "equals" in case:
        key = _classify_key(case["equals"], value_type)
        return key, key, True, True
    lower = _classify_key(case["min"], value_type) if "min" in case else None
    upper = _classify_key(case["max"], value_type) if "max" in case else None
    include_min = case.get("include_min", True)
    include_max = case.get("include_max", False)
    if value_type == "integer":
        # 整数开区间转换到实际可命中的闭区间后检测空区间与重叠。
        lower = lower + (not include_min) if lower is not None else None
        upper = upper - (not include_max) if upper is not None else None
        include_min = include_max = True
    return lower, upper, include_min, include_max


def _classify_result_type(value: Any) -> type | None:
    if value is None:
        return None
    if type(value) in (int, bool, str):
        return type(value)
    if type(value) is float and math.isfinite(value):
        return int  # JSON 数值可同列混用整数和小数，布尔值保持独立。
    raise ValueError("classify 结果必须是有限的 JSON 标量")


def _normalize_classify(values: dict[str, Any]) -> dict[str, Any]:
    if set(values) - {"value_type", "cases", "on_null", "on_unmatched", "default"}:
        raise ValueError("classify 参数包含未知字段")
    value_type = values.get("value_type")
    if not isinstance(value_type, str) or value_type not in _CLASSIFY_TYPES:
        raise ValueError("classify.value_type 必须是 integer、decimal、string 或 boolean")
    cases = values.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("classify.cases 必须为非空数组")
    result_types = set()
    intervals = []
    for index, case in enumerate(cases):
        if not isinstance(case, Mapping) or "result" not in case:
            raise ValueError(f"classify.cases[{index}] 必须声明 result")
        keys = set(case) - {"result"}
        if keys != {"equals"}:
            if (value_type not in {"integer", "decimal"} or not keys.intersection({"min", "max"})
                    or keys - {"min", "max", *_CLASSIFY_BOUND_FLAGS}):
                raise ValueError(f"classify.cases[{index}] 必须声明 equals 或数值区间")
            for flag, bound in _CLASSIFY_BOUND_FLAGS.items():
                if flag in case and (bound not in case or not isinstance(case[flag], bool)):
                    raise ValueError(f"classify.cases[{index}].{flag} 需要对应边界及布尔值")
        try:
            result_types.add(_classify_result_type(case["result"]))
            interval = _classify_interval(case, value_type)
        except ValueError as error:
            raise ValueError(f"classify.cases[{index}]：{error}") from error
        lower, upper, include_min, include_max = interval
        if lower is not None and upper is not None and (
            lower > upper or (lower == upper and not (include_min and include_max))
        ):
            raise ValueError(f"classify.cases[{index}] 区间为空或边界反向")
        intervals.append((*interval, index))
    sorted_intervals = sorted(intervals, key=lambda item: (item[0] is not None, item[0], not item[2]))
    for previous, current in zip(sorted_intervals, sorted_intervals[1:]):
        lower, upper = current[0], previous[1]
        if lower is None or upper is None or lower < upper or (lower == upper and current[2] and previous[3]):
            raise ValueError(f"classify.cases[{previous[4]}] 与 cases[{current[4]}] 重叠")
    for key, fallback in (("on_null", "null"), ("on_unmatched", "fail")):
        policy = values.setdefault(key, fallback)
        if not isinstance(policy, str) or policy not in _CLASSIFY_POLICIES:
            raise ValueError(f"classify.{key} 必须是 null、default 或 fail")
        if policy == "default" and "default" not in values:
            raise ValueError(f"classify.{key}=default 时必须提供 default")
    result_types.add(_classify_result_type(values.get("default")))
    if len(result_types - {None}) > 1:
        raise ValueError("classify 的 result 与 default 必须具有一致的非空类型")
    return values


def classify_value(value: Any, params: Mapping[str, Any]) -> Any:
    """执行已经通过配置校验的单值分级。失败由宿主的行级错误契约处理。"""
    if value is None:
        policy = params["on_null"]
        reason = "输入为空"
    else:
        value_type = params["value_type"]
        key = _classify_key(value, value_type)
        for case in params["cases"]:
            lower, upper, include_min, include_max = _classify_interval(case, value_type)
            if (lower is None or key > lower or (include_min and key == lower)) and (
                upper is None or key < upper or (include_max and key == upper)
            ):
                return case["result"]
        policy = params["on_unmatched"]
        reason = "未命中任何条件"
    if policy == "default":
        return params["default"]
    if policy == "null":
        return None
    raise ValueError(f"classify {reason}")


def normalize_operator_params(step_type: Any, params: Any, *, allow_nested_lookup: bool = False) -> dict[str, Any]:
    kind = str(step_type or "").strip().lower()
    values = dict(params) if isinstance(params, Mapping) else {}
    if kind in {"type_cast", "cast"}:
        raw = str(values.get("target_type") or values.get("targetType") or values.get("type") or "string").strip().lower().split("(", 1)[0].strip()
        canonical = CAST_ALIASES.get(raw)
        if canonical is None:
            raise ValueError(f"type_cast 不支持目标类型 {raw}；JSON 取值请使用 json_extract(path, as_json)")
        values["target_type"] = canonical
    elif kind in {"json_extract", "json_path"}:
        path = values.get("path", values.get("json_path"))
        if not isinstance(path, str) or not path.strip():
            raise ValueError("JSON 取值缺少 path（例如 $.user.name，根对象使用 $）")
        if "as_json" in values and not isinstance(values["as_json"], bool):
            raise ValueError("json_extract.as_json 必须是布尔值")
    elif kind == "date_diff":
        from services.mapping_date_diff import normalize_date_diff_params

        return normalize_date_diff_params(values)
    elif kind == "classify":
        return _normalize_classify(values)
    elif kind in {"expression", "compute"}:
        from services.mapping_expression_contract import validate_expression_step

        validate_expression_step(values)
    elif kind in {"lookup_map", "dictionary_lookup", "lookup"}:
        nested = next((values[key] for key in ("lookup", "lookup_map") if _lookup_descriptor(values.get(key))), None)
        if nested is not None:
            if not allow_nested_lookup:
                raise ValueError("查表来源描述不能作为内联字典执行；请重新编译为平铺 datasource_id/table/match_field/return_field")
            for key, value in nested.items():
                if key in values and key not in {"lookup", "lookup_map", "mapping"} and values[key] != value:
                    raise ValueError(f"查表配置内外层 {key} 冲突")
            values = {key: value for key, value in values.items() if key not in {"lookup", "lookup_map", "mapping"}}
            values.update(nested)
        if _LOOKUP_FIELDS.intersection(values):
            if not all(isinstance(values.get(key), str) and values[key].strip() for key in ("table", "return_field")):
                raise ValueError("表级查表必须声明 table 和 return_field")
            cardinality = values.get("cardinality", "one")
            if cardinality not in ("one", "many"):
                raise ValueError("查表映射 cardinality 必须为 one 或 many")
            if cardinality == "many" and (set(values) - (_LOOKUP_FIELDS | {"datasource_id", "schema_name", "table_ref", "fields", "cardinality"})):
                raise ValueError("多值查表必须使用表级来源，未命中固定返回空数组")
            if "match_fields" in values:
                matches, fields = values["match_fields"], values.get("fields")
                if (set(values) - (_LOOKUP_FIELDS | {"datasource_id", "schema_name", "table_ref", "fields", "default", "cardinality"})
                        or "match_field" in values or not isinstance(matches, list) or not 1 <= len(matches) <= 8
                        or any(not isinstance(field, str) or not field.strip() or field != field.strip() for field in matches)
                        or len(set(matches)) != len(matches)):
                    raise ValueError("表级查表需要 1 至 8 个不同的有序匹配字段，不能混用内联字典或单键")
                if len(matches) > 1 and (not isinstance(fields, list) or len(fields) != len(matches) or any(
                        not isinstance(ref, Mapping) or set(ref) != {"table_name", "field_name"}
                        or any(not isinstance(name, str) or not name.strip() for name in ref.values()) for ref in fields)
                        or len({ref["table_name"] for ref in fields}) != 1
                        or len({ref["field_name"] for ref in fields}) != len(fields)):
                    raise ValueError("复合查找键必须显式绑定同一行的位置对应来源字段")
            elif not isinstance(values.get("match_field"), str) or not values["match_field"].strip():
                raise ValueError("单键查表必须声明 match_field")
            try:
                datasource_id = int(values.get("datasource_id") or 0)
            except (TypeError, ValueError):
                datasource_id = 0
            if isinstance(values.get("datasource_id"), bool) or datasource_id <= 0:
                raise ValueError("表级查表必须声明有效 datasource_id")
            values["datasource_id"] = datasource_id
        else:
            if "cardinality" in values:
                raise ValueError("查表 cardinality 仅适用于表级来源")
            mapping = values.get("mapping") or values.get("lookup") or values.get("lookup_map") or {}
            if not isinstance(mapping, Mapping) or not mapping and not values.get("allow_empty"):
                raise ValueError("查表映射缺少内联字典或完整查表配置")
    return values


def assert_many_lookup_target(target_type: Any) -> None:
    if str(target_type or "").strip().lower() not in {"json", "jsonb", "array"}:
        raise ValueError("多值查表必须写入 JSON 或数组属性")


def validate_keyed_lookup_plan(steps, source_refs, target_type, *, has_conditions=False) -> bool:
    positions = [index for index, step in enumerate(steps) if isinstance(step, Mapping)
                 and step.get("type") == "lookup_map" and isinstance(step.get("params"), Mapping)
                 and step["params"].get("cardinality") in ("one", "many")]
    if not positions:
        return False
    many_positions = [index for index in positions if steps[index]["params"]["cardinality"] == "many"]
    if many_positions:
        if many_positions != [len(steps) - 1] or has_conditions or steps[-1].get("enabled", True) is False:
            raise ValueError("多值查表必须是启用的唯一数组输出步骤，且位于转换末尾")
        assert_many_lookup_target(target_type)
    elif len(steps) != 1:
        return False  # 复用已有复合键顺序转换契约。
    params = steps[-1]["params"]
    match_count = len(params.get("match_fields") or [params.get("match_field")])
    if len(source_refs) != match_count:
        raise ValueError("查表的匹配列数量与已绑定来源字段数量不一致")
    if match_count == 1:
        return False
    # 复合查找直接消费同一物理行的多个有序字段。
    location_keys = ("datasource_id", "table_name", "scan_id", "source_scan_id", "schema_name", "table_ref")
    locations = {tuple(ref.get(key) for key in location_keys) for ref in source_refs}
    fields = [{"table_name": ref.get("table_name"), "field_name": ref.get("field_name")} for ref in source_refs]
    if (has_conditions or steps[-1].get("enabled", True) is False or len(steps) != 1
            or len(locations) != 1 or params.get("fields") != fields):
        raise ValueError("复合查表必须按顺序绑定同一来源行的字段，并独立输出")
    return True


__all__ = ["MAPPING_OPERATOR_CONTRACT_VERSION", "CAST_ALIASES", "classify_value", "normalize_operator_params"]

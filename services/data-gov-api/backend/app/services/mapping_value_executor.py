"""字段映射的确定性值转换执行器。"""

from __future__ import annotations

import ast
import json
import operator
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, Optional

from services.mapping_operator_contract import assert_many_lookup_target, classify_value, normalize_operator_params
from services.field_type_contract import canonical_governance_type
from services.source_value_binding import canonical_key_text
from services.target_dialect_contract import (
    assert_output_matches_dialect,
    canonical_temporal_value,
    is_temporal_target_type,
)


class MappingValueConversionError(ValueError):
    """单个映射值无法按已配置规则完成转换。"""

    def __init__(
        self,
        message: str,
        *,
        value: Any = None,
        step_type: str = "",
        target_type: str = "",
    ) -> None:
        super().__init__(message)
        self.value = value
        self.step_type = step_type
        self.target_type = target_type


@dataclass(frozen=True)
class MappingValueErrorResolution:
    action: str
    value: Any = None


_TYPE_ALIASES = {
    "str": "string",
    "string": "string",
    "char": "string",
    "varchar": "string",
    "text": "string",
    "enum": "string",
    "smallint": "integer",
    "int": "integer",
    "integer": "integer",
    "long": "integer",
    "bigint": "integer",
    "number": "decimal",
    "numeric": "decimal",
    "decimal": "decimal",
    "float": "decimal",
    "double": "decimal",
    "real": "decimal",
    "bool": "boolean",
    "boolean": "boolean",
    "timestamp": "datetime",
    "timestamptz": "datetime",
    "datetime": "datetime",
}

_TRUE_VALUES = {"1", "true", "t", "yes", "y", "是"}
_FALSE_VALUES = {"0", "false", "f", "no", "n", "否"}
_NULL_VALUES = {
    "",
    "[null]",
    "null",
    "none",
    "nan",
    "n/a",
    "na",
    "nil",
    "#n/a",
    "undefined",
    "<null>",
    "\\n",  # PostgreSQL COPY / 外部导出的 \N 字面量空值
    "\\\\n",  # 双重反斜杠的历史导出
}
# 只对日期/时间目标生效：源表常用 0/0000-00-00 表示缺失日期，
# 但 0 对整数/小数目标是合法值，不能全局当 null。
_DATE_NULL_VALUES = {"0", "0000-00-00", "0000/00/00", "0000.00.00", "00000000"}
_QUOTE_PAIRS = {
    '"': '"',
    "'": "'",
    "“": "”",
    "‘": "’",
    "「": "」",
    "『": "』",
}


def _is_null_text(value: Any, target_type: Any = None) -> bool:
    """文本空值哨兵判定；日期/时间目标额外识别 0/0000-00-00 等写法。"""

    if value is None:
        return True
    if not isinstance(value, str):
        return False
    text = value.strip()
    while len(text) >= 2 and _QUOTE_PAIRS.get(text[0]) == text[-1]:
        text = text[1:-1].strip()
    lowered = text.lower()
    if lowered in _NULL_VALUES:
        return True
    if is_temporal_target_type(target_type) and lowered in _DATE_NULL_VALUES:
        return True
    return False


_EXPRESSION_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def canonical_type(raw_type: Any) -> str:
    text = str(raw_type or "").strip().lower()
    base = text.split("(", 1)[0].strip()
    return _TYPE_ALIASES.get(base, base)


def json_safe_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        # 目标方言时间列统一为「无时区 + 空格分隔 + 毫秒精度」，
        # 避免 isoformat 的 ``T`` 分隔与时区偏移写不进 M3/MySQL/PG。
        return canonical_temporal_value(value, target_type="timestamp")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): json_safe_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe_value(item) for item in value]
    return value


def resolve_mapping_conversion_error(
    definition: Dict[str, Any],
    raw_value: Any,
) -> MappingValueErrorResolution:
    mapping_ir = definition.get("_mapping_ir") if isinstance(definition.get("_mapping_ir"), dict) else {}
    policy = mapping_ir.get("error_policy") if isinstance(mapping_ir.get("error_policy"), dict) else {}
    raw_action = str(policy.get("on_failure") or policy.get("action") or policy.get("strategy") or "fail").strip().lower()
    if raw_action == "quarantine":
        return MappingValueErrorResolution(action="quarantine", value=None)
    return MappingValueErrorResolution(action="fail", value=None)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def _as_date_formats(value: Any) -> list[str]:
    """日期格式配置既支持数组，也支持 Schema 注释里的逗号分隔字符串。

    2026-11-02 现场：SemanticMapping.input_format 写成 ``YYYY-MM-DD,YYYY/MM/DD`` 时，
    旧实现把它当成一个整体格式，导致所有日期都解析失败。
    """

    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return [str(part).strip() for part in _as_list(value) if str(part).strip()]


def _field_ref(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    text = str(value or "").strip()
    if "." in text:
        table_name, field_name = text.rsplit(".", 1)
        return {"tableName": table_name, "fieldName": field_name}
    return {"fieldName": text}


def _row_value(row: Dict[str, Any], field: Any) -> Any:
    ref = _field_ref(field)
    table_name = ref.get("tableName") or ref.get("table_name") or ref.get("table")
    field_name = ref.get("fieldName") or ref.get("field_name") or ref.get("field") or ref.get("name")
    for key in (f"{table_name}.{field_name}" if table_name and field_name else None, field_name):
        if key and key in row:
            return row[key]
    return None


def _normalize_number_text(value: Any) -> str:
    text = str(value).strip()
    while len(text) >= 2 and _QUOTE_PAIRS.get(text[0]) == text[-1]:
        text = text[1:-1].strip()
    if text.lower() in _NULL_VALUES:
        return ""
    if text.endswith("%"):
        text = text[:-1].strip()
    if "," in text and re.fullmatch(r"[-+]?\d{1,3}(,\d{3})+(\.\d+)?", text):
        return text.replace(",", "")
    return text


def _normalize_datetime_format(value: Any) -> str:
    text = str(value or "").strip()
    if not text or "%" in text:
        return text
    token_map = {
        "YYYY": "%Y",
        "yyyy": "%Y",
        "YY": "%y",
        "yy": "%y",
        "SSS": "%f",
        "MM": "%m",
        "DD": "%d",
        "dd": "%d",
        "HH": "%H",
        "hh": "%I",
        "mm": "%M",
        "ss": "%S",
    }
    pattern = re.compile("|".join(sorted((re.escape(item) for item in token_map), key=len, reverse=True)))
    return pattern.sub(lambda match: token_map[match.group(0)], text)


def _json_path_tokens(path: str) -> list[Any]:
    """把 JSON path 拆成令牌序列（`.` 分隔 + `[n]` 下标）。

    支持形态：`$.a.b`、`a.b`、`items[0].id`、`[0].name`。
    """

    text = str(path or "").strip()
    if text.startswith("$"):
        text = text[1:]
    tokens: list[Any] = []
    for chunk in re.finditer(r"\.?([^.\[\]]+)|\[(\d+)\]", text):
        if chunk.group(2) is not None:
            tokens.append(int(chunk.group(2)))
        else:
            name = str(chunk.group(1) or "").strip()
            if name:
                tokens.append(name)
    return tokens


def _json_extract(value: Any, params: Dict[str, Any]) -> Any:
    """半结构化取值：从 JSON 字符串/对象里按 path 取一个字段（目标 ⑥）。

    口径（与 data-sync `mapping_ir._json_extract` **必须逐字一致**，否则样例试跑与实际同步会分叉）：
    - `path` 缺失 → 抛配置错误（这是规则写错了，不是数据问题）；
    - 空值（None / 空串）→ 走 `default`（`use_default` 时）否则 None；
    - 值是字符串 → 按 JSON 解析；**解析失败或取不到路径 → default/None**（脏数据由空值率与身份唯一性去暴露，
      不在这里抛行级异常，避免一条脏数据打断整批）；
    - `as_json=true` → 取到的对象/数组序列化成紧凑 JSON 字符串（属性列是标量时用）。
    """

    if "path" not in params and "json_path" not in params:
        raise MappingValueConversionError(
            "json_extract 缺少 path（JSON 路径）",
            value=value,
            step_type="json_extract",
        )
    raw_path = params.get("path") or params.get("json_path")
    default = params.get("default")
    use_default = bool(params.get("use_default"))
    if value is None or (isinstance(value, str) and not value.strip()):
        return default if use_default else None
    payload: Any = value
    if isinstance(value, (bytes, bytearray)):
        payload = bytes(value).decode("utf-8", errors="replace")
    if isinstance(payload, str):
        try:
            payload = json.loads(payload, parse_float=Decimal)
        except (TypeError, ValueError):
            return default if use_default else None
    current = payload
    for token in _json_path_tokens(str(raw_path)):
        if isinstance(token, int):
            if not isinstance(current, (list, tuple)) or token >= len(current):
                return default if use_default else None
            current = current[token]
            continue
        if not isinstance(current, dict) or token not in current:
            return default if use_default else None
        current = current[token]
    if current is None:
        return default if use_default else None
    if params.get("as_json") and isinstance(current, (dict, list)):
        from services.json_values import exact_json_text
        return exact_json_text(current)
    return current


def _clean(value: Any, params: Dict[str, Any]) -> Any:
    if value is None:
        return params.get("default") if params.get("use_default") else None
    if isinstance(value, list):
        return [_clean(item, params) for item in value]
    if params.get("preserve_non_text") is True and not isinstance(value, str):
        return value
    text = str(value)
    if params.get("trim", True):
        text = text.strip()
    for char in _as_list(params.get("remove_chars") or params.get("removeChars") or params.get("strip_chars")):
        text = text.replace(str(char), "")
    if params.get("collapse_spaces"):
        text = re.sub(r"\s+", " ", text)
    return None if params.get("empty_to_null") and text == "" else text


def _null_normalize(value: Any, params: Dict[str, Any]) -> Any:
    empty_values = params.get("empty_values") or params.get("emptyValues") or params.get("null_values") or params.get("nullValues") or []
    if isinstance(empty_values, str):
        empty_values = [item.strip() for item in empty_values.split(",")]
    normalized = {str(item).strip().lower() for item in _as_list(empty_values)}
    if not normalized:
        normalized = _NULL_VALUES
    if value is not None and isinstance(value, list):
        return [_null_normalize(item, params) for item in value]
    if value is not None:
        text = str(value).strip()
        if text and text.lower() not in normalized:
            return text if isinstance(value, str) else value
    strategy = str(params.get("empty_strategy") or params.get("strategy") or "return_null").lower()
    if strategy in {"use_default", "default"}:
        return params.get("default")
    if strategy in {"keep_original", "keep"}:
        return params.get("original", value)
    return None


def _choice_scalar(value: Any) -> Any:
    if isinstance(value, list):
        if not value:
            return None
        if len(value) == 1:
            return _choice_scalar(value[0])
        scalars = [_choice_scalar(item) for item in value]
        scalars = [item for item in scalars if item not in (None, "")]
        return scalars[0] if len(scalars) == 1 else scalars
    if isinstance(value, dict):
        for key in ("value", "name", "fullname", "sid", "accountId", "key", "rowid", "_id"):
            if value.get(key) not in (None, "", [], {}):
                return _choice_scalar(value[key])
    return value


def _type_cast(value: Any, params: Dict[str, Any]) -> Any:
    try:
        params = normalize_operator_params("type_cast", params)
    except ValueError as error:
        raise MappingValueConversionError(str(error), value=value, step_type="unsupported_step") from error
    target_type = canonical_type(params["target_type"])
    value = _choice_scalar(value)
    if value is None or (isinstance(value, (list, dict)) and not value):
        # Empty choice/multi-value payloads are missing values, not numeric/date errors.
        return None
    if target_type == "string":
        return str(value)
    if target_type in {"date", "datetime", "time"}:
        return _date_format(value, {}, {}, target_type=target_type)
    text = _normalize_number_text(value)
    if text == "":
        return None
    try:
        if target_type == "integer":
            decimal_value = Decimal(text)
            if not decimal_value.is_finite():
                raise InvalidOperation
            if decimal_value != decimal_value.to_integral_value():
                raise MappingValueConversionError(
                    f"值 {value!r} 不是整数，无法转换为整数",
                    value=value,
                    step_type="type_cast",
                    target_type=target_type,
                )
            return int(decimal_value)
        if target_type == "decimal":
            decimal_value = Decimal(text)
            if not decimal_value.is_finite():
                raise InvalidOperation
            return decimal_value
    except (InvalidOperation, ValueError) as exc:
        raise MappingValueConversionError(
            f"值 {value!r} 无法转换为{target_type}",
            value=value,
            step_type="type_cast",
            target_type=target_type,
        ) from exc
    if target_type == "boolean":
        normalized = str(value).strip().lower()
        if normalized in _TRUE_VALUES:
            return True
        if normalized in _FALSE_VALUES:
            return False
        raise MappingValueConversionError(
            f"值 {value!r} 无法转换为布尔值",
            value=value,
            step_type="type_cast",
            target_type=target_type,
        )
    return value


def _default_temporal_output(value: datetime, target_type: Any, raw_text: str) -> str:
    normalized_target = canonical_type(target_type)
    if normalized_target == "date":
        return value.date().isoformat()
    if normalized_target == "time":
        timespec = "microseconds" if value.microsecond % 1000 else "milliseconds"
        if not value.microsecond:
            timespec = "seconds"
        return value.timetz().isoformat(timespec=timespec)
    if normalized_target in {"datetime", "timestamp", "timestamptz"}:
        # 目标方言时间列统一「无时区 + 空格分隔 + 毫秒精度」，见
        # target_dialect_contract.canonical_temporal_value。
        return canonical_temporal_value(value, target_type="timestamp")
    if not re.search(r"\d[T\s]\d", raw_text):
        return value.date().isoformat()
    return canonical_temporal_value(value, target_type="timestamp")


def _parse_temporal_text(text: str, input_formats: list[Any]) -> Optional[datetime]:
    for input_format in input_formats:
        if str(input_format or "").strip().lower() in _EXCEL_SERIAL_FORMATS:
            parsed = _parse_excel_serial_datetime(text)
            if parsed is not None:
                return parsed
            continue
        try:
            return datetime.strptime(text, _normalize_datetime_format(input_format))
        except ValueError:
            continue
    # 配置了输入格式也对不上时，**再试一批无歧义的通用写法**（用户口径 2026-09-21：
    # "需要充分归一化"）：ISO、`yyyy.MM.dd`、`yyyy/MM/dd`、`yyyyMMdd`、Excel 序列、纪元秒。
    # 刻意**不**猜 `MM/dd/yyyy` 与 `dd/MM/yyyy` 这类日月顺序有歧义的写法——猜错会静默写错日期；
    # 那种样本按"样本不可用"跳过并提示，而不是判成规则失败。
    if input_formats:
        for fallback in (
            "%Y.%m.%d %H:%M:%S",
            "%Y.%m.%d",
            "%Y/%m/%d %H:%M:%S",
            "%Y/%m/%d",
            "%Y%m%d",
        ):
            try:
                return datetime.strptime(text, fallback)
            except ValueError:
                continue
        serial = _parse_excel_serial_datetime(text)
        if serial is not None:
            return serial
        return _parse_generic_temporal_text(text)
    return _parse_generic_temporal_text(text)


def _parse_generic_temporal_text(text: str) -> Optional[datetime]:
    """无配置格式时的通用解析（ISO → 常见年月日写法 → 纯时间 → 纪元秒）。"""

    try:
        return datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text)
    except ValueError:
        pass
    for input_format in (
        "%Y/%m/%d",
        "%Y.%m.%d",
        "%Y%m%d",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S.%f",
        "%Y.%m.%d %H:%M:%S",
        "%H:%M:%S",
        "%H:%M:%S.%f",
    ):
        try:
            return datetime.strptime(text, input_format)
        except ValueError:
            continue
    return _parse_epoch_datetime(text)


def _parse_epoch_datetime(value: Any) -> Optional[datetime]:
    if isinstance(value, bool):
        return None
    text = str(value).strip()
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text):
        return None
    try:
        raw = Decimal(text)
    except InvalidOperation:
        return None
    magnitude = abs(raw)
    divisor: Decimal
    if Decimal("946684800") <= magnitude <= Decimal("4102444800"):
        divisor = Decimal(1)
    elif Decimal("946684800000") <= magnitude <= Decimal("4102444800000"):
        divisor = Decimal(1000)
    elif Decimal("946684800000000") <= magnitude <= Decimal("4102444800000000"):
        divisor = Decimal(1_000_000)
    else:
        return None
    try:
        return datetime.fromtimestamp(float(raw / divisor), tz=timezone.utc)
    except (OSError, OverflowError, ValueError):
        return None


_EXCEL_SERIAL_FORMATS = {
    "excel_serial",
    "excel",
    "excel_1900",
    "excel_serial_1900",
}


def _parse_excel_serial_datetime(value: Any) -> Optional[datetime]:
    """Parse an Excel 1900-date-system serial, including its fractional time."""

    if isinstance(value, bool):
        return None
    text = str(value).strip()
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text):
        return None
    try:
        serial = Decimal(text)
    except InvalidOperation:
        return None
    if serial < 0:
        return None
    whole_days = int(serial)
    fraction = serial - whole_days
    # Excel's 1900 calendar contains the fictitious 1900-02-29 at serial 60.
    adjusted_days = whole_days - (1 if whole_days >= 60 else 0)
    try:
        return datetime(1899, 12, 31) + timedelta(
            days=adjusted_days,
            seconds=float(fraction * Decimal(86400)),
        )
    except (OverflowError, ValueError):
        return None


def _date_format(
    value: Any,
    params: Dict[str, Any],
    row: Dict[str, Any],
    *,
    target_type: Any = None,
) -> Any:
    field = params.get("field") or params.get("source_field") or params.get("sourceField")
    if field:
        value = _row_value(row, field)
    if value in (None, ""):
        return value
    # 文本空值哨兵（含纯空白、"null"/"none"/"nan"/"[null]"）在非字符串目标上就是缺失值：
    # 与 _type_cast（经 _normalize_number_text）以及同步端 _normalize_target_null 同口径，
    # 否则同一列的 "" 走 type_cast 没事、走 date_format 却在样例试跑里报「无法按日期格式解析」。
    if isinstance(value, str) and not _is_string_target(target_type):
        if _is_null_text(value, target_type):
            return None
    configured_output_format = params.get("target_format") or params.get("output_format") or params.get("format")
    output_format = _normalize_datetime_format(configured_output_format)
    # 目标是规范日期/时间类型时，输出由目标类型 + 目标方言规范决定，忽略模型
    # 自定义的 target_format；否则模型配成 %Y/%m/%d 之类非规范格式，规则能
    # 跑通却写不进 M3/MySQL/PG。字符串目标仍保留模型自定义输出格式。
    if is_temporal_target_type(target_type):
        output_format = ""
    if isinstance(value, datetime):
        return value.strftime(output_format) if output_format else _default_temporal_output(value, target_type, value.isoformat())
    if isinstance(value, date):
        return value.strftime(output_format) if output_format else value.isoformat()
    input_formats = _as_date_formats(
        params.get("source_formats")
        or params.get("source_format")
        or params.get("input_formats")
        or params.get("input_format")
    )
    text = str(value).strip()
    parsed = _parse_temporal_text(text, input_formats)
    if parsed is not None:
        return parsed.strftime(output_format) if output_format else _default_temporal_output(parsed, target_type, text)
    raise MappingValueConversionError(
        f"值 {value!r} 无法按配置的日期格式解析",
        value=value,
        step_type="date_format",
        target_type="datetime",
    )


def _is_string_target(target_type: Any) -> bool:
    """目标是不是字符串族（字符串目标要保留 "null" 这种字面量）。"""
    return canonical_governance_type(target_type) in {"", "varchar", "text"}


_OPTION_DISPLAY_KEYS = ("value", "fullname", "name", "label", "text", "title", "display")


def _option_display_text(item: Any) -> Optional[str]:
    if not isinstance(item, dict):
        return None
    for key in _OPTION_DISPLAY_KEYS:
        candidate = item.get(key)
        if candidate not in (None, ""):
            return str(candidate)
    return None


def _flatten_option_value(value: Any) -> Any:
    """把 API 选项/关联/人员等结构化值归约为标量显示文本。

    与 data-sync ``pipeline/mapping_ir._flatten_option_value`` 同口径：在线 API（明道云等）对下拉、
    单选、关联、人员字段返回结构化值，``direct`` 到标量属性时直接透传会在最终目标类型校验失败。
    单对象取显示字段，对象列表取各显示字段并以逗号连接，纯标量列表直接连接，空列表视为缺失。
    """

    if isinstance(value, list):
        if not value:
            return None
        if all(isinstance(item, dict) for item in value):
            parts = [text for item in value if (text := _option_display_text(item)) is not None]
            return ", ".join(parts) if parts else None
        return ", ".join(str(item) for item in value if item not in (None, "")) or None
    if isinstance(value, dict):
        return _option_display_text(value)
    return value


def coerce_typed_target_value(value: Any, target_type: Any) -> Any:
    """直连（执行计划为空）映射的标量归约：结构化选项摊平、数值/布尔文本按目标类型解析。

    为什么必须与同步端同口径：data-sync 对**执行计划为空**的 ``direct``/``identity`` 规则，会在
    最终目标类型校验前调 ``mapping_ir._coerce_direct_value`` 做一次幂等归约；样例试跑之前只做
    ``normalize_typed_null`` + 严格断言，于是同一份样本出现"样例试跑报错、真同步写得好好的"——
    真机 196 ``process_seq`` 的字符串样本 ``"56"``（目标 int）就是这样：样例试跑报
    「值 '56' 不是整数，无法写入 目标类型 int 列」，数据管道却正常写入 56。
    **只用于直连映射**：带执行计划的规则由各步骤自己完成转换，这里若无条件归约，会让样例试跑比同步端更宽松（反向不一致，见 ``test_rule_canvas_dry_run_rejects_string_left_for_numeric_target``）。

    时间目标同样要归约（真机 129 发布校验 339 条 ``target_dialect_output`` 失败）：MySQL 等
    数据源的 datetime 采样值以 ISO-8601 序列化（``2024-01-12T10:00:00``），而目标方言契约
    要求"M3/MySQL/PG 时间列统一无时区 + 空格分隔"，直连映射原样透传就会被判成不可写。
    这里按 ``_default_temporal_output`` 归约成规范时间串（与 ``json_safe_value`` 对
    datetime 值的处理同口径）；**解析不出来就原样返回**，仍由方言断言报错，不做静默兜底。
    ``date`` 目标不在此列：带时间分量的值降到日期会丢信息，继续按契约报错。
    """

    if value is None:
        return value
    target = canonical_type(target_type)
    if target in {"string", "integer", "decimal", "boolean"}:
        value = _flatten_option_value(value)
    if value is None:
        return value
    if target in {"integer", "decimal", "boolean"} and isinstance(value, str):
        return _type_cast(value, {"target_type": target})
    if target in {"datetime", "timestamp"} and isinstance(value, (str, date, datetime)):
        if isinstance(value, str):
            parsed = _parse_temporal_text(value.strip(), [])
        elif isinstance(value, datetime):
            parsed = value
        else:
            parsed = datetime(value.year, value.month, value.day)
        if parsed is not None:
            return _default_temporal_output(parsed, target, str(value))
        return value
    if target == "string" and not isinstance(value, str):
        return str(value)
    return value


def normalize_typed_null(value: Any, target_type: Any) -> Any:
    """非字符串目标上的文本空值哨兵归一成 ``None``（与 data-sync ``mapping_ir`` 同口径）。

    为什么必须与同步端一致：同步端 ``mapping_ir._normalize_target_null`` 会在最终目标类型
    校验前把 ``""``/``null``/``none``/``nan``/``[null]`` 归一为 NULL，而样例试跑之前少了
    这一步——同一个映射在样例试跑里报「值 '' 不是规范时间戳（yyyy-MM-dd HH:mm:ss…）」，
    真正同步时却什么都不报（列里写 NULL）。**文本目标保留字面量**：``"null"`` 是合法的
    字符串值，不能被吞掉。同步契约声明的 ``N/A`` 等空值保持一致，其他占位符（如``待定``）仍由规则处理。
    """

    if not isinstance(value, str):
        return value
    governance = canonical_governance_type(target_type)
    if not governance or governance in {"varchar", "text"}:
        return value
    return None if _is_null_text(value, target_type) else value


def assert_mapping_value_matches_target_type(value: Any, target_type: Any) -> None:
    """断言转换结果可写入目标方言物理列（M3/MySQL/PG 的交集规范）。

    委托 ``target_dialect_contract.assert_output_matches_dialect``：日期/时间
    必须是规范格式（无时区、空格分隔、毫秒精度），数值必须落在 int/bigint/
    double 的取值范围内。这让样例试跑 / 数据预览在「产出非规范格式」时直接
    失败，而不是等到数据同步端写库报错。
    """
    if value is None or not str(target_type or "").strip():
        return
    try:
        assert_output_matches_dialect(value, target_type=target_type, dialect="generic")
    except ValueError as exc:
        raw = str(target_type or "").strip()
        raise MappingValueConversionError(
            f"与目标类型 {raw} 不匹配：{exc}",
            value=value,
            step_type="target_type_validation",
            target_type=raw,
        ) from exc


def _mapping_dict(params: Dict[str, Any]) -> Dict[str, Any]:
    value = params.get("mappings") or params.get("mapping") or params.get("enum_mappings") or params.get("enum_map") or {}
    return value if isinstance(value, dict) else {}


def _expression_value(value: Any) -> Any:
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip()
    try:
        number = float(text)
        return int(number) if number.is_integer() else number
    except ValueError:
        return text


def _expression_variables(value: Any, row: Dict[str, Any], params: Dict[str, Any]) -> Dict[str, Any]:
    variables: Dict[str, Any] = {"value": value}
    configured_variables = params.get("variables")
    if not isinstance(configured_variables, dict):
        configured_variables = {}
    for raw_name, raw_ref in configured_variables.items():
        name = str(raw_name or "").strip()
        if name:
            variables[name] = _row_value(row, raw_ref)
    for key, raw_value in row.items():
        alias = str(key).split(".")[-1]
        if alias and alias not in variables:
            variables[alias] = raw_value
    return variables


def _eval_expression_node(node: ast.AST, variables: Dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in variables:
            raise MappingValueConversionError(
                f"未知表达式变量：{node.id}",
                step_type="expression",
            )
        return _expression_value(variables[node.id])
    if isinstance(node, ast.BinOp):
        op = _EXPRESSION_OPERATORS.get(type(node.op))
        if not op:
            raise MappingValueConversionError("表达式包含不支持的运算符", step_type="expression")
        return op(
            _eval_expression_node(node.left, variables),
            _eval_expression_node(node.right, variables),
        )
    if isinstance(node, ast.UnaryOp):
        op = _EXPRESSION_OPERATORS.get(type(node.op))
        if not op:
            raise MappingValueConversionError("表达式包含不支持的一元运算符", step_type="expression")
        return op(_eval_expression_node(node.operand, variables))
    raise MappingValueConversionError(
        "表达式只支持数字、变量和基础四则运算",
        step_type="expression",
    )


def _apply_expression(value: Any, row: Dict[str, Any], params: Dict[str, Any]) -> Any:
    expression = str(params.get("expression") or params.get("code") or "").strip()
    if not expression:
        raise MappingValueConversionError("表达式节点缺少 expression", value=value, step_type="expression")
    try:
        tree = ast.parse(expression, mode="eval")
        return _eval_expression_node(tree.body, _expression_variables(value, row, params))
    except MappingValueConversionError:
        raise
    except SyntaxError as exc:
        raise MappingValueConversionError(
            "表达式语法无效", value=value, step_type="unsupported_step",
        ) from exc
    except (TypeError, ValueError, ZeroDivisionError) as exc:
        raise MappingValueConversionError(
            f"表达式执行失败：{exc}",
            value=value,
            step_type="expression_sample_value",
        ) from exc


def apply_mapping_step(
    value: Any,
    row: Optional[Dict[str, Any]],
    step: Dict[str, Any],
    *,
    target_type: Any = None,
) -> Any:
    row = row if isinstance(row, dict) else {}
    subtype = str(step.get("type") or step.get("step_type") or step.get("node_subtype") or "").strip().lower()
    params = step.get("params") if isinstance(step.get("params"), dict) else {}
    if not params and isinstance(step.get("step_params"), dict):
        params = step.get("step_params") or {}
    try:
        params = normalize_operator_params(subtype, params)
    except ValueError as error:
        raise MappingValueConversionError(str(error), value=value,
            step_type=subtype if subtype in {"json_extract", "json_path", "lookup_map", "lookup", "dictionary_lookup"} else "unsupported_step") from error
    if subtype == "identity" and (params.get("identity_attribute_contract") or params.get("generation_rule_ref")):
        from services.generated_identity_attribute_contract import validate_identity_step_params
        from services.source_identity import canonical_source_token
        from services.source_value_binding import resolve_single
        from app.services.ontology_mapping.support import _render_identity_expression

        try:
            bound = validate_identity_step_params(params)
        except ValueError as error:
            raise MappingValueConversionError(str(error), value=value, step_type="unsupported_step") from error
        rule = bound["identity_rule"]
        table = str(rule["primary_source_table"])
        identity_row = dict(row.get(table)) if isinstance(row.get(table), dict) else dict(row)
        # Samples carry both bare and qualified field keys. The qualified row
        # is authoritative when another input happens to have the same field.
        for key, item in row.items():
            if str(key).startswith(table + "."):
                identity_row[str(key)[len(table) + 1:]] = item
        for key, binding in (rule.get("value_bindings") or {}).items():
            if "." not in str(key):
                continue
            binding_table, field = str(key).split(".", 1)
            if canonical_source_token(binding_table) != canonical_source_token(table):
                continue
            resolved, status = resolve_single(identity_row.get(field), binding)
            identity_row[field] = resolved if status == "ok" else None
        expression = str(rule["id_expression"]).replace("{datagov}", "{namespace}")
        # The existing renderer expects braced refs; the execution contract also
        # accepts the consumer's bare single-field/hash arguments.
        if re.fullmatch(r"[A-Za-z_]\w*\.[A-Za-z_]\w*", expression):
            expression = "{" + expression + "}"
        expression = re.sub(r"\b(hash(?:_v1)?)\(([^()]*)\)",
                            lambda match: match.group(1) + "(" + ",".join(
                                item if item.startswith("{") else "{" + item + "}"
                                for item in (part.strip() for part in match.group(2).split(","))
                            ) + ")", expression, flags=re.IGNORECASE)
        result = _render_identity_expression(expression, namespace=bound.get("namespace", ""),
                                             row_by_table={table: identity_row}, entity_key=bound["entity_key"])
        if result is None:
            raise MappingValueConversionError("对象身份字段缺少可用的完整身份分量", value=value, step_type="identity")
        return result
    if subtype == "identity":
        return value
    if subtype == "fixed_value":
        return params.get("value")
    if subtype == "default_value":
        return value if _choice_scalar(value) not in (None, "") else params.get("value")
    if subtype in {"", "direct"}:
        scalar = _choice_scalar(value)
        if scalar is None:
            return None
        normalized_target = canonical_type(target_type)
        if normalized_target == "string" and not isinstance(scalar, str):
            if isinstance(scalar, list):
                return ",".join(str(item) for item in scalar if item not in (None, ""))
            return str(scalar)
        return scalar
    if subtype in {"clean", "trim"}:
        return _clean(value, params)
    if subtype == "null_normalize":
        return _null_normalize(value, params)
    if subtype in {"type_cast", "cast"}:
        return _type_cast(value, params)
    if subtype in {"concat", "merge"}:
        fields = _as_list(params.get("fields") or params.get("source_fields"))
        values = [_row_value(row, field) for field in fields] if fields else (_as_list(value) if isinstance(value, list) else [value])
        return str(params.get("separator", "")).join(str(item).strip() for item in values if item not in (None, ""))
    if subtype in {"coalesce", "first_non_empty", "priority_value"}:
        fields = _as_list(params.get("fields") or params.get("source_fields"))
        values = [_row_value(row, field) for field in fields] if fields else (_as_list(value) if isinstance(value, list) else [value])
        return next((item for item in values if item not in (None, "")), None)
    if subtype == "split":
        if value is None:
            return None
        parts = str(value).split(str(params.get("separator", params.get("delimiter", ","))))
        if params.get("index") is None:
            return parts
        try:
            return parts[int(params["index"])]
        except (IndexError, ValueError):
            return None
    if subtype in {"regex_extract", "regexp_extract"}:
        if value is None:
            return None
        pattern = str(params.get("pattern") or params.get("regex") or "")
        if not pattern:
            return value
        match = re.search(pattern, str(value))
        if not match:
            return params.get("default") if params.get("use_default") else None
        template = params.get("template") or params.get("replacement")
        if template:
            result = str(template)
            for index, group in enumerate(match.groups(), start=1):
                result = result.replace(f"${index}", group or "")
            return result
        try:
            return match.group(int(params.get("group", params.get("group_index", 1 if match.groups() else 0))))
        except (IndexError, ValueError):
            return match.group(0)
    if subtype in {"json_extract", "json_path"}:
        return _json_extract(value, params)
    if subtype in {"date_format", "format_date"}:
        return _date_format(value, params, row, target_type=target_type)
    if subtype == "date_diff":
        from services.mapping_date_diff import date_diff_value

        start, end = (_row_value(row, field) for field in params["fields"])
        try:
            return date_diff_value(start, end, params)
        except ValueError as error:
            raise MappingValueConversionError(str(error), value=value, step_type=subtype) from error
    if subtype == "classify":
        try:
            return classify_value(value, params)
        except ValueError as error:
            raise MappingValueConversionError(str(error), value=value, step_type=subtype) from error
    if subtype in {"enum_map", "mapping"}:
        return _mapping_dict(params).get(str(value), params.get("default", value))
    if subtype in {"lookup_map", "dictionary_lookup", "lookup"}:
        if params.get("table") and params.get("return_field") and (params.get("match_field") or params.get("match_fields")):
            raise MappingValueConversionError(
                "表级查表映射尚未解析，不能按原值静默通过",
                value=value,
                step_type="lookup_map",
                target_type=canonical_type(target_type),
            )
        mapping = params.get("mapping") or params.get("lookup") or params.get("lookup_map") or {}
        if isinstance(mapping, dict):
            return mapping.get(canonical_key_text(value), params.get("default"))
        raise MappingValueConversionError("查表来源描述不能作为内联字典执行", value=value, step_type="lookup_map")
    if subtype in {"expression", "compute"}:
        return _apply_expression(value, row, params)
    if subtype == "llm_structuring":
        return value
    raise MappingValueConversionError(
        f"可执行映射规则包含不支持的操作码：{subtype or '<empty>'}",
        value=value,
        # 专属 step_type：未知操作码是**规则配置**问题，必须继续阻断（不能被行级分类
        # 当成"样本值没法转换"跳过），所以不能复用 subtype 当标签。
        step_type="unsupported_step",
        target_type=canonical_type(target_type),
    )


def _target_type(definition: Dict[str, Any]) -> Any:
    target = definition.get("target") if isinstance(definition.get("target"), dict) else {}
    return target.get("target_type_final") or target.get("target_type_draft") or target.get("canonical_type")


def apply_mapping_transform(raw_value: Any, definition: Dict[str, Any], row_data: Optional[Dict[str, Any]] = None, *, lookup_resolver=None) -> Any:
    row = row_data if isinstance(row_data, dict) else {}
    mapping_ir = definition.get("_mapping_ir") if isinstance(definition.get("_mapping_ir"), dict) else {}
    if not mapping_ir:
        mapping_id = definition.get("id") or definition.get("mapping_definition_id") or "unknown"
        raise MappingValueConversionError(
            f"字段映射 {mapping_id} 缺少可执行映射规则",
            value=raw_value,
            step_type="missing_mapping_ir",
            target_type=canonical_type(_target_type(definition)),
        )
    execution_plan: Iterable[Dict[str, Any]] = mapping_ir.get("execution_plan") if isinstance(mapping_ir.get("execution_plan"), list) else []
    value = raw_value
    for step in execution_plan:
        if not isinstance(step, dict):
            continue
        params = step.get('params') or {}
        if lookup_resolver is not None and step.get('type') in {'lookup_map', 'dictionary_lookup', 'lookup'}:
            from services.mapping_lookup import table_lookup_source

            if (source := table_lookup_source(params)) is not None:
                if source.cardinality == "many":
                    try:
                        assert_many_lookup_target(_target_type(definition))
                    except ValueError as exc:
                        raise MappingValueConversionError(str(exc), step_type="lookup_map") from exc
                key = tuple(_row_value(row, ref) for ref in params['fields']) if len(source.match_fields) > 1 else value
                value = lookup_resolver(key, params)
                continue
        value = apply_mapping_step(value, row, step, target_type=_target_type(definition))
    if not list(execution_plan):
        # 直连/身份映射：与同步端一致，先做一次标量归约（数值文本、结构化选项、非字符串序列化），
        # 否则同一个映射会「样例试跑红、同步绿」。
        value = coerce_typed_target_value(value, _target_type(definition))
    value = normalize_typed_null(value, _target_type(definition))
    assert_mapping_value_matches_target_type(value, _target_type(definition))
    return value


class MappingValueExecutor:
    canonical_type = staticmethod(canonical_type)
    json_safe_value = staticmethod(json_safe_value)
    resolve_error = staticmethod(resolve_mapping_conversion_error)
    apply_step = staticmethod(apply_mapping_step)
    apply_transform = staticmethod(apply_mapping_transform)
    assert_target_type = staticmethod(assert_mapping_value_matches_target_type)
    coerce_direct_value = staticmethod(coerce_typed_target_value)

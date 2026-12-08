"""编译并执行发布计划中的可执行映射规则。"""

from __future__ import annotations

from .platform_object_id import ALGORITHM, UID_PATTERN, render_platform_id, parse_platform_identity_expression

from app.pipeline.operator_contract import classify_value, normalize_operator_params, validate_keyed_lookup_plan
from app.pipeline.identity_attribute_contract import (
    generated_identity_plan_issues,
    is_generated_identity_attribute,
    validate_identity_step_params,
)

import ast
import hashlib
import itertools
import json
import math
import operator
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from collections.abc import Mapping
from typing import Any, Callable

from .llm_structuring import LLMStructuringConfigurationError, LLMStructuringValidationError
from .json_values import exact_json_text
from .value_binding import canonical_identity_value, canonical_key_text, composite_lookup_key, path_tokens, resolve_raw_values, resolve_single, resolve_values
from app.llm_structuring_cache import canonical_fingerprint
from app.publication.context import (
    is_materializable_relationship,
    waived_relationship_keys as _waived_relationship_keys_from_plan,
)
from app.publication.published_release import published_release_is_legacy
from app.relation_join_projection import PROJECTED_JOIN_STORAGES, ProvenProjectedContext

# 单行多值外键的扇出上限（与平台侧 relation_fetch_spec 同一口径）。
RELATION_FANOUT_MAX_COMBINATIONS = 1_000


class MappingIRContractError(ValueError):
    pass


def _class_identity_rule(item: Mapping[str, Any]) -> dict[str, Any]:
    """读取对象身份规则，兼容发布快照的三种落点。

    发布侧接受顶层 ``identity_rule``、顶层 ``primary_key`` 和嵌在
    ``source_refs`` 中的规则；执行器过去只读顶层，导致预检通过但运行时报
    ``对象 xxx 缺少确定性身份规则``。这里与发布侧保持同一优先级。
    """

    direct = item.get("identity_rule")
    if isinstance(direct, Mapping) and direct:
        return dict(direct)
    primary_key = item.get("primary_key")
    if isinstance(primary_key, Mapping) and primary_key:
        return dict(primary_key)
    source_refs = item.get("source_refs")
    if isinstance(source_refs, Mapping):
        nested = source_refs.get("identity_rule")
        if isinstance(nested, Mapping) and nested:
            return dict(nested)
        fields = source_refs.get("fields")
        if isinstance(fields, list):
            for ref in fields:
                nested = ref.get("identity_rule") if isinstance(ref, Mapping) else None
                if isinstance(nested, Mapping) and nested:
                    return dict(nested)
    elif isinstance(source_refs, list):
        for ref in source_refs:
            nested = ref.get("identity_rule") if isinstance(ref, Mapping) else None
            if isinstance(nested, Mapping) and nested:
                return dict(nested)
    return {}


class MappingIRConversionError(ValueError):
    pass


@dataclass(frozen=True)
class ObjectRecord:
    class_name: str
    object_id: str
    values: dict[str, Any]
    datasource_id: int
    table_name: str
    row_index: int
    row_state: str = "active"


@dataclass(frozen=True)
class RelationRecord:
    relationship_key: str
    edge_name: str
    from_class: str
    to_class: str
    from_id: str
    to_id: str
    datasource_id: int
    table_name: str
    row_index: int
    row_state: str = "active"
    # 仅可信旧边事实的生产者能设置；普通墓碑从当前上下文渲染，不是历史证据。
    verified_old_edge: bool = False


@dataclass(frozen=True)
class RelationQualityRecord:
    relationship_key: str
    datasource_id: int
    table_name: str
    row_index: int
    row_state: str = "active"
    driver_row_count: int = 1
    blank_join_count: int = 0
    unmatched_join_count: int = 0
    endpoint_id_failure_count: int = 0
    materialized_relation_count: int = 0
    fanout_limit_exceeded_count: int = 0
    required: bool = False
    scan_scope: str = "full"


@dataclass(frozen=True)
class RowFailure:
    code: str
    message: str
    datasource_id: int
    table_name: str
    row_index: int
    mapping_definition_id: str | None = None
    field_name: str | None = None
    target_field: str | None = None
    sample_value: Any = None
    target_type: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class RowOutput:
    objects: list[ObjectRecord] = field(default_factory=list)
    relations: list[RelationRecord] = field(default_factory=list)
    relation_quality: list[RelationQualityRecord] = field(default_factory=list)
    failures: list[RowFailure] = field(default_factory=list)
    source_row_key: str | None = None
    row_state: str = "active"
    source_data: dict[str, Any] = field(default_factory=dict)
    absent_classes: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class _CompiledRule:
    mapping_definition_id: str
    entity_key: str
    source_field: str
    target_field: str
    target_type: str
    execution_plan: tuple[dict[str, Any], ...]
    error_action: str
    generated_identity: bool = False
    source_table: str = ""
    composition_branch: str = ""


@dataclass(frozen=True)
class _CompiledClass:
    class_name: str
    identity_expression: str
    source_table: str = ""
    identity_value_bindings: dict[str, Any] = field(default_factory=dict)
    source_constants: dict[str, Any] = field(default_factory=dict)
    composition_join: dict[str, Any] = field(default_factory=dict)
    absence_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Join:
    left_table: str
    left_field: str
    right_table: str = ""
    right_field: str = ""
    operator: str = "field_eq"
    literal: Any = None
    # 值绑定（2026-10-23）：任意 API 都可能把外键放在嵌套结构里（明道「关联记录」=
    # ``[{sid,name}]``）。由平台解析后随 relation_fetch_spec 下发，这里只负责按契约定值；
    # 未声明时走自动识别（键优先序），保证「校验/预览/同步」同一口径。
    left_binding: Any = None
    right_binding: Any = None
    left_projection: dict[str, Any] | None = None
    right_projection: dict[str, Any] | None = None

    @property
    def projected(self) -> bool:
        return self.left_projection is not None or self.right_projection is not None


def _joins_from_fetch_spec(spec: Mapping[str, Any]) -> tuple[_Join, ...]:
    """把平台侧 relation_fetch_spec/v1 的条件摊成 `_Join`（同一套算子词表）。

    平台 spec 把条件分成 `hops`(field_eq) / `filters`(literal_eq) / `not_null`(is_not_null)，
    与 data-sync 的 join 算子一一对应；这里按 hops → filters → not_null 的顺序还原，
    保证同步执行期与样例数据/预览/校验消费同一份描述。
    """

    joins: list[_Join] = []
    for hop in spec.get("hops") or []:
        item = _as_dict(hop)
        if not item:
            continue
        joins.append(_Join(
            left_table=str(item.get("left_table") or ""),
            left_field=str(item.get("left_field") or ""),
            right_table=str(item.get("right_table") or ""),
            right_field=str(item.get("right_field") or ""),
            operator=str(item.get("operator") or "field_eq"),
            left_binding=item.get("left_binding") or item.get("from_binding"),
            right_binding=item.get("right_binding") or item.get("to_binding"),
            left_projection=item.get("left_projection"),
            right_projection=item.get("right_projection"),
        ))
    for item in spec.get("filters") or []:
        entry = _as_dict(item)
        if not entry:
            continue
        joins.append(_Join(
            left_table=str(entry.get("table") or ""),
            left_field=str(entry.get("field") or ""),
            operator=str(entry.get("operator") or "literal_eq"),
            literal=entry.get("literal"),
        ))
    for item in spec.get("not_null") or []:
        entry = _as_dict(item)
        if not entry:
            continue
        joins.append(_Join(
            left_table=str(entry.get("table") or ""),
            left_field=str(entry.get("field") or ""),
            operator=str(entry.get("operator") or "is_not_null"),
        ))
    return tuple(joins)


def _joins_for_relationship(
    *,
    fetch_spec: Mapping[str, Any] | None,
    join_condition: Any,
    edge_strategy: str,
) -> tuple[_Join, ...]:
    """决定这条关系的 join 从哪儿来（平台 spec 优先，回退既有解析器）。

    - `same_table_split` 是「驱动表同一行内两个字段簇」的物化，不存在跨表 join；
      自等式 join_condition 无意义，直接置空，由端点表达式渲染 + 字段非空检查驱动。
    - spec 一条条件都没解析出来、而原始 `join_condition` 有值时，**回退到既有解析器**：
      平台侧条件解析比这里更保守（认不出的行会被丢掉），而静默产出「无 join 的边」等于
      悄悄生成错误的关系数据。回退后由 `_parse_joins` 按既有契约抛
      `MappingIRContractError`——宁可报错，不要静默错值。
    """

    if str(edge_strategy or "").strip().lower() == "same_table_split":
        return ()
    spec = _as_dict(fetch_spec)
    if str(spec.get("contract") or "").strip() == "relation_fetch_spec/v1":
        joins = _joins_from_fetch_spec(spec)
        if joins:
            return joins
    return _parse_joins(join_condition)


@dataclass(frozen=True)
class _CompiledRelationship:
    relationship_key: str
    edge_name: str
    from_class: str
    to_class: str
    driver_table: str
    from_id_expression: str
    to_id_expression: str
    joins: tuple[_Join, ...]
    null_handling: str
    orphan_handling: str
    required: bool
    cardinality: str = "unknown"
    driver_side: str = "unknown"
    edge_generation_strategy: str = "direct_fk"
    table_sources: dict[str, dict[str, Any]] = field(default_factory=dict)
    require_endpoint_presence: bool = False
    identity_value_bindings: dict[str, Any] = field(default_factory=dict)

    @property
    def projected(self) -> bool:
        return any(join.projected for join in self.joins)


@dataclass(frozen=True)
class _CompiledLLMBinding:
    rule: _CompiledRule
    step: dict[str, Any]
    attribute: str
    output_attribute: str = ""


@dataclass(frozen=True)
class _CompiledLLMGroup:
    entity_key: str
    input_refs: tuple[dict[str, Any], ...]
    output_contract: dict[str, Any]
    target_fields: dict[str, str]
    target_entities: dict[str, str]
    bindings: tuple[_CompiledLLMBinding, ...]
    execution_step: dict[str, Any]


_SUPPORTED_STEP_TYPES = frozenset({
    "direct",
    "identity",
    "fixed_value",
    "default_value",
    "type_cast",
    "date_format",
    "date_diff",
    "null_normalize",
    "clean",
    "split",
    "enum_map",
    "classify",
    "lookup_map",
    "regex_extract",
    "json_extract",
    "concat",
    "coalesce",
    "expression",
    "llm_structuring",
})
_LLM_GROUP_MAX_OUTPUT_TOKENS = 4_000
_LLM_DEFAULT_OUTPUT_TOKENS = 1_200
_LLM_OUTPUT_TOKEN_OVERHEAD = 256
_LLM_FIELD_OUTPUT_TOKEN_ESTIMATE = 160
_NULL_TEXT = frozenset(
    {
        "",
        "null",
        "none",
        "nan",
        "[null]",
        "n/a",
        "na",
        "nil",
        "#n/a",
        "undefined",
        "<null>",
        "\\n",  # PostgreSQL COPY / 外部导出的 \N 字面量空值
        "\\\\n",  # 双重反斜杠的历史导出
    }
)
# 只对日期/时间目标生效：0/0000-00-00 是缺失日期，但 0 对数值目标合法。
_DATE_NULL_TEXT = frozenset({"0", "0000-00-00", "0000/00/00", "0000.00.00", "00000000"})
_TRUE_TEXT = frozenset({"1", "true", "t", "yes", "y", "是"})
_FALSE_TEXT = frozenset({"0", "false", "f", "no", "n", "否"})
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
    if lowered in _NULL_TEXT:
        return True
    target = str(target_type or "").strip().lower().split("(", 1)[0]
    if (
        target in {"date", "datetime", "timestamp", "timestamptz", "time"}
        and lowered in _DATE_NULL_TEXT
    ):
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


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _as_date_formats(value: Any) -> list[str]:
    """日期格式配置支持数组和 Schema 注释里的逗号分隔字符串。"""

    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    return [str(part).strip() for part in _as_list(value) if str(part).strip()]


def _llm_share_policy_key(step: dict[str, Any]) -> str:
    extraction = _as_dict(step.get("extraction_policy"))
    retry = _as_dict(step.get("retry_policy"))
    return json.dumps(
        {
            "extraction": {
                key: value
                for key, value in extraction.items()
                if key not in {"instruction", "max_input_chars", "max_output_tokens"}
            },
            "retry": {
                key: value
                for key, value in retry.items()
                if key not in {"max_attempts", "backoff_seconds"}
            },
        },
        ensure_ascii=False,
        sort_keys=True,
        default=str,
    )


def _llm_field_output_token_estimate(field: dict[str, Any]) -> int:
    estimate = _LLM_FIELD_OUTPUT_TOKEN_ESTIMATE
    field_type = str(field.get("type") or "").strip().lower()
    if field_type in {"array", "object", "json"}:
        estimate += 160
    if field.get("evidence_required"):
        estimate += 80
    enum_values = field.get("enum_values")
    if isinstance(enum_values, list):
        estimate += min(120, len(enum_values) * 8)
    return estimate


def _llm_output_alias(entity_key: str, attribute: str, used: set[str]) -> str:
    if attribute not in used:
        used.add(attribute)
        return attribute
    prefix = re.sub(r"[^A-Za-z0-9_]", "_", entity_key).strip("_") or "entity"
    base = f"{prefix}__{attribute}"
    alias = base
    suffix = 2
    while alias in used:
        alias = f"{base}_{suffix}"
        suffix += 1
    used.add(alias)
    return alias


def _canonical_source_token(value: Any) -> str:
    """与主后端 services.source_identity.canonical_source_token 同口径：
    casefold + 去分隔符（保留 Unicode 字母数字，含中文）。"""
    return "".join(ch for ch in str(value or "").strip().casefold() if ch.isalnum())


# 匹配 id_expression 中「表名.字段」的表名部分：支持英文与中文表名，
# 排除花括号/冒号/逗号/括号/空白等分隔符；负向后顾避免把 fact_table 里的 _table 误当表名。
_TABLE_FIELD_REF_RE = re.compile(r"(?<![\w])([^\s{}:,().]+)(?=\.)")


def _canonical_date_format(value: Any) -> str:
    text = str(value or "").strip()
    if not text or "%" in text:
        return text
    replacements = (
        ("YYYY", "%Y"),
        ("yyyy", "%Y"),
        ("SSS", "%f"),
        ("MM", "%m"),
        ("DD", "%d"),
        ("dd", "%d"),
        ("HH", "%H"),
        ("hh", "%I"),
        ("mm", "%M"),
        ("ss", "%S"),
    )
    for source, target in replacements:
        text = text.replace(source, target)
    return text


def _choice_scalar(value: Any) -> Any:
    """Normalize common API choice/list shapes to one scalar when unambiguous."""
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


def _cast_value(value: Any, params: dict[str, Any]) -> Any:
    try:
        params = normalize_operator_params("type_cast", params)
    except ValueError as error:
        raise MappingIRContractError(str(error)) from error
    value = _choice_scalar(value)
    if value is None or (isinstance(value, (list, dict)) and not value):
        # API 的空多选/对象字段会序列化为 [] / {}；对数值、日期和布尔目标，
        # 它与 SQL NULL 等价，不能把整行判成转换失败。
        return None
    target = str(
        params.get("target_type")
        or params.get("targetType")
        or params.get("type")
        or "string"
    ).strip().lower()
    aliases = {
        "int": "integer",
        "long": "integer",
        "bigint": "integer",
        "number": "decimal",
        "numeric": "decimal",
        "float": "decimal",
        "double": "decimal",
        "bool": "boolean",
        "varchar": "string",
        "text": "string",
        "timestamp": "datetime",
        "timestamptz": "datetime",
    }
    target = aliases.get(target, target)
    if target == "string":
        return str(value)
    if target in {"date", "datetime", "time"}:
        return _format_date(value, {}, target_type=target)
    text = str(value).strip()
    while len(text) >= 2 and _QUOTE_PAIRS.get(text[0]) == text[-1]:
        text = text[1:-1].strip()
    if _is_null_text(value, target):
        return None
    if text.endswith("%"):
        text = text[:-1].strip()
    if re.fullmatch(r"[-+]?\d{1,3}(,\d{3})+(\.\d+)?", text):
        text = text.replace(",", "")
    try:
        if target == "decimal":
            converted = Decimal(text)
            if not converted.is_finite():
                raise InvalidOperation
            return converted
        if target == "integer":
            converted = Decimal(text)
            if not converted.is_finite() or converted != converted.to_integral_value():
                raise InvalidOperation
            return int(converted)
    except (InvalidOperation, ValueError) as exc:
        raise MappingIRConversionError(f"值 {value!r} 无法转换为 {target}") from exc
    if target == "boolean":
        normalized = text.lower()
        if normalized in _TRUE_TEXT:
            return True
        if normalized in _FALSE_TEXT:
            return False
        raise MappingIRConversionError(f"值 {value!r} 无法转换为 boolean")
    raise MappingIRContractError(f"type_cast 不支持目标类型：{target}")


def _default_temporal_output(value: datetime, target_type: str, raw_text: str) -> str:
    normalized_target = str(target_type or "").strip().lower()
    if normalized_target == "date":
        return value.date().isoformat()
    if normalized_target == "time":
        timespec = "microseconds" if value.microsecond % 1000 else "milliseconds"
        if not value.microsecond:
            timespec = "seconds"
        return value.timetz().isoformat(timespec=timespec)
    if normalized_target not in {"datetime", "timestamp", "timestamptz"} and not re.search(r"\d[T\s]\d", raw_text):
        return value.date().isoformat()
    timespec = "microseconds" if value.microsecond % 1000 else "milliseconds"
    if not value.microsecond:
        timespec = "seconds"
    return value.isoformat(sep=" ", timespec=timespec)


def _wall_clock_timestamp(value: Any, target_type: str) -> Any:
    if value is None or target_type not in {"datetime", "timestamp", "timestamptz"}:
        return value
    if isinstance(value, str):
        parsed = _parse_generic_temporal_text(value)
    elif isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, datetime.min.time())
    else:
        return value
    if parsed is None:
        return value
    millis = parsed.microsecond // 1000
    base = parsed.strftime("%Y-%m-%d %H:%M:%S")
    return f"{base}.{millis:03d}" if millis else base


def _parse_temporal_text(text: str, input_formats: list[Any]) -> datetime | None:
    for raw_format in input_formats:
        if str(raw_format or "").strip().lower() in _EXCEL_SERIAL_FORMATS:
            parsed = _parse_excel_serial_datetime(text)
            if parsed is not None:
                return parsed
            continue
        try:
            return datetime.strptime(text, _canonical_date_format(raw_format))
        except ValueError:
            continue
    if input_formats:
        # 与后端 mapping_value_executor._parse_temporal_text 保持同一归一化口径：
        # 配置格式未命中后，再尝试无歧义的通用日期写法、Excel 序列和纪元时间。
        # 不猜 MM/dd/yyyy 与 dd/MM/yyyy 这类日月顺序有歧义的写法。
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


def _parse_generic_temporal_text(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text)
    except ValueError:
        pass
    for raw_format in (
        "%Y.%m.%d %H:%M:%S",
        "%Y.%m.%d",
        "%Y/%m/%d",
        "%Y%m%d",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S.%f",
        "%H:%M:%S",
        "%H:%M:%S.%f",
    ):
        try:
            return datetime.strptime(text, raw_format)
        except ValueError:
            continue
    return _parse_epoch_datetime(text)


def _parse_epoch_datetime(value: Any) -> datetime | None:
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


def _parse_excel_serial_datetime(value: Any) -> datetime | None:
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


_OPTION_DISPLAY_KEYS = ("value", "fullname", "name", "label", "text", "title", "display")


def _option_display_text(item: Mapping[str, Any]) -> str | None:
    for key in _OPTION_DISPLAY_KEYS:
        candidate = item.get(key)
        if candidate not in (None, ""):
            return str(candidate)
    return None


def _flatten_option_value(value: Any) -> Any:
    """把 API 选项/关联/协作人结构化值归约为标量显示文本。

    在线 API（明道云等）对下拉、单选、关联、人员字段返回结构化值：下拉返回
    ``[{"key": ..., "value": "三级"}]``、关联返回 ``[{"sid": ..., "name": ...}]``、
    人员返回 ``{"fullname": ..., "accountId": ...}``。映射规则把它们声明为
    ``direct`` 到标量字符串属性，直接透传会在最终目标类型校验时失败。这里按
    值形状做通用归约：单对象取显示字段，对象列表取各显示字段并以逗号连接，
    纯标量列表直接连接，空列表视为缺失。与具体厂商无关，对所有 API 源生效。
    """
    if isinstance(value, list):
        if not value:
            return None
        if all(isinstance(item, Mapping) for item in value):
            parts = [
                text
                for item in value
                if (text := _option_display_text(item)) is not None
            ]
            return ", ".join(parts) if parts else None
        return ", ".join(
            str(item) for item in value if item not in (None, "")
        ) or None
    if isinstance(value, Mapping):
        return _option_display_text(value)
    return value


def _coerce_direct_value(value: Any, target_type: str) -> Any:
    """对 direct/identity 直连映射做标量归约，保证源值可写目标标量类型。

    AI 生成的直连映射可能直接引用结构化选项字段或数值文本字段；执行层在这里
    做一次通用、幂等的归约：结构化选项值摊平为显示文本，数值文本按目标类型
    解析。已经标量且类型匹配的值保持不变，不做额外推断。
    """
    if value is None:
        return value
    target = str(target_type or "").strip().lower().split("(", 1)[0]
    target = {
        "str": "string",
        "char": "string",
        "varchar": "string",
        "text": "string",
        "enum": "string",
        "smallint": "integer",
        "int": "integer",
        "bigint": "integer",
        "number": "decimal",
        "numeric": "decimal",
        "float": "decimal",
        "double": "decimal",
        "real": "decimal",
        "bool": "boolean",
        "timestamp": "datetime",
        "timestamptz": "datetime",
    }.get(target, target)
    if target in {"string", "integer", "decimal", "boolean"}:
        value = _flatten_option_value(value)
    if value is None:
        return value
    if target in {"integer", "decimal"} and isinstance(value, str):
        return _cast_value(value, {"target_type": target})
    if target == "boolean" and isinstance(value, str):
        return _cast_value(value, {"target_type": "boolean"})
    if target == "string" and not isinstance(value, str):
        return str(value)
    return value


def _validate_target_value(value: Any, target_type: str) -> None:
    target = str(target_type or "").strip().lower().split("(", 1)[0]
    integer_bits = {"smallint": 32, "int": 32, "integer": 32, "bigint": 64}.get(target)
    target = {
        "str": "string",
        "char": "string",
        "varchar": "string",
        "text": "string",
        "enum": "string",
        "smallint": "integer",
        "int": "integer",
        "bigint": "integer",
        "number": "decimal",
        "numeric": "decimal",
        "float": "decimal",
        "double": "decimal",
        "real": "decimal",
        "bool": "boolean",
        "timestamp": "datetime",
        "timestamptz": "datetime",
    }.get(target, target)
    if value is None or not target:
        return
    valid = True
    if target == "string":
        valid = isinstance(value, str)
    elif target == "integer":
        valid = isinstance(value, int) and not isinstance(value, bool)
        if valid and integer_bits is not None:
            limit = 1 << (integer_bits - 1)
            if not -limit <= value < limit:
                raise MappingIRConversionError(f"值 {value!r} 超出目标整数的 {integer_bits} 位范围")
    elif target == "decimal":
        valid = (
            not isinstance(value, bool)
            and isinstance(value, (int, float, Decimal))
            and (not isinstance(value, float) or math.isfinite(value))
            and (not isinstance(value, Decimal) or value.is_finite())
        )
    elif target == "boolean":
        if isinstance(value, bool):
            valid = True
        elif isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
            valid = value in (0, 1)
        elif isinstance(value, str):
            valid = value.strip().lower() in _TRUE_TEXT | _FALSE_TEXT
        else:
            valid = False
    elif target == "date":
        if isinstance(value, datetime):
            valid = False
        elif isinstance(value, date):
            valid = True
        elif isinstance(value, str):
            try:
                date.fromisoformat(value.strip())
                valid = True
            except ValueError:
                valid = False
        else:
            valid = False
    elif target in {"datetime", "time"}:
        valid = isinstance(value, (date, datetime)) or (
            isinstance(value, str)
            and _parse_temporal_text(value.strip(), []) is not None
        )
    if not valid:
        raise MappingIRConversionError(
            f"值 {value!r} 与目标类型 {target_type} 不匹配"
        )


def _json_attribute_value(value: Any, target_type: str) -> Any:
    if value is None or str(target_type or "").strip().lower() not in {"json", "jsonb", "object", "array"}:
        return value
    try:
        # Text survives PostgreSQL staging without a second numeric decode.
        parsed = json.loads(value, parse_float=Decimal) if isinstance(value, str) else value
        expected = {"object": dict, "array": list}.get(str(target_type).strip().lower())
        if expected and not isinstance(parsed, expected):
            raise ValueError(f"目标属性要求 {target_type}")
        return exact_json_text(parsed)
    except (ValueError, TypeError, RecursionError) as exc:
        raise MappingIRConversionError(f"JSON 属性不是有效的有限 JSON 值：{exc}") from exc


def _normalize_target_null(value: Any, target_type: str) -> Any:
    """Treat textual null sentinels as missing values for typed targets.

    Excel and CSV imports may persist missing numeric/date values as the
    literal string ``NULL``.  Direct mappings do not pass through the
    type-cast opcode, so normalize the sentinel immediately before the final
    target validation.  String attributes intentionally retain the literal.
    """
    if not isinstance(value, str):
        return value
    target = str(target_type or "").strip().lower().split("(", 1)[0]
    if target in {"", "string", "str", "char", "varchar", "text", "enum"}:
        return value
    return None if _is_null_text(value, target_type) else value


def _format_date(value: Any, params: dict[str, Any], *, target_type: str = "") -> Any:
    if value in (None, ""):
        return value
    # 文本空值哨兵（含纯空白、"null"/"none"/"nan"/"[null]"）在非字符串目标上就是缺失值，
    # 与后端 Dry Run 的 mapping_value_executor._date_format 同口径：否则同一列的空串
    # 在 Dry Run 里报「无法按日期格式解析」，同步时却会被 _normalize_target_null 写成 NULL。
    if isinstance(value, str) and str(target_type or "").strip().lower().split("(", 1)[0] not in {
        "", "string", "str", "char", "varchar", "text", "enum",
    }:
        text = value.strip()
        while len(text) >= 2 and _QUOTE_PAIRS.get(text[0]) == text[-1]:
            text = text[1:-1].strip()
        if _is_null_text(value, target_type):
            return None
    configured_output_format = (
        params.get("output_format")
        or params.get("target_format")
        or params.get("format")
    )
    output_format = _canonical_date_format(configured_output_format)
    # 与后端 mapping_value_executor._date_format 同口径：目标是规范日期/时间类型时，
    # 输出由目标类型（及目标方言）决定，忽略模型自定义的 output_format。否则
    # date_format(YYYY-MM-DD HH:mm:ss) 写 date 目标会产出 datetime 文本，最终被
    # _validate_target_value 拒绝（2026-11-06 项目 56 yj_invest_time 真机）。
    if str(target_type or "").strip().lower().split("(", 1)[0] in {
        "date",
        "datetime",
        "timestamp",
        "timestamptz",
        "time",
    }:
        output_format = ""
    if isinstance(value, datetime):
        return value.strftime(output_format) if output_format else _default_temporal_output(value, target_type, value.isoformat())
    if isinstance(value, date):
        return value.strftime(output_format) if output_format else value.isoformat()
    input_formats = _as_date_formats(
        params.get("input_formats")
        or params.get("input_format")
        or params.get("source_formats")
        or params.get("source_format")
    )
    text = str(value).strip()
    parsed = _parse_temporal_text(text, input_formats)
    if parsed is not None:
        return parsed.strftime(output_format) if output_format else _default_temporal_output(parsed, target_type, text)
    raise MappingIRConversionError(f"值 {value!r} 无法按日期格式解析")


def _normalize_null(value: Any, params: dict[str, Any]) -> Any:
    configured = (
        params.get("null_values")
        or params.get("nullValues")
        or params.get("empty_values")
        or params.get("emptyValues")
        or []
    )
    if isinstance(configured, str):
        configured = [item.strip() for item in configured.split(",")]
    null_values = {str(item).strip().lower() for item in configured}
    if not null_values:
        null_values = _NULL_TEXT
    if value is not None and str(value).strip().lower() not in null_values:
        return str(value).strip() if isinstance(value, str) else value
    handling = str(
        params.get("null_handling")
        or params.get("empty_strategy")
        or params.get("strategy")
        or "set_null"
    ).strip().lower()
    if handling in {"use_default", "default"}:
        return params.get("default")
    if handling in {"keep", "keep_original", "passthrough"}:
        return value
    return None


def _field_ref(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    text = str(value or "").strip()
    if "." in text:
        table_name, field_name = text.rsplit(".", 1)
        return {"tableName": table_name, "fieldName": field_name}
    return {"fieldName": text}


def _row_value(row: dict[str, Any], field: Any) -> Any:
    ref = _field_ref(field)
    table_name = ref.get("tableName") or ref.get("table_name") or ref.get("table")
    field_name = (
        ref.get("fieldName")
        or ref.get("field_name")
        or ref.get("field")
        or ref.get("name")
    )
    for key in (
        f"{table_name}.{field_name}" if table_name and field_name else None,
        field_name,
    ):
        if key and key in row:
            return row[key]
    return None


def _clean(value: Any, params: dict[str, Any]) -> Any:
    if value is None:
        return params.get("default") if params.get("use_default") else None
    if isinstance(value, list):
        return [_clean(item, params) for item in value]
    if params.get("preserve_non_text") is True and not isinstance(value, str):
        return value
    text = str(value)
    if params.get("trim", True):
        text = text.strip()
    remove_chars = _as_list(
        params.get("remove_chars")
        or params.get("removeChars")
        or params.get("strip_chars")
    )
    for char in remove_chars:
        text = text.replace(str(char), "")
    if params.get("collapse_spaces"):
        text = re.sub(r"\s+", " ", text)
    return None if params.get("empty_to_null") and text == "" else text


def _multi_field_values(value: Any, row: dict[str, Any], params: dict[str, Any]) -> list[Any]:
    fields = _as_list(params.get("fields") or params.get("source_fields"))
    if fields:
        return [_row_value(row, field) for field in fields]
    return _as_list(value) if isinstance(value, list) else [value]


def _split(value: Any, params: dict[str, Any]) -> Any:
    if value is None:
        return None
    pattern = params.get("regex") or params.get("pattern")
    if pattern:
        parts = re.split(str(pattern), str(value))
    else:
        parts = str(value).split(str(params.get("separator", params.get("delimiter", ","))))
    if params.get("index") is None:
        return parts
    try:
        return parts[int(params["index"])]
    except (IndexError, TypeError, ValueError):
        return None


def _json_path_tokens(path: str) -> list[Any]:
    """JSON path → 令牌序列（`.` 分隔 + `[n]` 下标）。

    支持 `$.a.b` / `a.b` / `items[0].id` / `[0].name`。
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


def _json_extract(value: Any, params: dict[str, Any]) -> Any:
    """半结构化取值：从 JSON 字符串/对象里按 path 取一个字段（目标 ⑥）。

    ⚠️ 与平台侧 `app/services/mapping_value_executor._json_extract` **必须逐字一致**
    （否则 Dry Run 预览与实际同步会分叉）。口径：
    - `path` 缺失 → `MappingIRContractError`（规则写错，继续阻断）；
    - 空值 → `default`（`use_default` 时）否则 None；
    - 字符串按 JSON 解析；**解析失败或路径不存在 → default/None**（脏数据交给空值率与身份唯一性暴露，
      不在行级抛异常打断整批）；
    - `as_json=true` → 对象/数组序列化成紧凑 JSON。
    """

    if "path" not in params and "json_path" not in params:
        raise MappingIRContractError("json_extract 缺少 path（JSON 路径）")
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
        try:
            return exact_json_text(current)
        except (ValueError, TypeError, RecursionError) as exc:
            raise MappingIRConversionError(f"JSON 提取结果不能序列化：{exc}") from exc
    return current


def _regex_extract(value: Any, params: dict[str, Any]) -> Any:
    if value is None:
        return None
    pattern = str(params.get("pattern") or params.get("regex") or "")
    if not pattern:
        raise MappingIRContractError("regex_extract 缺少 pattern")
    try:
        match = re.search(pattern, str(value))
    except re.error as exc:
        raise MappingIRContractError(f"regex_extract pattern 无效：{exc}") from exc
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
    except (IndexError, TypeError, ValueError):
        return match.group(0)


def _expression_value(value: Any) -> Any:
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip()
    try:
        number = float(text)
        return int(number) if number.is_integer() else number
    except ValueError:
        return text


def _expression_variables(
    value: Any,
    row: dict[str, Any],
    params: dict[str, Any],
) -> dict[str, Any]:
    variables: dict[str, Any] = {"value": value}
    configured = params.get("variables")
    if isinstance(configured, dict):
        for raw_name, raw_ref in configured.items():
            name = str(raw_name or "").strip()
            if name:
                variables[name] = _row_value(row, raw_ref)
    for key, raw_value in row.items():
        alias = str(key).split(".")[-1]
        if alias and alias not in variables:
            variables[alias] = raw_value
    return variables


def _eval_expression(node: ast.AST, variables: dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id not in variables:
            raise MappingIRConversionError(f"未知表达式变量：{node.id}")
        return _expression_value(variables[node.id])
    if isinstance(node, ast.BinOp):
        operation = _EXPRESSION_OPERATORS.get(type(node.op))
        if operation is None:
            raise MappingIRConversionError("表达式包含不支持的运算符")
        return operation(
            _eval_expression(node.left, variables),
            _eval_expression(node.right, variables),
        )
    if isinstance(node, ast.UnaryOp):
        operation = _EXPRESSION_OPERATORS.get(type(node.op))
        if operation is None:
            raise MappingIRConversionError("表达式包含不支持的一元运算符")
        return operation(_eval_expression(node.operand, variables))
    raise MappingIRConversionError("表达式只支持数字、变量和基础四则运算")


def _expression(value: Any, row: dict[str, Any], params: dict[str, Any]) -> Any:
    source = str(params.get("expression") or params.get("code") or "").strip()
    if not source:
        raise MappingIRContractError("expression 缺少 expression")
    try:
        tree = ast.parse(source, mode="eval")
        return _eval_expression(tree.body, _expression_variables(value, row, params))
    except MappingIRConversionError:
        raise
    except (SyntaxError, TypeError, ValueError, ZeroDivisionError) as exc:
        raise MappingIRConversionError(f"表达式执行失败：{exc}") from exc


def _apply_step(
    value: Any,
    step: dict[str, Any],
    row: dict[str, Any],
    *,
    target_type: str = "",
) -> Any:
    step_type = str(step.get("type") or "").strip().lower()
    params = _as_dict(step.get("params"))
    try:
        params = normalize_operator_params(step_type, params)
    except ValueError as error:
        raise MappingIRContractError(str(error)) from error
    if step_type == "identity" and ("identity_attribute_contract" in params or params.get("generation_rule_ref") == "identity_rule"):
        descriptor = validate_identity_step_params(params)
        identity = descriptor["identity_rule"]
        table = identity["primary_source_table"]
        identity_row = dict(row)
        for key, binding in (identity.get("value_bindings") or {}).items():
            if "." not in key:
                continue
            source_table, source_field = key.split(".", 1)
            if _canonical_source_token(source_table) == _canonical_source_token(table):
                resolved, status = resolve_single(identity_row.get(source_field), binding)
                identity_row[source_field] = resolved if status == "ok" else None
        return _render_expression(identity["id_expression"], namespace=descriptor["namespace"],
                                  rows_by_table={table: identity_row}, class_name=descriptor["entity_key"],
                                  identity_value_contract="typed-numeric/v2")
    if step_type == "identity":
        return value
    if step_type == "fixed_value":
        return params.get("value")
    if step_type == "default_value":
        return value if _choice_scalar(value) not in (None, "") else params.get("value")
    if step_type in {"", "direct"}:
        scalar = _choice_scalar(value)
        if scalar is None:
            return None
        target = str(target_type or "").strip().lower().split("(", 1)[0]
        if target in {"string", "str", "char", "varchar", "text", "enum"} and not isinstance(scalar, str):
            if isinstance(scalar, list):
                return ",".join(str(item) for item in scalar if item not in (None, ""))
            return str(scalar)
        return scalar
    if step_type == "type_cast":
        return _cast_value(value, params)
    if step_type == "date_format":
        return _format_date(value, params, target_type=target_type)
    if step_type == "null_normalize":
        return _normalize_null(value, params)
    if step_type == "clean":
        return _clean(value, params)
    if step_type == "split":
        return _split(value, params)
    if step_type == "date_diff":
        from app.pipeline.mapping_date_diff import date_diff_value

        start, end = _multi_field_values(value, row, params)
        try:
            return date_diff_value(start, end, params)
        except ValueError as error:
            raise MappingIRConversionError(str(error)) from error
    if step_type == "classify":
        try:
            return classify_value(value, params)
        except ValueError as error:
            raise MappingIRConversionError(str(error)) from error
    if step_type == "enum_map":
        mapping = params.get("mappings") or params.get("mapping") or params.get("enum_mappings") or {}
        if not isinstance(mapping, dict) or not mapping:
            raise MappingIRContractError("enum_map 缺少映射表")
        return mapping.get(str(value), params.get("default", value))
    if step_type == "lookup_map":
        if params.get("table"):
            mapping = step.get("_resolved_table_lookup")
            if mapping is None:
                raise MappingIRContractError("lookup_map 表级查找必须由批量查找执行层解析")
            key = (composite_lookup_key(_multi_field_values(value, row, params))
                   if len(params.get("match_fields") or []) > 1 else canonical_key_text(value))
            return mapping.get(key, [] if params.get("cardinality") == "many" else params.get("default"))
        mapping = params.get("mapping") or params.get("lookup") or params.get("lookup_map") or {}
        if not isinstance(mapping, dict):
            mapping = {}
        if not mapping and not params.get("allow_empty"):
            raise MappingIRContractError("lookup_map 缺少内联字典")
        # 表级 lookup_map 表示“按关联键取主数据”：未命中时应写 null，
        # 而不是把外键原值塞进业务字段。只有规则显式声明 default 才使用默认值。
        return mapping.get(canonical_key_text(value), params.get("default"))
    if step_type == "regex_extract":
        return _regex_extract(value, params)
    if step_type == "json_extract":
        return _json_extract(value, params)
    if step_type == "concat":
        values = _multi_field_values(value, row, params)
        return str(params.get("separator", "")).join(
            str(item).strip() for item in values if item not in (None, "")
        )
    if step_type == "coalesce":
        return next(
            (item for item in _multi_field_values(value, row, params) if item not in (None, "")),
            None,
        )
    if step_type == "expression":
        return _expression(value, row, params)
    raise MappingIRContractError(f"可执行映射规则包含不支持的操作码：{step_type}")


def _parse_joins(value: Any) -> tuple[_Join, ...]:
    joins: list[_Join] = []
    items = _as_list(value)
    if len(items) == 1 and isinstance(items[0], str):
        items = [part.strip() for part in re.split(r"\s+AND\s+", items[0], flags=re.IGNORECASE) if part.strip()]
    for item in items:
        left_binding: Any = None
        right_binding: Any = None
        if isinstance(item, str):
            condition = item.strip()
            null_match = re.fullmatch(
                r"([A-Za-z_][\w]*\.[A-Za-z_][\w]*)\s+IS\s+NOT\s+NULL",
                condition,
                flags=re.IGNORECASE,
            )
            if null_match:
                left_table, left_field = null_match.group(1).rsplit(".", 1)
                joins.append(_Join(left_table, left_field, operator="is_not_null"))
                continue
            parts = re.split(r"\s*=\s*", condition, maxsplit=1)
            if len(parts) != 2 or "." not in parts[0]:
                raise MappingIRContractError(f"关系连接条件不可执行：{item}")
            left_table, left_field = parts[0].strip().rsplit(".", 1)
            right = parts[1].strip()
            if "." in right and re.fullmatch(r"[A-Za-z_][\w]*\.[A-Za-z_][\w]*", right):
                right_table, right_field = right.rsplit(".", 1)
                joins.append(_Join(left_table, left_field, right_table, right_field))
            else:
                literal = right
                if len(literal) >= 2 and literal[0] == literal[-1] and literal[0] in {"'", '"'}:
                    literal = literal[1:-1].replace(literal[0] * 2, literal[0])
                joins.append(_Join(left_table, left_field, operator="literal_eq", literal=literal))
            continue
        elif isinstance(item, dict):
            left_table = str(item.get("from_table") or item.get("left_table") or item.get("source_table") or "")
            left_field = str(item.get("from_field") or item.get("left_field") or item.get("source_field") or "")
            right_table = str(item.get("to_table") or item.get("right_table") or item.get("target_table") or "")
            right_field = str(item.get("to_field") or item.get("right_field") or item.get("target_field") or "")
            operator = str(item.get("operator") or "field_eq").strip().lower()
            literal = item.get("value", item.get("literal"))
            if operator in {"is_not_null", "not_null"}:
                right_table = ""
                right_field = ""
                operator = "is_not_null"
            elif operator in {"literal_eq", "equals_literal", "value_eq"}:
                right_table = ""
                right_field = ""
                operator = "literal_eq"
            elif operator not in {"field_eq", "eq", "equals"}:
                raise MappingIRContractError(f"关系连接条件操作符不可执行：{operator or '<empty>'}")
            else:
                operator = "field_eq"
            left_binding = (
                item.get("from_binding")
                or item.get("left_binding")
                or item.get("source_binding")
            )
            right_binding = (
                item.get("to_binding")
                or item.get("right_binding")
                or item.get("target_binding")
            )
        else:
            raise MappingIRContractError("关系连接条件必须是字符串或对象")
        values = tuple(
            str(token or "").strip()
            for token in (left_table, left_field, right_table, right_field)
        )
        if not values[0] or not values[1] or (
            operator == "field_eq" and not values[2] and not values[3]
        ):
            raise MappingIRContractError(f"关系连接条件缺少表或字段：{item}")
        joins.append(
            _Join(
                *values,
                operator=operator,
                literal=literal,
                left_binding=left_binding,
                right_binding=right_binding,
            )
        )
    return tuple(joins)


def _join_payload(join: _Join) -> dict[str, Any]:
    return {
        "left_table": join.left_table,
        "left_field": join.left_field,
        "right_table": join.right_table,
        "right_field": join.right_field,
        "operator": join.operator,
        "literal": join.literal,
        "left_binding": join.left_binding,
        "right_binding": join.right_binding,
        **({"left_projection": join.left_projection, "right_projection": join.right_projection} if join.projected else {}),
    }


def _typed_join_values(value: Any, binding: Any = None) -> dict[str, Any]:
    # Join comparison uses canonical text; identity hashing still needs the
    # selected source value's type (integer 1 and business string "1" differ).
    values: dict[str, Any] = {}
    for raw in resolve_raw_values(value, binding):
        key = canonical_key_text(raw)
        if key:
            values.setdefault(key, raw)
    return values


def _relation_requires_external_context(
    relation: _CompiledRelationship,
    driver_table: str,
) -> bool:
    if relation.require_endpoint_presence or relation.projected:
        return True
    available_external_fields: set[tuple[str, str]] = set()
    for join in relation.joins:
        if join.operator != "field_eq":
            if join.left_table != driver_table:
                return True
            continue
        if join.left_table == driver_table and join.right_table != driver_table:
            available_external_fields.add((join.right_table, join.right_field))
            continue
        if join.right_table == driver_table and join.left_table != driver_table:
            available_external_fields.add((join.left_table, join.left_field))
            continue
        if join.left_table != driver_table and join.right_table != driver_table:
            return True

    for expression in (relation.from_id_expression, relation.to_id_expression):
        expression = str(expression or "")
        tokens = re.findall(r"\{([^{}]+)\}", expression)
        hash_tokens = {token.strip().strip("{}").strip()
                       for match in re.finditer(r"\b(?:hash(?:_v1)?|object_id_v2)\(([^()]*)\)", expression, re.IGNORECASE)
                       for token in match.group(1).split(",")}
        tokens.extend(hash_tokens)
        if re.fullmatch(r"[A-Za-z_]\w*\.[A-Za-z_]\w*", expression):
            tokens.append(expression)
        for token in tokens:
            normalized = str(token or "").strip().strip("{}").strip()
            if "." not in normalized:
                continue
            table_name, field_name = normalized.split(".", 1)
            if (
                table_name != driver_table
                # A join key proves equality only after canonical comparison.
                # It does not prove the target's raw hash atom: int 1, "1",
                # and padded strings can match while hashing differently.
                and (normalized in hash_tokens
                     or (table_name, field_name) not in available_external_fields)
            ):
                return True
    return False


def _relation_driver_join_has_blank(
    relation: _CompiledRelationship,
    *,
    driver_table: str,
    source_row: dict[str, Any],
) -> bool:
    for join in relation.joins:
        if join.operator == "field_eq":
            if join.left_table == driver_table and source_row.get(join.left_field) in (None, ""):
                return True
            if join.right_table == driver_table and source_row.get(join.right_field) in (None, ""):
                return True
        elif join.left_table == driver_table and source_row.get(join.left_field) in (None, ""):
            return True
    return False


def _relation_driver_row_in_scope(
    relation: _CompiledRelationship,
    *,
    driver_table: str,
    source_row: dict[str, Any],
) -> bool:
    for join in relation.joins:
        if join.left_table != driver_table:
            continue
        value = _row_value(source_row, join.left_field)
        if join.operator == "literal_eq" and str(value) != str(join.literal):
            return False
        if join.operator == "is_not_null" and value in (None, ""):
            return False
    return True


def _relation_expression_has_driver_blank(
    expression: str,
    *,
    driver_table: str,
    source_row: dict[str, Any],
) -> bool:
    for token in re.findall(r"\{([^{}]+)\}", str(expression or "")):
        normalized = str(token or "").strip()
        if "." not in normalized:
            continue
        table_name, field_name = normalized.split(".", 1)
        if table_name == driver_table and source_row.get(field_name) in (None, ""):
            return True
    return False


def _identity_component(value: Any, contract: str | None, *, for_hash: bool = False) -> Any:
    canonical = canonical_identity_value(value)
    if contract != "typed-numeric/v2" and isinstance(value, (Decimal, float)):
        legacy = str(value) if isinstance(value, Decimal) else value
        # A legacy JSONB decoder may have delivered float where the current
        # exact decoder delivers Decimal. A non-integer hashed component has
        # no provable legacy JSON representation, so require a new plan.
        changed = (json.dumps(legacy, default=str) != json.dumps(canonical, default=str)
                   or isinstance(value, Decimal)) if for_hash else str(legacy) != str(canonical)
        if changed:
            raise MappingIRContractError(
                "identity_contract_upgrade_required: 旧发布计划未声明 typed-numeric/v2，数值身份规范化将改变对象或关系 ID；请重新发布并创建新批次，不能继续旧断点"
            )
    return canonical


def _assert_legacy_identity_components(expression: str, rows: dict[str, dict[str, Any]], contract: str | None) -> None:
    if contract == "typed-numeric/v2":
        return
    hashed_tokens = {token.strip().strip("{}") for match in re.finditer(r"\b(?:hash(?:_v1)?|object_id_v2)\(([^()]*)\)", expression, re.IGNORECASE)
                     for token in match.group(1).split(",")}
    tokens = set(re.findall(r"\{([^{}]+)\}", expression)) | hashed_tokens
    if re.fullmatch(r"[A-Za-z_]\w*\.[A-Za-z_]\w*", expression):
        tokens.add(expression)
    for token in tokens:
        if "." in token:
            table, field = token.split(".", 1)
            _identity_component(_row_value(rows.get(table, {}), field), contract, for_hash=token in hashed_tokens)


def _is_scalar_relationship_identity(value: Any) -> bool:
    return value is None or isinstance(value, (str, bool, int, float, Decimal, date))


def _render_expression(
    expression: str,
    *,
    namespace: str,
    rows_by_table: dict[str, dict[str, Any]],
    class_name: str | None = None,
    identity_value_contract: str | None = None,
    scalar_only: bool = False,
) -> str | None:
    if str(expression or "").startswith(ALGORITHM + "("):
        return render_platform_id(expression, rows_by_table)
    rendered = str(expression or "").replace("{namespace}", namespace)
    # 历史建模产物用 `{datagov}` 作为平台命名空间占位符（等价于 `{namespace}`），
    # 与后端 identity 校验「无点 token 跳过」的宽松口径对齐，避免在线源身份生成失败。
    rendered = rendered.replace("{datagov}", namespace)
    expected_class = str(class_name or "").strip()
    expected_class_token = re.sub(r"[^A-Za-z0-9]+", "", expected_class).casefold()
    if expected_class_token:
        expected_class_literal = expected_class.rsplit("/", 1)[-1]

        def replace_class_prefix(match: re.Match[str]) -> str:
            token = re.sub(r"[^A-Za-z0-9]+", "", match.group(1)).casefold()
            return expected_class_literal if token == expected_class_token else match.group(0)

        rendered = re.sub(r"\{([^{}]+)\}(?=:)", replace_class_prefix, rendered)

    def identity_value(token: str, *, for_hash: bool = False) -> Any:
        normalized = str(token or "").strip().strip("{}").strip()
        if re.fullmatch(r"datasource_\d+", normalized):
            return normalized
        if "." not in normalized:
            return None
        table_name, field_name = normalized.split(".", 1)
        value = _row_value(rows_by_table.get(table_name, {}), field_name)
        if (scalar_only and not _is_scalar_relationship_identity(value)) or value in (None, ""):
            return None
        value = _identity_component(value, identity_value_contract, for_hash=for_hash)
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        return value

    if re.fullmatch(r"[A-Za-z_]\w*\.[A-Za-z_]\w*", rendered):
        value = identity_value(rendered)
        return None if value in (None, "") else str(value).strip() or None

    hash_pattern = re.compile(r"\b(?:hash(?:_v1)?|object_id_v2)\(([^()]*)\)", re.IGNORECASE)
    while True:
        match = hash_pattern.search(rendered)
        if not match:
            break
        raw_tokens = [item.strip() for item in match.group(1).split(",") if item.strip()]
        if not raw_tokens:
            return None
        values: list[Any] = []
        for token in raw_tokens:
            value = identity_value(token, for_hash=True)
            if value is None:
                return None
            values.append(value)
        canonical = json.dumps(
            {
                "algorithm": "sha256-128-v1",
                "values": values,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]
        rendered = rendered[:match.start()] + digest + rendered[match.end():]

    missing = False

    def replace(match: re.Match[str]) -> str:
        nonlocal missing
        token = match.group(1).strip()
        if token == "namespace":
            return namespace
        if re.fullmatch(r"datasource_\d+", token):
            return token
        if "." not in token:
            missing = True
            return ""
        table_name, field_name = token.split(".", 1)
        value = _as_dict(rows_by_table.get(table_name)).get(field_name)
        if (scalar_only and not _is_scalar_relationship_identity(value)) or value in (None, ""):
            missing = True
            return ""
        value = _identity_component(value, identity_value_contract)
        # 与平台侧 `services/ontology_mapping/support._json_safe_value` **同口径**：
        # date/datetime → ISO-8601（`2025-08-19T06:00:00`），Decimal → 字符串。
        # 以前这里用 `str(value)`，Python datetime 会渲染成 `2025-08-19 06:00:00`（带空格），
        # 于是**同一个字段**在平台侧与数据面算出两个不同的对象 RID（平台 T 分隔、数据面空格分隔）
        # ⇒ 关系端点/回读校验与目标里的对象对不上（生产项目 12 记录 #50 的同类现场）。
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, (date, datetime)):
            return value.isoformat()
        return str(value).strip()

    rendered = re.sub(r"\{([^{}]+)\}", replace, rendered)
    return None if missing or not rendered.strip() else rendered.strip()


def _identity_blank_source_fields(
    expression: str,
    *,
    table_name: str,
    source_row: dict[str, Any],
) -> list[str]:
    """身份表达式里「本表可解析、但当前行值为空」的字段名。

    用于把空身份行从"静默丢弃"变成可审计的行级失败（`identity_value_missing`）。
    只统计当前驱动表上的字段；跨表 token 由 `_out_of_row_context_identity_tokens` 负责。
    """

    fields: list[str] = []
    seen: set[str] = set()
    canonical_table = _canonical_source_token(table_name)

    def consider(token: str) -> None:
        normalized = str(token or "").strip().strip("{}").strip()
        if "." not in normalized:
            return
        left, right = normalized.split(".", 1)
        if _canonical_source_token(left) != canonical_table:
            return
        field_name = right.strip()
        if not field_name or field_name in seen:
            return
        value = source_row.get(field_name)
        if value in (None, ""):
            seen.add(field_name)
            fields.append(field_name)

    import re as _re

    raw = str(expression or "")
    for match in _re.findall(r"\{([^{}]+)\}", raw):
        consider(match)
    # 兼容裸 `table.field` 形式的身份表达式（不含占位符）。
    if raw.strip().count(".") == 1 and "{" not in raw:
        consider(raw.strip())
    return fields


def _unknown_identity_tokens(expression: str) -> list[str]:
    unknown: set[str] = set()
    for raw_token in re.findall(r"\{([^{}]+)\}", str(expression or "")):
        token = str(raw_token or "").strip()
        if (
            token == "namespace"
            or token == "datagov"
            or UID_PATTERN.fullmatch(token)
            or re.fullmatch(r"datasource_\d+", token)
            or "." in token
        ):
            continue
        unknown.add(token or "<empty>")
    return sorted(unknown)


def _out_of_row_context_identity_tokens(
    expression: str,
    *,
    row_tables: set[str],
) -> list[str]:
    """身份表达式里引用了「本行拿不到的表」的字段 token。

    为什么必须报错而不是跳过：`_render_expression` 对任何解析不出的 token 一律返回
    `None` → 这一行的对象**静默不产出**。当 token 是「另一张表的字段」时，这不是数据问题
    而是**配置问题**（对象身份声明的来源表不止主来源表，而执行层一次只渲染当前行），
    跳过只会整类丢对象（口径同 `orchestrator` 的 SKIPPABLE_ROW_FAILURE_CODES 注释）。
    多表身份的行上下文落地后，`row_tables` 会包含扩展表，本判据自动放行。
    """

    normalized_row_tables = {
        _canonical_source_token(item) for item in (row_tables or set()) if str(item or "").strip()
    }
    out_of_context: set[str] = set()
    for raw_token in re.findall(r"\{([^{}]+)\}", str(expression or "")):
        token = str(raw_token or "").strip()
        if "." not in token:
            continue
        table_name, field_name = token.split(".", 1)
        if not str(table_name).strip() or not str(field_name).strip():
            continue
        if _canonical_source_token(table_name) in normalized_row_tables:
            continue
        out_of_context.add(token)
    return sorted(out_of_context)


def _composition_inner_roles(composition):
    aliases = {f"{branch.get('datasource_id')}::{branch.get('table_name')}": branch.get("branch_alias")
               for branch in composition.get("sources") or [] if isinstance(branch, dict)}
    return {aliases.get(join.get("rightTable")) for join in composition.get("joins") or []
            if isinstance(join, dict) and str(join.get("type") or "inner").lower() == "inner"}


class MappingIRExecutor:
    def __init__(
        self,
        plan: dict[str, Any],
        *,
        llm_runner: Any | None = None,
        force_llm_structuring_refresh: bool = False,
        enabled_classes: set[str] | None = None,
        relation_scope_classes: set[str] | None = None,
        # 用户选择「跳过问题涉及的部分继续同步」时的跳过范围：
        # 类级/关系级/属性级（对象名, 属性名）分别过滤编译输入。
        skipped_class_names: set[str] | None = None,
        skipped_relationship_keys: set[str] | None = None,
        skipped_rule_targets: set[tuple[str, str]] | None = None,
        # 字段级「查表映射」（lookup_map 的 table/match_field/return_field 形态）的批量
        # 解析器：输入 (datasource_id, table, match_field, return_field)，返回
        # {匹配值: 回填值}。执行层不再抛「必须由批量查找执行层解析」，编译期就把表级
        # 查表解析成内联字典，供 _apply_step 走既有的内联查表路径。
        lookup_resolver: Callable[[int, str, str, str], dict[str, Any]] | None = None,
    ) -> None:
        self.plan = plan
        self.llm_runner = llm_runner
        self._lookup_resolver = lookup_resolver
        self.force_llm_structuring_refresh = bool(force_llm_structuring_refresh)
        from app.publication.quality import build_execution_skip_scope, data_sync_skip_receipts

        # The compiler sees the complete mapping bundle, even for a one-resource dispatch.
        self.execution_skips = data_sync_skip_receipts(plan, dispatch_only=False)
        automatic = build_execution_skip_scope(self.execution_skips)
        self._skipped_mapping_ids = {item['mapping_definition_id'] for item in self.execution_skips
                                     if item.get('mapping_definition_id')}
        skipped_class_names = set(skipped_class_names or ()) | set(automatic['classes'])
        skipped_relationship_keys = set(skipped_relationship_keys or ()) | set(automatic['relationships'])
        skipped_rule_targets = set(skipped_rule_targets or ()) | {
            (name, field) for name, fields in automatic['class_attributes'].items() for field in fields
        }
        self._skipped_class_names = {
            str(name).strip().casefold()
            for name in (skipped_class_names or set())
            if str(name).strip()
        }
        self._skipped_relationship_keys = {
            str(key).strip()
            for key in (skipped_relationship_keys or set())
            if str(key).strip()
        }
        self._skipped_rule_targets = {
            (str(class_name).strip().casefold(), str(field_name).strip().casefold())
            for class_name, field_name in (skipped_rule_targets or set())
            if str(class_name).strip()
        }
        # 部分对象同步：只物化所选对象（含关系自动带入的端点对象，None 表示全部）。
        self._enabled_classes = (
            {str(name).strip() for name in enabled_classes if str(name).strip()}
            if enabled_classes is not None
            else None
        )
        # 关系跟随范围：任一端点在用户所选对象内的关系才保留；
        # 默认与 enabled_classes 一致（全量或单层调用时的常规语义）。
        self._relation_scope_classes = (
            {str(name).strip() for name in relation_scope_classes if str(name).strip()}
            if relation_scope_classes is not None
            else self._enabled_classes
        )
        quality_policy = _as_dict(plan.get("quality_policy"))
        runtime_inputs = {
            "llm_runtime_fingerprint": quality_policy.get("llm_runtime_fingerprint"),
            "prompt_fingerprint": quality_policy.get("prompt_fingerprint"),
        }
        self._llm_cache_runtime_fingerprint = (
            canonical_fingerprint(runtime_inputs)
            if any(value not in (None, "", {}, []) for value in runtime_inputs.values())
            else ""
        )
        self.namespace = str(_as_dict(plan.get("ontology")).get("publish_namespace") or "").strip()
        temporal_contract = _as_dict(plan.get("ontology")).get("temporal_output_contract")
        if temporal_contract not in (None, "wall-clock-millis/v1"):
            raise MappingIRContractError("发布计划的时间输出契约版本不受支持")
        self._wall_clock_millis = temporal_contract == "wall-clock-millis/v1"
        self._identity_value_contract = str(_as_dict(plan.get("ontology")).get("identity_value_contract") or "")
        if self._identity_value_contract not in {"", "typed-numeric/v2"} and not published_release_is_legacy(
            _as_dict(plan.get("ontology")), plan.get("project_id")
        ):
            raise MappingIRContractError("identity_value_contract_unsupported: 发布计划的身份取值契约不受支持")
        if not self.namespace:
            raise MappingIRContractError("发布计划缺少 ontology.publish_namespace")
        mapping = _as_dict(plan.get("mapping"))
        if mapping.get("contract") != "mapping-ir-bundle/v1":
            raise MappingIRContractError("发布计划的映射契约版本不受支持")
        self._legacy_published_execution = published_release_is_legacy(
            _as_dict(plan.get("ontology")), plan.get("project_id")
        )
        identity_issues = (
            [] if self._legacy_published_execution
            else generated_identity_plan_issues(plan)
        )
        identity_issues = [issue for issue in identity_issues
                           if str(issue.get('entity_key') or '').casefold() not in self._skipped_class_names]
        if identity_issues:
            raise MappingIRContractError(f"generated_identity_attribute_upgrade_required: {identity_issues}")
        self._generated_identity_targets = {
            (str(entity.get("entity_key") or entity.get("class_name") or ""),
             str(attribute.get("field_name") or attribute.get("attr_key") or attribute.get("name") or ""))
            for entity in _as_list(_as_dict(plan.get("ontology")).get("classes"))
            for attribute in _as_list(_as_dict(entity).get("attributes"))
            if is_generated_identity_attribute(attribute)
        }
        self._scan_by_id: dict[str, tuple[int, str]] = {}
        self._source_by_scan: dict[str, dict[str, Any]] = {}
        for scan in _as_list(plan.get("sources")):
            scan = _as_dict(scan)
            scan_id = str(scan.get("scan_id") or "").strip()
            datasource_id = int(scan.get("datasource_id") or 0)
            table_name = str(scan.get("table_name") or "").strip()
            if not scan_id or datasource_id <= 0 or not table_name:
                raise MappingIRContractError("来源扫描缺少 scan_id/datasource_id/table_name")
            if scan_id in self._scan_by_id:
                raise MappingIRContractError(f"来源扫描 scan_id 重复：{scan_id}")
            self._scan_by_id[scan_id] = (datasource_id, table_name)
            self._source_by_scan[scan_id] = dict(scan)
        self._source_ids_by_name: dict[str, list[str]] = defaultdict(list)
        self._source_ids_by_token: dict[str, list[str]] = defaultdict(list)
        self._source_ids_by_ds_name: dict[tuple[int, str], list[str]] = defaultdict(list)
        self._source_ids_by_ds_token: dict[tuple[int, str], list[str]] = defaultdict(list)
        for scan_id, scan in self._source_by_scan.items():
            datasource_id = int(scan["datasource_id"])
            names = {str(scan["table_name"]), scan_id}
            names.update(str(scan.get(key) or "") for key in ("table_ref", "source_alias", "scan_alias", "alias"))
            if scan.get("schema_name"):
                names.add(f"{scan['schema_name']}.{scan['table_name']}")
            for name in names - {""}:
                self._source_ids_by_name[name].append(scan_id)
                self._source_ids_by_ds_name[(datasource_id, name)].append(scan_id)
            for token in {_canonical_source_token(name) for name in names - {""}}:
                self._source_ids_by_token[token].append(scan_id)
                self._source_ids_by_ds_token[(datasource_id, token)].append(scan_id)
        ontology = _as_dict(plan.get("ontology"))
        self._table_aliases = {
            _canonical_source_token(table): str(table)
            for _datasource_id, table in self._scan_by_id.values()
            if str(table).strip()
        }
        # Explicit role aliases must remain distinct in row contexts (including self joins).
        for scan in self._source_by_scan.values():
            for key in ("source_alias", "scan_alias", "alias"):
                alias = str(scan.get(key) or "").strip()
                if alias:
                    self._table_aliases[_canonical_source_token(alias)] = alias
        for class_item in _as_list(ontology.get("classes")):
            class_item = _as_dict(class_item)
            class_name = str(
                class_item.get("class_name") or class_item.get("entity_key") or ""
            ).strip()
            identity = _as_dict(class_item.get("identity_rule"))
            source_table = self._canonical_table_name(
                identity.get("primary_source_table")
            )
            if class_name and source_table:
                self._table_aliases.setdefault(
                    _canonical_source_token(class_name), source_table
                )
        self._rules_by_source = self._compile_rules(_as_list(mapping.get("rules")))
        self._llm_groups_by_source = self._compile_llm_groups()
        self._llm_total_rows = 0
        self._llm_total_rows_known = True
        self._llm_open_scans: set[str] = set()
        self._llm_restored_rows = 0
        self._llm_processed_rows = 0
        self._llm_success_rows = 0
        self._llm_failed_rows = 0
        self._llm_chunk_size = 0
        self._llm_chunk_count = 0
        self._llm_max_concurrency = 1
        self._llm_stats: dict[str, int] = defaultdict(int)
        self._llm_model_audit: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        self._llm_dataset_checkpoints: list[dict[str, Any]] = []
        self._classes_by_table = self._compile_classes(_as_list(ontology.get("classes")))
        self._presence_classes = {scan: tuple(c for c in classes if c.absence_fields)
                                  for scan, classes in self._classes_by_table.items()}
        class_scans: dict[str, set[str]] = defaultdict(set)
        for scan_id, classes in self._classes_by_table.items():
            for class_def in classes:
                class_scans[class_def.class_name].add(scan_id)
        for (_datasource_id, source_scan), targets in self._rules_by_source.items():
            for class_name in targets:
                declared = self._class_sources.get(class_name)
                if declared and declared[1].get("scan_id") and source_scan not in class_scans[class_name]:
                    raise MappingIRContractError(
                        f"对象 {class_name} 的属性映射来源与身份主表不在同一扫描；请先形成多源数据集或声明可执行查表转换"
                    )
        # 用户在治理待办里忽略过的关系（`relationship:<key>`）不阻断、也不进入投影（2026-09-21 ③）
        _waived_relationship_keys = _waived_relationship_keys_from_plan(self.plan)
        self._relations_by_table = self._compile_relationships(
            [
                item
                for item in _as_list(ontology.get("relationships"))
                if isinstance(item, dict)
                and is_materializable_relationship(
                    item,
                    waived_relationship_keys=_waived_relationship_keys,
                    allow_legacy_published=(
                        self._legacy_published_execution
                        and not bool(item.get("relationship_definition"))
                    ),
                )
            ]
        )

    def _canonical_table_name(self, value: Any) -> str:
        table_name = str(value or "").strip()
        if not table_name:
            return ""
        return self._table_aliases.get(_canonical_source_token(table_name), table_name)

    def _source_candidates(self, table_name: str, reference: Mapping[str, Any] | None = None) -> list[str]:
        """Resolve source identity once at compile time; never route rows by bare table name."""
        ref = dict(reference or {})
        requested_scan = str(ref.get("scan_id") or "").strip()
        requested_ds = int(ref.get("datasource_id") or ref.get("primary_source_datasource_id") or 0)
        requested_schema = str(ref.get("schema_name") or "").strip()
        requested_ref = str(ref.get("table_ref") or "").strip()
        requested_table = str(table_name or ref.get("table_name") or ref.get("table") or "").strip()
        if requested_scan:
            possible = [requested_scan] if requested_scan in self._source_by_scan else []
        elif requested_table:
            token = _canonical_source_token(self._canonical_table_name(requested_table))
            if requested_ds:
                possible = self._source_ids_by_ds_name.get((requested_ds, requested_table)) or self._source_ids_by_ds_token.get((requested_ds, token), [])
            else:
                possible = self._source_ids_by_name.get(requested_table) or self._source_ids_by_token.get(token, [])
        else:
            possible = self._source_by_scan.keys()
        candidates: list[str] = []
        for scan_id in possible:
            scan = self._source_by_scan[scan_id]
            if requested_scan and scan_id != requested_scan:
                continue
            if requested_ds and int(scan["datasource_id"]) != requested_ds:
                continue
            if requested_schema and str(scan.get("schema_name") or "") != requested_schema:
                continue
            if requested_ref and str(scan.get("table_ref") or "") != requested_ref:
                continue
            if requested_scan and requested_table:
                matching = self._source_ids_by_name.get(requested_table) or self._source_ids_by_token.get(
                    _canonical_source_token(self._canonical_table_name(requested_table)), [])
                if scan_id not in matching:
                    continue
            candidates.append(scan_id)
        return candidates

    def _resolve_source_scan(self, table_name: str, reference: Mapping[str, Any] | None = None,
                             *, label: str, source_refs: Any = None) -> str | None:
        candidates = self._source_candidates(table_name, reference)
        refs = source_refs
        if isinstance(refs, Mapping):
            refs = refs.get("fields") or [refs]
        matching_refs = []
        has_relevant_refs = False
        table_candidates = set(candidates)
        for ref in refs if isinstance(refs, list) else []:
            if not isinstance(ref, Mapping):
                continue
            ref_table = str(ref.get("table_name") or ref.get("table") or "").strip()
            if (ref_table and _canonical_source_token(self._canonical_table_name(ref_table)) != _canonical_source_token(self._canonical_table_name(table_name))
                    and not table_candidates.intersection(self._source_candidates(ref_table))):
                continue
            has_relevant_refs = True
            matching_refs.extend(self._source_candidates(table_name, ref))
        if has_relevant_refs:
            candidates = [scan_id for scan_id in candidates if scan_id in matching_refs]
        if len(candidates) > 1:
            raise MappingIRContractError(f"{label} 的来源表 {table_name} 不唯一；请声明 datasource_id、schema_name/table_ref 或 scan_id")
        return candidates[0] if candidates else None

    def _source_key(self, scan_id: str) -> tuple[int, str]:
        return (self._scan_by_id[scan_id][0], scan_id)

    def _canonical_expression(self, value: Any) -> str:
        expression = str(value or "").strip()
        if not expression:
            return ""
        return re.sub(
            _TABLE_FIELD_REF_RE,
            lambda match: self._canonical_table_name(match.group(1)),
            expression,
        )

    def _canonical_identity_expression(
        self,
        identity: Mapping[str, Any],
        *,
        class_name: str,
        table_name: str,
    ) -> str:
        """Canonicalize legacy bare field identities into a stable object ID.

        Older ontology drafts can persist ``id_expression='position_name'`` while
        the executable identity mapping already points at
        ``<table>.<source-field>``.  Treating the bare target field as a literal
        makes every source row produce the same object ID, so all rows collide
        and the batch appears to have materialized no objects.  Rebuild the
        complete expression from the declared source key fields instead.
        """
        expression = self._canonical_expression(identity.get("id_expression"))
        if not expression or "{" in expression or "." in expression:
            return expression
        source_fields = [
            str(field or "").strip()
            for field in (identity.get("source_key_fields") or [])
            if str(field or "").strip()
        ]
        if not source_fields or not table_name:
            return expression
        class_literal = str(class_name or "").rsplit("/", 1)[-1]
        tokens = [f"{table_name}.{field}" for field in source_fields]
        if len(tokens) == 1:
            value_expression = f"{{{tokens[0]}}}"
        else:
            value_expression = f"{{hash_v1({','.join(tokens)})}}"
        return f"{{namespace}}_{class_literal}:{value_expression}"

    @property
    def has_llm_structuring(self) -> bool:
        return bool(self._llm_groups_by_source)

    def has_llm_for_scan(self, scan_id: str) -> bool:
        source_key = self._source_key(str(scan_id)) if str(scan_id) in self._scan_by_id else None
        return bool(source_key and self._llm_groups_by_source.get(source_key))

    def independent_scans_first(self, scans, object_dependencies, frozen_dependencies):
        """Run independent deterministic components before ones that can wait on a model."""
        model_scans = {scan["scan_id"] for scan in scans if self.has_llm_for_scan(scan["scan_id"])}
        if not model_scans or len(model_scans) == len(scans):
            return scans
        dependencies = list(object_dependencies.values()) + list(frozen_dependencies.values())
        relation_dependencies = defaultdict(set)
        for driver, relations in self._relations_by_table.items():
            for relation in relations:
                group = relation_dependencies[relation.relationship_key]
                group.add(driver)
                group.update(source["scan_id"] for source in relation.table_sources.values() if source.get("scan_id"))
                group.update(object_dependencies.get(relation.from_class, ()))
                group.update(object_dependencies.get(relation.to_class, ()))
        dependencies.extend(relation_dependencies.values())
        # Any shared identity, join, endpoint or lookup keeps its original scan order.
        peers = defaultdict(set)
        for group in dependencies:
            if group:
                anchor = next(iter(group))
                peers[anchor].update(group)
                for scan_id in group:
                    peers[scan_id].add(anchor)
        pending = list(model_scans)
        while pending:
            related = peers[pending.pop()] - model_scans
            model_scans.update(related)
            pending.extend(related)
        return sorted(scans, key=lambda scan: scan["scan_id"] in model_scans)

    def materializing_class_names(self) -> list[str]:
        """本次实际物化的对象集合（部分对象同步时只有所选对象）。"""
        names = {
            compiled_class.class_name
            for table_classes in self._classes_by_table.values()
            for compiled_class in table_classes
        }
        return sorted(names)

    @staticmethod
    def _absence_fields(identity):
        fields = identity.get("absence_if_all_blank", [])
        if not isinstance(fields, list) or any(not isinstance(f, str) or not f.strip() for f in fields):
            raise MappingIRContractError("absence_if_all_blank 需要当前来源的业务存在性字段名数组")
        return tuple(dict.fromkeys(fields))

    def presence_fields(self, scan_id):
        return {field for item in self._classes_by_table.get(scan_id, ()) for field in item.absence_fields}

    def local_identity_projection(self, scan_id, names):
        """Project only identities determined entirely by the frozen driver row."""
        classes = self._classes_by_table.get(scan_id, ())
        eligible = [c for c in classes if c.class_name in names and not c.composition_join
                    and not c.identity_value_bindings and not c.source_constants
                    and c.identity_expression.startswith(ALGORITHM + "(")
                    and sum(other.class_name == c.class_name for other in classes) == 1]
        if not eligible:
            return None

        def project(row):
            for c in eligible:
                identity = render_platform_id(c.identity_expression, {c.source_table or self._scan_by_id[scan_id][1]: row})
                if identity:
                    yield c.class_name, identity
        fields = {}
        for entity in eligible:
            parsed = parse_platform_identity_expression(entity.identity_expression)
            if parsed:
                fields[entity.class_name] = [field for _, field in parsed[1]]
        # One source aggregate serves all identities containing this component.
        choices = [field for columns in fields.values() for field in columns]
        expressions = {c.class_name: c.identity_expression for c in eligible}
        project.relationship_keys = {r.relationship_key for r in self._relations_by_table.get(scan_id, ())
                                     if r.edge_generation_strategy == "same_table_split" and not r.identity_value_bindings
                                     and expressions.get(r.from_class) == r.from_id_expression
                                     and expressions.get(r.to_class) == r.to_id_expression}
        project.names = tuple(c.class_name for c in eligible)
        project.anchor = max(dict.fromkeys(choices), key=choices.count) if choices else None
        project.anchored_classes = {name for name, columns in fields.items() if project.anchor in columns}
        return project

    def object_names_for_scan(self, scan_id: str) -> list[str]:
        return sorted({item.class_name for item in self._classes_by_table.get(scan_id, ())})

    def materializing_relationship_keys(self, scan_ids: set[str]) -> list[str]:
        return sorted({relation.relationship_key for scan_id in scan_ids
                       for relation in self._relations_by_table.get(scan_id, ())})

    def object_scan_dependencies(self) -> dict[str, set[str]]:
        class_scans: dict[str, set[str]] = defaultdict(set)
        for scan_id, classes in self._classes_by_table.items():
            for item in classes:
                class_scans[item.class_name].add(scan_id)
        # A narrowed plan can omit an independent identity branch or a logical
        # join input, so the compiled class scan list alone is insufficient.
        for entity in _as_list(_as_dict(self.plan.get('ontology')).get('classes')):
            entity = _as_dict(entity)
            name = str(entity.get('class_name') or entity.get('entity_key') or '').strip()
            identity = _class_identity_rule(entity)
            composition = _as_dict(identity.get('composition'))
            primary = self._class_sources.get(name)
            if primary and name in class_scans:
                primary_scan = primary[1].get('scan_id')
                class_scans[name].add(str(primary_scan) if primary_scan else '')
            dependencies = [ref for ref in _as_list(identity.get('source_key_mappings'))
                            if isinstance(ref, Mapping) and ref.get('materialize_rows') is True]
            if composition.get('kind') == 'join':
                dependencies.extend(_as_list(composition.get('sources')))
            for dependency in dependencies:
                reference = _as_dict(dependency)
                table_name = str(reference.get('table_name') or '').strip()
                scan_id = self._resolve_source_scan(table_name, reference, label=f'对象 {name} 的关系基线') if table_name else None
                class_scans[name].add(scan_id or '')
        return class_scans

    def complete_relationship_keys(self, complete_scan_ids: set[str]) -> set[str]:
        class_scans = self.object_scan_dependencies()
        complete = set()
        incomplete = set()
        for driver_scan, relations in self._relations_by_table.items():
            for relation in relations:
                source_ids = {str(source.get('scan_id') or '') for source in relation.table_sources.values()}
                left = class_scans.get(relation.from_class)
                right = class_scans.get(relation.to_class)
                if left and right and ({driver_scan} | source_ids | left | right) <= complete_scan_ids:
                    complete.add(relation.relationship_key)
                else:
                    incomplete.add(relation.relationship_key)
        return complete - incomplete

    def _projection_lookup_scans(self, joins):
        scans = {}
        for join in joins:
            for side in ('left', 'right'):
                projection = join.get(side + '_projection') or {}
                for step in projection.get('execution_plan') or []:
                    if step.get('type') not in {'lookup_map', 'lookup', 'dictionary_lookup'}:
                        continue
                    params = _as_dict(step.get('params'))
                    if not params.get('table'):
                        params = {**params, **_as_dict(params.get('lookup') or params.get('lookup_map'))}
                    table = str(params.get('table') or '').strip()
                    if not table:
                        continue
                    scan_id = self._resolve_source_scan(table, params, label='关系比较字典')
                    if scan_id is None:
                        raise MappingIRContractError(f'关系比较字典 {table} 缺少冻结来源扫描')
                    scans[scan_id] = self._source_by_scan[scan_id]
        return list(scans.values())

    def relation_context_specs_for_scan(self, scan_id: str) -> tuple[dict[str, Any], ...]:
        """Return relations that need a batched data-plane bridge lookup.

        Row-local joins remain in the executor. A relation whose join graph has
        an edge between two non-driver tables needs the source data plane to
        resolve the graph before endpoint expressions are rendered.
        """
        source_key = self._scan_by_id.get(str(scan_id))
        if not source_key:
            return ()
        datasource_id, table_name = source_key
        specs: list[dict[str, Any]] = []
        seen_composition_keys: set[str] = set()
        for class_def in self._classes_by_table.get(str(scan_id), []):
            composition = dict(class_def.composition_join or {})
            composition_key = str(composition.get("view_key") or "").strip()
            if not composition_key or composition_key in seen_composition_keys:
                continue
            seen_composition_keys.add(composition_key)
            branches = [dict(item) for item in composition.get("sources") or [] if isinstance(item, dict)]
            if not branches:
                raise MappingIRContractError(f"逻辑关联连接 {composition_key} 缺少来源分支")
            branch_by_source = {
                f"{int(item.get('datasource_id') or 0)}::{str(item.get('table_name') or '').strip()}": str(item.get("branch_alias") or "")
                for item in branches
            }
            table_sources = {}
            for branch in branches:
                branch_datasource = int(branch.get("datasource_id") or 0)
                branch_table = str(branch.get("table_name") or "").strip()
                branch_scan = self._resolve_source_scan(
                    branch_table, {"datasource_id": branch_datasource}, label=f"逻辑关联连接 {composition_key}",
                )
                table_sources[str(branch.get("branch_alias") or "")] = (
                    {"storage": "postgresql_view_v2", **self._source_by_scan[branch_scan]} if branch_scan else {
                        "datasource_id": branch_datasource,
                        "table_name": branch_table,
                        "storage": "postgresql_view_v2",
                    }
                )
            joins = []
            for item in composition.get("joins") or []:
                if not isinstance(item, dict):
                    continue
                left_alias = branch_by_source.get(str(item.get("leftTable") or "").strip())
                right_alias = branch_by_source.get(str(item.get("rightTable") or "").strip())
                if not left_alias or not right_alias:
                    raise MappingIRContractError(f"逻辑关联连接 {composition_key} 的 JOIN 表别名无法解析")
                joins.append({
                    "left_table": left_alias,
                    "left_field": str(item.get("leftField") or "").strip(),
                    "right_table": right_alias,
                    "right_field": str(item.get("rightField") or "").strip(),
                    "operator": "field_eq",
                    **{key: item[key] for key in ("left_projection", "right_projection") if key in item},
                })
            driver_alias = str(composition.get("driver_alias") or "c0")
            specs.append({
                "relationship_key": composition_key,
                "requires_object_context": True,
                "inner_roles": sorted(_composition_inner_roles(composition)),
                "cardinality": "unknown",
                "driver_side": "from",
                "driver_table": driver_alias,
                "driver_datasource_id": int(datasource_id),
                "joins": joins,
                **({'lookup_sources': lookup_scans} if (lookup_scans := self._projection_lookup_scans(joins)) else {}),
                "table_datasources": {alias: int(source.get("datasource_id") or 0) for alias, source in table_sources.items()},
                "table_sources": table_sources,
            })
        for relation in self._relations_by_table.get(str(scan_id), []):
            needs_context = _relation_requires_external_context(relation, relation.driver_table)
            if not needs_context:
                continue
            for join in relation.joins:
                for binding in (join.left_binding, join.right_binding):
                    if isinstance(binding, Mapping) and path_tokens(binding.get("key_path") or binding.get("path")).count("*") > 1:
                        raise MappingIRContractError(
                            f"relation_context_value_binding_unsupported: 关系 {relation.relationship_key} 的辅助来源最多支持一层数组通配；请先归一嵌套数组"
                        )
            if any(str(source.get("storage") or "").lower() == "external_source" for source in relation.table_sources.values()):
                for join in relation.joins:
                    for binding in (join.left_binding, join.right_binding):
                        if isinstance(binding, Mapping) and "*" in str(binding.get("key_path") or binding.get("path") or ""):
                            raise MappingIRContractError(
                                f"relation_context_multivalue_binding_unsupported: 关系 {relation.relationship_key} 的在线辅助来源不支持通配多值键；当前行多值关系不受此限制"
                            )
            projected_fields: dict[str, list[str]] = {}
            if relation.projected:
                for role, source in relation.table_sources.items():
                    storage = str(source.get("storage") or "").lower()
                    if storage not in PROJECTED_JOIN_STORAGES:
                        raise MappingIRContractError(
                            f"join_projection_source_unsupported: 关系 {relation.relationship_key} 的角色 {role} 不支持来源存储 {storage or '<empty>'}"
                        )
                required_fields: dict[str, set[str]] = defaultdict(set)
                for join in relation.joins:
                    for role, field, projection in ((join.left_table, join.left_field, join.left_projection),
                                                    (join.right_table, join.right_field, join.right_projection)):
                        if role and field:
                            required_fields[role].add(field)
                            if projection:
                                required_fields[role].update(projection["source_fields"])
                for expression in (relation.from_id_expression, relation.to_id_expression):
                    for ref in re.findall(r"[^\s{}:,().]+\.[^\s{}:,().]+", expression):
                        role, field = ref.split(".", 1)
                        if role in relation.table_sources:
                            required_fields[role].add(field)
                projected_fields = {role: sorted(fields) for role, fields in required_fields.items()}
            specs.append({
                "relationship_key": relation.relationship_key,
                "cardinality": relation.cardinality,
                "driver_side": relation.driver_side,
                "driver_table": relation.driver_table,
                "driver_datasource_id": int(datasource_id),
                "joins": (joins := [_join_payload(join) for join in relation.joins]),
                **({'lookup_sources': lookup_scans} if (lookup_scans := self._projection_lookup_scans(joins)) else {}),
                "table_datasources": {table: int(source["datasource_id"]) for table, source in relation.table_sources.items()},
                "table_sources": {table: dict(source) for table, source in relation.table_sources.items()},
                **({"required_fields": projected_fields} if relation.projected else {}),
            })
        return tuple(specs)

    def inference_group_count_for_scan(self, scan_id: str) -> int:
        """Number of independent calls for a cold non-empty row, before retries."""
        return len(self._llm_groups_by_source.get(self._source_key(scan_id), ()))

    def planned_llm_rows(
        self,
        sources: list[Any],
        *,
        scan_row_limits: dict[str, int] | None = None,
        skipped_scan_ids: set[str] | None = None,
    ) -> int | None:
        total = 0
        limits = scan_row_limits if isinstance(scan_row_limits, dict) else {}
        skipped = skipped_scan_ids if skipped_scan_ids is not None else set()
        for raw_source in sources:
            source = _as_dict(raw_source)
            key = (int(source.get("datasource_id") or 0), str(source.get("scan_id") or ""))
            if key not in self._llm_groups_by_source:
                continue
            if str(source.get("scan_id") or "") in skipped:
                continue
            row_count = max(0, int(source.get("row_count") or 0))
            if not row_count or source.get("row_scope") or source.get("row_filter_sql"):
                return None
            row_limit = limits.get(str(source.get("scan_id") or ""), 0)
            total += min(row_count, row_limit) if row_limit else row_count
        return total

    def configure_llm_execution(self, *, total_rows: int | None, chunk_size: int, scan_ids: set[str]) -> None:
        self._llm_total_rows_known = total_rows is not None
        self._llm_total_rows = max(0, int(total_rows or 0))
        self._llm_open_scans = {key for key in scan_ids if self.has_llm_for_scan(key)}
        self._llm_chunk_size = max(1, int(chunk_size))
        configure = getattr(self.llm_runner, "configure", None)
        if callable(configure):
            self._llm_max_concurrency = max(1, int(configure(total_rows=total_rows)))
        else:
            self._llm_max_concurrency = max(
                1,
                int(getattr(self.llm_runner, "current_concurrency", 1) or 1),
            )

    def record_llm_chunk(self) -> None:
        if self.has_llm_structuring:
            self._llm_chunk_count += 1

    def restore_llm_rows(self, scan_id: str, processed_rows: int, failed_rows: int) -> None:
        if scan_id in self._llm_open_scans:
            self._llm_restored_rows += max(0, processed_rows)
            self._llm_success_rows += max(0, processed_rows - failed_rows)
            self._llm_failed_rows += failed_rows

    def record_llm_dataset_checkpoint(
        self,
        *,
        scan_id: str,
        datasource_id: int,
        table_name: str,
        processed_rows: int,
    ) -> None:
        if not self.has_llm_for_scan(scan_id):
            return
        self._llm_open_scans.discard(scan_id)
        self._llm_dataset_checkpoints.append({
            "scan_id": str(scan_id),
            "datasource_id": int(datasource_id),
            "table_name": str(table_name),
            "processed_rows": max(0, int(processed_rows)),
            "status": "completed",
        })

    def _record_llm_call_stats(self, value: Any) -> None:
        stats = _as_dict(value)
        counters = {
            "attempts": "llm_call_count",
            "retries": "retry_count",
            "transient_failures": "transient_failure_count",
            "cache_hits": "cache_hits",
            "cache_misses": "cache_misses",
            "cache_errors": "cache_errors",
            "cache_invalidations": "cache_invalidations",
            "generated_rows": "generated_rows",
            "saved_llm_calls": "saved_llm_calls",
            "prompt_tokens": "prompt_tokens",
            "completion_tokens": "completion_tokens",
            "total_tokens": "total_tokens",
        }
        for source_key, target_key in counters.items():
            self._llm_stats[target_key] += max(0, int(stats.get(source_key) or 0))
        audit = _as_dict(stats.get("model_audit"))
        if audit:
            normalized = {
                "provider": str(audit.get("provider") or "unknown"),
                "model": str(audit.get("model") or "unknown"),
            }
            if audit.get("model_version") not in (None, ""):
                normalized["model_version"] = str(audit["model_version"])
            if audit.get("config_id") not in (None, ""):
                normalized["config_id"] = audit["config_id"]
            key = (
                normalized["provider"],
                normalized["model"],
                str(normalized.get("model_version") or ""),
                str(normalized.get("config_id") or ""),
            )
            entry = self._llm_model_audit.setdefault(key, {**normalized, "call_count": 0})
            entry["call_count"] += max(1, int(stats.get("attempts") or 1))

    def llm_summary(self) -> dict[str, Any] | None:
        if not self.has_llm_structuring:
            return None
        processed = self._llm_processed_rows + self._llm_restored_rows
        total_rows = max(self._llm_total_rows, processed) if self._llm_open_scans else processed
        if self._llm_open_scans:
            status = "running"
        elif not processed:
            status = "skipped"
        elif self._llm_failed_rows >= processed:
            status = "failed"
        elif self._llm_failed_rows > 0:
            status = "completed_with_row_failures"
        else:
            status = "completed"
        groups = [
            group
            for values in self._llm_groups_by_source.values()
            for group in values
        ]
        cache_attempts = (
            self._llm_stats["cache_hits"] + self._llm_stats["cache_misses"]
        )
        return {
            "status": status,
            "execution_status": status,
            "rule_count": sum(len(group.bindings) for group in groups),
            "step_count": len(groups),
            "field_count": sum(len(group.target_fields) for group in groups),
            "inference_group_count": len(groups),
            "total_rows": total_rows,
            "total_rows_known": self._llm_total_rows_known or not self._llm_open_scans,
            "processed_rows": processed,
            "restored_rows": self._llm_restored_rows,
            "success_rows": self._llm_success_rows,
            "failed_rows": self._llm_failed_rows,
            "force_cache_refresh": self.force_llm_structuring_refresh,
            "max_concurrency": self._llm_max_concurrency,
            "chunk_size": self._llm_chunk_size,
            "chunk_count": self._llm_chunk_count,
            "cache_hit_rate": (
                round(self._llm_stats["cache_hits"] / cache_attempts, 4)
                if cache_attempts
                else 0.0
            ),
            "model_audit": list(self._llm_model_audit.values()),
            "dataset_checkpoints": list(self._llm_dataset_checkpoints),
            **dict(self._llm_stats),
        }

    def _resolve_table_lookup_steps(
        self,
        steps: tuple[dict[str, Any], ...],
        *,
        rule_id: str,
    ) -> tuple[dict[str, Any], ...]:
        """把冻结表引用解析为本次运行的只读索引，按实际输入键获取属性值。"""
        resolved: list[dict[str, Any]] = []
        for step in steps:
            step = dict(step)
            if str(step.get("type") or "").strip().lower() == "lookup_map":
                params = dict(step.get("params") or {})
                has_table_lookup = all(
                    str(params.get(key) or "").strip()
                    for key in ("table", "return_field")
                ) and bool(params.get("match_field") or params.get("match_fields"))
                if has_table_lookup:
                    if self._lookup_resolver is None:
                        raise MappingIRContractError(
                            f"映射规则 {rule_id} 使用 lookup_map 表级查找，"
                            "但当前执行上下文未注入字典查表解析器"
                        )
                    datasource_id = int(params.get("datasource_id") or 0)
                    table = str(params.get("table") or "").strip()
                    fields = params.get("match_fields") or [params["match_field"]]
                    match_field = tuple(fields) if len(fields) > 1 else str(fields[0]).strip()
                    return_field = str(params.get("return_field") or "").strip()
                    locator = {key: str(params[key]).strip() for key in ("schema_name", "table_ref") if params.get(key)}
                    if params.get("cardinality") == "many":
                        locator["cardinality"] = "many"
                    lookup = self._lookup_resolver(datasource_id, table, match_field, return_field, **locator)
                    if not isinstance(lookup, Mapping):
                        raise MappingIRContractError(f"映射规则 {rule_id} 的字典查表解析器未返回字典")
                    # 空集合也要写入，确保字典删掉最后一项后能清空此前发布的属性。
                    step["_resolved_table_lookup"] = lookup
            resolved.append(step)
        return tuple(resolved)

    def _compile_rules(
        self,
        rules: list[Any],
    ) -> dict[tuple[int, str], dict[str, list[_CompiledRule]]]:
        compiled: dict[tuple[int, str], dict[str, list[_CompiledRule]]] = {}
        for item in rules:
            item = _as_dict(item)
            rule_id = str(item.get("mapping_definition_id") or item.get("id") or "").strip()
            if rule_id in self._skipped_mapping_ids:
                continue
            ir = _as_dict(item.get("mapping_ir"))
            target = _as_dict(ir.get("target_ref"))
            entity_key = str(target.get("entity_key") or "").strip()
            # 部分对象同步：未选对象的映射规则不参与编译，也不触发其状态校验。
            if self._enabled_classes is not None and entity_key not in self._enabled_classes:
                continue
            if entity_key.casefold() in self._skipped_class_names:
                continue
            target_field = str(target.get("field_name") or "").strip()
            # 用户选择跳过的问题属性：规则不参与编译，也不触发其状态校验。
            if (
                entity_key.casefold(),
                target_field.casefold(),
            ) in self._skipped_rule_targets:
                continue
            if str(item.get("status") or "").strip().lower() not in {"ready", "published"}:
                raise MappingIRContractError(f"映射规则 {rule_id or '<unknown>'} 状态不可执行")
            source_refs = [_as_dict(ref) for ref in _as_list(ir.get("source_refs"))]
            if not source_refs:
                raise MappingIRContractError(f"映射规则 {rule_id} 必须声明行级 source_ref")
            try:
                steps = tuple({**_as_dict(step), "params": normalize_operator_params(_as_dict(step).get("type"), _as_dict(step).get("params"))}
                              for step in _as_list(ir.get("execution_plan")))
            except ValueError as error:
                raise MappingIRContractError(f"映射规则 {rule_id} 参数不支持：{error}") from error
            try:
                standalone_composite_lookup = validate_keyed_lookup_plan(steps, source_refs, target.get("canonical_type"),
                    has_conditions=bool(ir.get("conditions")))
            except ValueError as error:
                raise MappingIRContractError(f"映射规则 {rule_id}：{error}") from error
            if not standalone_composite_lookup:
                self._validate_row_compound_plan(ir, steps, rule_id, source_refs)
            source = source_refs[0]
            composition = _as_dict(ir.get("composition"))
            join_composition = composition if composition.get("kind") == "join" else {}
            actual_source = _as_dict(join_composition.get("source")) if join_composition else {}
            driver_source = source
            datasource_id = int((actual_source.get("datasource_id") or source.get("datasource_id") or 0))
            table_name = str(actual_source.get("table_name") or source.get("table_name") or "").strip()
            source_field = str(actual_source.get("field_name") or source.get("field_name") or "").strip()
            scan_datasource_id = int(driver_source.get("datasource_id") or 0)
            scan_table_name = str(driver_source.get("table_name") or "").strip()
            target_field = str(target.get("field_name") or "").strip()
            target_type = str(target.get("canonical_type") or "").strip().lower()
            if not all((datasource_id, table_name, source_field, scan_datasource_id, scan_table_name, entity_key, target_field)):
                raise MappingIRContractError(f"映射规则 {rule_id} 来源或目标引用不完整")
            scan_id = self._resolve_source_scan(scan_table_name, driver_source, label=f"映射规则 {rule_id}")
            if scan_id is None:
                # A narrowed incremental plan may retain rules for unscanned tables.
                # They cannot consume another source's same-named rows.
                continue
            self._validate_llm_compound_plan(ir, steps, rule_id, source, target)
            steps = self._resolve_table_lookup_steps(steps, rule_id=rule_id)
            for step in steps:
                step_type = str(step.get("type") or "").strip().lower()
                if step_type not in _SUPPORTED_STEP_TYPES:
                    raise MappingIRContractError(
                        f"可执行映射规则包含不支持的操作码：{step_type or '<empty>'}"
                    )
                params = _as_dict(step.get("params"))
                if step_type == "identity" and ("identity_attribute_contract" in params or params.get("generation_rule_ref") == "identity_rule"):
                    try:
                        validate_identity_step_params(params)
                    except ValueError as error:
                        raise MappingIRContractError(str(error)) from error
                    if (entity_key, target_field) not in self._generated_identity_targets:
                        raise MappingIRContractError("generated_identity_attribute_target_mismatch: 系统身份步骤只能写入显式系统派生属性")
            policy = _as_dict(ir.get("error_policy"))
            error_action = str(policy.get("on_failure") or "fail").strip().lower()
            if error_action not in {"fail", "quarantine"}:
                raise MappingIRContractError(
                    f"映射规则 {rule_id} 使用了不支持的错误策略 {error_action or '<empty>'}；"
                    "转换失败必须记录并在目标写入前阻断整次发布"
                )
            compiled.setdefault((scan_datasource_id, scan_id), {}).setdefault(entity_key, []).append(
                _CompiledRule(
                    mapping_definition_id=rule_id,
                    entity_key=entity_key,
                    source_field=source_field,
                    target_field=target_field,
                    target_type=target_type,
                    execution_plan=steps,
                    error_action=error_action,
                    generated_identity=(entity_key, target_field) in self._generated_identity_targets and not self._legacy_published_execution,
                    source_table=table_name,
                    composition_branch=str(join_composition.get("branch_alias") or ""),
                )
            )
        return compiled

    @staticmethod
    def _validate_row_compound_plan(ir, steps, rule_id, source_refs) -> None:
        mapping_type = str(ir.get("mapping_type") or "").strip().lower()
        compound = mapping_type == "compound"
        standalone = (len(steps) == 1 and mapping_type in {"concat", "coalesce", "llm_structuring"}
                      and steps[0].get("type") == mapping_type)
        row_positions = []
        for index, step in enumerate(steps):
            kind = str(step.get("type") or "").strip().lower()
            composite_lookup = kind == "lookup_map" and len(step["params"].get("match_fields") or []) > 1
            if composite_lookup or kind == "date_diff" or (compound and kind in {"concat", "coalesce"}):
                row_positions.append(index)
        if len(source_refs) == 1 and not row_positions:
            return
        prefix = f"映射规则 {rule_id} 的多字段组合"
        if not standalone and (not compound or row_positions != [0] or not 2 <= len(steps) <= 8 or ir.get("conditions")):
            raise MappingIRContractError(f"{prefix}必须以唯一的同一行多字段首步开始，并包含 2 至 8 个顺序步骤")
        if any(step.get("enabled", True) is False for step in steps):
            raise MappingIRContractError(f"{prefix}不支持禁用步骤")
        location_keys = ("datasource_id", "table_name", "scan_id", "source_scan_id", "schema_name", "table_ref")
        first_location = tuple(source_refs[0].get(key) for key in location_keys)
        if any(tuple(ref.get(key) for key in location_keys) != first_location for ref in source_refs):
            raise MappingIRContractError(f"{prefix}的来源须属于同一数据源、同一表及同一扫描")
        names = [ref.get("field_name") for ref in source_refs]
        if (len(names) < 2 or any(not isinstance(name, str) or not name.strip() for name in names)
                or len(set(names)) != len(names)):
            raise MappingIRContractError(f"{prefix}必须绑定至少两个不同的字段")
        fields = [{"table_name": first_location[1], "field_name": name} for name in names]
        if standalone and mapping_type == "llm_structuring":
            inputs = steps[0].get("input_refs") or []
            if (len(inputs) != len(fields) or any(not isinstance(ref, dict)
                    or ref.get("table") != first_location[1] or not isinstance(ref.get("field"), str)
                    or ref.get("datasource_id", first_location[0]) != first_location[0]
                    for ref in inputs) or {ref["field"] for ref in inputs} != set(names)):
                raise MappingIRContractError(f"{prefix}抽取输入须与同一行绑定的来源字段一致")
            return
        bound = steps[0]["params"].get("fields")
        if bound != fields and not (standalone and bound == names):
            raise MappingIRContractError(f"{prefix}首步字段须与来源及其顺序一致")

    @staticmethod
    def _validate_llm_compound_plan(ir, steps, rule_id, source, target) -> None:
        llm_positions = [i for i, step in enumerate(steps) if str(step.get("type") or "").strip().lower() == "llm_structuring"]
        mapping_type = str(ir.get("mapping_type") or "").strip().lower()
        if not llm_positions or (len(steps) == 1 and mapping_type != "compound"):
            return
        message = f"映射规则 {rule_id} 的 LLM 组合转换"
        if mapping_type != "compound" or llm_positions != [0] or not 2 <= len(steps) <= 8 or ir.get("conditions"):
            raise MappingIRContractError(f"{message}必须包含 2 至 8 个无分支步骤，且仅第一步可以抽取文本")
        first = steps[0]
        refs = first.get("input_refs")
        ref = refs[0] if isinstance(refs, list) and len(refs) == 1 else None
        if not isinstance(ref, dict) or set(ref) - {"datasource_id", "table", "field"} or (
            str(ref.get("datasource_id") or source.get("datasource_id")) != str(source.get("datasource_id"))
            or ref.get("table") != source.get("table_name") or ref.get("field") != source.get("field_name")
        ):
            raise MappingIRContractError(f"{message}的抽取输入必须是规则绑定的唯一来源字段")
        contract = _as_dict(first.get("output_contract"))
        fields = contract.get("fields")
        if not isinstance(fields, list) or len(fields) != 1 or not isinstance(fields[0], dict) or (
            contract.get("target_class") != target.get("entity_key")
            or not target.get("attribute_key") or fields[0].get("attribute") != target.get("attribute_key")
            or not fields[0].get("type") or first.get("params") != {}
        ):
            raise MappingIRContractError(f"{message}必须使用绑定到目标属性的单字段抽取契约")
        if any(step.get("enabled", True) is False for step in steps):
            raise MappingIRContractError(f"{message}包含禁用步骤")
        for step in steps[1:]:
            kind = str(step.get("type") or "").strip().lower()
            if kind not in {"clean", "type_cast", "date_format", "json_extract", "regex_extract", "enum_map",
                            "lookup_map", "classify", "expression", "null_normalize", "split"}:
                raise MappingIRContractError(f"{message}包含不支持的后处理步骤：{kind}")
            params = step["params"]
            if kind == "split" and (not isinstance(params.get("separator"), str) or not params["separator"]
                                    or type(params.get("index")) is not int or params["index"] < 0):
                raise MappingIRContractError(f"{message}的拆分步骤需要分隔符和非负位置")
            if kind == "enum_map" and not any(isinstance(params.get(key), dict) and params[key]
                                               for key in ("mapping", "mappings", "enum_mappings")):
                raise MappingIRContractError(f"{message}的枚举步骤缺少映射表")
            if kind == "regex_extract" and not str(params.get("pattern") or params.get("regex") or "").strip():
                raise MappingIRContractError(f"{message}的正则提取缺少 pattern")
            if kind != "expression":
                continue
            formula = params.get("expression")
            if not isinstance(formula, str) or not formula.strip() or params.get("variables"):
                raise MappingIRContractError(f"{message}的后处理表达式只允许引用上一步 value")
            try:
                tree = ast.parse(formula, mode="eval")
            except SyntaxError as error:
                raise MappingIRContractError(f"{message}的后处理表达式语法错误") from error
            allowed = (ast.Expression, ast.Constant, ast.Name, ast.Load, ast.BinOp, ast.UnaryOp,
                       ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow, ast.USub, ast.UAdd)
            if any(not isinstance(node, allowed) or (isinstance(node, ast.Name) and node.id != "value")
                   for node in ast.walk(tree)):
                raise MappingIRContractError(f"{message}的后处理表达式只允许引用 value 并执行算术")

    def _compile_llm_groups(self) -> dict[tuple[int, str], tuple[_CompiledLLMGroup, ...]]:
        grouped: dict[
            tuple[int, str, str, str],
            list[_CompiledLLMBinding],
        ] = defaultdict(list)
        for source_key, rules_by_entity in self._rules_by_source.items():
            datasource_id, table_name = source_key
            for entity_key, rules in rules_by_entity.items():
                for rule in rules:
                    llm_steps = [
                        step
                        for step in rule.execution_plan
                        if str(step.get("type") or "").strip().lower() == "llm_structuring"
                    ]
                    if not llm_steps:
                        continue
                    step = dict(llm_steps[0])
                    contract = step.get("output_contract")
                    if not isinstance(contract, dict) or not isinstance(contract.get("fields"), list):
                        raise MappingIRContractError(
                            f"映射规则 {rule.mapping_definition_id} 缺少规范 output_contract.fields"
                        )
                    fields = [field for field in contract["fields"] if isinstance(field, dict)]
                    if len(fields) != 1 or not str(fields[0].get("attribute") or "").strip():
                        raise MappingIRContractError(
                            f"映射规则 {rule.mapping_definition_id} 必须将一个输出属性绑定到一个目标字段"
                        )
                    input_refs = tuple(
                        {
                            key: value
                            for key, value in {
                                "datasource_id": ref.get("datasource_id"),
                                "table": str(ref.get("table") or "").strip(),
                                "field": str(ref.get("field") or "").strip(),
                            }.items()
                            if value not in (None, "")
                        }
                        for ref in (step.get("input_refs") or [])
                        if isinstance(ref, dict)
                    )
                    if not input_refs or any(
                        not ref.get("table") or not ref.get("field") for ref in input_refs
                    ):
                        raise MappingIRContractError(
                            f"映射规则 {rule.mapping_definition_id} 缺少可执行 input_refs"
                        )
                    attr = str(fields[0]["attribute"]).strip()
                    key = (
                        datasource_id,
                        table_name,
                        json.dumps(input_refs, ensure_ascii=False, sort_keys=True, default=str),
                        _llm_share_policy_key(step),
                    )
                    grouped[key].append(
                        _CompiledLLMBinding(rule=rule, step=step, attribute=attr)
                    )

        result: dict[tuple[int, str], list[_CompiledLLMGroup]] = defaultdict(list)
        for (datasource_id, table_name, _input_key, _policy_key), bindings in grouped.items():
            seen_targets: set[tuple[str, str]] = set()
            for binding in bindings:
                target = (binding.rule.entity_key.casefold(), binding.attribute)
                if target in seen_targets:
                    raise MappingIRContractError(
                        f"LLM 结构化属性 {binding.attribute} 在同一对象中重复绑定"
                    )
                seen_targets.add(target)

            batches: list[list[_CompiledLLMBinding]] = []
            current: list[_CompiledLLMBinding] = []
            current_tokens = _LLM_OUTPUT_TOKEN_OVERHEAD
            for binding in bindings:
                field = dict(binding.step["output_contract"]["fields"][0])
                field_tokens = _llm_field_output_token_estimate(field)
                if current and current_tokens + field_tokens > _LLM_GROUP_MAX_OUTPUT_TOKENS:
                    batches.append(current)
                    current = []
                    current_tokens = _LLM_OUTPUT_TOKEN_OVERHEAD
                current.append(binding)
                current_tokens += field_tokens
            if current:
                batches.append(current)

            for batch_index, batch in enumerate(batches, start=1):
                used_attributes: set[str] = set()
                compiled_bindings: list[_CompiledLLMBinding] = []
                fields: list[dict[str, Any]] = []
                target_fields: dict[str, str] = {}
                target_entities: dict[str, str] = {}
                instructions: list[str] = []
                configured_tokens = 0
                configured_concurrency: list[int] = []
                target_classes: list[str] = []
                for binding in batch:
                    output_attribute = _llm_output_alias(
                        binding.rule.entity_key,
                        binding.attribute,
                        used_attributes,
                    )
                    compiled_binding = _CompiledLLMBinding(
                        rule=binding.rule,
                        step=binding.step,
                        attribute=binding.attribute,
                        output_attribute=output_attribute,
                    )
                    compiled_bindings.append(compiled_binding)
                    field = dict(binding.step["output_contract"]["fields"][0])
                    field["attribute"] = output_attribute
                    fields.append(field)
                    target_fields[output_attribute] = binding.rule.target_field
                    target_entities[output_attribute] = binding.rule.entity_key
                    if binding.rule.entity_key not in target_classes:
                        target_classes.append(binding.rule.entity_key)

                    policy = _as_dict(binding.step.get("extraction_policy"))
                    instruction = str(policy.get("instruction") or "").strip()
                    if instruction and instruction not in instructions:
                        instructions.append(instruction)
                    field_instruction = str(
                        binding.step["output_contract"]["fields"][0].get(
                            "extraction_instruction"
                        )
                        or ""
                    ).strip()
                    if field_instruction and field_instruction not in instructions:
                        instructions.append(field_instruction)
                    try:
                        configured_tokens = max(
                            configured_tokens,
                            int(policy.get("max_output_tokens") or 0),
                        )
                    except (TypeError, ValueError):
                        pass
                    try:
                        concurrency = int(
                            _as_dict(binding.step.get("rate_limit_policy")).get(
                                "max_concurrency"
                            )
                            or 0
                        )
                    except (TypeError, ValueError):
                        concurrency = 0
                    if concurrency > 0:
                        configured_concurrency.append(concurrency)

                first = compiled_bindings[0]
                contract = {
                    "target_class": first.rule.entity_key,
                    "fields": fields,
                }
                if len(target_classes) > 1:
                    contract["target_classes"] = target_classes
                execution_step = dict(first.step)
                execution_step["node_key"] = (
                    "llm_structuring_group"
                    if len(batches) == 1
                    else f"llm_structuring_group_batch_{batch_index}"
                )
                execution_step["output_contract"] = contract
                execution_step["input_refs"] = [
                    dict(ref) for ref in first.step.get("input_refs") or []
                ]
                execution_step["target_field_map"] = dict(target_fields)
                execution_step["source_rule_ids"] = [
                    binding.rule.mapping_definition_id for binding in compiled_bindings
                ]
                estimated_tokens = _LLM_OUTPUT_TOKEN_OVERHEAD + sum(
                    _llm_field_output_token_estimate(field) for field in fields
                )
                extraction_policy = dict(_as_dict(first.step.get("extraction_policy")))
                if instructions:
                    extraction_policy["instruction"] = "\n".join(instructions)
                extraction_policy["max_output_tokens"] = min(
                    _LLM_GROUP_MAX_OUTPUT_TOKENS,
                    max(
                        _LLM_DEFAULT_OUTPUT_TOKENS,
                        configured_tokens,
                        estimated_tokens,
                    ),
                )
                execution_step["extraction_policy"] = extraction_policy
                if self._llm_cache_runtime_fingerprint:
                    execution_step["cache_runtime_fingerprint"] = self._llm_cache_runtime_fingerprint
                if configured_concurrency:
                    execution_step["rate_limit_policy"] = {
                        **_as_dict(first.step.get("rate_limit_policy")),
                        "max_concurrency": min(configured_concurrency),
                    }
                result[(datasource_id, table_name)].append(
                    _CompiledLLMGroup(
                        entity_key="+".join(target_classes),
                        input_refs=tuple(
                            dict(ref) for ref in first.step.get("input_refs") or []
                        ),
                        output_contract=contract,
                        target_fields=target_fields,
                        target_entities=target_entities,
                        bindings=tuple(compiled_bindings),
                        execution_step=execution_step,
                    )
                )
        return {key: tuple(value) for key, value in result.items()}

    def _compile_classes(self, classes: list[Any]) -> dict[str, list[_CompiledClass]]:
        compiled: dict[str, list[_CompiledClass]] = {}
        self._class_sources: dict[str, tuple[str, dict[str, Any]]] = {}
        release_scope = _as_dict(self.plan.get("release_scope"))
        narrowed = str(release_scope.get("scope_type") or "full").lower() in {
            "incremental", "full_incremental"
        } or bool(release_scope.get("source_tables"))
        for item in classes:
            item = _as_dict(item)
            class_name = str(item.get("class_name") or item.get("entity_key") or "").strip()
            if self._enabled_classes is not None and class_name not in self._enabled_classes:
                continue
            # 用户选择跳过的对象：整类不物化，也不触发其身份规则校验。
            if class_name.casefold() in self._skipped_class_names:
                continue
            identity = _class_identity_rule(item)
            class_composition = _as_dict(identity.get("composition"))
            composition_join = class_composition if class_composition.get("kind") == "join" else {}
            table_name = self._canonical_table_name(identity.get("primary_source_table"))
            expression = self._canonical_identity_expression(
                identity,
                class_name=class_name,
                table_name=table_name,
            )
            source_refs = item.get("source_refs")
            if not class_name:
                continue
            # 2026-10-24：纯语义对象（没有来源表/身份规则/来源引用）不物化，也不阻断整批。
            # 典型：口径(caliber)/规则(rule) 这类只有语义、没有可读来源的对象。
            if not table_name and not expression and not source_refs:
                self._skipped_class_names.add(class_name.casefold())
                continue
            if not table_name or not expression:
                raise MappingIRContractError(f"对象 {class_name or '<unknown>'} 缺少确定性身份规则")
            scan_id = self._resolve_source_scan(table_name, identity, label=f"对象 {class_name}", source_refs=source_refs)
            value_bindings = dict(_as_dict(identity.get("value_bindings")))
            if scan_id is None:
                if not narrowed:
                    raise MappingIRContractError(f"对象 {class_name} 的身份来源表 {table_name} 没有可定位扫描，不能跳过该对象后报告完成")
                refs = source_refs.get("fields", [source_refs]) if isinstance(source_refs, Mapping) else source_refs
                declared = [dict(ref) for ref in (refs or []) if isinstance(ref, Mapping)
                            and _canonical_source_token(self._canonical_table_name(ref.get("table_name") or ref.get("table"))) == _canonical_source_token(table_name)]
                if identity.get("datasource_id"):
                    declared = [{**(declared[0] if declared else {}), **identity, "table_name": table_name}]
                if len({int(ref.get("datasource_id") or 0) for ref in declared}) == 1 and declared and declared[0].get("datasource_id"):
                    self._class_sources[class_name] = (table_name, declared[0])
            else:
                self._class_sources[class_name] = (table_name, self._source_by_scan[scan_id])
                compiled.setdefault(scan_id, []).append(
                    _CompiledClass(class_name, expression, table_name, value_bindings,
                                   dict(_as_dict(identity.get("source_constants"))),
                                   dict(composition_join), self._absence_fields(identity))
                )
            for source in _as_list(identity.get("source_key_mappings")):
                source = _as_dict(source)
                if source.get("materialize_rows") is not True:
                    continue
                strategy = str(identity.get("strategy") or identity.get("rule_type") or "").strip().lower()
                local_table = self._canonical_table_name(source.get("table_name"))
                local_fields = [str(field or "").strip() for field in _as_list(source.get("source_key_fields"))]
                primary_fields = [str(field or "").strip() for field in _as_list(identity.get("source_key_fields"))]
                if strategy != "multi_table_merge" or not local_table or local_table == table_name or not source.get("datasource_id"):
                    raise MappingIRContractError(f"对象 {class_name} 的独立记录来源必须是标明数据源的非主表")
                if not local_fields or not all(local_fields) or len(local_fields) != len(primary_fields):
                    raise MappingIRContractError(f"对象 {class_name} 的独立记录来源键与主表身份键数量不一致")
                # Preserve the published RID expression and replace only its declared key components.
                replacements = dict(zip(primary_fields, local_fields))
                used: set[str] = set()
                def replace_key(match: re.Match[str]) -> str:
                    field = match.group(2)
                    if match.group(1) != table_name:
                        return match.group(0)
                    if field in replacements:
                        used.add(field)
                    return f"{local_table}.{replacements.get(field, field)}"
                local_expression = re.sub(r"([^\s{}:,().]+)\.([^\s{}:,().]+)", replace_key, expression)
                if used != set(primary_fields) or _out_of_row_context_identity_tokens(
                    local_expression, row_tables={local_table}
                ):
                    raise MappingIRContractError(f"对象 {class_name} 的独立记录来源不能复用该身份表达式")
                local_scan = self._resolve_source_scan(local_table, source, label=f"对象 {class_name} 的独立记录")
                if not local_scan:
                    if narrowed:
                        continue
                    raise MappingIRContractError(f"对象 {class_name} 的独立记录来源 {local_table} 未找到对应扫描")
                if any(item.class_name == class_name for item in compiled.get(local_scan, [])):
                    raise MappingIRContractError(f"对象 {class_name} 重复声明独立记录来源 {local_table}")
                if not self._rules_by_source.get(self._source_key(local_scan), {}).get(class_name):
                    raise MappingIRContractError(f"对象 {class_name} 的独立记录来源 {local_table} 没有字段映射")
                compiled.setdefault(local_scan, []).append(
                    _CompiledClass(class_name, local_expression, local_table, value_bindings,
                                   dict(_as_dict(source.get("source_constants"))), absence_fields=self._absence_fields(source))
                )
        return compiled

    def _compile_relationships(
        self,
        relationships: list[Any],
    ) -> dict[str, list[_CompiledRelationship]]:
        compiled: dict[str, list[_CompiledRelationship]] = {}
        for item in relationships:
            item = _as_dict(item)
            rule = _as_dict(item.get("relationship_rule"))
            relationship_key = str(item.get("relationship_key") or "").strip()
            from_class = str(item.get("from_class") or "").strip()
            to_class = str(item.get("to_class") or "").strip()
            # 用户选择跳过的问题关系：不物化，也不触发其驱动规则校验。
            if relationship_key in self._skipped_relationship_keys:
                continue
            # 端点对象被用户跳过时，引用它的关系一并跳过，避免物化出悬挂关系行。
            if (
                from_class.casefold() in self._skipped_class_names
                or to_class.casefold() in self._skipped_class_names
            ):
                continue
            # 部分对象同步：关系自动跟随用户所选对象
            # （任一端点在关系跟随范围内即保留；端点对象另由 enabled_classes 物化）。
            if self._relation_scope_classes is not None and not (
                from_class in self._relation_scope_classes
                or to_class in self._relation_scope_classes
            ):
                continue
            # 平台侧「关系读取规则」（relation_fetch_spec/v1）：同一套 hop 语义与算子词表
            # （field_eq/literal_eq/is_not_null）。存在时优先消费，保证样例数据/预览/校验与
            # 同步执行期用同一份描述；缺失时回退到既有 relationship_rule 推导（向后兼容）。
            #
            # 挂载点是**关系条目本身**（`relationships[i].relation_fetch_spec`，平台侧
            # `attach_relation_fetch_specs` 就写在这里），不是 `relationship_rule` 内部：
            # 2026-09-17 真机实证发现读错了位置，`spec_active` 恒为 False，第二条链路一直
            # 静默走旧 join_condition。接线由 tests/test_relation_fetch_spec_consumption.py
            # 的「诱饵 join_condition」用例端到端锁死。
            fetch_spec = _as_dict(item.get("relation_fetch_spec"))
            spec_active = str(fetch_spec.get("contract") or "").strip() == "relation_fetch_spec/v1"
            driver = _as_dict(rule.get("materialization_driver"))
            if spec_active:
                spec_endpoints = _as_dict(fetch_spec.get("endpoint_ids"))
                from_expression = self._canonical_expression(spec_endpoints.get("from"))
                to_expression = self._canonical_expression(spec_endpoints.get("to"))
                spec_driver = _as_dict(fetch_spec.get("driver"))
                driver_table = (
                    self._canonical_table_name(spec_driver.get("table"))
                    or self._canonical_table_name(driver.get("table"))
                )
            else:
                from_expression = self._canonical_expression(rule.get("from_id_expression"))
                to_expression = self._canonical_expression(rule.get("to_id_expression"))
                driver_table = self._canonical_table_name(driver.get("table"))
            edge_strategy = str(rule.get("edge_generation_strategy") or "direct_fk").strip().lower()
            if not all(
                (
                    relationship_key,
                    from_class,
                    to_class,
                    from_expression,
                    to_expression,
                    driver_table,
                )
            ):
                raise MappingIRContractError(
                    f"关系 {relationship_key or '<unknown>'} 缺少端点或物化驱动规则"
                )
            # same_table_split 与 spec/回退的选择收口在 `_joins_for_relationship`
            raw_joins = _joins_for_relationship(
                fetch_spec=fetch_spec if spec_active else None,
                join_condition=rule.get("join_condition"),
                edge_strategy=edge_strategy,
            )
            joins = tuple(
                _Join(
                    left_table=self._canonical_table_name(join.left_table),
                    left_field=join.left_field,
                    right_table=self._canonical_table_name(join.right_table),
                    right_field=join.right_field,
                    operator=join.operator,
                    literal=join.literal,
                    left_binding=(join.left_binding or _as_dict(rule.get("value_bindings")).get(f"{join.left_table}.{join.left_field}")),
                    right_binding=(join.right_binding or _as_dict(rule.get("value_bindings")).get(f"{join.right_table}.{join.right_field}")),
                    left_projection=join.left_projection,
                    right_projection=join.right_projection,
                )
                for join in raw_joins
            )
            driver_reference = {**driver, **(_as_dict(fetch_spec.get("driver")) if spec_active else {})}
            from_source = self._class_sources.get(from_class)
            to_source = self._class_sources.get(to_class)
            # 角色名保留在行上下文中，只在定位扫描时解析到物理来源。
            role_sources = _as_dict(fetch_spec.get("table_sources") or rule.get("table_sources"))
            driver_reference = {**_as_dict(role_sources.get(driver_table)), **driver_reference}
            if not any(driver_reference.get(key) for key in ("datasource_id", "scan_id", "schema_name", "table_ref")):
                side = str(driver.get("side") or "").lower()
                endpoint_candidates = ([from_source] if side == "from" else [to_source] if side == "to"
                                       else [from_source, to_source])
                endpoint_candidates = [entry[1] for entry in endpoint_candidates if entry and entry[0] == driver_table]
                identities = {(source.get("datasource_id"), source.get("scan_id"), source.get("schema_name"), source.get("table_ref"))
                              for source in endpoint_candidates}
                if len(identities) == 1:
                    driver_reference = {**endpoint_candidates[0], **driver_reference}
            physical_driver = str(driver_reference.get("table_name") or driver_reference.get("table") or driver_table)
            scan_id = self._resolve_source_scan(physical_driver, driver_reference, label=f"关系 {relationship_key} 驱动")
            if scan_id is None:
                if item.get("relationship_definition"):
                    raise MappingIRContractError(f"关系 {relationship_key} 的物化依赖未就绪：驱动来源没有可定位扫描")
                continue
            if ((_as_dict(_as_dict(item.get('relationship_definition')).get('match'))).get('kind') == 'same_row'
                    and any(not entry or str(entry[1].get('scan_id') or '') != scan_id
                            for entry in (from_source, to_source))):
                raise MappingIRContractError(f'关系 {relationship_key} 的同一行规则必须与两端对象共享身份来源扫描')
            if (not (rule.get("source_table_alias") and rule.get("target_table_alias")
                     and rule["source_table_alias"] != rule["target_table_alias"])
                    and from_source and to_source and from_source[0] == to_source[0]
                    and (from_source[1].get("datasource_id"), from_source[1].get("scan_id"), from_source[1].get("schema_name"), from_source[1].get("table_ref"))
                    != (to_source[1].get("datasource_id"), to_source[1].get("scan_id"), to_source[1].get("schema_name"), to_source[1].get("table_ref"))):
                raise MappingIRContractError(f"关系 {relationship_key} 的不同来源使用了同名表上下文；请为两端声明不同扫描别名")
            table_sources: dict[str, dict[str, Any]] = {driver_table: dict(self._source_by_scan[scan_id])}
            explicit_sources = _as_dict(fetch_spec.get("table_sources") or rule.get("table_sources"))
            explicit_datasources = _as_dict(fetch_spec.get("table_datasources") or rule.get("table_datasources"))
            tables = {table for join in joins for table in (join.left_table, join.right_table) if table}
            for table in tables - {driver_table}:
                reference = _as_dict(explicit_sources.get(table))
                if explicit_datasources.get(table):
                    reference.setdefault("datasource_id", explicit_datasources[table])
                endpoint_sources = [source for class_key in (from_class, to_class)
                                    if (entry := self._class_sources.get(class_key)) and entry[0] == table
                                    for source in [entry[1]]]
                unique_endpoint_ids = {str(source.get("scan_id") or "") for source in endpoint_sources}
                if not reference and len(unique_endpoint_ids) == 1 and endpoint_sources:
                    reference = dict(endpoint_sources[0])
                # An explicitly bound role is a context name, not a physical
                # scan name (e.g. ASSET_PARENT -> ASSET for a self join).
                physical_table = str(reference.get("table_name") or reference.get("table") or table)
                target_scan = self._resolve_source_scan(physical_table, reference, label=f"关系 {relationship_key} 连接")
                if target_scan is None:
                    if not reference.get("datasource_id"):
                        raise MappingIRContractError(f"关系 {relationship_key} 的连接来源 {table} 没有可定位扫描")
                    table_sources[table] = {**reference, "table_name": reference.get("table_name") or table}
                else:
                    table_sources[table] = dict(self._source_by_scan[target_scan])
            compiled.setdefault(scan_id, []).append(
                _CompiledRelationship(
                    relationship_key=relationship_key,
                    edge_name=str(item.get("edge_name") or relationship_key).strip(),
                    from_class=from_class,
                    to_class=to_class,
                    driver_table=driver_table,
                    from_id_expression=from_expression,
                    to_id_expression=to_expression,
                    joins=joins,
                    null_handling=str(rule.get("null_handling") or "skip").strip().lower(),
                    orphan_handling=str(rule.get("orphan_handling") or "skip").strip().lower(),
                    required=bool(rule.get("required"))
                    or str(rule.get("null_handling") or "").strip().lower()
                    in {"fail", "block", "error", "required"},
                    cardinality=(
                        str(item.get("cardinality") or "unknown")
                        .strip()
                        .lower()
                        .replace("-", "_")
                    ),
                    driver_side=str(driver.get("side") or "unknown").strip().lower(),
                    edge_generation_strategy=edge_strategy,
                    table_sources=table_sources,
                    require_endpoint_presence=fetch_spec.get('require_endpoint_presence') is True,
                    identity_value_bindings=_as_dict(rule.get("value_bindings")),
                )
            )
        return compiled

    def transform_row(
        self,
        *,
        scan_id: str,
        row_index: int,
        row: dict[str, Any],
        relation_contexts: dict[str, list[dict[str, dict[str, Any]]]] | None = None,
        row_state: str = "active",
        relationships_only: bool = False,
        source_object_ids: dict[str, str] | None = None,
        relationship_keys: set[str] | None = None,
    ) -> RowOutput:
        if (not (relationships_only and source_object_ids is not None) and scan_id in self._scan_by_id
                and self._llm_groups_by_source.get(self._source_key(scan_id))):
            raise MappingIRContractError(
                "该来源包含文本结构化步骤，必须通过异步执行接口处理"
            )
        return self._transform_row(
            scan_id=scan_id,
            row_index=row_index,
            row=row,
            llm_values={},
            relation_contexts=relation_contexts,
            row_state=row_state,
            relationships_only=relationships_only,
            source_object_ids=source_object_ids,
            relationship_keys=relationship_keys,
        )

    async def transform_row_async(
        self,
        *,
        scan_id: str,
        row_index: int,
        row: dict[str, Any],
        relation_contexts: dict[str, list[dict[str, dict[str, Any]]]] | None = None,
        row_state: str = "active",
    ) -> RowOutput:
        if scan_id not in self._scan_by_id:
            raise MappingIRContractError(f"未知来源扫描：{scan_id}")
        datasource_id, table_name = self._scan_by_id[scan_id]
        groups = self._llm_groups_by_source.get(self._source_key(scan_id), ())
        if not groups:
            return self._transform_row(
                scan_id=scan_id,
                row_index=row_index,
                row=row,
                llm_values={},
                relation_contexts=relation_contexts,
                row_state=row_state,
            )
        if self.llm_runner is None:
            raise MappingIRContractError(
                "发布计划包含 llm_structuring，但数据同步服务未配置结构化执行器"
            )
        llm_values: dict[str, dict[str, Any]] = defaultdict(dict)
        failures: list[RowFailure] = []
        failed_entities: set[str] = set()
        for group in groups:
            try:
                result = await self.llm_runner.run(
                    project_id=int(self.plan["project_id"]),
                    datasource_id=datasource_id,
                    table_name=table_name,
                    row_index=int(row_index),
                    row=dict(row or {}),
                    group=group,
                    force_refresh=self.force_llm_structuring_refresh,
                )
                self._record_llm_call_stats(result.get("call_stats"))
                values = result.get("values") if isinstance(result, dict) else None
                if not isinstance(values, dict):
                    raise ValueError("结构化执行器未返回 values 对象")
                for attribute, target_field in group.target_fields.items():
                    if attribute in values:
                        entity_key = group.target_entities.get(attribute) or group.entity_key
                        llm_values[entity_key][target_field] = values[attribute]
            except LLMStructuringConfigurationError:
                raise
            except Exception as exc:
                self._record_llm_call_stats(getattr(exc, "call_stats", None))
                failed_entities.update(group.target_entities.values())
                if isinstance(exc, LLMStructuringValidationError) and exc.field_errors:
                    binding_by_attribute = {
                        (binding.output_attribute or binding.attribute): binding
                        for binding in group.bindings
                    }
                    for attribute, messages in exc.field_errors.items():
                        binding = binding_by_attribute.get(attribute)
                        failures.append(
                            RowFailure(
                                code="llm_structuring_validation_error",
                                message=(
                                    f"来源表 {table_name} 第 {int(row_index) + 1} 行"
                                    f"（字段 {binding.output_attribute or binding.attribute if binding is not None else attribute}）："
                                    + "；".join(messages)
                                ),
                                datasource_id=datasource_id,
                                table_name=table_name,
                                row_index=int(row_index),
                                field_name=(
                                    binding.rule.source_field
                                    if binding is not None
                                    else attribute
                                ),
                                target_field=attribute,
                                mapping_definition_id=(
                                    binding.rule.mapping_definition_id
                                    if binding is not None
                                    else None
                                ),
                            )
                        )
                else:
                    failures.append(
                        RowFailure(
                            code="llm_structuring_error",
                            message=f"来源表 {table_name} 第 {int(row_index) + 1} 行 AI 结构化失败：{exc}",
                            datasource_id=datasource_id,
                            table_name=table_name,
                            row_index=int(row_index),
                            mapping_definition_id=group.bindings[0].rule.mapping_definition_id,
                        )
                    )
        output = self._transform_row(
            scan_id=scan_id,
            row_index=row_index,
            row=row,
            llm_values=llm_values,
            relation_contexts=relation_contexts,
            row_state=row_state,
        )
        if failures:
            output.failures.extend(failures)
            output.objects = [
                item for item in output.objects if item.class_name not in failed_entities
            ]
            output.relations = [
                item
                for item in output.relations
                if item.from_class not in failed_entities and item.to_class not in failed_entities
            ]
        self._llm_processed_rows += 1
        if failures:
            self._llm_failed_rows += 1
        else:
            self._llm_success_rows += 1
        return output

    def _transform_row(
        self,
        *,
        scan_id: str,
        row_index: int,
        row: dict[str, Any],
        llm_values: dict[str, dict[str, Any]],
        relation_contexts: dict[str, list[dict[str, dict[str, Any]]]] | None = None,
        row_state: str = "active",
        relationships_only: bool = False,
        source_object_ids: dict[str, str] | None = None,
        relationship_keys: set[str] | None = None,
    ) -> RowOutput:
        if scan_id not in self._scan_by_id:
            raise MappingIRContractError(f"未知来源扫描：{scan_id}")
        datasource_id, table_name = self._scan_by_id[scan_id]
        source_row = dict(row or {})
        normalized_row_state = "deleted" if str(row_state or "").strip().lower() == "deleted" else "active"
        output = RowOutput(row_state=normalized_row_state, source_data=source_row)
        rules_by_class = self._rules_by_source.get(self._source_key(scan_id), {})
        emitted_ids: dict[str, str] = dict(source_object_ids or {})
        failed_classes: set[str] = set()
        if relationships_only and source_object_ids is not None:
            # Streaming already evaluated objects once. Preserve both their
            # resolved identities and failed-object relationship gate while
            # avoiding all repeated attribute conversions for helper pages.
            failed_classes = {item.class_name for item in self._classes_by_table.get(scan_id, [])} - emitted_ids.keys()
        absent = set()
        for cls in self._presence_classes.get(scan_id, ()):
            if normalized_row_state == "active":
                if any(field not in source_row for field in cls.absence_fields):
                    raise MappingIRContractError(f"对象 {cls.class_name} 缺少业务存在性字段，无法判断该对象是否产生")
                if all(source_row[field] is None or (isinstance(source_row[field], str) and not source_row[field].strip())
                       for field in cls.absence_fields):
                    absent.add(cls.class_name)
        if not relationships_only:
            output.absent_classes = absent
        for class_def in ([] if relationships_only else self._classes_by_table.get(scan_id, [])):
            if class_def.class_name in absent:
                continue
            # 本行能提供给身份渲染的来源表：今天只有当前扫描表（多表身份的行上下文
            # 落地后在这里扩展，判据本身不用改）。
            identity_table = class_def.source_table or table_name
            identity_row_tables = {identity_table}
            joined_rows: dict[str, dict[str, Any]] = {}
            if class_def.composition_join:
                composition_key = str(class_def.composition_join.get("view_key") or "").strip()
                contexts = (relation_contexts or {}).get(composition_key) or []
                inner_aliases = _composition_inner_roles(class_def.composition_join)
                if inner_aliases:
                    contexts = [context for context in contexts if all(context.get(alias) for alias in inner_aliases)]
                    if not contexts:
                        continue
                if len(contexts) > 1:
                    raise MappingIRContractError(
                        f"逻辑关联连接 {composition_key} 在主表键上产生了多条匹配；"
                        "当前对象身份无法唯一确定目标实例"
                    )
                if not contexts:
                    join_types = {
                        str(item.get("type") or "inner").strip().lower()
                        for item in class_def.composition_join.get("joins") or []
                        if isinstance(item, dict)
                    }
                    if "left" not in join_types:
                        continue
                    contexts = [{}]
                joined_rows = {
                    str(alias): dict(value)
                    for alias, value in dict(contexts[0] or {}).items()
                    if isinstance(value, dict)
                }
                driver_alias = str(class_def.composition_join.get("driver_alias") or "c0")
                joined_rows.setdefault(driver_alias, source_row)
                identity_row = dict(joined_rows.get(driver_alias) or source_row)
            else:
                identity_row = {**source_row, **(class_def.source_constants or {})}
            _assert_legacy_identity_components(class_def.identity_expression, {identity_table: identity_row}, self._identity_value_contract)
            # 身份字段的显式取值契约（列级优先，已由平台合并进 identity_rule.value_bindings）：
            # 只对身份渲染用副本归一化，不改原始值，也不影响属性/展示映射。
            for binding_key, binding in (class_def.identity_value_bindings or {}).items():
                key_text = str(binding_key or "").strip()
                if "." not in key_text:
                    continue
                binding_table, binding_field = key_text.split(".", 1)
                if _canonical_source_token(binding_table) != _canonical_source_token(identity_table):
                    continue
                if self._identity_value_contract != "typed-numeric/v2":
                    for raw in resolve_raw_values(identity_row.get(binding_field), binding):
                        _identity_component(raw, self._identity_value_contract)
                resolved, status = resolve_single(identity_row.get(binding_field), binding)
                identity_row[binding_field] = resolved if status == "ok" else None
            object_id = _render_expression(
                class_def.identity_expression,
                namespace=self.namespace,
                rows_by_table={identity_table: identity_row},
                class_name=class_def.class_name,
                identity_value_contract=self._identity_value_contract,
            )
            if not object_id:
                unknown_tokens = _unknown_identity_tokens(
                    class_def.identity_expression
                )
                out_of_context_tokens = _out_of_row_context_identity_tokens(
                    class_def.identity_expression,
                    row_tables=identity_row_tables,
                )
                if unknown_tokens or out_of_context_tokens:
                    failed_classes.add(class_def.class_name)
                    # 未知占位符的既有载荷保持不变（既有契约测试锁着）；跨表身份是新增
                    # 诊断维度，只在真的出现时补键，避免无关场景的载荷被动漂移。
                    failure_details: dict[str, Any] = {
                        "class_name": class_def.class_name,
                        "id_expression": class_def.identity_expression,
                        "unknown_tokens": unknown_tokens,
                    }
                    if out_of_context_tokens:
                        failure_details["out_of_row_context_tokens"] = (
                            out_of_context_tokens
                        )
                        failure_details["row_context_tables"] = sorted(
                            identity_row_tables
                        )
                    output.failures.append(
                        RowFailure(
                            code=(
                                "identity_expression_unresolved"
                                if unknown_tokens
                                else "identity_expression_out_of_row_context"
                            ),
                            message=(
                                f"对象“{class_def.class_name}”无法生成稳定 ID："
                                + (
                                    "身份表达式包含未知占位符"
                                    if unknown_tokens
                                    else "身份表达式引用了当前行之外的来源表"
                                )
                            ),
                            datasource_id=datasource_id,
                            table_name=table_name,
                            row_index=int(row_index),
                            details=failure_details,
                        )
                    )
                else:
                    # 身份字段可解析但当前行值为空：以前这里直接 continue（静默丢对象，
                    # 不产生任何 failure）。改为产出 identity_value_missing，进入 skipped
                    # 统计与「数据同步记录 → 问题清单」（2026-11-04 异常数据测试 D5）。
                    blank_fields = _identity_blank_source_fields(
                        class_def.identity_expression,
                        table_name=identity_table,
                        source_row=source_row,
                    )
                    failed_classes.add(class_def.class_name)
                    output.failures.append(
                        RowFailure(
                            code="identity_value_missing",
                            message=(
                                f"对象“{class_def.class_name}”第 {int(row_index) + 1} 行身份字段为空："
                                + "、".join(f"{table_name}.{field}" for field in blank_fields)
                                + "（该行未生成对象）"
                            ),
                            datasource_id=datasource_id,
                            table_name=table_name,
                            row_index=int(row_index),
                            details={
                                "class_name": class_def.class_name,
                                "id_expression": class_def.identity_expression,
                                "blank_fields": blank_fields,
                            },
                        )
                    )
                continue
            values: dict[str, Any] = {}
            for rule in rules_by_class.get(class_def.class_name, []):
                if rule.generated_identity:
                    # The object's RID is already authoritative (including value
                    # bindings and publication namespace). Do not hash it twice
                    # or allow individual source-key writers to replace it.
                    values[rule.target_field] = object_id
                    continue
                steps = rule.execution_plan
                if rule.composition_branch:
                    rule_row = joined_rows.get(rule.composition_branch)
                    if not rule_row:
                        values[rule.target_field] = None
                        continue
                else:
                    rule_row = source_row
                value = rule_row.get(rule.source_field)
                llm_suffix = False
                if steps and str(steps[0].get("type") or "").strip().lower() == "llm_structuring":
                    extracted = llm_values.get(class_def.class_name, {})
                    if rule.target_field not in extracted:
                        # 结构化执行器在来源文本为空时不产出值。后处理不能凭空填值。
                        continue
                    value = extracted[rule.target_field]
                    steps = steps[1:]
                    llm_suffix = True
                step = {}
                try:
                    for step in steps:
                        value = _apply_step(
                            value,
                            step,
                            rule_row,
                            target_type=rule.target_type,
                        )
                    # direct/identity 直连映射可能引用结构化选项字段（下拉/关联/
                    # 人员返回对象或对象数组）；执行计划为空时这里按目标标量类型
                    # 做一次幂等归约，避免最终目标类型校验把整行判为转换失败。
                    if not rule.execution_plan:
                        value = _coerce_direct_value(value, rule.target_type)
                    value = _json_attribute_value(value, rule.target_type)
                    # JSON null, [null], [] and the JSON string "null" have distinct meanings.
                    if str(rule.target_type).lower() not in {"json", "jsonb", "object", "array"}:
                        value = _normalize_target_null(value, rule.target_type)
                    _validate_target_value(value, rule.target_type)
                    if self._wall_clock_millis:
                        value = _wall_clock_timestamp(value, rule.target_type)
                except MappingIRConversionError as exc:
                    failed_classes.add(class_def.class_name)
                    output.failures.append(
                        RowFailure(
                            code="mapping_conversion_error",
                            message=(
                                f"来源表 {table_name} 字段 {rule.source_field} "
                                f"第 {int(row_index) + 1} 行：{exc}"
                            ),
                            datasource_id=datasource_id,
                            table_name=table_name,
                            row_index=int(row_index),
                            mapping_definition_id=rule.mapping_definition_id,
                            field_name=rule.source_field,
                            target_field=rule.target_field,
                            sample_value=value,
                            target_type=rule.target_type,
                            details={"node_key": step.get("node_key") or step.get("type")} if llm_suffix else {},
                        )
                    )
                    break
                values[rule.target_field] = value
            if class_def.class_name in failed_classes:
                continue
            emitted_ids[class_def.class_name] = object_id
            output.objects.append(
                ObjectRecord(
                    class_name=class_def.class_name,
                    object_id=object_id,
                    values=values,
                    datasource_id=datasource_id,
                    table_name=table_name,
                    row_index=int(row_index),
                    row_state=normalized_row_state,
                )
            )
        for relation in self._relations_by_table.get(scan_id, []):
            if relationship_keys is not None and relation.relationship_key not in relationship_keys:
                continue
            driver_table = relation.driver_table
            if relation.from_class in absent or relation.to_class in absent:
                continue
            if relation.from_class in failed_classes or relation.to_class in failed_classes:
                output.relation_quality.append(RelationQualityRecord(
                    relationship_key=relation.relationship_key, datasource_id=datasource_id,
                    table_name=table_name, row_index=int(row_index), row_state=normalized_row_state,
                    required=relation.required, endpoint_id_failure_count=1,
                ))
                continue
            if not relation.projected and not _relation_driver_row_in_scope(
                relation,
                driver_table=driver_table,
                source_row=source_row,
            ):
                continue
            contexts = None if relation_contexts is None else relation_contexts.get(
                relation.relationship_key
            )
            requires_external_context = _relation_requires_external_context(
                relation,
                driver_table,
            )
            quality = {
                "driver_row_count": 1,
                "blank_join_count": 0,
                "unmatched_join_count": 0,
                "endpoint_id_failure_count": 0,
                "materialized_relation_count": 0,
                "fanout_limit_exceeded_count": 0,
            }
            if requires_external_context and not contexts:
                if _relation_driver_join_has_blank(
                    relation,
                    driver_table=driver_table,
                    source_row=source_row,
                ):
                    quality["blank_join_count"] = 1
                else:
                    quality["unmatched_join_count"] = 1
                output.relation_quality.append(
                    RelationQualityRecord(
                        relationship_key=relation.relationship_key,
                        datasource_id=datasource_id,
                        table_name=table_name,
                        row_index=int(row_index),
                        row_state=normalized_row_state,
                        required=relation.required,
                        **quality,
                    )
                )
                continue
            candidate_contexts = contexts if contexts is not None else [None]
            for supplied_context in candidate_contexts:
                if relation.projected:
                    if not isinstance(supplied_context, ProvenProjectedContext):
                        raise MappingIRContractError(
                            f"join_projection_proof_missing: 关系 {relation.relationship_key} 没有经过平台验证的匹配结果"
                        )
                    if not supplied_context.matched:
                        counter = "blank_join_count" if supplied_context.driver_blank else "unmatched_join_count"
                        quality[counter] += 1
                        continue
                    if any(not supplied_context.get(role) for role in relation.table_sources):
                        raise MappingIRContractError(
                            f"join_projection_context_missing: 关系 {relation.relationship_key} 缺少已匹配的原始来源行"
                        )
                rows_by_table: dict[str, dict[str, Any]] = {driver_table: source_row}
                if supplied_context is not None:
                    rows_by_table.update(
                        {
                            str(key): dict(value or {})
                            for key, value in supplied_context.items()
                            if isinstance(value, dict)
                        }
                    )
                    rows_by_table[driver_table] = source_row
                _assert_legacy_identity_components(relation.from_id_expression, rows_by_table, self._identity_value_contract)
                _assert_legacy_identity_components(relation.to_id_expression, rows_by_table, self._identity_value_contract)
                join_missing = False
                join_invalid = False
                context_missing = False
                fanout_axes: list[list[str]] = []
                fanout_slots: list[tuple[Any, str, dict[str, Any], dict[str, Any]]] = []
                # 投影关系的整张连接图已由平台按冻结规则匹配。保留真实角色行，
                # 不能用投影键替换身份字段，也不能再次按原始键拒绝投影命中。
                for join in (() if relation.projected else relation.joins):
                    if join.operator == "literal_eq":
                        value, _value_status = resolve_single(
                            _row_value(rows_by_table.get(join.left_table, {}), join.left_field),
                            join.left_binding,
                        )
                        join_missing = join_missing or value in (None, "")
                        join_invalid = join_invalid or str(value) != str(join.literal)
                        continue
                    if join.operator == "is_not_null":
                        value, _value_status = resolve_single(
                            _row_value(rows_by_table.get(join.left_table, {}), join.left_field),
                            join.left_binding,
                        )
                        join_missing = join_missing or value in (None, "")
                        join_invalid = join_invalid or value in (None, "")
                        continue
                    if supplied_context is not None:
                        left_row = rows_by_table.get(join.left_table, {})
                        right_row = rows_by_table.get(join.right_table, {})
                        left_present = join.left_field in left_row
                        right_present = join.right_field in right_row
                        # Context rows may still carry several declared keys.
                        # Expand only their intersection; never pick the first
                        # key or mutate the driver before the next context.
                        left_value_map = _typed_join_values(
                            _row_value(left_row, join.left_field), join.left_binding
                        )
                        right_value_map = _typed_join_values(
                            _row_value(right_row, join.right_field), join.right_binding
                        )
                        left_values, right_values = list(left_value_map), list(right_value_map)
                        context_missing = context_missing or not left_present or not right_present
                        join_missing = join_missing or not left_values or not right_values
                        right_keys = set(right_values)
                        matches = [value for value in left_values if value in right_keys]
                        join_invalid = join_invalid or bool(left_values and right_values and not matches)
                        if matches:
                            fanout_axes.append(matches)
                            fanout_slots.append((join, "context", left_value_map, right_value_map))
                        continue
                    if join.left_table == driver_table:
                        if self._identity_value_contract != "typed-numeric/v2":
                            for raw in resolve_raw_values(source_row.get(join.left_field), join.left_binding):
                                _identity_component(raw, self._identity_value_contract)
                        value_map = _typed_join_values(source_row.get(join.left_field), join.left_binding)
                        values = list(value_map)
                        side = "left"
                    elif join.right_table == driver_table:
                        if self._identity_value_contract != "typed-numeric/v2":
                            for raw in resolve_raw_values(source_row.get(join.right_field), join.right_binding):
                                _identity_component(raw, self._identity_value_contract)
                        value_map = _typed_join_values(source_row.get(join.right_field), join.right_binding)
                        values = list(value_map)
                        side = "right"
                    else:
                        raise MappingIRContractError(
                            f"关系 {relation.relationship_key} 的连接条件不包含驱动表 {table_name}；"
                            "需要数据面提供多表关联上下文"
                        )
                    if not values:
                        join_missing = True
                        continue
                    # 一个外键指向多个对端（API 多值关联）→ 扇出成多条边，而不是取第一个。
                    fanout_axes.append(values)
                    fanout_slots.append((join, side, value_map, {}))
                if context_missing:
                    if _relation_driver_join_has_blank(
                        relation,
                        driver_table=driver_table,
                        source_row=source_row,
                    ):
                        quality["blank_join_count"] += 1
                    else:
                        quality["unmatched_join_count"] += 1
                    continue
                if join_missing:
                    quality["blank_join_count"] += 1
                    if relation.null_handling == "skip":
                        continue
                if join_invalid:
                    quality["unmatched_join_count"] += 1
                    continue
                combinations = itertools.product(*fanout_axes) if fanout_axes else [()]
                total_combinations = 1
                for axis in fanout_axes:
                    total_combinations *= max(1, len(axis))
                if total_combinations > RELATION_FANOUT_MAX_COMBINATIONS:
                    quality["fanout_limit_exceeded_count"] = 1
                    output.failures.append(RowFailure(
                        code="relation_fanout_limit_exceeded",
                        message=f"关系 {relation.relationship_key} 第 {int(row_index) + 1} 行的多值组合数 {total_combinations} 超过上限 {RELATION_FANOUT_MAX_COMBINATIONS}，该行关系未写入",
                        datasource_id=datasource_id,
                        table_name=table_name,
                        row_index=int(row_index),
                        details={"record_kind": "relation", "relationship_key": relation.relationship_key,
                                 "combination_count": total_combinations,
                                 "limit": RELATION_FANOUT_MAX_COMBINATIONS},
                    ))
                    continue
                row_edge_keys: set[tuple[str, str]] = set()
                has_consistent_combination = False
                for combination in combinations:
                    combo_rows = {key: dict(value) for key, value in rows_by_table.items()}
                    selected_keys: dict[tuple[str, str], str] = {}

                    def assign_join_value(table: str, field: str, key: str, raw: Any) -> bool:
                        slot = (table, field)
                        if slot in selected_keys and selected_keys[slot] != key:
                            return False
                        selected_keys[slot] = key
                        combo_rows.setdefault(table, {})[field] = raw
                        return True

                    consistent = True
                    for value, (join, side, left_values, right_values) in zip(combination, fanout_slots):
                        if side == "context":
                            consistent = (
                                assign_join_value(join.left_table, join.left_field, value, left_values[value])
                                and assign_join_value(join.right_table, join.right_field, value, right_values[value])
                            )
                        elif side == "left":
                            # 同表自连接：不能把 left_field 复制到 right_field（会覆盖当前行身份）。
                            if join.right_table != join.left_table:
                                consistent = assign_join_value(join.right_table, join.right_field, value, left_values[value])
                        else:
                            if join.left_table != join.right_table:
                                consistent = assign_join_value(join.left_table, join.left_field, value, left_values[value])
                        if not consistent:
                            break
                    if not consistent:
                        continue
                    has_consistent_combination = True
                    if relation.projected:
                        # 身份绑定作用于渲染副本，比较投影不参与 RID 生成。
                        for reference, binding in relation.identity_value_bindings.items():
                            role, separator, field = reference.partition(".")
                            identity_row = combo_rows.get(role) if separator else None
                            if identity_row is not None:
                                raw_identity = _row_value(identity_row, field)
                                if _is_scalar_relationship_identity(raw_identity):
                                    resolved, status = resolve_single(raw_identity, binding)
                                    identity_row[field] = resolved if status == "ok" else None
                                else:
                                    identity_row[field] = None
                    cached_from_id = None if relation.projected else emitted_ids.get(relation.from_class)
                    from_id = cached_from_id or _render_expression(
                        relation.from_id_expression,
                        namespace=self.namespace,
                        rows_by_table=combo_rows,
                        class_name=relation.from_class,
                        identity_value_contract=self._identity_value_contract,
                        scalar_only=relation.projected,
                    )
                    # 自关系（from_class == to_class）的 to 端是另一个实例（如父记录），
                    # 不能用 emitted_ids 里当前行对象的 id 缓存，必须按 to_id_expression 单独渲染。
                    if relation.projected or relation.from_class == relation.to_class:
                        to_id = _render_expression(
                            relation.to_id_expression,
                            namespace=self.namespace,
                            rows_by_table=combo_rows,
                            class_name=relation.to_class,
                            identity_value_contract=self._identity_value_contract,
                            scalar_only=relation.projected,
                        )
                    else:
                        to_id = emitted_ids.get(relation.to_class) or _render_expression(
                            relation.to_id_expression,
                            namespace=self.namespace,
                            rows_by_table=combo_rows,
                            class_name=relation.to_class,
                            identity_value_contract=self._identity_value_contract,
                        )
                    if not from_id or not to_id:
                        expression_blank = (
                            _relation_expression_has_driver_blank(
                                relation.from_id_expression,
                                driver_table=driver_table,
                                source_row=source_row,
                            )
                            or _relation_expression_has_driver_blank(
                                relation.to_id_expression,
                                driver_table=driver_table,
                                source_row=source_row,
                            )
                        )
                        if relation.null_handling == "skip" and expression_blank:
                            quality["blank_join_count"] += 1
                        else:
                            quality["endpoint_id_failure_count"] += 1
                        continue
                    edge_key = (from_id, to_id)
                    if edge_key in row_edge_keys:
                        continue
                    row_edge_keys.add(edge_key)
                    output.relations.append(
                        RelationRecord(
                            relationship_key=relation.relationship_key,
                            edge_name=relation.edge_name,
                            from_class=relation.from_class,
                            to_class=relation.to_class,
                            from_id=from_id,
                            to_id=to_id,
                            datasource_id=datasource_id,
                            table_name=table_name,
                            row_index=int(row_index),
                            row_state=normalized_row_state,
                        )
                    )
                    quality["materialized_relation_count"] += 1
                if not has_consistent_combination:
                    quality["unmatched_join_count"] += 1
            output.relation_quality.append(
                RelationQualityRecord(
                    relationship_key=relation.relationship_key,
                    datasource_id=datasource_id,
                    table_name=table_name,
                    row_index=int(row_index),
                    required=relation.required,
                    **quality,
                )
            )
        return output


__all__ = [
    "MappingIRContractError",
    "MappingIRExecutor",
    "ObjectRecord",
    "RelationQualityRecord",
    "RelationRecord",
    "RowFailure",
    "RowOutput",
]

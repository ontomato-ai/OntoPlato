"""Exact decimal DDL and value checks; never delegate rounding to a target.

Bounds follow PostgreSQL Numeric Types, MySQL DECIMAL characteristics and
DM_SQL numeric types. DM's default 38 significant digits is the portable floor
independent of DECIMAL_ENHANCED. Parsing is cached; checks never query a database.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import re
from typing import Any


class DecimalContractError(ValueError):
    pass


@dataclass(frozen=True)
class DecimalSpec:
    precision: int | None = None
    scale: int | None = None


@lru_cache(maxsize=512)
def parse_decimal_type(data_type: str) -> DecimalSpec | None:
    value = str(data_type or "").strip().lower()
    if value in {"decimal", "numeric"}:
        return DecimalSpec()
    matched = re.fullmatch(r"(?:decimal|numeric)\s*\(\s*(\d{1,5})\s*(?:,\s*(-?\d{1,5})\s*)?\)", value)
    if matched:
        return DecimalSpec(int(matched[1]), int(matched[2]) if matched[2] is not None else 0)
    if value.startswith(("decimal", "numeric")):
        raise DecimalContractError(f"非法十进制类型声明：{value}")
    return None


@lru_cache(maxsize=512)
def effective_decimal_spec(data_type: str, dialect: str) -> DecimalSpec | None:
    spec = parse_decimal_type(data_type)
    if spec is None:
        return None
    if spec.precision is None:
        return DecimalSpec(65, 30) if dialect == "mysql" else DecimalSpec(38, None) if dialect == "dm" else spec
    precision, scale = spec.precision, int(spec.scale or 0)
    maximum = {"postgresql": 1000, "mysql": 65, "dm": 38}[dialect]
    if not 1 <= precision <= maximum:
        raise DecimalContractError(f"{dialect} 十进制精度必须在 1..{maximum}：{precision}")
    if dialect == "postgresql":
        valid_scale = -1000 <= scale <= 1000
    else:
        valid_scale = 0 <= scale <= min(precision, 30 if dialect == "mysql" else precision)
    if not valid_scale:
        raise DecimalContractError(f"{dialect} 十进制标度超出可用范围：precision={precision}, scale={scale}")
    return spec


def decimal_sql_type(data_type: str, dialect: str) -> str | None:
    spec = effective_decimal_spec(data_type, dialect)
    if spec is None:
        return None
    name = "NUMERIC" if dialect == "postgresql" else "DECIMAL"
    if parse_decimal_type(data_type).precision is None and dialect in {"postgresql", "dm"}:
        return name
    return f"{name}({spec.precision},{spec.scale})"


def decimal_attribute_type(attribute: dict[str, Any], canonical_type: str) -> str:
    """Keep explicit decimal modifiers separate from the semantic type family."""
    if parse_decimal_type(canonical_type) is None:
        return canonical_type
    constraints = attribute.get("constraint_spec")
    physical = constraints.get("physical") if isinstance(constraints, dict) else None
    physical = physical if isinstance(physical, dict) else {}
    precision = attribute.get("decimal_precision", attribute.get("precision"))
    scale = attribute.get("decimal_scale", attribute.get("scale"))
    if (precision is not None or scale is not None) and (
        isinstance(precision, bool) or not isinstance(precision, int)
        or (scale is not None and (isinstance(scale, bool) or not isinstance(scale, int)))
    ):
        raise DecimalContractError("十进制 precision/scale 必须为整数，scale 不能脱离 precision 单独声明")
    if "precision" in physical or "scale" in physical:
        # Published ontology attributes retain physical modifiers here; top-level
        # fields exist in earlier immutable plans. Contradictions must not pick
        # a different storage/rounding contract silently.
        physical_precision, physical_scale = physical.get("precision"), physical.get("scale")
        if (precision is not None or scale is not None) and (precision, scale or 0) != (physical_precision, physical_scale or 0):
            raise DecimalContractError("十进制顶层参数与 constraint_spec.physical 不一致")
        precision, scale = physical_precision, physical_scale
    if precision is None and scale is None:
        declared = str(attribute.get("data_type") or "")
        parsed = parse_decimal_type(declared)
        return declared if parsed is not None and parsed.precision is not None else canonical_type
    if isinstance(precision, bool) or not isinstance(precision, int) or (scale is not None and (isinstance(scale, bool) or not isinstance(scale, int))):
        raise DecimalContractError("十进制 precision/scale 必须为整数，scale 不能脱离 precision 单独声明")
    for declaration in (canonical_type, str(attribute.get("data_type") or "")):
        declared = parse_decimal_type(declaration)
        if declared is not None and declared.precision is not None and (declared.precision, declared.scale or 0) != (precision, scale or 0):
            raise DecimalContractError("十进制类型声明与属性 precision/scale 不一致")
    return f"decimal({precision},{0 if scale is None else scale})"


def exact_decimal_value(value: Any, data_type: str, dialect: str, *, actual_type: str | None = None) -> Any:
    requested = effective_decimal_spec(data_type, dialect)
    if requested is None or value is None:
        return value
    limits = [requested]
    if actual_type is not None:
        actual = effective_decimal_spec(actual_type, dialect)
        if actual is None:
            raise DecimalContractError(f"实际目标列类型 {actual_type} 无法按声明的十进制契约精确写入")
        limits.append(actual)
    try:
        if isinstance(value, bool):
            raise InvalidOperation
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise DecimalContractError("十进制字段包含无效数值") from exc
    if not number.is_finite():
        raise DecimalContractError("十进制字段不接受 NaN 或 Infinity")
    if number.is_zero():
        return number
    _sign, digits, exponent = number.as_tuple()
    trailing = 0
    for digit in reversed(digits):
        if digit:
            break
        trailing += 1
    effective_exponent = int(exponent) + trailing
    significant = len(digits) - trailing
    integer_digits = max(0, number.adjusted() + 1)
    for spec in limits:
        if spec.scale is None:
            if spec.precision is not None and significant > spec.precision:
                raise DecimalContractError(f"数值有 {significant} 位有效精度，超过目标上限 {spec.precision}")
            if dialect == "dm" and integer_digits > 126:
                raise DecimalContractError("数值整数部分超过 DM 动态十进制的 126 位范围")
        else:
            if effective_exponent < -spec.scale:
                raise DecimalContractError(f"数值超出目标标度 {spec.scale}，写入将发生舍入")
            if number.adjusted() >= int(spec.precision) - spec.scale:
                raise DecimalContractError(f"数值超出目标 precision={spec.precision}, scale={spec.scale} 的整数范围")
    return number

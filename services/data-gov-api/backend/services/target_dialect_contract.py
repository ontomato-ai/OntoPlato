"""目标方言输出契约：M3 / MySQL / PostgreSQL 的规范类型与格式。

映射值执行器产出的是平台治理类型值（varchar/text/int/bigint/double/date/
timestamp/boolean）；数据同步服务按目标方言把这些值写入物理列。本模块是
「值能否写入目标库」的唯一事实源，供两处共用：

1. 映射值执行器收紧最终断言（`assert_mapping_value_matches_target_type`
   委托到本模块），使样例试跑 / 数据预览在「产出非规范格式」时直接失败；
2. 发布校验链路按目标方言对预览输出值做二次闸门，失败阻断数据同步。

目标方言规范事实源（避免与 data-sync-service 的投影漂移）：

- M3：`docs/数据治理skill-老版本/01_M3_语法与基础规范.md`、
  `uino-04-sql-generator/references/m3-syntax.md`、
  `uino-06-m3-mql-loader/references/m3-api-notes.md`。
  timestamp = ``yyyy-MM-dd HH:mm:ss[.SSS]``（无时区，毫秒精度）；
  date = ``yyyy-MM-dd``；boolean = true/false（内部 1/0）；
  int = 32 位、bigint = 64 位、double = IEEE-754 64 位。
- MySQL / PostgreSQL 为通用口径：DATE = ``YYYY-MM-DD``；
  DATETIME / TIMESTAMP = ``YYYY-MM-DD HH:MM:SS[.ffffff]``（无时区）；
  BOOLEAN = true/false（MySQL 底层 TINYINT(1) 为 0/1）；
  数值为 INT / BIGINT / DOUBLE / DECIMAL，与治理类型对齐。
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from services.field_type_contract import canonical_governance_type

DIALECTS = frozenset({"m3", "mysql", "postgresql", "generic"})

_DATE_WIRE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIMESTAMP_WIRE_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d{1,6})?$"
)

_INT32_MIN = -(2**31)
_INT32_MAX = 2**31 - 1
_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1

_TEMPORAL_TIME_TYPES = frozenset({"timestamp", "datetime", "timestamptz"})
_TEMPORAL_DATE_TYPES = frozenset({"date"})
_STRING_TYPES = frozenset({"varchar", "text", "string", "str", "char"})

_BOOLEAN_TRUE_TEXT = frozenset({"true", "t", "yes", "y", "1", "是", "真"})
_BOOLEAN_FALSE_TEXT = frozenset({"false", "f", "no", "n", "0", "否", "假"})


def is_temporal_target_type(target_type: Any) -> bool:
    """目标治理类型是否为日期/时间（需要规范时间输出）。"""
    return canonical_governance_type(target_type) in (
        _TEMPORAL_TIME_TYPES | _TEMPORAL_DATE_TYPES
    )


def is_date_target_type(target_type: Any) -> bool:
    """目标治理类型是否为纯日期（date）。"""
    return canonical_governance_type(target_type) in _TEMPORAL_DATE_TYPES


def canonical_temporal_value(value: Any, *, target_type: Any) -> str | None:
    """把 datetime/date 规范化为目标方言共用的字符串形式。

    - 去时区（M3/MySQL/PG 的时间列都不接受 ``+08:00``/``Z`` 偏移）；
    - 时间戳统一为 ``yyyy-MM-dd HH:mm:ss[.SSS]``，微秒截断到毫秒
      （M3 为毫秒精度，是三方最小公共精度）；
    - 日期统一为 ``yyyy-MM-dd``。
    """
    target = canonical_governance_type(target_type)
    if isinstance(value, datetime):
        naive = value.replace(tzinfo=None) if value.tzinfo is not None else value
        if target in _TEMPORAL_DATE_TYPES:
            return naive.date().isoformat()
        base = naive.strftime("%Y-%m-%d %H:%M:%S")
        millis = naive.microsecond // 1000
        return base if millis == 0 else f"{base}.{millis:03d}"
    if isinstance(value, date):
        return value.isoformat()
    return None


def dialect_type_for(target_type: Any, *, dialect: str = "m3") -> str:
    """返回目标方言的物理列类型（仅用于报错与展示）。"""
    governance = canonical_governance_type(target_type)
    if dialect == "mysql":
        return {
            "varchar": "VARCHAR",
            "text": "TEXT",
            "int": "INT",
            "bigint": "BIGINT",
            "double": "DOUBLE",
            "decimal": "DECIMAL",
            "date": "DATE",
            "timestamp": "DATETIME",
            "boolean": "TINYINT(1)",
        }.get(governance, governance or "VARCHAR")
    if dialect == "postgresql":
        return {
            "varchar": "VARCHAR",
            "text": "TEXT",
            "int": "INTEGER",
            "bigint": "BIGINT",
            "double": "DOUBLE PRECISION",
            "decimal": "NUMERIC",
            "date": "DATE",
            "timestamp": "TIMESTAMP",
            "boolean": "BOOLEAN",
        }.get(governance, governance or "VARCHAR")
    return governance or "varchar"


def assert_output_matches_dialect(
    value: Any,
    *,
    target_type: Any,
    dialect: str = "generic",
) -> None:
    """断言映射输出值可写入目标方言的物理列，失败抛 ``ValueError``。

    值层面的规范在三方言间一致（差异只影响同步端的最终物理序列化，例如
    MySQL 布尔写 0/1），因此本断言按治理类型做统一校验，``dialect`` 仅
    用于错误信息中标注目标系统。
    """
    if value is None:
        return
    governance = canonical_governance_type(target_type)
    if not governance:
        return

    physical = dialect_type_for(governance, dialect=dialect)
    column = (
        f"{dialect} 的 {physical} 列"
        if dialect in {"m3", "mysql", "postgresql"}
        else f"目标类型 {physical} 列"
    )

    if governance in _STRING_TYPES:
        if isinstance(value, str):
            return
        raise ValueError(f"值 {value!r} 不是字符串，无法写入 {column}")

    if governance == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"值 {value!r} 不是整数，无法写入 {column}")
        if not (_INT32_MIN <= value <= _INT32_MAX):
            raise ValueError(
                f"值 {value!r} 超出 {physical} 的 32 位范围 [{_INT32_MIN}, {_INT32_MAX}]"
            )
        return

    if governance == "bigint":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"值 {value!r} 不是整数，无法写入 {column}")
        if not (_INT64_MIN <= value <= _INT64_MAX):
            raise ValueError(
                f"值 {value!r} 超出 {physical} 的 64 位范围 [{_INT64_MIN}, {_INT64_MAX}]"
            )
        return

    if governance == "double":
        if isinstance(value, bool):
            raise ValueError(f"值 {value!r} 不是数值，无法写入 {column}")
        if isinstance(value, int):
            return
        if isinstance(value, float):
            if math.isfinite(value):
                return
            raise ValueError(f"值 {value!r} 不是有限浮点数，无法写入 {column}")
        if isinstance(value, Decimal):
            if value.is_finite():
                return
            raise ValueError(f"值 {value!r} 不是有限数值，无法写入 {column}")
        raise ValueError(f"值 {value!r} 不是数值，无法写入 {column}")

    if governance == "decimal":
        # 治理层的定点类型：值必须是有限数值（int/float/Decimal），布尔不算。
        # 发布层（M3/SmartQA）把它投影为 double，见 external_ontology_sync_service._M3_TYPE_MAP。
        if isinstance(value, bool):
            raise ValueError(f"值 {value!r} 不是数值，无法写入 {column}")
        if isinstance(value, (int, Decimal)):
            return
        if isinstance(value, float):
            if math.isfinite(value):
                return
            raise ValueError(f"值 {value!r} 不是有限数值，无法写入 {column}")
        raise ValueError(f"值 {value!r} 不是数值，无法写入 {column}")

    if governance == "boolean":
        if isinstance(value, bool):
            return
        if isinstance(value, int) and value in (0, 1):
            return
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in (_BOOLEAN_TRUE_TEXT | _BOOLEAN_FALSE_TEXT):
                return
        raise ValueError(f"值 {value!r} 不是布尔值，无法写入 {column}")

    if governance in _TEMPORAL_DATE_TYPES:
        if isinstance(value, datetime):
            raise ValueError(f"值 {value!r} 含时间分量，无法写入 {column}")
        if isinstance(value, date):
            return
        if isinstance(value, str):
            if _DATE_WIRE_RE.fullmatch(value.strip()):
                return
            raise ValueError(
                f"值 {value!r} 不是规范日期（yyyy-MM-dd），无法写入 {column}"
            )
        raise ValueError(f"值 {value!r} 不是日期，无法写入 {column}")

    if governance in _TEMPORAL_TIME_TYPES:
        if isinstance(value, (datetime, date)):
            return
        if isinstance(value, str):
            if _TIMESTAMP_WIRE_RE.fullmatch(value.strip()):
                return
            raise ValueError(
                f"值 {value!r} 不是规范时间戳（yyyy-MM-dd HH:mm:ss[.SSS]、无时区），"
                f"无法写入 {column}"
            )
        raise ValueError(f"值 {value!r} 不是时间戳，无法写入 {column}")

    # 未知治理类型：不阻断（由其它门禁负责），避免误伤。
    return


__all__ = [
    "DIALECTS",
    "assert_output_matches_dialect",
    "canonical_temporal_value",
    "dialect_type_for",
    "is_date_target_type",
    "is_temporal_target_type",
]

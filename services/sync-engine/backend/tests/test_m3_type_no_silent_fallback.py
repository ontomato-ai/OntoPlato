"""P0 回归：目标端**不再静默兜底**未知字段类型（data-sync-service 侧）。

2026-10-11：此前 `m3_type()` 对未知类型兜底 `varchar`，会把平台尚未表达的类型
（array/struct/inet…）静默写成字符串；现在未知返回空串，`require_m3_type()` 显式报错。
"""

from __future__ import annotations

import pytest

from app.targets.m3.schema import (
    M3_TYPE_MAP,
    M3UnsupportedFieldTypeError,
    m3_type,
    require_m3_type,
)


def test_known_governance_types_still_map():
    """平台侧 9 个治理类型 + M3 别名 string 都必须仍能映射（不能因为本次改动回归）。"""

    for raw in ["varchar", "text", "int", "bigint", "double", "decimal",
                "date", "timestamp", "boolean", "string"]:
        assert m3_type(raw), raw
        assert m3_type(raw) in set(M3_TYPE_MAP.values())


def test_unknown_type_is_empty_not_varchar():
    assert m3_type("some_unknown_type_xyz") == ""
    assert m3_type("inet") == ""   # M3 类型表里没有它 ⇒ 不再兜底 varchar
    assert m3_type("") == ""
    # 注意：M3 自己的类型表里**明确登记**了 array/object → text（有意的显式映射，不是兜底），
    # 平台侧则在 `type_disposition` 里把 array 标成 lossy 让用户看得见。
    assert m3_type("array") == "text"


def test_require_m3_type_raises_with_actionable_message():
    with pytest.raises(M3UnsupportedFieldTypeError) as exc_info:
        require_m3_type("inet", field_name="client_ip")

    message = str(exc_info.value)
    assert "不支持字段类型" in message
    assert "client_ip" in message
    assert "不参与同步" in message  # 给出出路，而不是只说失败


def test_require_m3_type_passes_through_known_type():
    assert require_m3_type("decimal", field_name="amount") == "double"

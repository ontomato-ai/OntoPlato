# -*- coding: utf-8 -*-
"""目标 ⑥ 半结构化：data-sync 侧 `json_extract` 算子（2026-10-10）。

⚠️ 口径必须与平台侧 `app/services/mapping_value_executor._json_extract` **逐字一致**——
否则"Dry Run 预览通过、实际同步换了个值"这类分叉会极难排查。本文件与平台侧用例一一对应。
"""

from __future__ import annotations

import pytest

from app.pipeline.mapping_ir import MappingIRContractError, _apply_step


def _extract(raw, path, **extra):
    return _apply_step(
        raw,
        {"type": "json_extract", "params": {"path": path, **extra}},
        {},
        target_type="",
    )


def test_extracts_nested_object_and_array_index():
    assert _extract('{"user": {"name": "阿星"}}', "$.user.name") == "阿星"
    assert _extract('{"items": [{"id": 1}, {"id": 2}]}', "items[1].id") == 2
    assert _extract({"user": {"name": "阿星"}}, "user.name") == "阿星"


def test_missing_path_falls_back_to_default_or_none():
    assert _extract('{"a": 1}', "missing") is None
    assert _extract('{"a": 1}', "missing", use_default=True, default="NA") == "NA"
    assert _extract(None, "a") is None
    assert _extract("", "a", use_default=True, default="EMPTY") == "EMPTY"


def test_unparsable_json_is_treated_as_no_value():
    assert _extract("not-json", "a") is None
    assert _extract("not-json", "a", use_default=True, default="X") == "X"


def test_as_json_serializes_objects_for_scalar_columns():
    import json
    assert json.loads(_extract('{"tags": ["x", "y"]}', "tags", as_json=True)) == ["x", "y"]
    assert json.loads(_extract('{"t": {"k": 1}}', "t", as_json=True)) == {"k": 1}


def test_missing_path_param_is_a_contract_error():
    with pytest.raises(MappingIRContractError) as excinfo:
        _apply_step('{"a": 1}', {"type": "json_extract", "params": {}}, {}, target_type="")

    assert "缺少 path" in str(excinfo.value)


def test_step_type_is_accepted_by_the_executor_contract():
    """白名单没加会报"不支持的操作码"——这里锁住它是**受支持**的步骤类型。"""

    from app.pipeline.mapping_ir import _SUPPORTED_STEP_TYPES

    assert "json_extract" in _SUPPORTED_STEP_TYPES

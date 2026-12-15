"""Deterministic preflight checks for datasource operations."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


_SOURCE_COLUMN_SENTINELS = {"from_source", "__from_source__"}


def validate_analyze_structure_payload(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Validate only the structural fields the adapter cannot infer safely."""

    plan = payload.get("layout_plan")
    if plan is None:
        plan = payload.get("structure_plan")
    if plan is None or str(payload.get("structure_plan_file") or "").strip():
        return []
    if not isinstance(plan, list):
        return [{"field": "layout_plan", "message": "layout_plan 必须是数组。"}]

    issues: list[dict[str, Any]] = []
    for index, item in enumerate(plan):
        prefix = f"layout_plan[{index}]"
        if not isinstance(item, Mapping):
            issues.append({"field": prefix, "message": "每个布局项必须是对象。"})
            continue
        if item.get("include_as_table") is False:
            continue
        table_name = str(
            item.get("table_name")
            or item.get("sheet_name")
            or item.get("table_ref")
            or ""
        ).strip()
        if not table_name:
            issues.append(
                {"field": f"{prefix}.table_name", "message": "业务表必须提供 table_name 或 sheet_name。"}
            )
        columns = item.get("columns")
        columns_from_source = (
            isinstance(columns, str)
            and columns.strip().lower() in _SOURCE_COLUMN_SENTINELS
        )
        if not columns_from_source and (not isinstance(columns, list) or not columns):
            issues.append(
                {
                    "field": f"{prefix}.columns",
                    "message": (
                        "业务表 columns 必须是非空数组，或使用 "
                        '"from_source"/"__from_source__" 复用来源字段。'
                    ),
                }
            )
    return issues


def analyze_structure_validation_error(issues: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "code": "validation_error",
        "message": "analyze_structure 的布局计划缺少必填字段。",
        "issues": issues,
        "next_action": (
            "补齐每个业务表的 table_name，并提供非空 columns 数组，"
            '或使用 "from_source"/"__from_source__" 复用来源字段后重试。'
        ),
    }

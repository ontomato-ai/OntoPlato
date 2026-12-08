"""映射规则样例试跑的统一风险合同。"""

from __future__ import annotations

from typing import Any

from services.sample_evidence import mapping_evidence_current, mapping_observation_invalidated


MAPPING_RULE_RISK_BY_STEP = {
    "direct": "low",
    "identity": "low",
    "fixed_value": "low",
    "default_value": "low",
    "field_ignore": "low",
    "relationship_only": "low",
    "clean": "low",
    "null_normalize": "medium",
    "type_cast": "medium",
    "date_format": "medium",
    "date_diff": "medium",
    "concat": "medium",
    "coalesce": "medium",
    "split": "medium",
    "enum_map": "medium",
    "classify": "medium",
    "lookup_map": "high",
    "regex_extract": "high",
    "json_extract": "high",
    "expression": "high",
    "llm_structuring": "high",
}
MAPPING_RULE_RISK_ORDER = {"low": 0, "medium": 1, "high": 2}


def mapping_ir_risk(mapping_ir: Any, *, mapping_type: Any = None) -> str:
    contract = mapping_ir if isinstance(mapping_ir, dict) else {}
    normalized_mapping_type = str(
        mapping_type or contract.get("mapping_type") or "unknown"
    ).strip().lower()
    execution_plan = (
        contract.get("execution_plan")
        if isinstance(contract.get("execution_plan"), list)
        else []
    )
    if (
        normalized_mapping_type == "identity"
        and len(execution_plan) == 1
        and isinstance(execution_plan[0], dict)
        and str(
            execution_plan[0].get("type")
            or execution_plan[0].get("node_subtype")
            or execution_plan[0].get("step_type")
            or ""
        ).strip().lower()
        in {"type_cast", "cast"}
        and str(
            (execution_plan[0].get("params") or {}).get("target_type")
            or (execution_plan[0].get("params") or {}).get("targetType")
            or ""
        ).strip().lower()
        in {"string", "str", "varchar", "text"}
    ):
        # Converting a confirmed numeric identity to its string RID is a
        # lossless wire-format bridge, not a business transformation.
        return "low"
    step_risks = [
        MAPPING_RULE_RISK_BY_STEP.get(
            str(
                step.get("type")
                or step.get("node_subtype")
                or step.get("step_type")
                or ""
            ).strip().lower(),
            "medium",
        )
        for step in execution_plan
        if isinstance(step, dict)
    ]
    return max(
        step_risks
        or [MAPPING_RULE_RISK_BY_STEP.get(normalized_mapping_type, "medium")],
        key=lambda item: MAPPING_RULE_RISK_ORDER.get(item, 1),
    )


def mapping_ir_requires_dry_run(mapping_ir: Any, *, mapping_type: Any = None) -> bool:
    return mapping_ir_risk(mapping_ir, mapping_type=mapping_type) in {"medium", "high"}


# 「样本读不到」的两种**数据条件**绑定状态（`mapping_rule_canvas_service` 诊断产出的词表）：
# 源表本身没有数据行、或源表有 Schema 但当前没有可读的持久化行。它们描述的是**数据现状**，
# 不是规则/绑定错误，所以只提示不阻断发布与同步（用户口径 2026-09-21：读取样本有限、
# 样本当前也没法换，数据本身的问题不得拦住发布）。
# 绑定/契约类状态（missing_datasource_id / incomplete_source_binding / source_schema_not_found /
# source_field_not_in_schema / no_matching_persisted_rows）仍然是规则问题，继续阻断。
SAMPLE_DATA_CONDITION_BINDING_STATUSES = frozenset({
    "source_table_empty",
    "missing_persisted_rows",
})


def dry_run_unavailable_due_to_sample_data_condition(summary: Any) -> bool:
    """这次样例试跑是因为「源里没数据可读」才没跑成吗（→ 不阻断，只提示）。"""

    data = summary if isinstance(summary, dict) else {}
    if str(data.get("status") or "").strip().lower() != "not_run":
        return False
    if str(data.get("reason") or "").strip().lower() != "sample_rows_empty":
        return False
    diagnostics = data.get("sample_diagnostics")
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    status = str(diagnostics.get("source_binding_status") or "").strip().lower()
    return status in SAMPLE_DATA_CONDITION_BINDING_STATUSES


def dry_run_insufficient_due_to_sample_condition(summary: Any) -> bool:
    """这次样例试跑是不是"样本值转换不出来，一行都没验证出结果"（→ 不阻断，只提示）。

    2026-11-07 真机（项目 64）：`insufficient` 被门禁一律当成「执行未通过」，
    真机 summary 是 ``{"status":"insufficient","passed_rows":0,"failed_rows":0,
    "skipped_rows":20,"sample_insufficient":true}`` —— **没有一行失败**，
    只是 20 行都因为值转换不成立被跳过（样本问题）。
    这与 `2026-09-21` 口径（"样本问题不阻断、skip 不算 failed、`sample_insufficient`
    只是提示字段"）直接冲突，导致用户/AI 被要求去修一个数据条件问题。
    """

    data = summary if isinstance(summary, dict) else {}
    status = str(data.get("status") or "").strip().lower()
    if status not in {"insufficient", "sample_insufficient"}:
        return False
    try:
        passed_rows = int(data.get("passed_rows") or 0)
        failed_rows = int(data.get("failed_rows") or 0)
        skipped_rows = int(data.get("skipped_rows") or 0)
    except (TypeError, ValueError):
        return False
    return passed_rows == 0 and failed_rows == 0 and (
        bool(data.get("sample_insufficient")) or skipped_rows > 0
    )



def dry_run_uses_untrusted_caller_sample(summary: Any) -> bool:
    """Preview and legacy unbound observations cannot authorize release, including skip exceptions."""
    data = summary if isinstance(summary, dict) else {}
    needs_evidence = (data.get("status") == "passed" or dry_run_unavailable_due_to_sample_data_condition(data)
                      or dry_run_insufficient_due_to_sample_condition(data))
    return mapping_observation_invalidated(data) or (needs_evidence and not mapping_evidence_current(data))


def dry_run_has_sample_data_condition(summary: Any) -> bool:
    """样本为空或全部因值条件跳过，均未证明规则通过，也不构成发布阻断。"""
    return mapping_evidence_current(summary) and (
        dry_run_unavailable_due_to_sample_data_condition(summary)
        or dry_run_insufficient_due_to_sample_condition(summary)
    )


__all__ = [
    "MAPPING_RULE_RISK_BY_STEP",
    "MAPPING_RULE_RISK_ORDER",
    "SAMPLE_DATA_CONDITION_BINDING_STATUSES",
    "dry_run_insufficient_due_to_sample_condition",
    "dry_run_has_sample_data_condition",
    "dry_run_uses_untrusted_caller_sample",
    "dry_run_unavailable_due_to_sample_data_condition",
    "mapping_ir_risk",
    "mapping_ir_requires_dry_run",
]

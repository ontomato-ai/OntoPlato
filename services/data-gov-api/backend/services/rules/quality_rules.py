"""Quality rule presets for data governance.

Provides built-in rule definitions that can be loaded into the
RuleEngine for common data quality scenarios. These cover:

- Data completeness checks
- Data consistency validations
- Data freshness / timeliness
- Schema drift detection
- Row-level validation rules

Each preset is a dictionary that can be parsed by RuleRegistry._parse_rule()
to create a Rule object.
"""

from __future__ import annotations

from typing import Any, Dict, List


# ============================================================================
# Data Completeness Quality Rules
# ============================================================================

COMPLETENESS_RULES: List[Dict[str, Any]] = [
    {
        "rule_id": "quality-null-rate-critical",
        "rule_type": "hard",
        "name": "关键字段空值率阈值",
        "description": "关键字段的空值率超过 50% 时触发硬拦截",
        "condition": "exists(critical_null_pct) AND {critical_null_pct} > 50",
        "condition_schema": {"critical_null_pct": "number"},
        "action": "block_quality_gate",
        "action_params": {
            "reason": "关键字段空值率过高",
            "threshold": 50,
            "severity": "critical",
        },
        "action_schema": {"type": "quality_gate_block"},
        "dimension": "project",
        "priority": 100,
        "tags": ["quality", "completeness", "critical"],
        "version": "1.0.0",
    },
    {
        "rule_id": "quality-null-rate-warning",
        "rule_type": "soft",
        "name": "字段空值率预警",
        "description": "字段空值率超过 30% 时发出质量预警",
        "condition": "exists(null_pct) AND {null_pct} > 30",
        "condition_schema": {"null_pct": "number"},
        "action": "log_quality_warning",
        "action_params": {
            "reason": "字段空值率偏高",
            "threshold": 30,
            "severity": "warning",
        },
        "action_schema": {"type": "quality_warning"},
        "dimension": "project",
        "priority": 80,
        "tags": ["quality", "completeness", "warning"],
        "version": "1.0.0",
    },
    {
        "rule_id": "quality-required-field-missing",
        "rule_type": "hard",
        "name": "必填字段缺失检测",
        "description": "检测必填字段是否完全缺失（空值率 >= 100%）",
        "condition": "exists(null_pct) AND {null_pct} >= 100",
        "condition_schema": {"null_pct": "number"},
        "action": "block_quality_gate",
        "action_params": {
            "reason": "必填字段完全缺失",
            "threshold": 100,
            "severity": "critical",
        },
        "action_schema": {"type": "quality_gate_block"},
        "dimension": "project",
        "priority": 110,
        "tags": ["quality", "completeness", "blocking"],
        "version": "1.0.0",
    },
]

# ============================================================================
# Consistency Quality Rules
# ============================================================================

CONSISTENCY_RULES: List[Dict[str, Any]] = [
    {
        "rule_id": "quality-duplicate-rate",
        "rule_type": "soft",
        "name": "重复数据检测",
        "description": "重复行占比超过 10% 时发出质量预警",
        "condition": "exists(duplicate_pct) AND {duplicate_pct} > 10",
        "condition_schema": {"duplicate_pct": "number"},
        "action": "log_quality_warning",
        "action_params": {
            "reason": "数据重复率偏高",
            "threshold": 10,
            "severity": "warning",
        },
        "action_schema": {"type": "quality_warning"},
        "dimension": "project",
        "priority": 85,
        "tags": ["quality", "consistency", "warning"],
        "version": "1.0.0",
    },
    {
        "rule_id": "quality-type-mismatch",
        "rule_type": "hard",
        "name": "数据类型不匹配检测",
        "description": "字段类型与 schema 定义不匹配时触发拦截",
        "condition": "exists(type_mismatch_count) AND {type_mismatch_count} > 0",
        "condition_schema": {"type_mismatch_count": "number"},
        "action": "block_quality_gate",
        "action_params": {
            "reason": "数据类型不匹配",
            "severity": "critical",
        },
        "action_schema": {"type": "quality_gate_block"},
        "dimension": "project",
        "priority": 95,
        "tags": ["quality", "consistency", "blocking"],
        "version": "1.0.0",
    },
]

# ============================================================================
# Freshness / Timeliness Quality Rules
# ============================================================================

FRESHNESS_RULES: List[Dict[str, Any]] = [
    {
        "rule_id": "quality-stale-data-warning",
        "rule_type": "soft",
        "name": "数据过期预警",
        "description": "数据最后更新超过 7 天时发出预警",
        "condition": "exists(days_since_update) AND {days_since_update} > 7",
        "condition_schema": {"days_since_update": "number"},
        "action": "log_quality_warning",
        "action_params": {
            "reason": "数据超过 7 天未更新",
            "threshold": 7,
            "severity": "warning",
        },
        "action_schema": {"type": "quality_warning"},
        "dimension": "project",
        "priority": 70,
        "tags": ["quality", "freshness", "warning"],
        "version": "1.0.0",
    },
    {
        "rule_id": "quality-critically-stale",
        "rule_type": "hard",
        "name": "数据严重过期拦截",
        "description": "数据最后更新超过 30 天时触发硬拦截",
        "condition": "exists(days_since_update) AND {days_since_update} > 30",
        "condition_schema": {"days_since_update": "number"},
        "action": "block_quality_gate",
        "action_params": {
            "reason": "数据超过 30 天未更新",
            "threshold": 30,
            "severity": "critical",
        },
        "action_schema": {"type": "quality_gate_block"},
        "dimension": "project",
        "priority": 90,
        "tags": ["quality", "freshness", "blocking"],
        "version": "1.0.0",
    },
]

# ============================================================================
# Schema Drift Quality Rules
# ============================================================================

SCHEMA_DRIFT_RULES: List[Dict[str, Any]] = [
    {
        "rule_id": "quality-schema-column-removed",
        "rule_type": "hard",
        "name": "Schema 列删除检测",
        "description": "检测到已有列被删除时触发拦截",
        "condition": "exists(removed_columns) AND length({removed_columns}) > 0",
        "condition_schema": {"removed_columns": "array"},
        "action": "block_quality_gate",
        "action_params": {
            "reason": "Schema 发生列删除（破坏性变更）",
            "severity": "critical",
        },
        "action_schema": {"type": "quality_gate_block"},
        "dimension": "project",
        "priority": 105,
        "tags": ["quality", "schema", "blocking"],
        "version": "1.0.0",
    },
    {
        "rule_id": "quality-schema-type-changed",
        "rule_type": "soft",
        "name": "Schema 列类型变更预警",
        "description": "检测到列类型变更时发出预警",
        "condition": "exists(type_changed_columns) AND length({type_changed_columns}) > 0",
        "condition_schema": {"type_changed_columns": "array"},
        "action": "log_quality_warning",
        "action_params": {
            "reason": "Schema 发生列类型变更",
            "severity": "warning",
        },
        "action_schema": {"type": "quality_warning"},
        "dimension": "project",
        "priority": 75,
        "tags": ["quality", "schema", "warning"],
        "version": "1.0.0",
    },
]

# ============================================================================
# Value Range Quality Rules
# ============================================================================

VALUE_RANGE_RULES: List[Dict[str, Any]] = [
    {
        "rule_id": "quality-out-of-range",
        "rule_type": "soft",
        "name": "数值越界检测",
        "description": "数值列出现超出预期范围的值时发出预警",
        "condition": "exists(out_of_range_pct) AND {out_of_range_pct} > 5",
        "condition_schema": {"out_of_range_pct": "number"},
        "action": "log_quality_warning",
        "action_params": {
            "reason": "数值越界比例偏高",
            "threshold": 5,
            "severity": "warning",
        },
        "action_schema": {"type": "quality_warning"},
        "dimension": "project",
        "priority": 78,
        "tags": ["quality", "range", "warning"],
        "version": "1.0.0",
    },
    {
        "rule_id": "quality-unexpected-enum",
        "rule_type": "soft",
        "name": "枚举值异常检测",
        "description": "枚举列出现预期外取值时发出预警",
        "condition": "exists(unexpected_enum_pct) AND {unexpected_enum_pct} > 1",
        "condition_schema": {"unexpected_enum_pct": "number"},
        "action": "log_quality_warning",
        "action_params": {
            "reason": "枚举字段出现非预期值",
            "threshold": 1,
            "severity": "warning",
        },
        "action_schema": {"type": "quality_warning"},
        "dimension": "project",
        "priority": 76,
        "tags": ["quality", "enum", "warning"],
        "version": "1.0.0",
    },
]

# ============================================================================
# Gate / Orchestration Rules
# ============================================================================

GATE_RULES: List[Dict[str, Any]] = [
    {
        "rule_id": "quality-gate-overall-threshold",
        "rule_type": "gate",
        "name": "总体质量评分门禁",
        "description": "总体质量评分低于阈值时阻止后续流程",
        "condition": "exists(overall_score) AND {overall_score} < 70",
        "condition_schema": {"overall_score": "number"},
        "action": "block_quality_gate",
        "action_params": {
            "reason": "总体质量评分不达标",
            "threshold": 70,
            "severity": "critical",
        },
        "action_schema": {"type": "quality_gate_block"},
        "dimension": "project",
        "priority": 120,
        "tags": ["quality", "gate", "blocking"],
        "version": "1.0.0",
    },
    {
        "rule_id": "quality-gate-human-review",
        "rule_type": "gate",
        "name": "高风险变更人工复核提示",
        "description": "高风险操作（如 schema 变更）需要在结果中提示人工复核要点",
        "condition": "exists(risk_level) AND {risk_level} == 'high'",
        "condition_schema": {"risk_level": "string"},
        "action": "require_human_review",
        "action_params": {
            "reason": "高风险操作需要人工复核",
            "review_type": "quality_gate_review",
        },
        "action_schema": {"type": "human_gate"},
        "dimension": "project",
        "priority": 115,
        "tags": ["quality", "gate", "human_review"],
        "version": "1.0.0",
    },
]

# ============================================================================
# Aggregated presets by category
# ============================================================================

ALL_QUALITY_RULES: List[Dict[str, Any]] = (
    COMPLETENESS_RULES
    + CONSISTENCY_RULES
    + FRESHNESS_RULES
    + SCHEMA_DRIFT_RULES
    + VALUE_RANGE_RULES
    + GATE_RULES
)

QUALITY_RULE_PRESETS: Dict[str, List[Dict[str, Any]]] = {
    "completeness": COMPLETENESS_RULES,
    "consistency": CONSISTENCY_RULES,
    "freshness": FRESHNESS_RULES,
    "schema_drift": SCHEMA_DRIFT_RULES,
    "value_range": VALUE_RANGE_RULES,
    "gate": GATE_RULES,
    "all": ALL_QUALITY_RULES,
}


def get_quality_rules_for_stage(stage: str) -> List[Dict[str, Any]]:
    """Return quality rule presets appropriate for a given pipeline stage.

    Args:
        stage: Pipeline stage identifier (e.g., 'data_access', 'mapping_rule_design')

    Returns:
        List of rule dicts to be loaded into the RuleEngine
    """
    stage = (stage or "").lower()

    if "access" in stage or "source" in stage:
        return COMPLETENESS_RULES + CONSISTENCY_RULES + FRESHNESS_RULES
    if "quality" in stage:
        return ALL_QUALITY_RULES
    if "ontology" in stage or "modeling" in stage:
        return CONSISTENCY_RULES + SCHEMA_DRIFT_RULES
    if "knowledge" in stage or "extraction" in stage:
        return COMPLETENESS_RULES + CONSISTENCY_RULES
    if "publish" in stage or "release" in stage:
        return GATE_RULES + SCHEMA_DRIFT_RULES

    # Default: all quality rules
    return ALL_QUALITY_RULES

"""Deterministic downstream-readiness investigations for governed data sources.

The Harness Agent decides which facts need investigation.  This module only
validates those requests and executes them against already-authorized rows or
through connector-owned, read-only aggregate queries.  It never receives or
returns datasource credentials and never executes model-supplied SQL.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any


INVESTIGATION_CONTRACT = "data_quality_investigations/v1"
SUPPORTED_INVESTIGATION_KINDS = {
    "key_candidate",
    "functional_dependency",
    "grain_uniqueness",
    "referential_integrity",
    "join_cardinality",
    "domain_distribution",
    "value_pattern",
    "temporal_consistency",
    "text_profile",
}
# 曾经还有一个 `relationship_materialization`（平台侧把连接链上各表数据拉进来做行集 join，
# 再渲染两端 ID）。**2026-09-17 停役**：① 它要回答的问题在执行面已有一份更好的实现（data-sync
# `_relation_requires_external_context` + 数据面批量桥接查询，读的是真实数据、SQL 下推）；
# ② 平台侧只读受控样本，结论系统性偏悲观（对端行不在样本里就报 unmatched）；
# ③ 三条执行路径都**故意**没实现它（文件源注释写明缺安全下推；在线源 `LIVE_PUSHDOWN_KINDS` 排除）。
# 文件源（全量入库、却完全没有跨表关系检查）的真实缺口另立需求，见
# docs/lessons/decisions.md「文件源跨表关系检查（已登记未实现）」——方向是在 `datasource_rows`
# 上按同一份 `relation_fetch_spec` 做跨表 SQL 下推，**不是**复活这条 Python 行集 join。
LIVE_PUSHDOWN_KINDS = SUPPORTED_INVESTIGATION_KINDS - {
    "value_pattern",
}
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_QUALIFIED_FIELD = re.compile(r"\b([A-Za-z_][A-Za-z0-9_$]*)\.([A-Za-z_][A-Za-z0-9_$]*)\b")
_FIELD_EQUALITY = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_$]*)\.([A-Za-z_][A-Za-z0-9_$]*)\s*=\s*"
    r"([A-Za-z_][A-Za-z0-9_$]*)\.([A-Za-z_][A-Za-z0-9_$]*)\s*$"
)
_LITERAL_EQUALITY = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_$]*)\.([A-Za-z_][A-Za-z0-9_$]*)\s*=\s*(.+?)\s*$"
)
_IS_NOT_NULL = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_$]*)\.([A-Za-z_][A-Za-z0-9_$]*)\s+IS\s+NOT\s+NULL\s*$",
    re.IGNORECASE,
)


def _as_fields(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(
        str(item).strip() for item in value if str(item or "").strip()
    ))


def _as_row_filters(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, Mapping)]


def _is_empty(value: Any) -> bool:
    """空值判定：唯一实现在 `relation_fetch_spec.is_blank_value`（两种读取模式共用一把尺子）。"""

    from services.relation_fetch_spec import is_blank_value

    return is_blank_value(value)


def _expectation_evidence(value: Any) -> dict[str, str]:
    if not isinstance(value, Mapping):
        return {}
    normalized = {
        key: str(value.get(key) or "").strip()
        for key in ("source_type", "source_ref", "expectation")
    }
    if not all(normalized.values()):
        return {}
    source_ref = normalized["source_ref"]
    reference_kind, separator, reference_value = source_ref.partition(":")
    if (
        separator != ":"
        or reference_kind.casefold()
        not in {"rule", "schema", "document", "message", "mapping", "knowledge"}
        or not reference_value.strip()
    ):
        return {}
    return normalized


def _marker(values: Sequence[Any]) -> str:
    return json.dumps(list(values), ensure_ascii=False, sort_keys=False, default=str)


def _display_key(values: Sequence[Any]) -> str:
    return " + ".join(str(value) for value in values)


def _relationship_investigation_is_governed(investigation: Mapping[str, Any]) -> bool:
    """Return whether a relationship has been adopted as a quality fact."""

    source = str(investigation.get("source") or "").strip()
    relationship_key = str(investigation.get("relationship_key") or "").strip()
    return source == "saved_ontology_relationship" or bool(relationship_key)


def _unconfirmed_relationship_result(
    investigation: Mapping[str, Any],
    *,
    kind: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    return {
        "kind": kind,
        "relationship_key": str(investigation.get("relationship_key") or "").strip() or None,
        "status": "not_checked",
        "scan_scope": "unknown",
        "evidence_gap": "关系候选尚未被 Agent 采纳或保存为本体关系，未纳入源数据质量问题。",
    }, []


def _table_fields(rows: Sequence[Mapping[str, Any]]) -> set[str]:
    return {str(key) for row in rows for key in row.keys()}


_INVESTIGATION_CONTEXT_KEYS = (
    "kind",
    "table_name",
    "field_name",
    "key_fields",
    "determinant_fields",
    "dependent_fields",
    "business_object",
    "from_table",
    "from_fields",
    "to_table",
    "to_fields",
    "from_filters",
    "to_filters",
    "relationship_key",
    "start_field",
    "end_field",
    "pattern",
    "expected_cardinality",
    "required",
    "source",
    "reason",
    "expectation_evidence",
)


def _with_investigation_context(
    result: Mapping[str, Any],
    investigation: Mapping[str, Any],
) -> dict[str, Any]:
    """Keep the location of an aggregate result beside its metrics.

    Aggregate checks used to return only ``kind/status/metrics``. That made a
    successful business-key check unusable by report assembly because the
    result no longer identified the table or fields it checked. Copy only the
    bounded request metadata needed for evidence correlation; do not echo row
    data or executable query details.
    """

    enriched = dict(result)
    for key in _INVESTIGATION_CONTEXT_KEYS:
        value = investigation.get(key)
        if value not in (None, "", [], {}):
            enriched.setdefault(key, value)
    return enriched


def _required_refs(investigation: Mapping[str, Any]) -> dict[str, list[str]]:
    kind = str(investigation.get("kind") or "").strip()
    if kind in {"key_candidate", "grain_uniqueness"}:
        return {str(investigation.get("table_name") or "").strip(): _as_fields(investigation.get("key_fields"))}
    if kind == "functional_dependency":
        return {
            str(investigation.get("table_name") or "").strip(): [
                *_as_fields(investigation.get("determinant_fields")),
                *_as_fields(investigation.get("dependent_fields")),
            ]
        }
    if kind in {"domain_distribution", "value_pattern", "text_profile"}:
        return {
            str(investigation.get("table_name") or "").strip(): [
                str(investigation.get("field_name") or "").strip()
            ]
        }
    if kind == "temporal_consistency":
        return {
            str(investigation.get("table_name") or "").strip(): [
                str(investigation.get("start_field") or "").strip(),
                str(investigation.get("end_field") or "").strip(),
            ]
        }
    if kind in {"referential_integrity", "join_cardinality"}:
        refs: dict[str, list[str]] = defaultdict(list)
        from_table = str(investigation.get("from_table") or "").strip()
        to_table = str(investigation.get("to_table") or "").strip()
        refs[from_table].extend(
            _as_fields(investigation.get("from_fields"))
        )
        refs[to_table].extend(
            _as_fields(investigation.get("to_fields"))
        )
        refs[from_table].extend(
            str(item.get("field_name") or "").strip()
            for item in _as_row_filters(investigation.get("from_filters"))
        )
        refs[to_table].extend(
            str(item.get("field_name") or "").strip()
            for item in _as_row_filters(investigation.get("to_filters"))
        )
        rule = investigation.get("relationship_rule")
        if isinstance(rule, Mapping):
            for condition in _parse_relationship_conditions(rule.get("join_condition")):
                if str(condition.get("operator") or "") in {"literal_eq", "is_not_null"}:
                    refs[str(condition.get("left_table") or "")].append(
                        str(condition.get("left_field") or "")
                    )
        return {
            table_name: list(dict.fromkeys(fields))
            for table_name, fields in refs.items()
        }
    return {}


def _validate_investigation(
    investigation: Mapping[str, Any],
    available_fields: Mapping[str, set[str]],
) -> dict[str, Any] | None:
    kind = str(investigation.get("kind") or "").strip()
    if kind not in SUPPORTED_INVESTIGATION_KINDS:
        return {
            "kind": kind or "unknown",
            "status": "invalid",
            "message": f"不支持的质量调查类型：{kind or '空'}",
        }
    if kind in {"value_pattern", "temporal_consistency"} and not _expectation_evidence(
        investigation.get("expectation_evidence")
    ):
        return {
            "kind": kind,
            "status": "invalid",
            "message": "值格式和时间先后调查必须提供可回读的规则依据引用。",
        }
    for filter_key in ("from_filters", "to_filters"):
        for item in _as_row_filters(investigation.get(filter_key)):
            operator = str(item.get("operator") or "").strip()
            if operator not in {"eq", "not_eq", "is_null", "is_not_null"}:
                return {
                    "kind": kind,
                    "status": "invalid",
                    "message": f"不支持的结构化过滤操作：{operator or '空'}",
                }
            if operator in {"eq", "not_eq"} and "value" not in item:
                return {
                    "kind": kind,
                    "status": "invalid",
                    "message": f"结构化过滤 {operator} 缺少比较值。",
                }
    refs = _required_refs(investigation)
    missing_tables = [table for table in refs if not table or table not in available_fields]
    missing_fields = [
        field
        for table, fields in refs.items()
        for field in fields
        if not field or field not in available_fields.get(table, set())
    ]
    if missing_tables or missing_fields or any(not fields for fields in refs.values()):
        return {
            "kind": kind,
            "status": "invalid",
            "missing_tables": list(dict.fromkeys(missing_tables)),
            "missing_fields": list(dict.fromkeys(missing_fields)),
            "message": "调查引用的表或字段不存在，未执行扫描。",
        }
    if kind in {"referential_integrity", "join_cardinality"}:
        if len(_as_fields(investigation.get("from_fields"))) != len(_as_fields(investigation.get("to_fields"))):
            return {
                "kind": kind,
                "status": "invalid",
                "message": "关系两端字段数量必须一致。",
            }
    return None


def _strip_relationship_literal(value: Any) -> str:
    literal = str(value or "").strip()
    if len(literal) >= 2 and literal[0] == literal[-1] and literal[0] in {"'", '"'}:
        quote = literal[0]
        return literal[1:-1].replace(quote * 2, quote)
    return literal


def _parse_relationship_conditions(value: Any) -> list[dict[str, Any]]:
    """连接条件解析：唯一实现已收口到 `services.relation_fetch_spec.parse_relation_conditions`
    （2026-09-17 第一步收口）。

    本函数只做「形状适配」：把共享实现的 `hops/filters/not_null` 摊平成调查侧原来用的
    `operator` 列表（`literal_eq` 的 `table/field` → `left_table/left_field`），
    解析词表（`field_eq`/`literal_eq`/`is_not_null`，与 data-sync IR 对齐）只有一份。
    """

    from services.relation_fetch_spec import parse_relation_conditions

    parsed = parse_relation_conditions({"join_condition": value})
    conditions: list[dict[str, Any]] = []
    for item in parsed.get("items") or []:
        operator = str(item.get("operator") or "field_eq")
        if operator == "field_eq":
            conditions.append(dict(item))
        elif operator == "is_not_null":
            conditions.append({
                "operator": "is_not_null",
                "left_table": item.get("table"),
                "left_field": item.get("field"),
            })
        elif operator == "literal_eq":
            conditions.append({
                "operator": "literal_eq",
                "left_table": item.get("table"),
                "left_field": item.get("field"),
                "literal": item.get("literal"),
            })
    return conditions


def _resolution_options() -> list[dict[str, str]]:
    return [
        {"action": "repair_source_identity", "label": "修复源数据或补充权威主数据", "description": "保证同一业务身份只对应一个真实对象，并保留原始数据用于审计。"},
        {"action": "revise_identity_rule", "label": "重新定义业务身份", "description": "基于业务依据调整单字段或组合身份，并重新执行全量验证。"},
        {"action": "filter_object_materialization", "label": "对象物化时排除冲突身份", "description": "保留原始行，只排除冲突对象及引用它们的关系。"},
        {"action": "skip_object_materialization", "label": "暂不发布该对象实例", "description": "保留对象概念和质量依据，待身份稳定后再发布实例。"},
    ]


def _functional_dependency_from_rows(
    rows: Sequence[Mapping[str, Any]],
    investigation: Mapping[str, Any],
    scan_scope: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    determinant_fields = _as_fields(investigation.get("determinant_fields"))
    dependent_fields = _as_fields(investigation.get("dependent_fields"))
    grouped: dict[str, dict[str, Any]] = {}
    for row_number, row in enumerate(rows, start=1):
        determinant = [row.get(field) for field in determinant_fields]
        if any(_is_empty(value) for value in determinant):
            continue
        marker = _marker(determinant)
        group = grouped.setdefault(marker, {
            "values": determinant,
            "rows": [],
            "dependents": {field: {} for field in dependent_fields},
        })
        group["rows"].append(row_number)
        for field in dependent_fields:
            value = row.get(field)
            if _is_empty(value):
                continue
            group["dependents"][field].setdefault(_marker([value]), value)
    violating = [
        group for group in grouped.values()
        if any(len(values) > 1 for values in group["dependents"].values())
    ]
    affected_rows = sum(len(group["rows"]) for group in violating)
    examples = [
        {
            "identity_values": dict(zip(determinant_fields, group["values"])),
            "sample_rows": group["rows"][:10],
            "conflicting_fields": [
                {"field_name": field, "values": list(values.values())[:10]}
                for field, values in group["dependents"].items()
                if len(values) > 1
            ],
        }
        for group in violating[:10]
    ]
    metrics = {
        "row_count": len(rows),
        "distinct_determinant_count": len(grouped),
        "violating_determinant_count": len(violating),
        "affected_row_count": affected_rows,
    }
    item = {
        "kind": "functional_dependency",
        "status": "issues_found" if violating else "passed",
        "scan_scope": scan_scope,
        "reason": str(investigation.get("reason") or "").strip(),
        "metrics": metrics,
        "examples": examples,
    }
    if not violating:
        return item, []
    table_name = str(investigation.get("table_name") or "").strip()
    business_object = str(investigation.get("business_object") or "").strip()
    identity_issue = bool(business_object)
    sample_values = [_display_key(group["values"]) for group in violating[:10]]
    issue = {
        "title": (
            f"{business_object}候选业务身份存在冲突"
            if identity_issue else "字段函数依赖存在冲突"
        ),
        "issue_kind": "identity_conflict" if identity_issue else "functional_dependency_violation",
        "dimension": "identifiability" if identity_issue else "consistency",
        "severity": "high",
        "issue_scope": "field",
        "table_name": table_name,
        "field_name": ", ".join(determinant_fields),
        "scan_scope": scan_scope,
        "sample_size": len(rows),
        "sample_rows": list(dict.fromkeys(row for example in examples for row in example["sample_rows"]))[:10],
        "sample_values": sample_values,
        "affected_count": len(violating),
        "affected_row_count": affected_rows,
        "description": (
            f"表「{table_name}」中 {len(violating)} 组「{' + '.join(determinant_fields)}」"
            f"对应互相冲突的「{'、'.join(dependent_fields)}」，涉及 {affected_rows} 行；"
            f"示例身份：{'、'.join(sample_values[:3])}。"
        ),
        "cause": "源数据不满足候选业务身份或字段间的函数依赖。",
        "impact": "后续可能错误合并对象、覆盖属性或生成错误关系。",
        "recommendation": "修复源数据、补充权威主数据，或基于业务依据重新定义身份和字段归属。",
        "conflict_examples": examples,
    }
    if identity_issue:
        issue["resolution_options"] = _resolution_options()
    return item, [issue]


def _key_investigation_from_rows(
    rows: Sequence[Mapping[str, Any]],
    investigation: Mapping[str, Any],
    scan_scope: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    kind = str(investigation.get("kind") or "")
    fields = _as_fields(investigation.get("key_fields"))
    groups: dict[str, dict[str, Any]] = {}
    empty_rows: list[int] = []
    for row_number, row in enumerate(rows, start=1):
        values = [row.get(field) for field in fields]
        if any(_is_empty(value) for value in values):
            empty_rows.append(row_number)
            continue
        group = groups.setdefault(_marker(values), {"values": values, "rows": []})
        group["rows"].append(row_number)
    duplicates = [group for group in groups.values() if len(group["rows"]) > 1]
    affected_rows = sum(len(group["rows"]) for group in duplicates)
    metrics = {
        "row_count": len(rows),
        "empty_key_row_count": len(empty_rows),
        "duplicate_group_count": len(duplicates),
        "duplicate_row_count": affected_rows,
    }
    item = {
        "kind": kind,
        "status": "issues_found" if empty_rows or duplicates else "passed",
        "scan_scope": scan_scope,
        "metrics": metrics,
        "examples": [
            {"key_values": dict(zip(fields, group["values"])), "sample_rows": group["rows"][:10]}
            for group in duplicates[:10]
        ],
    }
    issues: list[dict[str, Any]] = []
    table_name = str(investigation.get("table_name") or "")
    if duplicates:
        issues.append({
            "title": "业务粒度存在重复" if kind == "grain_uniqueness" else "候选键存在重复",
            "issue_kind": "duplicate_business_grain" if kind == "grain_uniqueness" else "duplicate_candidate_key",
            "dimension": "uniqueness",
            "severity": "high",
            "issue_scope": "field",
            "table_name": table_name,
            "field_name": ", ".join(fields),
            "scan_scope": scan_scope,
            "sample_size": len(rows),
            "sample_rows": list(dict.fromkeys(row for group in duplicates for row in group["rows"]))[:10],
            "sample_values": [_display_key(group["values"]) for group in duplicates[:10]],
            "affected_count": len(duplicates),
            "affected_row_count": affected_rows,
            "description": f"表「{table_name}」在组合字段「{' + '.join(fields)}」上发现 {len(duplicates)} 组重复粒度。",
            "recommendation": "确认业务粒度和唯一键，修复重复事实或调整组合键定义。",
        })
    if empty_rows:
        issues.append({
            "title": "候选键存在空值",
            "issue_kind": "empty_candidate_key",
            "dimension": "identifiability",
            "severity": "high",
            "issue_scope": "field",
            "table_name": table_name,
            "field_name": ", ".join(fields),
            "scan_scope": scan_scope,
            "sample_size": len(rows),
            "sample_rows": empty_rows[:10],
            "affected_count": len(empty_rows),
            "affected_row_count": len(empty_rows),
            "description": f"表「{table_name}」有 {len(empty_rows)} 行无法形成完整候选键。",
            "recommendation": "补齐关键字段，或基于业务依据选择其他稳定身份字段。",
        })
    return item, issues


def _referential_from_rows(
    rows_by_table: Mapping[str, Sequence[Mapping[str, Any]]],
    investigation: Mapping[str, Any],
    scan_scope: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not _relationship_investigation_is_governed(investigation):
        return _unconfirmed_relationship_result(
            investigation,
            kind="referential_integrity",
        )
    from_table = str(investigation.get("from_table") or "")
    to_table = str(investigation.get("to_table") or "")
    from_fields = _as_fields(investigation.get("from_fields"))
    to_fields = _as_fields(investigation.get("to_fields"))
    raw_source_rows = list(rows_by_table.get(from_table, []))
    raw_target_rows = list(rows_by_table.get(to_table, []))
    source_rows, filtered_source_count = _relationship_scoped_rows(
        raw_source_rows,
        investigation=investigation,
        table_name=from_table,
    )
    target_rows, filtered_target_count = _relationship_scoped_rows(
        raw_target_rows,
        investigation=investigation,
        table_name=to_table,
    )
    target_keys = {
        _marker([row.get(field) for field in to_fields])
        for row in target_rows
        if not any(_is_empty(row.get(field)) for field in to_fields)
    }
    orphans: list[dict[str, Any]] = []
    blank_rows: list[dict[str, Any]] = []
    for row_number, row in enumerate(source_rows, start=1):
        values = [row.get(field) for field in from_fields]
        if any(_is_empty(value) for value in values):
            blank_rows.append({"values": values, "row_number": row_number})
            continue
        if _marker(values) not in target_keys:
            orphans.append({"values": values, "row_number": row_number})
    blank_is_issue = not (
        str(investigation.get("source") or "") == "saved_ontology_relationship"
        and not bool(investigation.get("required"))
    )
    item = {
        "kind": "referential_integrity",
        "relationship_key": str(investigation.get("relationship_key") or "").strip() or None,
        "status": "issues_found" if orphans or (blank_rows and blank_is_issue) else "passed",
        "scan_scope": scan_scope,
        "required": bool(investigation.get("required")),
        "blank_is_issue": blank_is_issue,
        "metrics": {
            "source_row_count": len(source_rows),
            "raw_source_row_count": len(raw_source_rows),
            "filtered_row_count": filtered_source_count,
            "filtered_target_row_count": filtered_target_count,
            "target_key_count": len(target_keys),
            "orphan_row_count": len(orphans),
            "blank_join_count": len(blank_rows),
        },
    }
    issues: list[dict[str, Any]] = []
    if blank_rows and blank_is_issue:
        issues.append({
            "title": "关系连接字段为空",
            "issue_kind": "blank_relationship_key",
            "relationship_key": item["relationship_key"],
            "dimension": "consistency",
            "severity": "medium",
            "issue_scope": "field",
            "table_name": from_table,
            "field_name": ", ".join(from_fields),
            "scan_scope": scan_scope,
            "sample_size": len(source_rows),
            "sample_rows": [item["row_number"] for item in blank_rows[:10]],
            "sample_values": [_display_key(item["values"]) for item in blank_rows[:10]],
            "affected_count": len(blank_rows),
            "affected_row_count": len(blank_rows),
            "description": f"表「{from_table}」有 {len(blank_rows)} 行缺少关系连接字段，无法建立「{to_table}」关系。",
            "recommendation": "确认该关系是否允许为空；如果不允许，请补齐连接字段或在本体关系规则中明确可选关系。",
        })
    if orphans:
        issues.append({
            "title": "关系引用存在对端找不到的记录",
            "issue_kind": "orphan_reference",
            "relationship_key": item["relationship_key"],
            "dimension": "consistency",
            "severity": "high",
            "issue_scope": "field",
            "table_name": from_table,
            "field_name": ", ".join(from_fields),
            "scan_scope": scan_scope,
            "sample_size": len(source_rows),
            "sample_rows": [item["row_number"] for item in orphans[:10]],
            "sample_values": [_display_key(item["values"]) for item in orphans[:10]],
            "affected_count": len(orphans),
            "affected_row_count": len(orphans),
            "description": f"表「{from_table}」有 {len(orphans)} 行在「{to_table}」中找不到对应的记录。",
            "recommendation": "修复外键值、补齐目标主数据，或在关系物化时明确排除孤儿记录。",
        })
    if not issues:
        return item, []
    return item, issues


def _relationship_scoped_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    investigation: Mapping[str, Any],
    table_name: str,
) -> tuple[list[Mapping[str, Any]], int]:
    from services.relation_fetch_spec import condition_row_matches, parse_relation_conditions

    rule = investigation.get("relationship_rule")
    # 过滤条件（literal_eq / is_not_null）的评价只有一份实现：与行集 join、传播模式共用
    # `condition_row_matches`，条件词表也只有 `parse_relation_conditions` 一份。
    spec = parse_relation_conditions(rule) if isinstance(rule, Mapping) else {}
    filter_key = (
        "from_filters"
        if str(investigation.get("from_table") or "") == table_name
        else "to_filters"
        if str(investigation.get("to_table") or "") == table_name
        else ""
    )
    row_filters = _as_row_filters(investigation.get(filter_key)) if filter_key else []
    scoped = [
        row
        for row in rows
        if condition_row_matches(row, table=table_name, spec=spec)
        and _row_matches_structured_filters(row, row_filters)
    ]
    return scoped, len(rows) - len(scoped)


def _row_matches_structured_filters(
    row: Mapping[str, Any],
    filters: Sequence[Mapping[str, Any]],
) -> bool:
    for item in filters:
        field_name = str(item.get("field_name") or "")
        operator = str(item.get("operator") or "")
        actual = row.get(field_name)
        if operator == "eq" and str(actual) != str(item.get("value")):
            return False
        if operator == "not_eq" and str(actual) == str(item.get("value")):
            return False
        if operator == "is_null" and not _is_empty(actual):
            return False
        if operator == "is_not_null" and _is_empty(actual):
            return False
    return True


def _join_cardinality_from_rows(
    rows_by_table: Mapping[str, Sequence[Mapping[str, Any]]],
    investigation: Mapping[str, Any],
    scan_scope: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not _relationship_investigation_is_governed(investigation):
        return _unconfirmed_relationship_result(
            investigation,
            kind="join_cardinality",
        )
    from_table = str(investigation.get("from_table") or "")
    to_table = str(investigation.get("to_table") or "")
    from_fields = _as_fields(investigation.get("from_fields"))
    to_fields = _as_fields(investigation.get("to_fields"))
    raw_source_rows = list(rows_by_table.get(from_table, []))
    raw_target_rows = list(rows_by_table.get(to_table, []))
    source_rows, filtered_source_count = _relationship_scoped_rows(
        raw_source_rows,
        investigation=investigation,
        table_name=from_table,
    )
    target_rows, filtered_target_count = _relationship_scoped_rows(
        raw_target_rows,
        investigation=investigation,
        table_name=to_table,
    )
    from_counts = Counter(
        _marker([row.get(field) for field in from_fields])
        for row in source_rows
        if not any(_is_empty(row.get(field)) for field in from_fields)
    )
    to_counts = Counter(
        _marker([row.get(field) for field in to_fields])
        for row in target_rows
        if not any(_is_empty(row.get(field)) for field in to_fields)
    )
    from_many = any(value > 1 for value in from_counts.values())
    to_many = any(value > 1 for value in to_counts.values())
    cardinality = (
        "many_to_many" if from_many and to_many
        else "many_to_one" if from_many
        else "one_to_many" if to_many
        else "one_to_one"
    )
    item = {
        "kind": "join_cardinality",
        "relationship_key": str(investigation.get("relationship_key") or "").strip() or None,
        "status": "issues_found" if cardinality == "many_to_many" else "passed",
        "scan_scope": scan_scope,
        "metrics": {
            "source_row_count": len(source_rows),
            "target_row_count": len(target_rows),
            "filtered_source_row_count": filtered_source_count,
            "filtered_target_row_count": filtered_target_count,
            "inferred_cardinality": cardinality,
            "source_duplicate_key_count": sum(1 for value in from_counts.values() if value > 1),
            "target_duplicate_key_count": sum(1 for value in to_counts.values() if value > 1),
            "max_source_fanout": max(from_counts.values(), default=0),
            "max_target_fanout": max(to_counts.values(), default=0),
        },
    }
    if cardinality != "many_to_many":
        return item, []
    return item, [{
        "title": "关系 Join 可能产生多对多扩张",
        "issue_kind": "join_cardinality_risk",
        "relationship_key": item["relationship_key"],
        "dimension": "consistency",
        "severity": "high",
        "issue_scope": "table",
        "table_name": from_table,
        "field_name": ", ".join(from_fields),
        "scan_scope": scan_scope,
        "affected_count": item["metrics"]["source_duplicate_key_count"] + item["metrics"]["target_duplicate_key_count"],
        "description": f"「{from_table}」与「{to_table}」的候选连接键两端都不唯一，直接 Join 可能放大事实记录。",
        "recommendation": "确认真实关系粒度，补充关联表、去重条件或更完整的组合连接键。",
    }]


def _temporal_value(value: Any) -> Any:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)):
        return float(value)
    else:
        text = str(value or "").strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                return float(text)
            except ValueError:
                return None

    # Source files commonly mix ISO timestamps with and without an offset.
    # Treat an offset-less value as UTC and compare all datetime values on the
    # same timeline, avoiding a late scan failure on naive/aware comparisons.
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _single_table_profile(
    rows: Sequence[Mapping[str, Any]],
    investigation: Mapping[str, Any],
    scan_scope: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    kind = str(investigation.get("kind") or "")
    table_name = str(investigation.get("table_name") or "")
    issues: list[dict[str, Any]] = []
    if kind == "temporal_consistency":
        start_field = str(investigation.get("start_field") or "")
        end_field = str(investigation.get("end_field") or "")
        invalid_rows = []
        unparsable_rows = []
        for index, row in enumerate(rows, start=1):
            start = _temporal_value(row.get(start_field))
            end = _temporal_value(row.get(end_field))
            if start is None or end is None:
                if not (_is_empty(row.get(start_field)) and _is_empty(row.get(end_field))):
                    unparsable_rows.append(index)
                continue
            if start > end:
                invalid_rows.append(index)
        metrics = {"row_count": len(rows), "invalid_order_count": len(invalid_rows), "unparsable_row_count": len(unparsable_rows)}
        if invalid_rows:
            issues.append({
                "title": "时间先后顺序存在矛盾", "issue_kind": "temporal_order_violation",
                "dimension": "validity", "severity": "high", "issue_scope": "field",
                "table_name": table_name, "field_name": f"{start_field}, {end_field}",
                "scan_scope": scan_scope, "sample_size": len(rows), "sample_rows": invalid_rows[:10],
                "affected_count": len(invalid_rows), "affected_row_count": len(invalid_rows),
                "description": f"表「{table_name}」有 {len(invalid_rows)} 行的开始时间晚于结束时间。",
                "recommendation": "修正时间字段，或明确业务允许的逆序场景和转换规则。",
            })
    elif kind == "domain_distribution":
        field = str(investigation.get("field_name") or "")
        raw_counts = Counter(str(row.get(field)) for row in rows if not _is_empty(row.get(field)))
        normalized_groups: dict[str, set[str]] = defaultdict(set)
        for raw in raw_counts:
            normalized_groups[raw.strip().casefold()].add(raw)
        variants = [sorted(values) for values in normalized_groups.values() if len(values) > 1]
        metrics = {
            "row_count": len(rows), "distinct_value_count": len(raw_counts),
            "normalized_distinct_value_count": len(normalized_groups),
            "normalized_variant_group_count": len(variants),
            "top_values": [{"value": value, "count": count} for value, count in raw_counts.most_common(20)],
        }
        if variants:
            issues.append({
                "title": "枚举值存在格式漂移", "issue_kind": "domain_value_variants",
                "dimension": "consistency", "severity": "medium", "issue_scope": "field",
                "table_name": table_name, "field_name": field, "scan_scope": scan_scope,
                "sample_size": len(rows), "sample_values": [" / ".join(values) for values in variants[:10]],
                "affected_count": len(variants), "description": f"字段「{table_name}.{field}」存在大小写或首尾空格不同但语义相同的值。",
                "recommendation": "在映射规则中统一空格、大小写和枚举标准值。",
            })
    elif kind == "text_profile":
        field = str(investigation.get("field_name") or "")
        values = [str(row.get(field)) for row in rows if not _is_empty(row.get(field))]
        lengths = [len(value) for value in values]
        metrics = {
            "row_count": len(rows), "non_empty_count": len(values),
            "distinct_value_count": len(set(values)), "min_length": min(lengths, default=0),
            "max_length": max(lengths, default=0),
            "average_length": round(sum(lengths) / len(lengths), 2) if lengths else 0.0,
        }
    elif kind == "value_pattern":
        field = str(investigation.get("field_name") or "")
        pattern_text = str(investigation.get("pattern") or "")
        try:
            pattern = re.compile(pattern_text)
        except re.error as exc:
            return {"kind": kind, "status": "invalid", "scan_scope": scan_scope, "message": f"正则表达式无效：{exc}"}, []
        invalid = [
            (index, str(row.get(field)))
            for index, row in enumerate(rows, start=1)
            if not _is_empty(row.get(field)) and pattern.fullmatch(str(row.get(field))) is None
        ]
        metrics = {"row_count": len(rows), "invalid_value_count": len(invalid)}
        if invalid:
            issues.append({
                "title": "字段值不符合预期格式", "issue_kind": "value_pattern_violation",
                "dimension": "validity", "severity": "medium", "issue_scope": "field",
                "table_name": table_name, "field_name": field, "scan_scope": scan_scope,
                "sample_size": len(rows), "sample_rows": [item[0] for item in invalid[:10]],
                "sample_values": [item[1] for item in invalid[:10]], "affected_count": len(invalid),
                "affected_row_count": len(invalid), "description": f"字段「{table_name}.{field}」有 {len(invalid)} 个值不符合预期格式。",
                "recommendation": "修正源值或在映射规则中增加明确的格式解析。",
            })
    else:
        return {"kind": kind, "status": "invalid", "scan_scope": scan_scope, "message": "调查类型未实现。"}, []
    item = {
        "kind": kind,
        "status": "issues_found" if issues else "passed",
        "scan_scope": scan_scope,
        "metrics": metrics,
    }
    evidence = _expectation_evidence(investigation.get("expectation_evidence"))
    if evidence:
        item["expectation_evidence"] = evidence
        for issue in issues:
            issue["expectation_evidence"] = evidence
    return item, issues


def evaluate_row_investigations(
    *,
    rows_by_table: Mapping[str, Sequence[Mapping[str, Any]]],
    investigations: Sequence[Mapping[str, Any]],
    scan_scope: str,
    schema_by_table: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    available_fields = {
        str(table): (
            {
                str(column.get("name") or column.get("field_name") or "").strip()
                for column in (schema_by_table or {}).get(str(table), {}).get("columns", [])
                if isinstance(column, Mapping)
            }
            | _table_fields(list(rows))
        )
        for table, rows in rows_by_table.items()
    }
    for table, schema in (schema_by_table or {}).items():
        available_fields.setdefault(str(table), set()).update(
            str(column.get("name") or column.get("field_name") or "").strip()
            for column in schema.get("columns", [])
            if isinstance(column, Mapping)
        )
    items: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    for raw in investigations:
        investigation = dict(raw) if isinstance(raw, Mapping) else {}
        invalid = _validate_investigation(investigation, available_fields)
        if invalid:
            items.append(_with_investigation_context(invalid, investigation))
            continue
        kind = str(investigation.get("kind") or "")
        if kind == "functional_dependency":
            item, found = _functional_dependency_from_rows(
                rows_by_table.get(str(investigation.get("table_name") or ""), []), investigation, scan_scope
            )
        elif kind in {"key_candidate", "grain_uniqueness"}:
            item, found = _key_investigation_from_rows(
                rows_by_table.get(str(investigation.get("table_name") or ""), []), investigation, scan_scope
            )
        elif kind == "referential_integrity":
            item, found = _referential_from_rows(rows_by_table, investigation, scan_scope)
        elif kind == "join_cardinality":
            item, found = _join_cardinality_from_rows(rows_by_table, investigation, scan_scope)
        else:
            item, found = _single_table_profile(
                rows_by_table.get(str(investigation.get("table_name") or ""), []), investigation, scan_scope
            )
        items.append(_with_investigation_context(item, investigation))
        issues.extend(found)
    checked_count = sum(item.get("status") in {"passed", "issues_found"} for item in items)
    return {
        "contract": INVESTIGATION_CONTRACT,
        "execution_mode": "persisted_rows_full_scan" if scan_scope == "full" else "authorized_row_scan",
        "scan_scope": scan_scope,
        "requested_count": len(investigations),
        "checked_count": checked_count,
        "not_checked_count": sum(item.get("status") == "not_checked" for item in items),
        "invalid_count": sum(item.get("status") == "invalid" for item in items),
        "items": items,
        "issues": issues,
        "investigation_issues": issues,
    }


def _schema_fields(schema: Mapping[str, Any]) -> set[str]:
    return {
        str(column.get("name") or column.get("field_name") or "").strip()
        for column in schema.get("columns", [])
        if isinstance(column, Mapping)
        and str(column.get("name") or column.get("field_name") or "").strip()
    }


def _quote_identifier(value: str, datasource_type: str) -> str:
    if not _IDENTIFIER.fullmatch(value):
        raise ValueError(f"非法数据源标识符：{value}")
    if datasource_type in {"mysql", "polardb"}:
        return f"`{value}`"
    if datasource_type in {"sqlserver"}:
        return f"[{value}]"
    return f'"{value}"'


def _quote_table(value: str, datasource_type: str) -> str:
    parts = [part for part in str(value or "").split(".") if part]
    if not parts:
        raise ValueError("表名不能为空")
    return ".".join(_quote_identifier(part, datasource_type) for part in parts)


def _literal_sql(value: Any, datasource_type: str) -> str:
    """把确定值安全地写成 SQL 字面量（只允许数字/短字符串，防止注入）。"""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if len(text) > 200:
        text = text[:200]
    escaped = text.replace("'", "''")
    return f"'{escaped}'"


def _row_value(row: Mapping[str, Any], key: str, default: Any = None) -> Any:
    for raw_key, value in row.items():
        if str(raw_key).casefold() == key.casefold():
            return value
    return default


async def _query(connector: Any, sql: str, timeout_seconds: int) -> list[dict[str, Any]]:
    if not sql.lstrip().lower().startswith("select"):
        raise ValueError("质量调查只允许平台生成的 SELECT 查询")
    rows = await asyncio.wait_for(
        connector.execute_query(sql, params=None, limit=100),
        timeout=max(1, int(timeout_seconds)),
    )
    return [dict(row) for row in rows if isinstance(row, Mapping)]


async def _live_functional_dependency(
    connector: Any,
    datasource_type: str,
    investigation: Mapping[str, Any],
    timeout_seconds: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    table_name = str(investigation.get("table_name") or "")
    determinant_fields = _as_fields(investigation.get("determinant_fields"))
    dependent_fields = _as_fields(investigation.get("dependent_fields"))
    quoted_table = _quote_table(table_name, datasource_type)
    quoted_determinants = [_quote_identifier(field, datasource_type) for field in determinant_fields]
    group_sql = ", ".join(quoted_determinants)
    quoted_dependents = [
        _quote_identifier(field, datasource_type) for field in dependent_fields
    ]
    distinct_aliases = [f"dependent_{index}_distinct_count" for index in range(len(dependent_fields))]
    distinct_projections = ", ".join(
        f"COUNT(DISTINCT {field}) AS {alias}"
        for field, alias in zip(quoted_dependents, distinct_aliases)
    )
    violation_condition = " OR ".join(
        f"COUNT(DISTINCT {field}) > 1" for field in quoted_dependents
    )
    grouped_query = (
        f"SELECT {group_sql}, COUNT(*) AS row_count, {distinct_projections} "
        f"FROM {quoted_table} GROUP BY {group_sql} HAVING {violation_condition}"
    )
    aggregate_rows = await _query(
        connector,
        (
            "SELECT COUNT(*) AS violating_determinant_count, "
            "COALESCE(SUM(row_count), 0) AS affected_row_count FROM ("
            f"{grouped_query}"
            ") violating_groups"
        ),
        timeout_seconds,
    )
    aggregate = aggregate_rows[0] if aggregate_rows else {}
    violating_count = int(
        _row_value(aggregate, "violating_determinant_count", 0) or 0
    )
    affected_rows = int(_row_value(aggregate, "affected_row_count", 0) or 0)
    violations: dict[str, dict[str, Any]] = {}
    for row in await _query(connector, grouped_query, timeout_seconds):
        values = [_row_value(row, field) for field in determinant_fields]
        marker = _marker(values)
        violations[marker] = {
            "values": values,
            "row_count": int(_row_value(row, "row_count", 0) or 0),
            "fields": [
                {
                    "field_name": dependent,
                    "distinct_value_count": distinct_count,
                }
                for dependent, alias in zip(dependent_fields, distinct_aliases)
                if (distinct_count := int(_row_value(row, alias, 0) or 0)) > 1
            ],
        }
    item = {
        "kind": "functional_dependency",
        "status": "issues_found" if violating_count else "passed",
        "scan_scope": "full",
        "metrics": {
            "violating_determinant_count": violating_count,
            "affected_row_count": affected_rows,
        },
        "examples": list(violations.values())[:10],
        "examples_truncated": violating_count > len(violations),
    }
    if not violating_count:
        return item, []
    business_object = str(investigation.get("business_object") or "").strip()
    identity_issue = bool(business_object)
    conflict_examples: list[dict[str, Any]] = []
    # 冲突值明细：对前 10 组冲突身份，每组取前 5 个不同取值，
    # 让质量问题卡片能展示「哪个字段、具体哪些值冲突」。
    for violation in list(violations.values())[:10]:
        conflicts: list[dict[str, Any]] = []
        for field_entry in violation.get("fields") or []:
            dependent = str(field_entry.get("field_name") or "").strip()
            if not dependent:
                continue
            values = await _live_distinct_conflict_values(
                connector,
                datasource_type,
                table_name,
                determinant_fields,
                violation.get("values") or [],
                dependent,
                timeout_seconds,
            )
            conflicts.append({"field": dependent, "values": values})
        conflict_examples.append({
            "identity_values": list(violation.get("values") or []),
            "conflicts": conflicts,
        })
    issue = {
        "title": f"{business_object}候选业务身份存在冲突" if identity_issue else "字段函数依赖存在冲突",
        "issue_kind": "identity_conflict" if identity_issue else "functional_dependency_violation",
        "dimension": "identifiability" if identity_issue else "consistency",
        "severity": "high", "issue_scope": "field", "table_name": table_name,
        "field_name": ", ".join(determinant_fields), "scan_scope": "full",
        "dependent_fields": list(dependent_fields),
        "sample_values": [_display_key(item["values"]) for item in list(violations.values())[:10]],
        "conflict_examples": conflict_examples,
        "affected_count": violating_count, "affected_row_count": affected_rows,
        "description": f"数据全量检查发现 {violating_count} 组候选身份或决定字段对应多个冲突值。",
        "recommendation": "修复源数据或基于业务依据调整身份、属性归属和映射规则。",
    }
    if identity_issue:
        issue["resolution_options"] = _resolution_options()
    return item, [issue]


async def _live_distinct_conflict_values(
    connector: Any,
    datasource_type: str,
    table_name: str,
    determinant_fields: Sequence[str],
    determinant_values: Sequence[Any],
    dependent_field: str,
    timeout_seconds: int,
) -> list[str]:
    """按决定字段取值回读依赖字段的前几个不同取值（有界，供冲突明细展示）。"""
    quoted_table = _quote_table(table_name, datasource_type)
    quoted_dependent = _quote_identifier(dependent_field, datasource_type)
    equality = " AND ".join(
        f"{_quote_identifier(field, datasource_type)} = {_literal_sql(value, datasource_type)}"
        for field, value in zip(determinant_fields, determinant_values)
        if value not in (None, "")
    )
    if not equality:
        return []
    sql = (
        f"SELECT DISTINCT {quoted_dependent} AS conflict_value "
        f"FROM {quoted_table} WHERE {equality} "
        f"AND {quoted_dependent} IS NOT NULL LIMIT 6"
    )
    rows = await _query(connector, sql, timeout_seconds)
    return [
        str(_row_value(row, "conflict_value"))
        for row in rows
        if _row_value(row, "conflict_value") not in (None, "")
    ][:5]


def _non_null_condition(fields: Sequence[str], datasource_type: str, *, alias: str = "") -> str:
    prefix = f"{alias}." if alias else ""
    return " AND ".join(
        f"{prefix}{_quote_identifier(field, datasource_type)} IS NOT NULL"
        for field in fields
    )


def _string_expression(field_sql: str, datasource_type: str) -> str:
    if datasource_type in {"mysql", "polardb"}:
        return f"CAST({field_sql} AS CHAR)"
    if datasource_type == "sqlserver":
        return f"CAST({field_sql} AS NVARCHAR(4000))"
    if datasource_type == "oracle":
        return f"CAST({field_sql} AS VARCHAR2(4000))"
    return f"CAST({field_sql} AS TEXT)"


def _live_relationship_scope_clause(
    investigation: Mapping[str, Any],
    *,
    table_name: str,
    datasource_type: str,
    alias: str = "",
) -> str:
    rule = investigation.get("relationship_rule")
    prefix = f"{alias}." if alias else ""
    clauses: list[str] = []
    conditions = (
        _parse_relationship_conditions(rule.get("join_condition"))
        if isinstance(rule, Mapping)
        else []
    )
    for condition in conditions:
        if str(condition.get("left_table") or "") != table_name:
            continue
        operator = str(condition.get("operator") or "")
        field_sql = f"{prefix}{_quote_identifier(str(condition.get('left_field') or ''), datasource_type)}"
        if operator == "is_not_null":
            clauses.append(f"{field_sql} IS NOT NULL")
        elif operator == "literal_eq":
            literal = str(condition.get("literal") or "").replace("'", "''")
            clauses.append(
                f"{_string_expression(field_sql, datasource_type)} = '{literal}'"
            )
    filter_key = (
        "from_filters"
        if str(investigation.get("from_table") or "") == table_name
        else "to_filters"
        if str(investigation.get("to_table") or "") == table_name
        else ""
    )
    for item in _as_row_filters(investigation.get(filter_key)) if filter_key else []:
        field_sql = (
            f"{prefix}{_quote_identifier(str(item.get('field_name') or ''), datasource_type)}"
        )
        operator = str(item.get("operator") or "")
        if operator == "is_null":
            clauses.append(f"{field_sql} IS NULL")
        elif operator == "is_not_null":
            clauses.append(f"{field_sql} IS NOT NULL")
        else:
            literal = str(item.get("value") or "").replace("'", "''")
            comparison = "=" if operator == "eq" else "<>"
            clauses.append(
                f"{_string_expression(field_sql, datasource_type)} {comparison} '{literal}'"
            )
    return " AND ".join(clauses)


async def _live_row_count(
    connector: Any,
    datasource_type: str,
    table_name: str,
    timeout_seconds: int,
    *,
    where_condition: str = "",
) -> int:
    where_sql = f" WHERE {where_condition}" if where_condition else ""
    rows = await _query(
        connector,
        f"SELECT COUNT(*) AS quality_row_count FROM {_quote_table(table_name, datasource_type)}{where_sql}",
        timeout_seconds,
    )
    return int(_row_value(rows[0], "quality_row_count", 0) or 0) if rows else 0


async def _live_key_investigation(
    connector: Any,
    datasource_type: str,
    investigation: Mapping[str, Any],
    timeout_seconds: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    kind = str(investigation.get("kind") or "")
    table_name = str(investigation.get("table_name") or "")
    fields = _as_fields(investigation.get("key_fields"))
    quoted_table = _quote_table(table_name, datasource_type)
    quoted_fields = [_quote_identifier(field, datasource_type) for field in fields]
    group_fields = ", ".join(quoted_fields)
    non_null = _non_null_condition(fields, datasource_type)
    empty_condition = " OR ".join(f"{field} IS NULL" for field in quoted_fields)
    row_count = await _live_row_count(
        connector, datasource_type, table_name, timeout_seconds
    )
    empty_rows = await _query(
        connector,
        f"SELECT COUNT(*) AS empty_key_row_count FROM {quoted_table} WHERE {empty_condition}",
        timeout_seconds,
    )
    duplicate_rows = await _query(
        connector,
        (
            "SELECT COUNT(*) AS duplicate_group_count, "
            "COALESCE(SUM(group_row_count), 0) AS duplicate_row_count FROM ("
            f"SELECT COUNT(*) AS group_row_count FROM {quoted_table} "
            f"WHERE {non_null} GROUP BY {group_fields} HAVING COUNT(*) > 1"
            ") grouped_keys"
        ),
        timeout_seconds,
    )
    empty_count = int(_row_value(empty_rows[0], "empty_key_row_count", 0) or 0) if empty_rows else 0
    duplicate_group_count = int(_row_value(duplicate_rows[0], "duplicate_group_count", 0) or 0) if duplicate_rows else 0
    duplicate_row_count = int(_row_value(duplicate_rows[0], "duplicate_row_count", 0) or 0) if duplicate_rows else 0
    metrics = {
        "row_count": row_count,
        "empty_key_row_count": empty_count,
        "duplicate_group_count": duplicate_group_count,
        "duplicate_row_count": duplicate_row_count,
    }
    item = {
        "kind": kind,
        "status": "issues_found" if empty_count or duplicate_group_count else "passed",
        "scan_scope": "full",
        "metrics": metrics,
    }
    issues: list[dict[str, Any]] = []
    field_name = ", ".join(fields)
    if _is_ai_candidate_key_investigation(investigation) and (
        duplicate_group_count or empty_count
    ):
        details = []
        if duplicate_group_count:
            details.append(
                f"{duplicate_group_count} 组候选值重复，涉及 {duplicate_row_count} 行"
            )
        if empty_count:
            details.append(f"{empty_count} 行候选字段为空")
        return item, [{
            "title": "AI 候选身份未通过全量验证",
            "issue_kind": "candidate_identity_rule_review",
            "review_category": "identity_rule",
            "dimension": "identifiability",
            "responsibility": "governance_config",
            "severity": "medium",
            "blocking": False,
            "issue_scope": "field",
            "table_name": table_name,
            "field_name": field_name,
            "scan_scope": "full",
            "sample_size": row_count,
            "affected_count": duplicate_group_count + empty_count,
            "affected_row_count": duplicate_row_count + empty_count,
            "description": (
                "数据全量检查表明 AI 提出的候选身份不能稳定标识记录："
                + "；".join(details)
                + "。这需要确认业务身份或业务粒度，不应直接定性为源数据重复。"
            ),
            "recommendation": "确认业务身份和事实粒度；必要时改用组合键或将该字段保留为普通属性。",
            "resolution_options": [
                {"action": "confirm_business_identity", "label": "确认业务身份"},
                {"action": "revise_identity_rule", "label": "调整身份规则"},
                {"action": "treat_as_regular_attribute", "label": "保留为普通属性"},
            ],
        }]
    if duplicate_group_count:
        issues.append({
            "title": "业务粒度存在重复" if kind == "grain_uniqueness" else "候选键存在重复",
            "issue_kind": "duplicate_business_grain" if kind == "grain_uniqueness" else "duplicate_candidate_key",
            "dimension": "uniqueness",
            "severity": "high",
            "issue_scope": "field",
            "table_name": table_name,
            "field_name": field_name,
            "scan_scope": "full",
            "sample_size": row_count,
            "affected_count": duplicate_group_count,
            "affected_row_count": duplicate_row_count,
            "description": f"数据全量检查发现 {duplicate_group_count} 组重复业务记录组合，涉及 {duplicate_row_count} 行。",
            "recommendation": "确认业务粒度和唯一键，修复重复事实或调整组合键定义。",
        })
    if empty_count:
        issues.append({
            "title": "候选键存在空值",
            "issue_kind": "empty_candidate_key",
            "dimension": "identifiability",
            "severity": "high",
            "issue_scope": "field",
            "table_name": table_name,
            "field_name": field_name,
            "scan_scope": "full",
            "sample_size": row_count,
            "affected_count": empty_count,
            "affected_row_count": empty_count,
            "description": f"数据全量检查发现 {empty_count} 行无法形成完整候选键。",
            "recommendation": "补齐关键字段，或基于业务依据选择其他稳定身份字段。",
        })
    return item, issues


def _is_ai_candidate_key_investigation(investigation: Mapping[str, Any]) -> bool:
    return bool(
        str(investigation.get("kind") or "").strip() == "key_candidate"
        and str(investigation.get("source") or "").strip()
        == "quality_ai_planner"
    )


async def _live_referential_integrity(
    connector: Any,
    datasource_type: str,
    investigation: Mapping[str, Any],
    timeout_seconds: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not _relationship_investigation_is_governed(investigation):
        return _unconfirmed_relationship_result(
            investigation,
            kind="referential_integrity",
        )
    from_table = str(investigation.get("from_table") or "")
    to_table = str(investigation.get("to_table") or "")
    from_fields = _as_fields(investigation.get("from_fields"))
    to_fields = _as_fields(investigation.get("to_fields"))
    source_scope = _live_relationship_scope_clause(
        investigation,
        table_name=from_table,
        datasource_type=datasource_type,
    )
    target_scope = _live_relationship_scope_clause(
        investigation,
        table_name=to_table,
        datasource_type=datasource_type,
    )
    source_relation = _quote_table(from_table, datasource_type)
    if source_scope:
        source_relation = f"(SELECT * FROM {source_relation} WHERE {source_scope})"
    target_relation = _quote_table(to_table, datasource_type)
    if target_scope:
        target_relation = f"(SELECT * FROM {target_relation} WHERE {target_scope})"
    join_condition = " AND ".join(
        f"source_rows.{_quote_identifier(source, datasource_type)} = target_rows.{_quote_identifier(target, datasource_type)}"
        for source, target in zip(from_fields, to_fields)
    )
    source_non_null = _non_null_condition(from_fields, datasource_type, alias="source_rows")
    source_blank = " OR ".join(
        (
            f"source_rows.{_quote_identifier(field, datasource_type)} IS NULL OR "
            f"{_string_expression(f'source_rows.{_quote_identifier(field, datasource_type)}', datasource_type)} = ''"
        )
        for field in from_fields
    )
    target_probe = f"target_rows.{_quote_identifier(to_fields[0], datasource_type)} IS NULL"
    sql = (
        "SELECT COUNT(*) AS orphan_row_count FROM "
        f"{source_relation} source_rows LEFT JOIN "
        f"{target_relation} target_rows ON {join_condition} "
        f"WHERE {source_non_null} AND {target_probe}"
    )
    rows = await _query(connector, sql, timeout_seconds)
    blank_rows = await _query(
        connector,
        (
            f"SELECT COUNT(*) AS blank_join_count FROM "
            f"{source_relation} source_rows "
            f"WHERE {source_blank}"
        ),
        timeout_seconds,
    )
    orphan_count = int(_row_value(rows[0], "orphan_row_count", 0) or 0) if rows else 0
    blank_count = int(_row_value(blank_rows[0], "blank_join_count", 0) or 0) if blank_rows else 0
    raw_source_row_count = await _live_row_count(
        connector, datasource_type, from_table, timeout_seconds
    )
    source_row_count = await _live_row_count(
        connector,
        datasource_type,
        from_table,
        timeout_seconds,
        where_condition=source_scope,
    )
    blank_is_issue = not (
        str(investigation.get("source") or "") == "saved_ontology_relationship"
        and not bool(investigation.get("required"))
    )
    item = {
        "kind": "referential_integrity",
        "relationship_key": str(investigation.get("relationship_key") or "").strip() or None,
        "status": "issues_found" if orphan_count or (blank_count and blank_is_issue) else "passed",
        "scan_scope": "full",
        "required": bool(investigation.get("required")),
        "blank_is_issue": blank_is_issue,
        "metrics": {
            "source_row_count": source_row_count,
            "raw_source_row_count": raw_source_row_count,
            "filtered_row_count": raw_source_row_count - source_row_count,
            "orphan_row_count": orphan_count,
            "blank_join_count": blank_count,
        },
    }
    issues: list[dict[str, Any]] = []
    if blank_count and blank_is_issue:
        issues.append({
            "title": "关系连接字段为空",
            "issue_kind": "blank_relationship_key",
            "relationship_key": item["relationship_key"],
            "dimension": "consistency",
            "severity": "medium",
            "issue_scope": "field",
            "table_name": from_table,
            "field_name": ", ".join(from_fields),
            "scan_scope": "full",
            "sample_size": source_row_count,
            "affected_count": blank_count,
            "affected_row_count": blank_count,
            "description": f"数据全量检查发现 {blank_count} 行缺少关系连接字段，无法建立「{to_table}」关系。",
            "recommendation": "确认该关系是否允许为空；如果不允许，请补齐连接字段或在本体关系规则中明确可选关系。",
        })
    if orphan_count:
        issues.append({
            "title": "关系引用存在对端找不到的记录",
            "issue_kind": "orphan_reference",
            "relationship_key": item["relationship_key"],
            "dimension": "consistency",
            "severity": "high",
            "issue_scope": "field",
            "table_name": from_table,
            "field_name": ", ".join(from_fields),
            "scan_scope": "full",
            "sample_size": source_row_count,
            "affected_count": orphan_count,
            "affected_row_count": orphan_count,
            "description": f"数据全量检查发现 {orphan_count} 行在「{to_table}」中找不到对应的记录。",
            "recommendation": "修复外键值、补齐目标主数据，或在关系物化时明确排除孤儿记录。",
        })
    return item, issues


async def _live_duplicate_key_profile(
    connector: Any,
    datasource_type: str,
    table_name: str,
    fields: Sequence[str],
    timeout_seconds: int,
    *,
    where_condition: str = "",
) -> tuple[int, int]:
    quoted_table = _quote_table(table_name, datasource_type)
    group_fields = ", ".join(_quote_identifier(field, datasource_type) for field in fields)
    non_null = _non_null_condition(fields, datasource_type)
    where_sql = " AND ".join(
        condition for condition in (non_null, where_condition) if condition
    )
    rows = await _query(
        connector,
        (
            "SELECT COUNT(*) AS duplicate_key_count, COALESCE(MAX(group_row_count), 0) AS max_fanout FROM ("
            f"SELECT COUNT(*) AS group_row_count FROM {quoted_table} WHERE {where_sql} "
            f"GROUP BY {group_fields} HAVING COUNT(*) > 1"
            ") grouped_keys"
        ),
        timeout_seconds,
    )
    if not rows:
        return 0, 0
    return (
        int(_row_value(rows[0], "duplicate_key_count", 0) or 0),
        int(_row_value(rows[0], "max_fanout", 0) or 0),
    )


async def _live_join_cardinality(
    connector: Any,
    datasource_type: str,
    investigation: Mapping[str, Any],
    timeout_seconds: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not _relationship_investigation_is_governed(investigation):
        return _unconfirmed_relationship_result(
            investigation,
            kind="join_cardinality",
        )
    from_table = str(investigation.get("from_table") or "")
    to_table = str(investigation.get("to_table") or "")
    from_fields = _as_fields(investigation.get("from_fields"))
    to_fields = _as_fields(investigation.get("to_fields"))
    source_scope = _live_relationship_scope_clause(
        investigation,
        table_name=from_table,
        datasource_type=datasource_type,
    )
    target_scope = _live_relationship_scope_clause(
        investigation,
        table_name=to_table,
        datasource_type=datasource_type,
    )
    source_duplicates, max_source_fanout = await _live_duplicate_key_profile(
        connector,
        datasource_type,
        from_table,
        from_fields,
        timeout_seconds,
        where_condition=source_scope,
    )
    target_duplicates, max_target_fanout = await _live_duplicate_key_profile(
        connector,
        datasource_type,
        to_table,
        to_fields,
        timeout_seconds,
        where_condition=target_scope,
    )
    raw_source_row_count = await _live_row_count(
        connector, datasource_type, from_table, timeout_seconds
    )
    raw_target_row_count = await _live_row_count(
        connector, datasource_type, to_table, timeout_seconds
    )
    source_row_count = await _live_row_count(
        connector,
        datasource_type,
        from_table,
        timeout_seconds,
        where_condition=source_scope,
    )
    target_row_count = await _live_row_count(
        connector,
        datasource_type,
        to_table,
        timeout_seconds,
        where_condition=target_scope,
    )
    cardinality = (
        "many_to_many" if source_duplicates and target_duplicates
        else "many_to_one" if source_duplicates
        else "one_to_many" if target_duplicates
        else "one_to_one"
    )
    expected = str(investigation.get("expected_cardinality") or "").strip()
    mismatch = bool(expected and expected != cardinality)
    risky = cardinality == "many_to_many"
    item = {
        "kind": "join_cardinality",
        "relationship_key": str(investigation.get("relationship_key") or "").strip() or None,
        "status": "issues_found" if risky or mismatch else "passed",
        "scan_scope": "full",
        "metrics": {
            "source_row_count": source_row_count,
            "target_row_count": target_row_count,
            "filtered_source_row_count": raw_source_row_count - source_row_count,
            "filtered_target_row_count": raw_target_row_count - target_row_count,
            "inferred_cardinality": cardinality,
            "expected_cardinality": expected or None,
            "source_duplicate_key_count": source_duplicates,
            "target_duplicate_key_count": target_duplicates,
            "max_source_fanout": max_source_fanout,
            "max_target_fanout": max_target_fanout,
        },
    }
    if not (risky or mismatch):
        return item, []
    description = (
        f"全量聚合推断的连接基数为 {cardinality}，与预期 {expected} 不一致。"
        if mismatch else
        f"「{from_table}」与「{to_table}」的连接键两端都不唯一，直接 Join 可能放大事实记录。"
    )
    return item, [{
        "title": "关系 Join 基数与预期不一致" if mismatch else "关系 Join 可能产生多对多扩张",
        "issue_kind": "join_cardinality_mismatch" if mismatch else "join_cardinality_risk",
        "relationship_key": item["relationship_key"],
        "dimension": "consistency",
        "severity": "high",
        "issue_scope": "table",
        "table_name": from_table,
        "field_name": ", ".join(from_fields),
        "scan_scope": "full",
        "affected_count": source_duplicates + target_duplicates,
        "description": description,
        "recommendation": "确认真实关系粒度，补充关联表、去重条件或更完整的组合连接键。",
    }]


async def _live_domain_distribution(
    connector: Any,
    datasource_type: str,
    investigation: Mapping[str, Any],
    timeout_seconds: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    table_name = str(investigation.get("table_name") or "")
    field = str(investigation.get("field_name") or "")
    quoted_table = _quote_table(table_name, datasource_type)
    quoted_field = _quote_identifier(field, datasource_type)
    string_value = _string_expression(quoted_field, datasource_type)
    normalized_value = f"LOWER(TRIM({string_value}))"
    row_count = await _live_row_count(
        connector, datasource_type, table_name, timeout_seconds
    )
    stats_rows = await _query(
        connector,
        (
            f"SELECT COUNT({quoted_field}) AS non_empty_count, "
            f"COUNT(DISTINCT {quoted_field}) AS distinct_value_count FROM {quoted_table}"
        ),
        timeout_seconds,
    )
    variant_rows = await _query(
        connector,
        (
            "SELECT COUNT(*) AS normalized_variant_group_count FROM ("
            f"SELECT {normalized_value} AS normalized_value FROM {quoted_table} "
            f"WHERE {quoted_field} IS NOT NULL GROUP BY {normalized_value} "
            f"HAVING COUNT(DISTINCT {string_value}) > 1"
            ") normalized_values"
        ),
        timeout_seconds,
    )
    non_empty_count = int(_row_value(stats_rows[0], "non_empty_count", 0) or 0) if stats_rows else 0
    distinct_count = int(_row_value(stats_rows[0], "distinct_value_count", 0) or 0) if stats_rows else 0
    variant_count = int(_row_value(variant_rows[0], "normalized_variant_group_count", 0) or 0) if variant_rows else 0
    item = {
        "kind": "domain_distribution",
        "status": "issues_found" if variant_count else "passed",
        "scan_scope": "full",
        "metrics": {
            "row_count": row_count,
            "non_empty_count": non_empty_count,
            "distinct_value_count": distinct_count,
            "normalized_variant_group_count": variant_count,
        },
    }
    if not variant_count:
        return item, []
    return item, [{
        "title": "枚举值存在格式漂移",
        "issue_kind": "domain_value_variants",
        "dimension": "consistency",
        "severity": "medium",
        "issue_scope": "field",
        "table_name": table_name,
        "field_name": field,
        "scan_scope": "full",
        "sample_size": row_count,
        "affected_count": variant_count,
        "description": f"数据全量检查发现 {variant_count} 组仅大小写或首尾空格不同的枚举值。",
        "recommendation": "在映射规则中统一空格、大小写和枚举标准值。",
    }]


async def _live_temporal_consistency(
    connector: Any,
    datasource_type: str,
    investigation: Mapping[str, Any],
    timeout_seconds: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    table_name = str(investigation.get("table_name") or "")
    start_field = str(investigation.get("start_field") or "")
    end_field = str(investigation.get("end_field") or "")
    quoted_start = _quote_identifier(start_field, datasource_type)
    quoted_end = _quote_identifier(end_field, datasource_type)
    rows = await _query(
        connector,
        (
            "SELECT SUM(CASE WHEN "
            f"{quoted_start} > {quoted_end} THEN 1 ELSE 0 END) AS invalid_order_count, "
            "0 AS unparsable_row_count "
            f"FROM {_quote_table(table_name, datasource_type)}"
        ),
        timeout_seconds,
    )
    invalid_count = int(_row_value(rows[0], "invalid_order_count", 0) or 0) if rows else 0
    row_count = await _live_row_count(
        connector, datasource_type, table_name, timeout_seconds
    )
    evidence = _expectation_evidence(investigation.get("expectation_evidence"))
    item = {
        "kind": "temporal_consistency",
        "status": "issues_found" if invalid_count else "passed",
        "scan_scope": "full",
        "expectation_evidence": evidence,
        "metrics": {
            "row_count": row_count,
            "invalid_order_count": invalid_count,
            "unparsable_row_count": 0,
        },
    }
    if not invalid_count:
        return item, []
    return item, [{
        "title": "时间先后顺序存在矛盾",
        "issue_kind": "temporal_order_violation",
        "dimension": "validity",
        "severity": "high",
        "issue_scope": "field",
        "table_name": table_name,
        "field_name": f"{start_field}, {end_field}",
        "scan_scope": "full",
        "sample_size": row_count,
        "affected_count": invalid_count,
        "affected_row_count": invalid_count,
        "description": f"数据全量检查发现 {invalid_count} 行的开始时间晚于结束时间。",
        "recommendation": "修正时间字段，或明确业务允许的逆序场景和转换规则。",
        "expectation_evidence": evidence,
    }]


async def _live_text_profile(
    connector: Any,
    datasource_type: str,
    investigation: Mapping[str, Any],
    timeout_seconds: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    table_name = str(investigation.get("table_name") or "")
    field = str(investigation.get("field_name") or "")
    quoted_field = _quote_identifier(field, datasource_type)
    string_value = _string_expression(quoted_field, datasource_type)
    length_function = "LEN" if datasource_type == "sqlserver" else "LENGTH"
    length_value = f"{length_function}({string_value})"
    rows = await _query(
        connector,
        (
            f"SELECT COUNT({quoted_field}) AS non_empty_count, "
            f"COUNT(DISTINCT {quoted_field}) AS distinct_value_count, "
            f"MIN({length_value}) AS min_length, MAX({length_value}) AS max_length, "
            f"AVG({length_value}) AS average_length "
            f"FROM {_quote_table(table_name, datasource_type)} WHERE {quoted_field} IS NOT NULL"
        ),
        timeout_seconds,
    )
    row = rows[0] if rows else {}
    row_count = await _live_row_count(
        connector, datasource_type, table_name, timeout_seconds
    )
    item = {
        "kind": "text_profile",
        "status": "passed",
        "scan_scope": "full",
        "metrics": {
            "row_count": row_count,
            "non_empty_count": int(_row_value(row, "non_empty_count", 0) or 0),
            "distinct_value_count": int(_row_value(row, "distinct_value_count", 0) or 0),
            "min_length": int(_row_value(row, "min_length", 0) or 0),
            "max_length": int(_row_value(row, "max_length", 0) or 0),
            "average_length": round(float(_row_value(row, "average_length", 0) or 0), 2),
        },
    }
    return item, []


async def execute_live_investigations(
    *,
    connector: Any,
    datasource_type: str,
    investigations: Sequence[Mapping[str, Any]],
    schema_by_table: Mapping[str, Mapping[str, Any]],
    timeout_seconds: int = 30,
) -> dict[str, Any]:
    available_fields = {str(table): _schema_fields(schema) for table, schema in schema_by_table.items()}
    items: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    for raw in investigations:
        investigation = dict(raw) if isinstance(raw, Mapping) else {}
        invalid = _validate_investigation(investigation, available_fields)
        if invalid:
            items.append(_with_investigation_context(invalid, investigation))
            continue
        kind = str(investigation.get("kind") or "")
        execution_investigation = dict(investigation)
        for table_key in ("table_name", "from_table", "to_table"):
            logical_table = str(investigation.get(table_key) or "")
            schema = schema_by_table.get(logical_table, {})
            execution_investigation[table_key] = str(
                schema.get("table_ref") or logical_table
            )
        if kind not in LIVE_PUSHDOWN_KINDS:
            items.append(_with_investigation_context({
                "kind": kind,
                "status": "not_checked",
                "scan_scope": "unknown",
                "evidence_gap": "当前连接器没有该检查的安全全量下推实现；未使用有限样本冒充全量结论。",
            }, investigation))
            continue
        normalized_type = str(datasource_type or "").lower()
        try:
            if kind == "functional_dependency":
                item, found = await _live_functional_dependency(
                    connector, normalized_type, execution_investigation, timeout_seconds
                )
            elif kind in {"key_candidate", "grain_uniqueness"}:
                item, found = await _live_key_investigation(
                    connector, normalized_type, execution_investigation, timeout_seconds
                )
            elif kind == "referential_integrity":
                item, found = await _live_referential_integrity(
                    connector, normalized_type, execution_investigation, timeout_seconds
                )
            elif kind == "join_cardinality":
                item, found = await _live_join_cardinality(
                    connector, normalized_type, execution_investigation, timeout_seconds
                )
            elif kind == "domain_distribution":
                item, found = await _live_domain_distribution(
                    connector, normalized_type, execution_investigation, timeout_seconds
                )
            elif kind == "temporal_consistency":
                item, found = await _live_temporal_consistency(
                    connector, normalized_type, execution_investigation, timeout_seconds
                )
            elif kind == "text_profile":
                item, found = await _live_text_profile(
                    connector, normalized_type, execution_investigation, timeout_seconds
                )
            else:
                items.append(_with_investigation_context({
                    "kind": kind,
                    "status": "not_checked",
                    "scan_scope": "unknown",
                    "evidence_gap": "当前连接器的该检查尚未形成安全聚合下推。",
                }, investigation))
                continue
        except Exception:
            items.append(_with_investigation_context({
                "kind": kind,
                "status": "not_checked",
                "scan_scope": "unknown",
                "evidence_gap": "源端只读聚合调查未能安全完成；未使用有限样本冒充全量结论。",
            }, investigation))
            continue
        items.append(_with_investigation_context(item, investigation))
        issues.extend(found)
    checked_count = sum(item.get("status") in {"passed", "issues_found"} for item in items)
    not_checked_count = sum(item.get("status") == "not_checked" for item in items)
    scan_scope = "full" if checked_count and not not_checked_count else "unknown"
    return {
        "contract": INVESTIGATION_CONTRACT,
        "execution_mode": "source_aggregate_pushdown",
        "scan_scope": scan_scope,
        "requested_count": len(investigations),
        "checked_count": checked_count,
        "not_checked_count": not_checked_count,
        "invalid_count": sum(item.get("status") == "invalid" for item in items),
        "items": items,
        "issues": issues,
        "investigation_issues": issues,
    }


__all__ = [
    "INVESTIGATION_CONTRACT",
    "SUPPORTED_INVESTIGATION_KINDS",
    "evaluate_row_investigations",
    "execute_live_investigations",
]

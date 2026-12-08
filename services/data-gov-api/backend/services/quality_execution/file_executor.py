"""Bounded-memory aggregation for persisted file rows (in-memory streaming).

生产系统统一基于 PostgreSQL，不在服务内使用 SQLite。这里的分组聚合改为
「流式读取 + 内存字典聚合」：只保留去重键与计数，不保留原始业务行。
超大文件的聚合已由 data_quality.py 的 PostgreSQL 下推路径（GROUP BY）承担。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, AsyncIterable, Iterable, Mapping


@dataclass(frozen=True)
class FileQualityCheck:
    check_key: str
    dimension: str
    table_name: str
    fields: list[str]


@dataclass(frozen=True)
class FileQualityScanResult:
    metrics: dict[str, Any]
    check_metrics: dict[str, dict[str, int]] = field(default_factory=dict)
    failure_locators: list[dict[str, Any]] = field(default_factory=list)
    evidence_gaps: list[dict[str, Any]] = field(default_factory=list)
    memory_strategy: str = "in_memory_aggregate"


SUPPORTED_GROUP_CHECKS = {"exact_row", "exact_row_duplicate", "candidate_key", "grain_uniqueness"}


def _is_exact_row_check(check_key: str) -> bool:
    normalized = str(check_key or "").strip()
    return normalized in {"exact_row", "exact_row_duplicate"} or normalized.startswith("exact_row:")


def _is_supported_group_check(check_key: str) -> bool:
    normalized = str(check_key or "").strip()
    return (
        normalized in SUPPORTED_GROUP_CHECKS
        or _is_exact_row_check(normalized)
        or normalized.startswith("identity:")
    )


def _key_values(row: Mapping[str, Any], fields: list[str], *, exact_row: bool) -> str | None:
    if exact_row and not fields:
        return json.dumps(dict(row), ensure_ascii=False, sort_keys=True, default=str)
    values = [row.get(field) for field in fields]
    if any(value is None or (isinstance(value, str) and not value.strip()) for value in values):
        return None
    return json.dumps(values, ensure_ascii=False, sort_keys=True, default=str)


async def scan_file_quality_rows(
    rows: Iterable[tuple[str, int, Mapping[str, Any]]] | AsyncIterable[tuple[str, int, Mapping[str, Any]]],
    *,
    checks: Iterable[FileQualityCheck],
    locator_limit: int = 100,
) -> FileQualityScanResult:
    """Aggregate duplicate checks with an in-memory group table."""

    checks = [check for check in checks]
    bounded_locator_limit = max(0, min(int(locator_limit), 1000))
    supported = [check for check in checks if _is_supported_group_check(check.check_key)]
    evidence_gaps = [
        {
            "code": "unsupported_file_quality_check",
            "check_key": check.check_key,
            "dimension": check.dimension,
            "message": "当前文件扫描器只支持有界分组聚合检查。",
        }
        for check in checks
        if not _is_supported_group_check(check.check_key)
    ]
    if not supported:
        return FileQualityScanResult(
            metrics={"duplicate_group_count": 0, "duplicate_row_count": 0, "not_checked_count": len(evidence_gaps)},
            evidence_gaps=evidence_gaps,
        )

    check_by_table: dict[str, list[FileQualityCheck]] = {}
    for check in supported:
        check_by_table.setdefault(check.table_name, []).append(check)

    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    stats: dict[str, dict[str, int]] = {}
    row_counts: dict[str, int] = {}

    def consume(table_name: str, row_index: int, row: Mapping[str, Any]) -> None:
        if not isinstance(row, Mapping):
            return
        normalized_table = str(table_name or "default").strip() or "default"
        row_counts[normalized_table] = row_counts.get(normalized_table, 0) + 1
        for check in check_by_table.get(normalized_table, []):
            stat = stats.setdefault(check.check_key, {"total_count": 0, "complete_count": 0})
            stat["total_count"] += 1
            key_values = _key_values(row, check.fields, exact_row=_is_exact_row_check(check.check_key))
            if key_values is None:
                continue
            stat["complete_count"] += 1
            key = (check.check_key, normalized_table, key_values)
            group = groups.get(key)
            if group is None:
                groups[key] = {"row_count": 1, "first_row_index": int(row_index), "key_values": key_values}
            else:
                group["row_count"] += 1

    if hasattr(rows, "__aiter__"):
        async for table_name, row_index, row in rows:  # type: ignore[union-attr]
            consume(table_name, row_index, row)
    else:
        for table_name, row_index, row in rows:  # type: ignore[union-attr]
            consume(table_name, row_index, row)
    return _build_result(groups, stats, supported, bounded_locator_limit, evidence_gaps, row_counts)


async def scan_file_quality_investigations(
    rows: Iterable[tuple[str, int, Mapping[str, Any]]] | AsyncIterable[tuple[str, int, Mapping[str, Any]]],
    *,
    investigations: Iterable[Mapping[str, Any]],
    locator_limit: int = 100,
) -> dict[str, Any]:
    """Run key, grain, and functional-dependency checks with in-memory state."""

    investigations = [dict(item) for item in investigations if isinstance(item, Mapping)]
    supported_kinds = {"key_candidate", "grain_uniqueness", "functional_dependency"}
    items: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    supported: list[tuple[int, dict[str, Any]]] = []
    for index, investigation in enumerate(investigations):
        kind = str(investigation.get("kind") or "").strip()
        if kind not in supported_kinds:
            items.append({
                "kind": kind or "unknown",
                "status": "not_checked",
                "scan_scope": "unknown",
                "evidence_gap": "当前文件调查器没有跨表安全聚合实现。",
                **_context(investigation),
            })
        else:
            supported.append((index, investigation))
    if not supported:
        return {
            "contract": "data_quality_investigations/v1",
            "execution_mode": "in_memory_streaming_scan",
            "scan_scope": "unknown",
            "requested_count": len(investigations),
            "checked_count": 0,
            "not_checked_count": len(investigations) - len(supported),
            "invalid_count": 0,
            "items": items,
            "issues": [],
            "investigation_issues": [],
        }

    by_table: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for index, investigation in supported:
        by_table.setdefault(str(investigation.get("table_name") or "").strip(), []).append((index, investigation))

    determinants: dict[tuple[str, str], dict[str, Any]] = {}
    values: dict[tuple[str, str, str], set[str]] = {}
    key_stats: dict[str, dict[str, Any]] = {}

    def consume(table_name: str, row_index: int, row: Mapping[str, Any]) -> None:
        if not isinstance(row, Mapping):
            return
        normalized_table = str(table_name or "default").strip() or "default"
        for index, investigation in by_table.get(normalized_table, []):
            inv_key = f"inv_{index}"
            kind = str(investigation.get("kind") or "").strip()
            fields = (
                investigation.get("key_fields")
                if kind in {"key_candidate", "grain_uniqueness"}
                else investigation.get("determinant_fields")
            )
            fields = [str(field).strip() for field in (fields or []) if str(field).strip()]
            vals = [row.get(field) for field in fields]
            has_empty_key = not fields or any(
                value is None or (isinstance(value, str) and not value.strip())
                for value in vals
            )
            if kind in {"key_candidate", "grain_uniqueness"}:
                stat = key_stats.setdefault(
                    inv_key, {"row_count": 0, "empty_key_row_count": 0, "first_empty_row_index": None}
                )
                stat["row_count"] += 1
                if has_empty_key:
                    stat["empty_key_row_count"] += 1
                    if stat["first_empty_row_index"] is None:
                        stat["first_empty_row_index"] = int(row_index)
            if has_empty_key:
                continue
            determinant_key = json.dumps(vals, ensure_ascii=False, sort_keys=True, default=str)
            det = determinants.get((inv_key, determinant_key))
            if det is None:
                determinants[(inv_key, determinant_key)] = {
                    "row_count": 1, "first_row_index": int(row_index), "key_values": determinant_key,
                }
            else:
                det["row_count"] += 1
            if kind != "functional_dependency":
                continue
            for dependent in investigation.get("dependent_fields") or []:
                dependent = str(dependent).strip()
                value = row.get(dependent)
                if not dependent or value is None or (isinstance(value, str) and not value.strip()):
                    continue
                values.setdefault((inv_key, determinant_key, dependent), set()).add(
                    json.dumps(value, ensure_ascii=False, default=str)
                )

    if hasattr(rows, "__aiter__"):
        async for table_name, row_index, row in rows:  # type: ignore[union-attr]
            consume(table_name, row_index, row)
    else:
        for table_name, row_index, row in rows:  # type: ignore[union-attr]
            consume(table_name, row_index, row)

    for index, investigation in supported:
        inv_key = f"inv_{index}"
        kind = str(investigation.get("kind") or "").strip()
        if kind == "functional_dependency":
            item, found = _build_functional_dependency_result(determinants, values, inv_key, investigation, locator_limit)
        else:
            item, found = _build_key_result(determinants, key_stats, inv_key, investigation, locator_limit)
        items.append({**item, **_context(investigation)})
        issues.extend(found)
    checked_count = sum(item.get("status") in {"passed", "issues_found"} for item in items)
    return {
        "contract": "data_quality_investigations/v1",
        "execution_mode": "in_memory_streaming_scan",
        "scan_scope": "full" if checked_count else "unknown",
        "requested_count": len(investigations),
        "checked_count": checked_count,
        "not_checked_count": sum(item.get("status") == "not_checked" for item in items),
        "invalid_count": sum(item.get("status") == "invalid" for item in items),
        "items": items,
        "issues": issues,
        "investigation_issues": issues,
    }


def _build_functional_dependency_result(
    determinants: Mapping[tuple[str, str], Mapping[str, Any]],
    values: Mapping[tuple[str, str, str], set[str]],
    inv_key: str,
    investigation: Mapping[str, Any],
    locator_limit: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    violating_keys: list[str] = []
    for (key_inv, determinant_key) in determinants:
        if key_inv != inv_key:
            continue
        if any(
            len(values.get((inv_key, determinant_key, dependent), set())) > 1
            for dependent in (investigation.get("dependent_fields") or [])
            if str(dependent).strip()
        ):
            violating_keys.append(determinant_key)
    violating_count = len(violating_keys)
    affected_rows = sum(int(determinants[(inv_key, key)]["row_count"]) for key in violating_keys)
    bounded_locator_limit = max(0, min(int(locator_limit), 1000))
    sorted_violating = sorted(violating_keys, key=lambda key: determinants[(inv_key, key)]["row_count"], reverse=True)
    examples = []
    if bounded_locator_limit:
        for key in sorted_violating[:bounded_locator_limit]:
            det = determinants[(inv_key, key)]
            examples.append({
                "identity_values": json.loads(det["key_values"]),
                "sample_rows": [int(det["first_row_index"])],
            })
    determinant_fields = [str(item).strip() for item in investigation.get("determinant_fields") or [] if str(item).strip()]
    dependent_fields = [str(item).strip() for item in investigation.get("dependent_fields") or [] if str(item).strip()]
    business_object = str(investigation.get("business_object") or "").strip()
    # 冲突值明细：每个冲突身份 → 各依赖字段的具体冲突取值（有界，供问题卡片展示）
    conflict_examples: list[dict[str, Any]] = []
    for key in sorted_violating[:bounded_locator_limit][:10]:
        conflicts = []
        for dependent in dependent_fields:
            raw_values = values.get((inv_key, key, dependent), set())
            conflicts.append({
                "field": dependent,
                "values": sorted(str(json.loads(value)) for value in raw_values)[:5],
            })
        conflict_examples.append({
            "identity_values": json.loads(determinants[(inv_key, key)]["key_values"]),
            "conflicts": conflicts,
        })
    item = {
        "kind": "functional_dependency",
        "status": "issues_found" if violating_count else "passed",
        "scan_scope": "full",
        "execution_mode": "in_memory_streaming_scan",
        "metrics": {
            "violating_determinant_count": violating_count,
            "affected_row_count": affected_rows,
        },
        "examples": examples,
    }
    if not violating_count:
        return item, []
    issue = {
        "title": f"{business_object}候选业务身份存在冲突" if business_object else "字段函数依赖存在冲突",
        "issue_kind": "identity_conflict" if business_object else "functional_dependency_violation",
        "dimension": "identifiability" if business_object else "consistency",
        "severity": "high",
        "issue_scope": "field",
        "table_name": str(investigation.get("table_name") or ""),
        "field_name": ", ".join(determinant_fields),
        "dependent_fields": dependent_fields,
        "conflict_examples": conflict_examples,
        "scan_scope": "full",
        "sample_size": affected_rows,
        "sample_rows": [int(determinants[(inv_key, key)]["first_row_index"]) for key in sorted_violating[:bounded_locator_limit][:10]],
        "sample_values": [" + ".join(str(item) for item in json.loads(determinants[(inv_key, key)]["key_values"])) for key in sorted_violating[:bounded_locator_limit][:10]],
        "affected_count": violating_count,
        "affected_row_count": affected_rows,
        "description": f"数据全量检查发现 {violating_count} 组候选身份或决定字段对应多个冲突值。",
        "recommendation": "修复源数据或基于业务依据调整身份、属性归属和映射规则。",
    }
    if business_object:
        issue["resolution_options"] = [
            {"action": "repair_source_identity", "label": "修复源数据"},
            {"action": "revise_identity_rule", "label": "重新定义业务身份"},
            {"action": "filter_object_materialization", "label": "对象生成时排除冲突身份"},
            {"action": "skip_object_materialization", "label": "暂不发布该对象实例"},
        ]
    return item, [issue]


def _build_key_result(
    determinants: Mapping[tuple[str, str], Mapping[str, Any]],
    key_stats: Mapping[str, Mapping[str, Any]],
    inv_key: str,
    investigation: Mapping[str, Any],
    locator_limit: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    duplicate_items = [
        det
        for (key_inv, _key), det in determinants.items()
        if key_inv == inv_key and det["row_count"] > 1
    ]
    duplicate_groups = len(duplicate_items)
    duplicate_rows = sum(int(det["row_count"]) for det in duplicate_items)
    stats = key_stats.get(inv_key, {"row_count": 0, "empty_key_row_count": 0, "first_empty_row_index": None})
    row_count = int(stats.get("row_count") or 0)
    empty_key_rows = int(stats.get("empty_key_row_count") or 0)
    first_empty_row_index = stats.get("first_empty_row_index")
    bounded_locator_limit = max(0, min(int(locator_limit), 1000))
    sorted_duplicates = sorted(duplicate_items, key=lambda det: det["row_count"], reverse=True)
    examples = []
    if bounded_locator_limit:
        for det in sorted_duplicates[:bounded_locator_limit]:
            examples.append({
                "key_values": json.loads(det["key_values"]),
                "sample_rows": [int(det["first_row_index"])],
            })
    kind = str(investigation.get("kind") or "key_candidate")
    fields = [str(item).strip() for item in investigation.get("key_fields") or [] if str(item).strip()]
    item = {
        "kind": kind,
        "status": "issues_found" if duplicate_groups or empty_key_rows else "passed",
        "scan_scope": "full",
        "execution_mode": "in_memory_streaming_scan",
        "metrics": {
            "row_count": row_count,
            "empty_key_row_count": empty_key_rows,
            "duplicate_group_count": duplicate_groups,
            "duplicate_row_count": duplicate_rows,
        },
        "examples": examples,
    }
    if not duplicate_groups and not empty_key_rows:
        return item, []

    if _is_ai_candidate_key_investigation(investigation):
        affected_count = duplicate_groups or empty_key_rows
        affected_row_count = duplicate_rows + empty_key_rows
        sample_rows = [int(det["first_row_index"]) for det in sorted_duplicates[:bounded_locator_limit][:10]]
        if (
            first_empty_row_index is not None
            and first_empty_row_index not in sample_rows
            and len(sample_rows) < bounded_locator_limit
        ):
            sample_rows.append(int(first_empty_row_index))
        return item, [{
            "title": "AI 候选身份未通过全量验证",
            "issue_kind": "candidate_identity_rule_review",
            "review_category": "identity_rule",
            "dimension": "identifiability",
            "responsibility": "governance_config",
            "severity": "medium",
            "blocking": False,
            "issue_scope": "field",
            "table_name": str(investigation.get("table_name") or ""),
            "field_name": ", ".join(fields),
            "scan_scope": "full",
            "sample_size": row_count,
            "sample_rows": sample_rows,
            "sample_values": [" + ".join(str(value) for value in json.loads(det["key_values"])) for det in sorted_duplicates[:bounded_locator_limit][:10]],
            "affected_count": affected_count,
            "affected_row_count": affected_row_count,
            "description": (
                "数据全量检查表明 AI 提出的候选身份不能稳定标识记录："
                + "；".join(
                    [
                        *([f"{duplicate_groups} 组候选值重复，涉及 {duplicate_rows} 行"] if duplicate_groups else []),
                        *([f"{empty_key_rows} 行候选字段为空"] if empty_key_rows else []),
                    ]
                )
                + "。这需要确认业务身份或业务粒度，不应直接定性为源数据重复。"
            ),
            "recommendation": "确认业务身份和事实粒度；必要时改用组合键或将该字段保留为普通属性。",
            "resolution_options": [
                {"action": "revise_identity_rule", "label": "重新定义业务身份"},
                {"action": "confirm_business_grain", "label": "确认业务粒度"},
                {"action": "repair_source_identity", "label": "确认后修复源数据"},
            ],
        }]

    issues: list[dict[str, Any]] = []
    if duplicate_groups:
        issues.append({
            "title": "业务粒度存在重复" if kind == "grain_uniqueness" else "候选键存在重复",
            "issue_kind": "duplicate_business_grain" if kind == "grain_uniqueness" else "duplicate_candidate_key",
            "dimension": "uniqueness",
            "severity": "high",
            "issue_scope": "field",
            "table_name": str(investigation.get("table_name") or ""),
            "field_name": ", ".join(fields),
            "scan_scope": "full",
            "sample_size": row_count,
            "sample_rows": [int(det["first_row_index"]) for det in sorted_duplicates[:bounded_locator_limit][:10]],
            "sample_values": [" + ".join(str(value) for value in json.loads(det["key_values"])) for det in sorted_duplicates[:bounded_locator_limit][:10]],
            "affected_count": duplicate_groups,
            "affected_row_count": duplicate_rows,
            "description": f"数据全量检查发现 {duplicate_groups} 组重复业务记录组合，涉及 {duplicate_rows} 行。",
            "recommendation": "确认业务粒度和唯一键，修复重复事实或调整组合键定义。",
        })
    if empty_key_rows:
        issues.append({
            "title": "候选键存在空值",
            "issue_kind": "empty_candidate_key",
            "dimension": "identifiability",
            "severity": "high",
            "issue_scope": "field",
            "table_name": str(investigation.get("table_name") or ""),
            "field_name": ", ".join(fields),
            "scan_scope": "full",
            "sample_size": row_count,
            "sample_rows": [int(first_empty_row_index)] if first_empty_row_index is not None else [],
            "affected_count": empty_key_rows,
            "affected_row_count": empty_key_rows,
            "description": f"数据全量检查发现 {empty_key_rows} 行无法形成完整候选键。",
            "recommendation": "补齐关键字段，或基于业务依据选择其他稳定身份字段。",
        })
    return item, issues


def _is_ai_candidate_key_investigation(investigation: Mapping[str, Any]) -> bool:
    return bool(
        str(investigation.get("kind") or "").strip() == "key_candidate"
        and str(investigation.get("source") or "").strip() == "quality_ai_planner"
    )


def _context(investigation: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: investigation[key]
        for key in (
            "kind", "table_name", "field_name", "key_fields",
            "determinant_fields", "dependent_fields", "business_object",
            "source",
        )
        if investigation.get(key) not in (None, "", [])
    }


def _build_result(
    groups: Mapping[tuple[str, str, str], Mapping[str, Any]],
    stats: Mapping[str, Mapping[str, int]],
    checks: list[FileQualityCheck],
    locator_limit: int,
    evidence_gaps: list[dict[str, Any]],
    row_counts: Mapping[str, int],
) -> FileQualityScanResult:
    duplicate_group_count = 0
    duplicate_row_count = 0
    check_metrics: dict[str, dict[str, int]] = {}
    locators: list[dict[str, Any]] = []
    for check in checks:
        dup_groups = 0
        dup_rows = 0
        dup_items: list[Mapping[str, Any]] = []
        for (ck, tbl, _gk), group in groups.items():
            if ck != check.check_key or tbl != check.table_name or group["row_count"] <= 1:
                continue
            dup_groups += 1
            dup_rows += (int(group["row_count"]) - 1) if _is_exact_row_check(check.check_key) else int(group["row_count"])
            dup_items.append(group)
        duplicate_group_count += dup_groups
        duplicate_row_count += dup_rows
        stat = stats.get(check.check_key, {"total_count": 0, "complete_count": 0})
        check_metrics[check.check_key] = {
            "duplicate_group_count": dup_groups,
            "duplicate_row_count": dup_rows,
            "total_count": int(stat.get("total_count") or 0),
            "complete_count": int(stat.get("complete_count") or 0),
        }
        if len(locators) >= locator_limit:
            continue
        remaining = locator_limit - len(locators)
        for group in sorted(dup_items, key=lambda item: item["row_count"], reverse=True)[:remaining]:
            values = json.loads(group["key_values"])
            locators.append({
                "check_key": check.check_key,
                "table_name": check.table_name,
                "field_name": ", ".join(check.fields),
                "row_locator": {"row_index": int(group["first_row_index"])},
                "locator_kind": "file_row",
                "business_key": dict(zip(check.fields, values)) if not _is_exact_row_check(check.check_key) else None,
                "group_row_count": int(group["row_count"]),
            })
    return FileQualityScanResult(
        metrics={
            "duplicate_group_count": duplicate_group_count,
            "duplicate_row_count": duplicate_row_count,
            "row_count": sum(int(value or 0) for value in row_counts.values()),
            "table_row_counts": {str(table_name): int(count or 0) for table_name, count in row_counts.items()},
            "not_checked_count": len(evidence_gaps),
        },
        check_metrics=check_metrics,
        failure_locators=locators,
        evidence_gaps=evidence_gaps,
    )


__all__ = [
    "FileQualityCheck",
    "FileQualityScanResult",
    "scan_file_quality_investigations",
    "scan_file_quality_rows",
]

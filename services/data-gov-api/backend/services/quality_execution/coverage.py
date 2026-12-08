"""Stable, user-facing coverage facts for one quality run.

The contract deliberately contains only deterministic check facts.  It never
generates a finding, a score, or an AI conclusion that is absent from the
persisted profile/report evidence.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable, Mapping

from services.quality_execution.scoring import QUALITY_DIMENSIONS


QUALITY_RUN_COVERAGE_CONTRACT = "quality_run_coverage/v1"
CHECK_STATUSES = {"pass", "warn", "fail", "error", "not_checked"}
SCAN_SCOPES = {"full", "sample", "partial", "unknown"}

_PROFILE_METRIC_KEYS = (
    "actual_value",
    "expected_value",
    "denominator",
    "total_rows",
    "total_fields",
    "checked_values",
    "missing_fields",
    "invalid_values",
    "duplicate_rows",
    "duplicate_group_count",
    "affected_count",
    "affected_row_count",
    "affected_percentage",
    "score",
    "evidence_gap",
    "basis",
)


def check_results_from_profiles(profiles: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Build a deterministic check-result view from persisted profile facts."""

    profiles = profiles if isinstance(profiles, Mapping) else {}
    results: list[dict[str, Any]] = []
    for dimension in QUALITY_DIMENSIONS:
        profile = profiles.get(dimension)
        if isinstance(profile, Mapping):
            results.append(_profile_check_result(dimension, profile))

    investigation_profile = profiles.get("investigations")
    items = (
        investigation_profile.get("items")
        if isinstance(investigation_profile, Mapping)
        and isinstance(investigation_profile.get("items"), list)
        else []
    )
    for item in items:
        if isinstance(item, Mapping):
            results.append(_investigation_check_result(item))
    return results


def build_quality_run_coverage(
    check_results: Iterable[Mapping[str, Any]],
    *,
    locator_count: int = 0,
    issues: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Aggregate durable check facts without changing their result semantics."""

    normalized = [
        _normalize_check_result(item)
        for item in check_results
        if isinstance(item, Mapping) and str(item.get("check_key") or "").strip()
    ]
    status_counts = {status: 0 for status in CHECK_STATUSES}
    for item in normalized:
        status_counts[item["status"]] += 1
    problem_types = _problem_types_from_issues(issues)
    if not problem_types:
        problem_types = _problem_types_from_check_results(normalized)
    return {
        "contract": QUALITY_RUN_COVERAGE_CONTRACT,
        "summary": {
            "total_check_count": len(normalized),
            "executed_check_count": sum(
                status_counts[status] for status in ("pass", "warn", "fail")
            ),
            "pass_count": status_counts["pass"],
            "warning_count": status_counts["warn"],
            "failure_count": status_counts["fail"],
            "error_count": status_counts["error"],
            "not_checked_count": status_counts["not_checked"],
            "evidence_gap_count": sum(
                1
                for item in normalized
                if item.get("status") == "not_checked" or item.get("skip_reason")
            ),
            "affected_check_count": sum(
                1 for item in normalized if int(item.get("affected_count") or 0) > 0
            ),
            "failure_locator_count": max(int(locator_count or 0), 0),
        },
        "problem_types": problem_types,
        "check_results": normalized,
    }


def normalize_check_status(
    value: Any,
    *,
    check_type: str = "",
    source: str = "",
) -> str:
    """Map executor-specific status values into the immutable API vocabulary."""

    status = str(value or "").strip().casefold()
    if status in CHECK_STATUSES:
        return status
    if status in {"passed", "completed", "success"}:
        return "pass"
    if status == "issues_found":
        # A rejected AI identity proposal is a modeling review signal, rather
        # than a high-severity source-data defect.
        if check_type == "key_candidate" and source == "quality_ai_planner":
            return "warn"
        return "fail"
    if status in {"skipped", "unsupported", "unavailable", "pending", "queued"}:
        return "not_checked"
    if status in {"invalid", "failed", "error"}:
        return "error"
    return "not_checked"


def _profile_check_result(dimension: str, profile: Mapping[str, Any]) -> dict[str, Any]:
    score = _number(profile.get("score"))
    status = normalize_check_status(
        profile.get("status"),
        check_type="dimension_profile",
    )
    if profile.get("status") in (None, ""):
        status = "not_checked" if score is None else "pass"
    scan_scope = _scan_scope(profile.get("scan_scope"))
    metrics = {
        key: profile.get(key)
        for key in _PROFILE_METRIC_KEYS
        if profile.get(key) not in (None, "", [], {})
    }
    evidence_gap = _text(profile.get("evidence_gap"))
    return {
        "check_key": f"profile_{dimension}",
        "check_type": "dimension_profile",
        "dimension": dimension,
        "table_name": None,
        "field_name": None,
        "status": status,
        "scan_scope": scan_scope,
        "execution_mode": _text(profile.get("execution_mode")) or "quality_profile",
        "evidence_basis": _evidence_basis(profile),
        "actual_value": _first_number(
            profile.get("actual_value"),
            profile.get("checked_values"),
            profile.get("total_rows"),
            profile.get("total_fields"),
        ),
        "expected_value": _number(profile.get("expected_value")),
        "denominator": _first_nonnegative_int(
            profile.get("denominator"),
            profile.get("total_rows"),
            profile.get("checked_values"),
            profile.get("total_fields"),
        ),
        "affected_count": _first_nonnegative_int(
            profile.get("affected_count"),
            profile.get("affected_row_count"),
            profile.get("missing_fields"),
            profile.get("invalid_values"),
            profile.get("duplicate_rows"),
        ),
        "affected_percentage": _number(profile.get("affected_percentage")),
        "score": score,
        "metrics": metrics,
        "evidence_gap": evidence_gap or None,
        "skip_reason": evidence_gap if status == "not_checked" else None,
        "source": "profile",
    }


def _investigation_check_result(item: Mapping[str, Any]) -> dict[str, Any]:
    check_type = _text(item.get("kind")) or "investigation"
    source = _text(item.get("source"))
    metrics = item.get("metrics") if isinstance(item.get("metrics"), Mapping) else {}
    table_name = _text(item.get("table_name") or item.get("table")) or None
    key_fields = _fields(item.get("key_fields") or item.get("determinant_fields"))
    field_name = _text(item.get("field_name")) or ", ".join(key_fields) or None
    status = normalize_check_status(
        item.get("status"),
        check_type=check_type,
        source=source,
    )
    evidence_gap = _text(item.get("evidence_gap"))
    error = item.get("error")
    skip_reason = ""
    if status in {"not_checked", "error"}:
        skip_reason = (
            evidence_gap
            or _text(item.get("skip_reason"))
            or _text(error)
        )
    return {
        "check_key": _investigation_check_key(item),
        "check_type": check_type,
        "dimension": _investigation_dimension(item, check_type),
        "table_name": table_name,
        "field_name": field_name,
        "status": status,
        "scan_scope": _scan_scope(item.get("scan_scope")),
        "execution_mode": _text(item.get("execution_mode")) or "quality_investigation",
        "evidence_basis": _investigation_evidence_basis(item),
        "actual_value": _first_number(
            metrics.get("actual_value"),
            metrics.get("row_count"),
            metrics.get("checked_count"),
        ),
        "expected_value": _number(metrics.get("expected_value")),
        "denominator": _first_nonnegative_int(
            metrics.get("denominator"),
            metrics.get("row_count"),
            metrics.get("checked_count"),
        ),
        "affected_count": _first_nonnegative_int(
            metrics.get("affected_count"),
            metrics.get("affected_row_count"),
            metrics.get("duplicate_row_count"),
            metrics.get("empty_key_row_count"),
            metrics.get("violating_determinant_count"),
            metrics.get("orphan_row_count"),
            metrics.get("invalid_count"),
        ),
        "affected_percentage": _number(metrics.get("affected_percentage")),
        "score": _number(metrics.get("score")),
        "metrics": dict(metrics),
        "evidence_gap": evidence_gap or None,
        "skip_reason": skip_reason or None,
        "source": source or "investigation",
        "context": {
            "key_fields": key_fields,
            "dependent_fields": _fields(item.get("dependent_fields")),
            "business_object": _text(item.get("business_object")) or None,
        },
    }


def _normalize_check_result(item: Mapping[str, Any]) -> dict[str, Any]:
    result = dict(item)
    check_type = _text(result.get("check_type")) or "quality_check"
    source = _text(result.get("source"))
    result["check_key"] = _text(result.get("check_key"))
    result["check_type"] = check_type
    result["status"] = normalize_check_status(
        result.get("status"), check_type=check_type, source=source
    )
    result["scan_scope"] = _scan_scope(result.get("scan_scope"))
    result["dimension"] = _text(result.get("dimension")) or "quality"
    result["affected_count"] = _first_nonnegative_int(result.get("affected_count")) or 0
    result["metrics"] = (
        dict(result.get("metrics"))
        if isinstance(result.get("metrics"), Mapping)
        else {}
    )
    return result


def _problem_types_from_issues(
    issues: Iterable[Mapping[str, Any]] | None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for issue in issues or []:
        if not isinstance(issue, Mapping):
            continue
        issue_kind = _text(issue.get("issue_kind") or issue.get("issue_type"))
        dimension = _text(issue.get("dimension")) or "quality"
        table_name = _text(issue.get("table_name") or issue.get("table"))
        field_name = _text(issue.get("field_name") or issue.get("column"))
        signature = (issue_kind, dimension, table_name, field_name)
        if not issue_kind or signature in seen:
            continue
        seen.add(signature)
        rows.append(
            {
                "issue_kind": issue_kind,
                "dimension": dimension,
                "table_name": table_name or None,
                "field_name": field_name or None,
                "severity": _text(issue.get("severity")) or "medium",
                "status": _text(issue.get("status")) or "open",
                "affected_count": _first_nonnegative_int(
                    issue.get("affected_count"), issue.get("affected_row_count")
                )
                or 0,
                "title": _text(issue.get("title")) or None,
                "source": "report_issue",
            }
        )
    return rows


def _problem_types_from_check_results(
    check_results: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    return [
        {
            "issue_kind": _text(item.get("check_type")) or "quality_check",
            "dimension": _text(item.get("dimension")) or "quality",
            "table_name": item.get("table_name"),
            "field_name": item.get("field_name"),
            "severity": "medium" if item.get("status") == "warn" else "high",
            "status": "open",
            "affected_count": int(item.get("affected_count") or 0),
            "title": None,
            "source": "check_result",
        }
        for item in check_results
        if item.get("status") in {"warn", "fail"}
    ]


def _investigation_check_key(item: Mapping[str, Any]) -> str:
    identity = {
        key: item.get(key)
        for key in (
            "kind",
            "table_name",
            "field_name",
            "key_fields",
            "determinant_fields",
            "dependent_fields",
            "relationship_key",
            "from_table",
            "from_fields",
            "to_table",
            "to_fields",
            "source",
        )
    }
    digest = hashlib.sha256(
        json.dumps(identity, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:20]
    return f"investigation_{_text(item.get('kind')) or 'unknown'}_{digest}"


def _investigation_dimension(item: Mapping[str, Any], check_type: str) -> str:
    explicit = _text(item.get("dimension"))
    if explicit in QUALITY_DIMENSIONS:
        return explicit
    if check_type == "key_candidate":
        return "identifiability"
    if check_type == "grain_uniqueness":
        return "uniqueness"
    if check_type == "functional_dependency":
        return "identifiability" if _text(item.get("business_object")) else "consistency"
    if check_type in {"referential_integrity", "join_cardinality", "temporal_consistency"}:
        return "consistency"
    if check_type in {"value_pattern", "domain_distribution", "text_profile"}:
        return "validity"
    return "quality"


def _evidence_basis(profile: Mapping[str, Any]) -> str:
    explicit = _text(profile.get("evidence_basis"))
    if explicit:
        return explicit
    basis = _text(profile.get("basis")).lower()
    if "代理" in basis or "proxy" in basis or profile.get("source_metrics"):
        return "sample_proxy"
    mode = _text(profile.get("execution_mode")).lower()
    if "columnar" in mode:
        return "columnar_full_scan"
    if "aggregate" in mode or "pushdown" in mode:
        return "source_aggregate"
    if _scan_scope(profile.get("scan_scope")) == "full":
        return "persisted_full_scan"
    if _scan_scope(profile.get("scan_scope")) == "sample":
        # 有界样本画像：可计分但置信受限（sampled 等级）
        return "bounded_sample"
    return "unknown"


def _investigation_evidence_basis(item: Mapping[str, Any]) -> str:
    explicit = _text(item.get("evidence_basis"))
    if explicit:
        return explicit
    mode = _text(item.get("execution_mode")).lower()
    if "columnar" in mode:
        return "columnar_full_scan"
    if "aggregate" in mode or "pushdown" in mode or "spill" in mode:
        return "source_aggregate"
    if _scan_scope(item.get("scan_scope")) == "full":
        return "persisted_full_scan"
    return "unknown"


def _scan_scope(value: Any) -> str:
    normalized = _text(value).lower()
    return normalized if normalized in SCAN_SCOPES else "unknown"


def _fields(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    return [str(item).strip() for item in value or [] if str(item).strip()]


def _text(value: Any) -> str:
    return str(value or "").strip()


def _number(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _first_number(*values: Any) -> float | None:
    for value in values:
        normalized = _number(value)
        if normalized is not None:
            return normalized
    return None


def _first_nonnegative_int(*values: Any) -> int | None:
    for value in values:
        if value in (None, ""):
            continue
        try:
            return max(int(value), 0)
        except (TypeError, ValueError):
            continue
    return None


__all__ = [
    "CHECK_STATUSES",
    "QUALITY_RUN_COVERAGE_CONTRACT",
    "build_quality_run_coverage",
    "check_results_from_profiles",
    "normalize_check_status",
]

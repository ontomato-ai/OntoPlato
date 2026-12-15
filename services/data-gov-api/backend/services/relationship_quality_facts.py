"""Shared relationship-quality fact projection for governance stages.

The data-quality adapter, ontology completion gate and mapping dry run all need
to reason about the same downstream relationship risks.  Keep that
interpretation deterministic and small here instead of re-explaining QualityReport
payloads in each tool adapter.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping


RELATIONSHIP_ISSUE_KINDS = {
    "blank_relationship_key",
    "orphan_reference",
    "join_cardinality_risk",
    "join_cardinality_mismatch",
    "endpoint_id_failure",
    "excluded_object_reference",
    "zero_materialized_relation",
}
RELATIONSHIP_QUALITY_DISPOSITIONS = {
    "warn_and_skip_row",
    "review_modeling",
    "block_contract_error",
}
_DISPOSITION_PRIORITY = {
    "warn_and_skip_row": 1,
    "review_modeling": 2,
    "block_contract_error": 3,
}


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def relationship_scan_scope_label(fact: Mapping[str, Any]) -> str:
    """把事实记录的扫描口径渲染成给用户看的短语。

    口径（2026-09-17 用户拍板）：**扫描范围内没有 ≠ 数据源里没有**。建模/治理期用的是受控样本
    （默认每表 200 行，可配 50–1000），真实同步走 data-sync 直读源数据；所以凡是引用扫描结果的
    文案都必须说清是哪一种范围，绝不许把样本或有界扫描写成「全量检查」。
    """

    scope = str((fact or {}).get("scan_scope") or "").strip().lower()
    if scope == "full":
        return "本次全量扫描"
    if scope == "sample":
        return "本次受控样本扫描"
    return "本次扫描"


def _relationship_key(value: Mapping[str, Any]) -> str:
    return str(
        value.get("relationship_key")
        or value.get("relation_key")
        or value.get("edge_key")
        or value.get("target_key")
        or ""
    ).strip()


def _fact_template(key: str) -> dict[str, Any]:
    return {
        "relationship_key": key,
        "driver_row_count": 0,
        "blank_join_count": 0,
        "unmatched_join_count": 0,
        "endpoint_id_failure_count": 0,
        "materialized_relation_count": 0,
        "excluded_object_reference_count": 0,
        "join_cardinality_risk_count": 0,
        "join_cardinality_mismatch_count": 0,
        "sample_rows": [],
        "sample_values": [],
        "issue_kinds": [],
        "scan_scope": None,
        "required": False,
    }


def _fact_for(facts: dict[str, dict[str, Any]], key: str) -> dict[str, Any]:
    return facts.setdefault(key, _fact_template(key))


def _append_unique(target: list[Any], values: Iterable[Any], *, limit: int = 20) -> None:
    seen = {repr(item) for item in target}
    for value in values:
        marker = repr(value)
        if marker in seen:
            continue
        target.append(value)
        seen.add(marker)
        if len(target) >= limit:
            break


def _add_issue_kind(fact: dict[str, Any], kind: str) -> None:
    if kind and kind not in fact["issue_kinds"]:
        fact["issue_kinds"].append(kind)


def _merge_disposition(fact: dict[str, Any], value: Any) -> None:
    disposition = str(value or "").strip()
    if not disposition:
        return
    if disposition not in RELATIONSHIP_QUALITY_DISPOSITIONS:
        raise ValueError(f"不支持的关系质量处置语义：{disposition}")
    current = str(fact.get("disposition") or "").strip()
    if not current or _DISPOSITION_PRIORITY[disposition] > _DISPOSITION_PRIORITY[current]:
        fact["disposition"] = disposition


def _add_report_issue(facts: dict[str, dict[str, Any]], issue: Mapping[str, Any]) -> None:
    kind = str(issue.get("issue_kind") or issue.get("code") or "").strip()
    if kind not in RELATIONSHIP_ISSUE_KINDS:
        return
    key = _relationship_key(issue)
    if not key:
        return
    fact = _fact_for(facts, key)
    _merge_disposition(fact, issue.get("disposition"))
    affected = _int(
        issue.get("affected_count")
        or issue.get("affected_row_count")
        or issue.get("count")
    )
    if kind == "blank_relationship_key":
        fact["blank_join_count"] = max(fact["blank_join_count"], affected)
    elif kind == "orphan_reference":
        fact["unmatched_join_count"] = max(fact["unmatched_join_count"], affected)
    elif kind == "join_cardinality_risk":
        fact["join_cardinality_risk_count"] = max(
            fact["join_cardinality_risk_count"],
            max(affected, 1),
        )
    elif kind == "join_cardinality_mismatch":
        fact["join_cardinality_mismatch_count"] = max(
            fact["join_cardinality_mismatch_count"],
            max(affected, 1),
        )
    elif kind == "endpoint_id_failure":
        fact["endpoint_id_failure_count"] = max(
            fact["endpoint_id_failure_count"],
            affected,
        )
    elif kind == "excluded_object_reference":
        fact["excluded_object_reference_count"] = max(
            fact["excluded_object_reference_count"],
            affected,
        )
    elif kind == "zero_materialized_relation":
        _add_issue_kind(fact, "zero_materialized_relation")
    if issue.get("sample_size") is not None:
        fact["driver_row_count"] = max(fact["driver_row_count"], _int(issue.get("sample_size")))
    scan_scope = str(issue.get("scan_scope") or "").strip()
    if scan_scope and not fact.get("scan_scope"):
        fact["scan_scope"] = scan_scope
    _append_unique(fact["sample_rows"], _list(issue.get("sample_rows")))
    _append_unique(fact["sample_values"], _list(issue.get("sample_values")))
    _add_issue_kind(fact, kind)


def _iter_investigation_items(report_payload: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    direct_profiles = _mapping(report_payload.get("profiles"))
    direct_investigations = _mapping(direct_profiles.get("investigations"))
    for item in _list(direct_investigations.get("items")):
        if isinstance(item, dict):
            yield item

    report_data = _mapping(report_payload.get("report_data"))
    nested_profiles = _mapping(report_data.get("profiles"))
    nested_investigations = _mapping(nested_profiles.get("investigations"))
    for item in _list(nested_investigations.get("items")):
        if isinstance(item, dict):
            yield item


def _add_investigation_item(facts: dict[str, dict[str, Any]], item: Mapping[str, Any]) -> None:
    key = _relationship_key(item)
    if not key:
        return
    kind = str(item.get("kind") or "").strip()
    metrics = _mapping(item.get("metrics"))
    fact = _fact_for(facts, key)
    _merge_disposition(fact, item.get("disposition"))
    if item.get("required") is not None:
        fact["required"] = bool(fact["required"] or item.get("required"))
    scan_scope = str(item.get("scan_scope") or "").strip()
    if scan_scope and not fact.get("scan_scope"):
        fact["scan_scope"] = scan_scope
    if kind == "referential_integrity":
        fact["driver_row_count"] = max(
            fact["driver_row_count"],
            _int(metrics.get("source_row_count") or metrics.get("driver_row_count")),
        )
        if item.get("blank_is_issue", True):
            fact["blank_join_count"] = max(
                fact["blank_join_count"],
                _int(metrics.get("blank_join_count")),
            )
        fact["unmatched_join_count"] = max(
            fact["unmatched_join_count"],
            _int(metrics.get("orphan_row_count") or metrics.get("unmatched_join_count")),
        )
        if fact["blank_join_count"] > 0 and item.get("blank_is_issue", True):
            _add_issue_kind(fact, "blank_relationship_key")
        if fact["unmatched_join_count"] > 0:
            _add_issue_kind(fact, "orphan_reference")
    elif kind == "join_cardinality":
        status = str(item.get("status") or "").strip()
        inferred = str(metrics.get("inferred_cardinality") or "").strip()
        expected = str(metrics.get("expected_cardinality") or "").strip()
        if inferred == "many_to_many":
            fact["join_cardinality_risk_count"] = max(
                fact["join_cardinality_risk_count"],
                _int(metrics.get("source_duplicate_key_count"))
                + _int(metrics.get("target_duplicate_key_count"))
                or 1,
            )
            _add_issue_kind(fact, "join_cardinality_risk")
        if status == "issues_found" and expected and inferred and inferred != expected:
            fact["join_cardinality_mismatch_count"] = max(
                fact["join_cardinality_mismatch_count"],
                1,
            )
            _add_issue_kind(fact, "join_cardinality_mismatch")
def _add_pipeline_quality(facts: dict[str, dict[str, Any]], item: Mapping[str, Any]) -> None:
    key = _relationship_key(item)
    if not key:
        return
    fact = _fact_for(facts, key)
    _merge_disposition(fact, item.get("disposition"))
    for field in (
        "driver_row_count",
        "blank_join_count",
        "unmatched_join_count",
        "endpoint_id_failure_count",
        "materialized_relation_count",
        "excluded_object_reference_count",
    ):
        fact[field] = max(_int(fact.get(field)), _int(item.get(field)))
    if item.get("required") is not None:
        fact["required"] = bool(fact["required"] or item.get("required"))
    scan_scope = str(item.get("scan_scope") or "").strip()
    if scan_scope and not fact.get("scan_scope"):
        fact["scan_scope"] = scan_scope
    if fact["blank_join_count"] > 0:
        _add_issue_kind(fact, "blank_relationship_key")
    if fact["unmatched_join_count"] > 0:
        _add_issue_kind(fact, "orphan_reference")
    if fact["endpoint_id_failure_count"] > 0:
        _add_issue_kind(fact, "endpoint_id_failure")
    if fact["excluded_object_reference_count"] > 0:
        _add_issue_kind(fact, "excluded_object_reference")


def build_relationship_quality_facts(
    report_payload: Mapping[str, Any] | None,
    *,
    pipeline_relationship_quality: Iterable[Mapping[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Return relationship-keyed quality facts from report and pipeline payloads."""

    payload = report_payload if isinstance(report_payload, Mapping) else {}
    facts: dict[str, dict[str, Any]] = {}
    for issue in _list(payload.get("issues")):
        if isinstance(issue, dict):
            _add_report_issue(facts, issue)
    for item in _iter_investigation_items(payload):
        _add_investigation_item(facts, item)
    for item in pipeline_relationship_quality or []:
        if isinstance(item, dict):
            _add_pipeline_quality(facts, item)
    return {
        key: fact
        for key, fact in sorted(facts.items())
        if fact.get("issue_kinds") or any(
            _int(fact.get(field)) > 0
            for field in (
                "blank_join_count",
                "unmatched_join_count",
                "endpoint_id_failure_count",
                "excluded_object_reference_count",
                "join_cardinality_risk_count",
                "join_cardinality_mismatch_count",
            )
        )
    }


def classify_relationship_quality_facts(
    facts: Mapping[str, Mapping[str, Any]],
    *,
    required_relationship_keys: Iterable[str] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Classify observed data gaps separately from explicit contract errors."""

    required_keys = {str(item).strip() for item in required_relationship_keys or [] if str(item).strip()}
    blocking: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for key in sorted(facts):
        raw = facts[key]
        fact = dict(raw)
        fact["relationship_key"] = str(fact.get("relationship_key") or key)
        required = bool(fact.get("required") or fact["relationship_key"] in required_keys)
        fact["required"] = required
        disposition = str(fact.get("disposition") or "").strip()
        if disposition and disposition not in RELATIONSHIP_QUALITY_DISPOSITIONS:
            raise ValueError(f"不支持的关系质量处置语义：{disposition}")
        if not disposition:
            disposition = (
                "review_modeling"
                if _int(fact.get("join_cardinality_mismatch_count")) > 0
                or _int(fact.get("join_cardinality_risk_count")) > 0
                else "warn_and_skip_row"
            )
        fact["disposition"] = disposition
        if disposition == "block_contract_error":
            blocking.append(fact)
        elif (
            _int(fact.get("blank_join_count")) > 0
            or _int(fact.get("unmatched_join_count")) > 0
            or _int(fact.get("endpoint_id_failure_count")) > 0
            or _int(fact.get("excluded_object_reference_count")) > 0
            or _int(fact.get("join_cardinality_risk_count")) > 0
            or _int(fact.get("join_cardinality_mismatch_count")) > 0
        ):
            warnings.append(fact)
    return {"blocking": blocking, "warnings": warnings}


def merge_relationship_quality_facts(
    target: dict[str, dict[str, Any]],
    source: Mapping[str, Mapping[str, Any]],
) -> None:
    additive_fields = {
        "driver_row_count",
        "blank_join_count",
        "unmatched_join_count",
        "endpoint_id_failure_count",
        "materialized_relation_count",
        "excluded_object_reference_count",
        "join_cardinality_risk_count",
        "join_cardinality_mismatch_count",
    }
    for key, raw_fact in source.items():
        fact = target.setdefault(str(key), {"relationship_key": str(key)})
        for field in additive_fields:
            fact[field] = _int(fact.get(field)) + _int(raw_fact.get(field))
        fact["required"] = bool(fact.get("required") or raw_fact.get("required"))
        _merge_disposition(fact, raw_fact.get("disposition"))
        if raw_fact.get("scan_scope") and not fact.get("scan_scope"):
            fact["scan_scope"] = raw_fact.get("scan_scope")
        for list_field in ("sample_rows", "sample_values", "issue_kinds"):
            values = list(fact.get(list_field) or [])
            _append_unique(values, _list(raw_fact.get(list_field)))
            fact[list_field] = values[:20]


async def load_latest_project_relationship_quality_facts(
    db: Any,
    *,
    project_id: int,
    relationship_keys: Iterable[str] | None = None,
    limit: int = 50,
) -> dict[str, dict[str, Any]]:
    """Load latest per-datasource relationship facts from persisted QualityReports."""

    from sqlalchemy import select

    from app.models import QualityReport

    wanted = {
        str(item).strip()
        for item in relationship_keys or []
        if str(item).strip()
    }
    reports = (
        await db.execute(
            select(QualityReport)
            .where(QualityReport.project_id == int(project_id))
            .order_by(QualityReport.id.desc())
            .limit(max(1, min(int(limit or 50), 200)))
        )
    ).scalars().all()
    latest_by_datasource: dict[Any, Any] = {}
    for report in reports:
        key = getattr(report, "datasource_id", None)
        if key not in latest_by_datasource:
            latest_by_datasource[key] = report

    merged: dict[str, dict[str, Any]] = {}
    for report in latest_by_datasource.values():
        facts = build_relationship_quality_facts(
            {
                "issues": list(getattr(report, "issues", None) or []),
                "report_data": dict(getattr(report, "report_data", None) or {}),
            }
        )
        if wanted:
            facts = {key: fact for key, fact in facts.items() if key in wanted}
        merge_relationship_quality_facts(merged, facts)
    return merged


__all__ = [
    "RELATIONSHIP_ISSUE_KINDS",
    "RELATIONSHIP_QUALITY_DISPOSITIONS",
    "build_relationship_quality_facts",
    "classify_relationship_quality_facts",
    "load_latest_project_relationship_quality_facts",
    "merge_relationship_quality_facts",
]

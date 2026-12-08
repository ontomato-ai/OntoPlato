"""Convert quality profile/report payloads into durable fact contracts."""

from __future__ import annotations

from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.quality_execution import QualityCheckRun, QualityFailureLocator, QualityMetric, QualityRun
from services.quality_execution.contracts import (
    QualityFailureLocatorPayload,
    QualityMetricPayload,
)
from services.quality_execution.coverage import QUALITY_DIMENSIONS


def metric_payloads_from_profiles(
    profiles: Mapping[str, Any],
) -> list[QualityMetricPayload]:
    metrics: list[QualityMetricPayload] = []
    for dimension, raw_profile in profiles.items():
        if str(dimension) not in QUALITY_DIMENSIONS:
            continue
        if not isinstance(raw_profile, Mapping):
            continue
        score = raw_profile.get("score")
        scan_scope = str(raw_profile.get("scan_scope") or "unknown").strip().lower()
        if scan_scope not in {"full", "sample", "partial", "unknown"}:
            scan_scope = "unknown"
        raw_status = str(raw_profile.get("status") or "").strip().lower()
        status = raw_status if raw_status in {"pass", "warn", "fail", "error", "not_checked"} else (
            "not_checked" if score is None else "pass"
        )
        metrics.append(
            QualityMetricPayload(
                check_key=f"profile_{dimension}",
                dimension=str(dimension),
                status=status,
                scan_scope=scan_scope,
                evidence_basis=_evidence_basis(raw_profile),
                actual_value=_first_numeric(
                    raw_profile.get("actual_value"),
                    raw_profile.get("checked_values"),
                    raw_profile.get("total_rows"),
                ),
                expected_value=_first_numeric(raw_profile.get("expected_value")),
                denominator=_first_int(
                    raw_profile.get("denominator"),
                    raw_profile.get("total_rows"),
                    raw_profile.get("checked_values"),
                    raw_profile.get("total_fields"),
                ),
                affected_count=_first_int(
                    raw_profile.get("affected_count"),
                    raw_profile.get("invalid_values"),
                    raw_profile.get("duplicate_rows"),
                    raw_profile.get("missing_fields"),
                ),
                affected_percentage=_first_float(raw_profile.get("affected_percentage")),
                score=float(score) if score is not None else None,
                execution_ref={
                    "execution_mode": raw_profile.get("execution_mode"),
                    "metric": {
                        key: raw_profile.get(key)
                        for key in (
                            "metric_key", "checked_values", "invalid_values", "missing_fields",
                            "duplicate_rows", "duplicate_group_count", "affected_count",
                            "affected_percentage", "evidence_gap", "basis",
                        )
                        if raw_profile.get(key) not in (None, "", [], {})
                    },
                    "metric_key": raw_profile.get("metric_key"),
                },
            )
        )
    return metrics


def failure_locator_payloads_from_issues(
    issues: list[Mapping[str, Any]],
    *,
    source_revision: str,
    locator_limit: int = 100,
) -> list[QualityFailureLocatorPayload]:
    locators: list[QualityFailureLocatorPayload] = []
    limit = max(0, min(int(locator_limit), 1000))
    for issue in issues:
        if not isinstance(issue, Mapping) or len(locators) >= limit:
            continue
        rows = list(issue.get("sample_rows") or [])
        values = list(issue.get("sample_values") or [])
        for index, row_index in enumerate(rows):
            if len(locators) >= limit:
                break
            try:
                normalized_row_index = int(row_index)
            except (TypeError, ValueError):
                continue
            locators.append(
                QualityFailureLocatorPayload(
                    source_revision=str(source_revision),
                    table_name=str(issue.get("table_name") or issue.get("table") or "unknown"),
                    field_name=str(issue.get("field_name") or issue.get("column") or "") or None,
                    row_locator={
                        "row_index": normalized_row_index,
                        "issue_kind": str(issue.get("issue_kind") or "quality_issue"),
                    },
                    locator_kind="file_row" if str(issue.get("scan_scope") or "") == "full" else "sample_only",
                    sample_value=values[index] if index < len(values) else None,
                )
            )
    return locators


async def persist_quality_facts(
    db: AsyncSession,
    *,
    run: QualityRun,
    profile_payload: Mapping[str, Any],
    locator_limit: int = 100,
) -> dict[str, int]:
    """Persist profile metrics and bounded locators idempotently for one run."""

    profiles = profile_payload.get("profiles")
    profiles = profiles if isinstance(profiles, Mapping) else {}
    metrics = metric_payloads_from_profiles(profiles)
    issues = profile_payload.get("issues")
    issues = issues if isinstance(issues, list) else []
    locators = failure_locator_payloads_from_issues(
        issues,
        source_revision=str(run.source_revision),
        locator_limit=locator_limit,
    )
    metric_count = 0
    locator_count = 0
    for metric in metrics:
        check_run_id = _stable_id(run.run_id, metric.check_key)
        check_run = (
            await db.execute(
                select(QualityCheckRun).where(QualityCheckRun.check_run_id == check_run_id)
            )
        ).scalar_one_or_none()
        if check_run is None:
            check_run = QualityCheckRun(
                check_run_id=check_run_id,
                run_id=run.run_id,
                check_key=metric.check_key,
                dimension=metric.dimension,
                status=metric.status,
                scan_scope=metric.scan_scope,
                execution_mode=str(metric.execution_ref.get("execution_mode") or "quality_profile"),
                metrics={"score": metric.score},
            )
            db.add(check_run)
            await db.flush()
        existing_metric = (
            await db.execute(
                select(QualityMetric).where(
                    QualityMetric.run_id == run.run_id,
                    QualityMetric.check_run_id == check_run_id,
                    QualityMetric.check_key == metric.check_key,
                )
            )
        ).scalar_one_or_none()
        if existing_metric is None:
            db.add(
                QualityMetric(
                    run_id=run.run_id,
                    check_run_id=check_run_id,
                    check_key=metric.check_key,
                    dimension=metric.dimension,
                    status=metric.status,
                    scan_scope=metric.scan_scope,
                    evidence_basis=metric.evidence_basis,
                    actual_value=metric.actual_value,
                    expected_value=metric.expected_value,
                    denominator=metric.denominator,
                    affected_count=metric.affected_count,
                    affected_percentage=metric.affected_percentage,
                    score=metric.score,
                    execution_ref=metric.execution_ref,
                )
            )
            metric_count += 1
    await db.flush()
    locator_check_run_id = _stable_id(run.run_id, "failure_locators")
    locator_check_run = (
        await db.execute(
            select(QualityCheckRun).where(QualityCheckRun.check_run_id == locator_check_run_id)
        )
    ).scalar_one_or_none()
    if locator_check_run is None and locators:
        db.add(
            QualityCheckRun(
                check_run_id=locator_check_run_id,
                run_id=run.run_id,
                check_key="failure_locators",
                dimension="quality",
                status="completed",
                scan_scope=(
                    "sample"
                    if any(item.locator_kind == "sample_only" for item in locators)
                    else "full"
                ),
                execution_mode="quality_profile",
                metrics={"locator_count": len(locators)},
            )
        )
        await db.flush()
    for index, locator in enumerate(locators):
        locator_id = _stable_id(run.run_id, "locator", str(index), locator.table_name, str(locator.row_locator))
        existing = (
            await db.execute(
                select(QualityFailureLocator).where(QualityFailureLocator.locator_id == locator_id)
            )
        ).scalar_one_or_none()
        if existing is not None:
            continue
        db.add(
            QualityFailureLocator(
                locator_id=locator_id,
                run_id=run.run_id,
                check_run_id=locator_check_run_id,
                source_revision=locator.source_revision,
                table_name=locator.table_name,
                field_name=locator.field_name,
                locator_kind=locator.locator_kind,
                row_locator=locator.row_locator,
                business_key=locator.business_key,
                sample_value=locator.sample_value,
            )
        )
        locator_count += 1
    await db.flush()
    return {"metric_count": metric_count, "locator_count": locator_count}


def _evidence_basis(profile: Mapping[str, Any]) -> str:
    explicit = str(profile.get("evidence_basis") or "").strip()
    if explicit:
        return explicit
    basis = str(profile.get("basis") or "").lower()
    if "代理" in basis or "proxy" in basis or profile.get("source_metrics"):
        return "sample_proxy"
    mode = str(profile.get("execution_mode") or "").strip().lower()
    if "columnar" in mode:
        return "columnar_full_scan"
    if "aggregate" in mode or "pushdown" in mode:
        return "source_aggregate"
    if str(profile.get("scan_scope") or "").strip().lower() == "full":
        return "persisted_full_scan"
    if str(profile.get("scan_scope") or "").strip().lower() == "sample":
        # 有界样本画像：可计分但置信受限（sampled 等级）
        return "bounded_sample"
    return "legacy_input"


def _first_int(*values: Any) -> int | None:
    for value in values:
        if value in (None, ""):
            continue
        try:
            return max(int(value), 0)
        except (TypeError, ValueError):
            continue
    return None


def _first_float(*values: Any) -> float | None:
    for value in values:
        if value in (None, ""):
            continue
        try:
            return float(value)
        except (TypeError, ValueError):
            continue
    return None


def _first_numeric(*values: Any) -> float | None:
    return _first_float(*values)


def _stable_id(*parts: str) -> str:
    import hashlib

    raw = "|".join(str(part or "") for part in parts)
    return f"qf_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:48]}"


__all__ = [
    "failure_locator_payloads_from_issues",
    "metric_payloads_from_profiles",
    "persist_quality_facts",
]

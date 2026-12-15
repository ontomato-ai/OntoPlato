"""Evidence-aware quality score aggregation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable

from services.quality_execution.contracts import QualityMetricPayload


QUALITY_DIMENSIONS = (
    "completeness",
    "accuracy",
    "consistency",
    "uniqueness",
    "validity",
    "identifiability",
)

_DETERMINISTIC_EVIDENCE = {
    "source_constraint",
    "source_aggregate",
    "persisted_full_scan",
    "columnar_full_scan",
}
_BUSINESS_EVIDENCE = {"business_rule", "reference_dataset", "reconciliation"}
# 有界样本画像：可信度介于权威依据与代理依据之间，可计分但必须标注“基于样本”
_SAMPLED_EVIDENCE = {"api_sample", "bounded_sample"}
_PROXY_EVIDENCE = {"sample_proxy", "model_hypothesis"}


@dataclass(frozen=True)
class QualityScoreResult:
    overall_score: float | None
    evaluated_score: float | None
    dimension_scores: dict[str, float]
    dimension_evidence: dict[str, str]
    dimension_confidence: dict[str, str]
    unassessed_dimensions: list[str]
    quality_status: str
    governance_status: str
    blocking_issue_count: int = 0
    evaluated_metric_count: int = 0
    scan_scopes: list[str] = field(default_factory=list)
    proxy_dimensions: list[str] = field(default_factory=list)
    unknown_dimensions: list[str] = field(default_factory=list)
    sampled_dimensions: list[str] = field(default_factory=list)
    authoritative_dimension_count: int = 0
    sampled_dimension_count: int = 0
    evidence_coverage: float = 0.0


def _confidence_for_evidence(evidence_basis: str) -> str:
    if evidence_basis in _DETERMINISTIC_EVIDENCE:
        return "deterministic"
    if evidence_basis in _BUSINESS_EVIDENCE:
        return "business_rule"
    if evidence_basis in _SAMPLED_EVIDENCE:
        return "sampled"
    if evidence_basis in _PROXY_EVIDENCE:
        return "proxy"
    return "unknown"


def _mean(values: Iterable[float]) -> float:
    values = list(values)
    return round(sum(values) / len(values), 1) if values else 0.0


def aggregate_quality_scores(
    metrics: Iterable[QualityMetricPayload],
    *,
    blocking_issue_count: int = 0,
) -> QualityScoreResult:
    """Aggregate only evaluated metrics and preserve evidence limitations."""

    normalized = list(metrics)
    evaluated = [
        metric
        for metric in normalized
        if metric.status not in {"not_checked", "error"} and metric.score is not None
    ]
    by_dimension: dict[str, list[QualityMetricPayload]] = {}
    for metric in evaluated:
        by_dimension.setdefault(metric.dimension, []).append(metric)

    dimension_scores = {
        dimension: _mean(item.score for item in items if item.score is not None)
        for dimension, items in sorted(by_dimension.items())
    }
    dimension_evidence = {
        dimension: _preferred_evidence(items)
        for dimension, items in sorted(by_dimension.items())
    }
    dimension_confidence = {
        dimension: _confidence_for_evidence(evidence)
        for dimension, evidence in dimension_evidence.items()
    }
    proxy_dimensions = sorted(
        dimension
        for dimension, confidence in dimension_confidence.items()
        if confidence == "proxy"
    )
    sampled_dimensions = sorted(
        dimension
        for dimension, confidence in dimension_confidence.items()
        if confidence == "sampled"
    )
    authoritative_dimensions = sorted(
        dimension
        for dimension, confidence in dimension_confidence.items()
        if confidence in {"deterministic", "business_rule"}
    )
    authoritative_scores = [dimension_scores[dimension] for dimension in authoritative_dimensions]
    unknown_dimensions = sorted(
        dimension
        for dimension, confidence in dimension_confidence.items()
        if confidence == "unknown"
    )
    # 样本画像不再计入“未评估”：它们有分数，但仅覆盖有界样本
    unassessed = sorted(
        set(QUALITY_DIMENSIONS).difference(authoritative_dimensions).difference(sampled_dimensions)
    )
    normalized_blocking_count = max(int(blocking_issue_count or 0), 0)
    if normalized_blocking_count:
        quality_status = "blocked"
        governance_status = "blocked"
    elif unassessed or proxy_dimensions or unknown_dimensions:
        quality_status = "partial"
        governance_status = "needs_review"
    elif sampled_dimensions:
        # 全部维度都有评分依据，但部分仅基于有界样本：样本受限评估
        quality_status = "sample_limited"
        governance_status = "ready"
    else:
        quality_status = "assessed"
        governance_status = "ready"

    evaluated_score = _mean(authoritative_scores) if authoritative_scores else None
    return QualityScoreResult(
        # A value is a true overall score only after all six dimensions have
        # authoritative evidence. The evaluated mean remains available for
        # trend/debugging without presenting partial evidence as full quality.
        overall_score=(
            evaluated_score
            if len(authoritative_dimensions) == len(QUALITY_DIMENSIONS)
            else None
        ),
        evaluated_score=evaluated_score,
        dimension_scores=dimension_scores,
        dimension_evidence=dimension_evidence,
        dimension_confidence=dimension_confidence,
        unassessed_dimensions=unassessed,
        quality_status=quality_status,
        governance_status=governance_status,
        blocking_issue_count=normalized_blocking_count,
        evaluated_metric_count=len(evaluated),
        scan_scopes=sorted({metric.scan_scope for metric in normalized}),
        proxy_dimensions=proxy_dimensions,
        unknown_dimensions=unknown_dimensions,
        sampled_dimensions=sampled_dimensions,
        authoritative_dimension_count=len(authoritative_dimensions),
        sampled_dimension_count=len(sampled_dimensions),
        evidence_coverage=len(authoritative_dimensions) / len(QUALITY_DIMENSIONS),
    )


def metrics_from_dimension_scores(
    dimension_scores: dict[str, float | None],
    profiles: dict[str, object] | None = None,
) -> list[QualityMetricPayload]:
    """Convert existing profile/report fields into evidence-aware metrics."""

    profiles = profiles or {}
    metrics: list[QualityMetricPayload] = []
    for dimension, raw_score in dimension_scores.items():
        profile = profiles.get(dimension)
        profile = profile if isinstance(profile, dict) else {}
        score = float(raw_score) if raw_score is not None else None
        scan_scope = str(profile.get("scan_scope") or "unknown").strip().lower()
        if scan_scope not in {"full", "sample", "partial", "unknown"}:
            scan_scope = "unknown"
        evidence_basis = _profile_evidence_basis(dimension, profile)
        status = str(profile.get("status") or "").strip().lower()
        if status not in {"pass", "warn", "fail", "error", "not_checked"}:
            status = "not_checked" if score is None else "pass"
        metrics.append(
            QualityMetricPayload(
                check_key=f"profile_{dimension}",
                dimension=dimension,
                status=status,
                scan_scope=scan_scope,
                evidence_basis=evidence_basis,
                score=score,
            )
        )
    return metrics


def _profile_evidence_basis(dimension: str, profile: dict[str, object]) -> str:
    explicit = str(profile.get("evidence_basis") or "").strip()
    if explicit:
        return explicit
    basis = str(profile.get("basis") or "").lower()
    if "代理" in basis or "proxy" in basis or profile.get("source_metrics"):
        return "sample_proxy"
    if str(profile.get("scan_scope") or "").strip().lower() == "full":
        execution_mode = str(profile.get("execution_mode") or "").strip().lower()
        if "columnar" in execution_mode:
            return "columnar_full_scan"
        if "aggregate" in execution_mode or "pushdown" in execution_mode:
            return "source_aggregate"
        return "persisted_full_scan"
    if str(profile.get("scan_scope") or "").strip().lower() == "sample":
        # 有界样本画像：可计分但置信受限
        return "bounded_sample"
    return "legacy_input"


def _preferred_evidence(metrics: Iterable[QualityMetricPayload]) -> str:
    evidence = {metric.evidence_basis for metric in metrics}
    for candidate in ("columnar_full_scan", "persisted_full_scan", "source_aggregate", "source_constraint"):
        if candidate in evidence:
            return candidate
    for candidate in ("business_rule", "reference_dataset", "reconciliation", "bounded_sample", "api_sample", "sample_proxy", "model_hypothesis"):
        if candidate in evidence:
            return candidate
    return sorted(evidence)[0] if evidence else "unknown"


__all__ = [
    "QUALITY_DIMENSIONS",
    "QualityScoreResult",
    "aggregate_quality_scores",
    "metrics_from_dimension_scores",
]

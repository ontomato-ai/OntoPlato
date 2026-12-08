"""Stable, evidence-bound quality finding identities and normalization."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import GovernanceQualityFinding, QualityRun, QualityRunFinding

_FINGERPRINT_KEYS = (
    "issue_kind",
    "dimension",
    "table_name",
    "field_name",
    "key_fields",
    "determinant_fields",
    "dependent_fields",
    "relationship_key",
    "business_object",
)


def finding_fingerprint(
    *,
    project_id: int,
    datasource_id: int,
    source_revision: str,
    finding: Mapping[str, Any],
) -> str:
    identity = {
        "project_id": int(project_id),
        "datasource_id": int(datasource_id),
        "source_revision": str(source_revision),
        "finding": {
            key: finding.get(key)
            for key in _FINGERPRINT_KEYS
            if finding.get(key) not in (None, "", [], {})
        },
    }
    digest = hashlib.sha256(
        json.dumps(identity, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    return f"govq_{digest[:32]}"


def can_resolve_findings(*, scan_scope: str, source_revision: str) -> bool:
    return str(scan_scope or "").strip().lower() == "full" and bool(str(source_revision or "").strip())


def normalize_quality_finding(
    finding: Mapping[str, Any],
    *,
    project_id: int,
    datasource_id: int,
    source_revision: str,
) -> dict[str, Any]:
    raw = dict(finding)
    issue_kind = str(raw.get("issue_kind") or raw.get("finding_type") or "quality_issue").strip()
    severity = str(raw.get("severity") or "medium").strip().lower()
    dimension = str(raw.get("dimension") or "").strip()
    responsibility = str(raw.get("responsibility") or "").strip() or _responsibility_for_dimension(dimension)
    blocking = bool(raw.get("blocking")) or severity in {"critical", "high"} and issue_kind in {
        "candidate_key_duplicate",
        "duplicate_business_grain",
        "identity_conflict",
        "orphan_reference",
        "join_cardinality_risk",
    }
    normalized = {
        "finding_id": finding_fingerprint(
            project_id=project_id,
            datasource_id=datasource_id,
            source_revision=source_revision,
            finding=raw,
        ),
        "project_id": int(project_id),
        "datasource_id": int(datasource_id),
        "detected_stage": "datasource_assessment",
        "responsibility": responsibility,
        "severity": severity,
        "blocking": blocking,
        "status": str(raw.get("status") or "open").strip().lower(),
        "issue_kind": issue_kind,
        "dimension": dimension,
        "table_name": raw.get("table_name") or raw.get("table"),
        "field_name": raw.get("field_name") or raw.get("column"),
        "row_number": (raw.get("sample_rows") or [None])[0],
        "sample_value": (raw.get("sample_values") or [None])[0],
        "description": str(raw.get("description") or "发现数据质量问题。"),
        "cause": raw.get("cause"),
        "downstream_impact": raw.get("impact") or raw.get("downstream_impact"),
        "recommendation": raw.get("recommendation"),
        "source_type": "deterministic_quality_check",
        "source_ref": {
            "source_revision": str(source_revision),
            "quality_run_id": raw.get("quality_run_id"),
            "issue_kind": issue_kind,
            "dimension": dimension,
            "scan_scope": str(raw.get("scan_scope") or "unknown"),
            "key_fields": raw.get("key_fields") or raw.get("determinant_fields") or [],
            "dependent_fields": list(raw.get("dependent_fields") or []),
            "affected_count": int(raw.get("affected_count") or 0),
            "affected_row_count": int(
                raw.get("affected_row_count") or raw.get("affected_count") or 0
            ),
            "resolution_options": list(raw.get("resolution_options") or []),
            "sample_rows": list(raw.get("sample_rows") or [])[:1000],
            "sample_values": list(raw.get("sample_values") or [])[:1000],
            # 冲突值明细：身份字段取值对应的依赖字段冲突取值（供质量问题卡片展示）
            "conflict_examples": list(raw.get("conflict_examples") or [])[:10],
        },
        "affected_count": int(raw.get("affected_count") or 0),
        "affected_row_count": int(raw.get("affected_row_count") or raw.get("affected_count") or 0),
        "sample_rows": list(raw.get("sample_rows") or [])[:10],
        "sample_values": list(raw.get("sample_values") or [])[:10],
        "resolution_options": list(raw.get("resolution_options") or []),
    }
    return normalized


async def upsert_quality_findings(
    db: AsyncSession,
    *,
    findings: list[Mapping[str, Any]],
    project_id: int,
    datasource_id: int,
    source_revision: str,
) -> int:
    """Upsert current source findings while preserving lifecycle timestamps."""

    from app.time_utils import utc_now

    changed = 0
    now = utc_now()
    requested_run_ids = {
        str(item.get("quality_run_id") or "").strip()
        for item in findings
        if isinstance(item, Mapping) and str(item.get("quality_run_id") or "").strip()
    }
    valid_run_ids: set[str] = set()
    if requested_run_ids:
        valid_run_ids = {
            str(run_id)
            for run_id in (
                await db.execute(
                    select(QualityRun.run_id).where(
                        QualityRun.run_id.in_(requested_run_ids),
                        QualityRun.project_id == int(project_id),
                        QualityRun.datasource_id == int(datasource_id),
                    )
                )
            ).scalars().all()
        }
    for raw in findings:
        normalized = normalize_quality_finding(
            raw,
            project_id=project_id,
            datasource_id=datasource_id,
            source_revision=source_revision,
        )
        existing = (
            await db.execute(
                select(GovernanceQualityFinding).where(
                    GovernanceQualityFinding.finding_id == normalized["finding_id"]
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            existing = GovernanceQualityFinding(
                **{
                    key: normalized[key]
                    for key in (
                        "finding_id",
                        "project_id",
                        "datasource_id",
                        "detected_stage",
                        "responsibility",
                        "severity",
                        "blocking",
                        "status",
                        "table_name",
                        "field_name",
                        "row_number",
                        "sample_value",
                        "description",
                        "cause",
                        "downstream_impact",
                        "recommendation",
                        "source_type",
                        "source_ref",
                    )
                }
            )
            db.add(existing)
            await db.flush()
        else:
            existing.status = "open"
            existing.blocking = bool(normalized["blocking"])
            existing.severity = normalized["severity"]
            existing.description = normalized["description"]
            existing.cause = normalized["cause"]
            existing.downstream_impact = normalized["downstream_impact"]
            existing.recommendation = normalized["recommendation"]
            existing.source_ref = normalized["source_ref"]
            existing.last_detected_at = now
            existing.resolved_at = None
            existing.updated_at = now
        quality_run_id = str(normalized["source_ref"].get("quality_run_id") or "").strip()
        if quality_run_id and quality_run_id in valid_run_ids:
            association = (
                await db.execute(
                    select(QualityRunFinding).where(
                        QualityRunFinding.run_id == quality_run_id,
                        QualityRunFinding.finding_id == normalized["finding_id"],
                    )
                )
            ).scalar_one_or_none()
            if association is None:
                db.add(
                    QualityRunFinding(
                        run_id=quality_run_id,
                        finding_id=normalized["finding_id"],
                        finding_snapshot=normalized,
                    )
                )
        changed += 1
    await db.flush()
    return changed


async def resolve_quality_findings_not_seen(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
    source_revision: str,
    seen_finding_ids: set[str],
    scan_scope: str,
) -> int:
    """Resolve only same-revision findings absent from a complete scan."""

    if not can_resolve_findings(
        scan_scope=scan_scope,
        source_revision=source_revision,
    ):
        return 0
    from app.time_utils import utc_now

    result = await db.execute(
        select(GovernanceQualityFinding).where(
            GovernanceQualityFinding.project_id == int(project_id),
            GovernanceQualityFinding.datasource_id == int(datasource_id),
            GovernanceQualityFinding.status.in_(["open", "investigating"]),
        )
    )
    now = utc_now()
    resolved = 0
    for finding in result.scalars().all():
        source_ref = finding.source_ref if isinstance(finding.source_ref, Mapping) else {}
        if str(source_ref.get("source_revision") or "") != str(source_revision):
            continue
        if finding.finding_id in seen_finding_ids:
            continue
        finding.status = "resolved"
        finding.blocking = False
        finding.resolved_at = now
        finding.updated_at = now
        resolved += 1
    await db.flush()
    return resolved


def _responsibility_for_dimension(dimension: str) -> str:
    if dimension in {"completeness", "accuracy", "consistency", "uniqueness", "validity", "identifiability"}:
        return "source_data"
    return "governance_config"


__all__ = [
    "can_resolve_findings",
    "finding_fingerprint",
    "normalize_quality_finding",
    "resolve_quality_findings_not_seen",
    "upsert_quality_findings",
]

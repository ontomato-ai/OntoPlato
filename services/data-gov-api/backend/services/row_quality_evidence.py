"""Read durable quality facts and map them to source row positions."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping

from sqlalchemy import or_, select

from app.models import DatasourceRow, GovernanceQualityFinding, SourceDataRevision
from app.models.quality_execution import (
    QualityFailureLocator,
    QualityRun,
    QualityRunFinding,
)


_OPEN_STATUSES = ("queued", "running", "completed", "partial")


def _row_index(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _single_field_name(value: Any) -> str | None:
    """Return a field only when a locator unambiguously names one JSON key."""

    field_name = str(value or "").strip()
    if not field_name or "," in field_name or "、" in field_name:
        return None
    return field_name


def _scalar_text(value: Any) -> str | None:
    """Match PostgreSQL JSON scalar extraction without broad value coercion."""

    if value is None or isinstance(value, (Mapping, list, tuple, set, dict)):
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    normalized = str(value).strip()
    return normalized or None


def _run_issue_kind(
    issue_kinds: Mapping[tuple[str, str, str], str],
    *,
    run_id: Any,
    table_name: str,
    field_name: Any,
) -> str | None:
    run = str(run_id or "").strip()
    field = str(field_name or "").strip()
    if not run:
        return None
    return issue_kinds.get((run, table_name, field))


def _issue_payload(
    *,
    code: str,
    field: Any,
    message: Any,
    severity: Any,
    source: str,
    sample_value: Any = None,
) -> dict[str, Any]:
    payload = {
        "code": str(code or "quality_issue"),
        "field": str(field or "").strip() or None,
        "message": str(message or "质量检查发现问题"),
        "severity": str(severity or "medium").strip().lower(),
        "source": source,
    }
    if sample_value is not None:
        payload["sample_value"] = sample_value
    return payload


def _add_issue(
    result: dict[int, list[dict[str, Any]]],
    row_index: Any,
    issue: Mapping[str, Any],
) -> None:
    normalized = _row_index(row_index)
    if normalized is None:
        return
    bucket = result[normalized]
    code = str(issue.get("code") or "")
    field = str(issue.get("field") or "")
    # A full-scan identity conflict is one diagnosis for a field. The durable
    # finding, immutable run snapshot, and representative locator are separate
    # evidence records for that same diagnosis, not separate user-facing issues.
    identity = (
        (code, field)
        if code == "identity_conflict"
        else (code, field, str(issue.get("message") or ""))
    )
    if not any(
        (
            (str(existing.get("code") or ""), str(existing.get("field") or ""))
            if str(existing.get("code") or "") == "identity_conflict"
            else (
                str(existing.get("code") or ""),
                str(existing.get("field") or ""),
                str(existing.get("message") or ""),
            )
        ) == identity
        for existing in bucket
    ):
        bucket.append(dict(issue))


async def _current_source_revision(
    db: Any,
    *,
    project_id: int,
    datasource_id: int,
) -> tuple[int | None, str | None]:
    result = await db.execute(
        select(SourceDataRevision)
        .where(
            SourceDataRevision.project_id == int(project_id),
            SourceDataRevision.datasource_id == int(datasource_id),
            SourceDataRevision.status == "accepted",
        )
        .order_by(SourceDataRevision.id.desc())
        .limit(1)
    )
    revisions = result.scalars().all()
    revision = revisions[0] if revisions else None
    revision_id = getattr(revision, "id", None)
    value = getattr(revision, "content_fingerprint", None)
    return (
        int(revision_id) if revision_id is not None else None,
        str(value).strip() if value else None,
    )


async def _expand_identity_conflict_rows(
    db: Any,
    *,
    datasource_id: int,
    table_name: str,
    data_revision_id: int | None,
    values_by_field: Mapping[str, set[str]],
    result: dict[int, list[dict[str, Any]]],
) -> None:
    """Mark every row sharing a full-scan single-field conflict value.

    File quality jobs intentionally keep only bounded representative locators.
    For a single determinant field the representative value is exact, so it is
    safe to resolve the rest of the affected managed rows from the same current
    datasource. Composite determinants and value-less findings remain bounded
    to their stored locators to avoid inferring a false positive.
    """

    for field_name, values in values_by_field.items():
        if not values:
            continue
        conditions = [
            DatasourceRow.datasource_id == int(datasource_id),
            DatasourceRow.table_name == table_name,
            or_(
                DatasourceRow.row_state.is_(None),
                DatasourceRow.row_state != "deleted",
            ),
            DatasourceRow.row_data[field_name].as_string().in_(sorted(values)),
        ]
        if data_revision_id is not None:
            conditions.append(DatasourceRow.data_revision_id == int(data_revision_id))
        rows = (
            (await db.execute(select(DatasourceRow.row_index).where(*conditions)))
            .scalars()
            .all()
        )
        issue = _issue_payload(
            code="identity_conflict",
            field=field_name,
            message="数据全量检查发现该候选身份或决定字段存在冲突",
            severity="high",
            source="quality_failure_locator_value_match",
        )
        for row in rows:
            _add_issue(result, getattr(row, "row_index", row), issue)


async def load_quality_row_issues(
    db: Any,
    *,
    project_id: int,
    datasource_id: int,
    table_name: str,
) -> dict[int, list[dict[str, Any]]]:
    """Return quality issues keyed by the persisted source row index.

    Quality runs are revision-bound. When a current accepted revision is known,
    stale findings from an older source version are deliberately ignored.
    """

    table = str(table_name or "").strip()
    if not table:
        return {}
    data_revision_id, source_revision = await _current_source_revision(
        db,
        project_id=project_id,
        datasource_id=datasource_id,
    )
    result: dict[int, list[dict[str, Any]]] = defaultdict(list)

    locator_query = (
        select(QualityFailureLocator)
        .join(QualityRun, QualityRun.run_id == QualityFailureLocator.run_id)
        .where(
            QualityRun.project_id == int(project_id),
            QualityRun.datasource_id == int(datasource_id),
            QualityRun.status.in_(_OPEN_STATUSES),
            QualityFailureLocator.table_name == table,
        )
        .order_by(QualityFailureLocator.id.desc())
    )
    if source_revision:
        locator_query = locator_query.where(
            QualityFailureLocator.source_revision == source_revision
        )
    locators = (await db.execute(locator_query)).scalars().all()

    finding_query = (
        select(GovernanceQualityFinding)
        .where(
            GovernanceQualityFinding.project_id == int(project_id),
            GovernanceQualityFinding.datasource_id == int(datasource_id),
            GovernanceQualityFinding.table_name == table,
            GovernanceQualityFinding.status.notin_(("resolved", "closed", "ignored")),
        )
        .order_by(
            GovernanceQualityFinding.updated_at.desc(),
            GovernanceQualityFinding.id.desc(),
        )
    )
    findings = (await db.execute(finding_query)).scalars().all()
    run_issue_kinds: dict[tuple[str, str, str], str] = {}
    for finding in findings:
        source_ref = (
            finding.source_ref if isinstance(finding.source_ref, Mapping) else {}
        )
        if source_revision and str(
            source_ref.get("source_revision") or ""
        ).strip() not in {
            "",
            source_revision,
        }:
            continue
        issue_kind = str(source_ref.get("issue_kind") or "quality_issue").strip()
        quality_run_id = str(source_ref.get("quality_run_id") or "").strip()
        finding_table = str(finding.table_name or "").strip()
        finding_field = str(finding.field_name or "").strip()
        if quality_run_id and finding_table and finding_field:
            run_issue_kinds[(quality_run_id, finding_table, finding_field)] = issue_kind
        rows = source_ref.get("sample_rows")
        rows = rows if isinstance(rows, list) else []
        if not rows and getattr(finding, "row_number", None) is not None:
            rows = [finding.row_number]
        for row_index in rows:
            _add_issue(
                result,
                row_index,
                _issue_payload(
                    code=issue_kind,
                    field=finding.field_name,
                    message=finding.description,
                    severity=finding.severity,
                    source="governance_quality_finding",
                ),
            )

    snapshot_query = (
        select(QualityRunFinding)
        .join(QualityRun, QualityRun.run_id == QualityRunFinding.run_id)
        .where(
            QualityRun.project_id == int(project_id),
            QualityRun.datasource_id == int(datasource_id),
            QualityRun.status.in_(_OPEN_STATUSES),
        )
        .order_by(QualityRun.created_at.desc(), QualityRunFinding.id.desc())
    )
    if source_revision:
        snapshot_query = snapshot_query.where(
            QualityRun.source_revision == source_revision
        )
    snapshots = (await db.execute(snapshot_query)).scalars().all()
    snapshot_payloads: list[tuple[Any, Mapping[str, Any]]] = []
    for snapshot in snapshots:
        payload = (
            snapshot.finding_snapshot
            if isinstance(snapshot.finding_snapshot, Mapping)
            else {}
        )
        snapshot_table = str(
            payload.get("table_name") or payload.get("table") or ""
        ).strip()
        if snapshot_table != table:
            continue
        source_ref = (
            payload.get("source_ref")
            if isinstance(payload.get("source_ref"), Mapping)
            else {}
        )
        issue_kind = str(
            payload.get("issue_kind") or source_ref.get("issue_kind") or "quality_issue"
        )
        snapshot_field = str(
            payload.get("field_name") or payload.get("field") or ""
        ).strip()
        run_id = getattr(snapshot, "run_id", None)
        if run_id and snapshot_field:
            run_issue_kinds[(str(run_id), snapshot_table, snapshot_field)] = issue_kind
        snapshot_payloads.append((snapshot, payload))

    identity_values_by_field: dict[str, set[str]] = defaultdict(set)
    for locator in locators:
        row_locator = (
            locator.row_locator if isinstance(locator.row_locator, Mapping) else {}
        )
        issue_kind = str(
            row_locator.get("issue_kind")
            or _run_issue_kind(
                run_issue_kinds,
                run_id=getattr(locator, "run_id", None),
                table_name=table,
                field_name=locator.field_name,
            )
            or "quality_failure_locator"
        ).strip()
        _add_issue(
            result,
            row_locator.get("row_index"),
            _issue_payload(
                code=issue_kind,
                field=locator.field_name,
                message=(
                    "数据全量检查发现该候选身份或决定字段存在冲突"
                    if issue_kind == "identity_conflict"
                    else "质量检查定位到该行存在问题"
                ),
                severity="high",
                source="quality_failure_locator",
                sample_value=locator.sample_value,
            ),
        )
        field_name = _single_field_name(locator.field_name)
        sample_value = _scalar_text(locator.sample_value)
        if (
            issue_kind == "identity_conflict"
            and str(locator.locator_kind or "").strip() == "file_row"
            and field_name
            and sample_value
        ):
            identity_values_by_field[field_name].add(sample_value)

    for snapshot, payload in snapshot_payloads:
        source_ref = (
            payload.get("source_ref")
            if isinstance(payload.get("source_ref"), Mapping)
            else {}
        )
        issue_kind = str(
            payload.get("issue_kind") or source_ref.get("issue_kind") or "quality_issue"
        )
        rows = payload.get("sample_rows")
        rows = rows if isinstance(rows, list) else []
        if not rows and payload.get("row_number") is not None:
            rows = [payload.get("row_number")]
        for row_index in rows:
            _add_issue(
                result,
                row_index,
                _issue_payload(
                    code=issue_kind,
                    field=payload.get("field_name") or payload.get("field"),
                    message=payload.get("description"),
                    severity=payload.get("severity"),
                    source="quality_run_finding",
                ),
            )
    await _expand_identity_conflict_rows(
        db,
        datasource_id=datasource_id,
        table_name=table,
        data_revision_id=data_revision_id,
        values_by_field=identity_values_by_field,
        result=result,
    )
    return dict(result)


def issues_from_source_row_ref(
    source_row_ref: Mapping[str, Any] | None
) -> list[dict[str, Any]]:
    """Convert import-time row evidence into the shared issue shape."""

    ref = source_row_ref if isinstance(source_row_ref, Mapping) else {}
    if not ref.get("identity_conflict"):
        return []
    occurrence = ref.get("identity_conflict_occurrence")
    suffix = f"（第 {occurrence} 个冲突值）" if occurrence is not None else ""
    return [
        {
            "code": "identity_conflict",
            "field": None,
            "message": f"候选身份对应多个冲突值{suffix}",
            "severity": "high",
            "source": "source_row_ref",
        }
    ]


__all__ = ["issues_from_source_row_ref", "load_quality_row_issues"]

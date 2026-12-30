"""数据质量评估查询 API。

质量评估写入统一由 AI Runtime/Harness 的数据质量 Skill 和平台工具完成。
"""
from datetime import UTC, datetime
from typing import Annotated, List, Literal, Optional, Dict, Any, Mapping

from app.time_utils import utc_now, utc_now_iso
from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from pydantic_core import PydanticCustomError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.schemas import BaseResponse
from app.database import get_db
from app.exceptions import NotFoundException
from app.log_config import get_logger
from app.models import (
    DataSource,
    GovernanceQualityFinding,
    QualityReport,
    QualityRun,
    QualityRunFinding,
    QualityCheckRun,
    QualityMetric,
    QualityFailureLocator,
    ArtifactBundle,
)
from app.deps import get_current_user
from app.models import User
from app.services.authz.project_access import verify_project_access
from services.quality_execution.contracts import QualityRunRequest
from services.quality_execution.run_service import (
    QualityAssessmentDisabledError,
    QualityRunService,
    append_quality_progress_event,
    ensure_data_quality_assessment_enabled,
    enqueue_quality_run,
    resolve_quality_revisions,
)
from services.quality_finding_batch import (
    QualityFindingBatch,
    QualityFindingBatchStale,
    apply_quality_finding_batch,
    batch_finding_kind,
    preview_quality_finding_batch,
    quality_finding_batch_options,
)
from services.quality_finding_text import (
    friendly_finding_cause,
    friendly_finding_description,
    friendly_finding_recommendation,
    governance_finding_is_live_covered,
    governance_finding_is_sync_execution,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/quality", tags=["数据质量评估"])


def _require_data_quality_assessment_enabled() -> None:
    """Return one stable API error while the feature is temporarily disabled."""

    try:
        ensure_data_quality_assessment_enabled()
    except QualityAssessmentDisabledError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error_code": exc.error_code,
                "message": exc.message,
                "retryable": False,
            },
        ) from exc


def _serialize_quality_run_error(run: Any) -> Dict[str, Any] | None:
    raw_error = run.error
    if isinstance(raw_error, dict) and raw_error:
        return dict(raw_error)
    if str(raw_error or "").strip():
        return {"error_code": "quality_run_failed", "message": str(raw_error).strip()}
    summary = run.summary if isinstance(run.summary, dict) else {}
    error_code = str(summary.get("error_code") or "").strip()
    message = str(summary.get("message") or "").strip()
    if error_code or message:
        return {
            **({"error_code": error_code} if error_code else {}),
            **({"message": message} if message else {}),
        }
    if str(run.status or "").lower() == "failed":
        if summary.get("profile_success") is False:
            return {
                "error_code": "quality_profile_failed",
                "message": "质量画像阶段未成功完成，未生成可用质量报告。",
                "stage": "profile",
            }
        return {
            "error_code": "quality_run_failed",
            "message": "质量评估任务执行失败，未生成可用质量报告。",
        }
    return None


def _serialize_quality_run_timestamp(value: datetime | str | None) -> str | None:
    """Expose QualityRun's naive-UTC persistence values as explicit UTC."""

    if value is None:
        return None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return raw
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _serialize_quality_run_summary(summary: Any) -> Dict[str, Any]:
    """Normalize known QualityRun summary timestamps without changing facts."""

    result = dict(summary or {}) if isinstance(summary, dict) else {}
    for key in ("queue_submitted_at",):
        if key in result:
            result[key] = _serialize_quality_run_timestamp(result.get(key))
    for key in ("last_progress_event",):
        event = result.get(key)
        if isinstance(event, dict):
            normalized = dict(event)
            if "timestamp" in normalized:
                normalized["timestamp"] = _serialize_quality_run_timestamp(
                    normalized.get("timestamp")
                )
            result[key] = normalized
    events = result.get("progress_events")
    if isinstance(events, list):
        normalized_events = []
        for event in events:
            if not isinstance(event, dict):
                normalized_events.append(event)
                continue
            normalized = dict(event)
            if "timestamp" in normalized:
                normalized["timestamp"] = _serialize_quality_run_timestamp(
                    normalized.get("timestamp")
                )
            normalized_events.append(normalized)
        result["progress_events"] = normalized_events
    return result


def _resolve_quality_report_issue_count(report: QualityReport) -> int:
    """Read immutable report issues before accepting a legacy summary count."""

    if isinstance(report.issues, list) and report.issues:
        return len(report.issues)
    report_data = (
        report.report_data if isinstance(getattr(report, "report_data", None), dict) else {}
    )
    for key in ("issues", "source_issues"):
        candidate = report_data.get(key)
        if isinstance(candidate, list) and candidate:
            return len(candidate)
    if isinstance(getattr(report, "issues", None), list):
        # An empty normalized issue list is still more reliable than a stale
        # nonzero summary, after checking older report-data payloads above.
        return 0
    summary = report.summary if isinstance(report.summary, dict) else {}
    try:
        count = int(summary.get("issue_count"))
    except (TypeError, ValueError):
        count = -1
    if count >= 0:
        return count
    return 0


async def _resolve_quality_run_issue_count(
    db: AsyncSession,
    *,
    run_id: str,
    report: QualityReport,
) -> int:
    """Prefer immutable report facts, then the run's immutable finding snapshots."""

    report_issue_count = _resolve_quality_report_issue_count(report)
    if report_issue_count > 0:
        return report_issue_count
    normalized_run_id = str(run_id or "").strip()
    if not normalized_run_id:
        return report_issue_count
    finding_count = await db.scalar(
        select(func.count())
        .select_from(QualityRunFinding)
        .where(QualityRunFinding.run_id == normalized_run_id)
    )
    try:
        return max(int(finding_count or 0), report_issue_count)
    except (TypeError, ValueError):
        return report_issue_count


def _serialize_quality_run(
    run: Any,
    *,
    task_id: str | None = None,
    status_override: str | None = None,
    coverage: Mapping[str, Any] | None = None,
) -> Dict[str, Any]:
    result = {
        "run_id": run.run_id,
        "project_id": run.project_id,
        "datasource_id": run.datasource_id,
        "source_revision": run.source_revision,
        "schema_revision": run.schema_revision,
        "check_plan_digest": run.check_plan_digest,
        "scan_scope": run.scan_scope,
        "execution_mode": run.execution_mode,
        "status": status_override or run.status,
        "progress": run.progress,
        "total_partitions": run.total_partitions,
        "completed_partitions": run.completed_partitions,
        "summary": _serialize_quality_run_summary(run.summary),
        "error": _serialize_quality_run_error(run),
        "task_id": task_id,
        "created_at": _serialize_quality_run_timestamp(run.created_at),
        "started_at": _serialize_quality_run_timestamp(run.started_at),
        "completed_at": _serialize_quality_run_timestamp(run.completed_at),
    }
    if isinstance(coverage, Mapping):
        result["coverage"] = dict(coverage)
        result["check_results"] = list(coverage.get("check_results") or [])
    return result


async def _load_quality_run_coverage(
    db: AsyncSession,
    *,
    run_id: str,
    report: QualityReport | None = None,
) -> Dict[str, Any]:
    """Expose persisted per-check facts, with an immutable report fallback."""

    from services.quality_execution.coverage import (
        build_quality_run_coverage,
        check_results_from_profiles,
        normalize_check_status,
    )

    normalized_run_id = str(run_id or "").strip()
    if not normalized_run_id:
        report_data = (
            report.report_data
            if report is not None and isinstance(report.report_data, dict)
            else {}
        )
        profiles = (
            report_data.get("profiles")
            if isinstance(report_data.get("profiles"), dict)
            else {}
        )
        return build_quality_run_coverage(
            check_results_from_profiles(profiles),
            issues=_quality_report_issue_rows(report),
        )
    check_rows = (
        await db.execute(
            select(QualityCheckRun)
            .where(QualityCheckRun.run_id == normalized_run_id)
            .order_by(QualityCheckRun.created_at.asc(), QualityCheckRun.id.asc())
        )
    ).scalars().all()
    metric_rows = (
        await db.execute(
            select(QualityMetric)
            .where(QualityMetric.run_id == normalized_run_id)
            .order_by(QualityMetric.id.asc())
        )
    ).scalars().all()
    locator_rows = (
        await db.execute(
            select(QualityFailureLocator.check_run_id).where(
                QualityFailureLocator.run_id == normalized_run_id
            )
        )
    ).scalars().all()
    metrics_by_check = {
        str(metric.check_run_id): metric
        for metric in metric_rows
        if str(metric.check_run_id or "").strip()
    }
    locator_counts: Dict[str, int] = {}
    for check_run_id in locator_rows:
        key = str(check_run_id or "").strip()
        if key:
            locator_counts[key] = locator_counts.get(key, 0) + 1

    persisted: dict[str, Dict[str, Any]] = {}
    for check in check_rows:
        if str(check.check_key or "") in {
            "failure_locators",
            "profile_investigations",
        }:
            continue
        metric = metrics_by_check.get(str(check.check_run_id))
        execution_ref = (
            dict(metric.execution_ref)
            if metric is not None and isinstance(metric.execution_ref, dict)
            else {}
        )
        metric_details = execution_ref.get("metric")
        metric_details = dict(metric_details) if isinstance(metric_details, dict) else {}
        check_error = check.error if isinstance(check.error, dict) else {}
        check_type = str(
            execution_ref.get("check_type")
            or ("dimension_profile" if str(check.check_key).startswith("profile_") else "quality_check")
        )
        source = str(execution_ref.get("source") or "persisted_fact")
        status = normalize_check_status(
            metric.status if metric is not None else check.status,
            check_type=check_type,
            source=source,
        )
        evidence_gap = str(metric_details.get("evidence_gap") or "").strip() or None
        skip_reason = (
            evidence_gap
            or str(execution_ref.get("skip_reason") or "").strip()
            or str(check_error.get("reason") or check_error.get("message") or "").strip()
            or None
        )
        persisted[str(check.check_key)] = {
            "check_run_id": check.check_run_id,
            "check_key": check.check_key,
            "check_type": check_type,
            "dimension": check.dimension,
            "table_name": check.table_name,
            "field_name": check.field_name,
            "status": status,
            "scan_scope": metric.scan_scope if metric is not None else check.scan_scope,
            "execution_mode": check.execution_mode,
            "evidence_basis": metric.evidence_basis if metric is not None else "unknown",
            "actual_value": metric.actual_value if metric is not None else None,
            "expected_value": metric.expected_value if metric is not None else None,
            "denominator": metric.denominator if metric is not None else None,
            "affected_count": metric.affected_count if metric is not None else 0,
            "affected_percentage": metric.affected_percentage if metric is not None else None,
            "score": metric.score if metric is not None else None,
            "metrics": {**metric_details, **(check.metrics or {})},
            "evidence_gap": evidence_gap,
            "skip_reason": skip_reason if status in {"not_checked", "error"} else None,
            "source": source,
            "locator_count": locator_counts.get(str(check.check_run_id), 0),
        }

    if report is None:
        report = (
            await db.execute(
                select(QualityReport)
                .where(
                    QualityReport.report_data["quality_run_id"].as_string()
                    == normalized_run_id
                )
                .order_by(QualityReport.created_at.desc(), QualityReport.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
    report_data = report.report_data if report is not None and isinstance(report.report_data, dict) else {}
    profiles = report_data.get("profiles") if isinstance(report_data.get("profiles"), dict) else {}
    fallback_results = check_results_from_profiles(profiles)
    merged_results: list[Dict[str, Any]] = []
    seen_keys: set[str] = set()
    for fallback in fallback_results:
        key = str(fallback.get("check_key") or "")
        persisted_result = persisted.get(key)
        if persisted_result is None:
            merged_results.append(fallback)
        else:
            merged_results.append({
                **fallback,
                **{
                    item_key: item_value
                    for item_key, item_value in persisted_result.items()
                    if item_value not in (None, "", {}, [])
                },
                "metrics": {
                    **dict(fallback.get("metrics") or {}),
                    **dict(persisted_result.get("metrics") or {}),
                },
            })
        seen_keys.add(key)
    for key, result in persisted.items():
        if key not in seen_keys:
            merged_results.append(result)
    report_issues = _quality_report_issue_rows(report)
    return build_quality_run_coverage(
        merged_results,
        locator_count=len(locator_rows),
        issues=report_issues,
    )


def _quality_report_issue_rows(report: QualityReport | None) -> list[Dict[str, Any]]:
    if report is None:
        return []
    if isinstance(report.issues, list) and report.issues:
        return [dict(item) for item in report.issues if isinstance(item, dict)]
    report_data = report.report_data if isinstance(report.report_data, dict) else {}
    for key in ("issues", "source_issues"):
        candidate = report_data.get(key)
        if isinstance(candidate, list):
            return [dict(item) for item in candidate if isinstance(item, dict)]
    return []


async def _enrich_quality_run_from_report(
    db: AsyncSession,
    run: QualityRun,
) -> str | None:
    """Repair legacy terminal labels from the immutable report conclusion.

    Older runs recorded only worker completion.  A report with incomplete
    evidence is a partial assessment even when every scan task finished.  The
    report is the authoritative conclusion, so preserve the completed
    execution facts and correct the externally visible assessment state.
    """

    if str(run.status or "").lower() not in {"completed", "partial"}:
        return None
    report = (
        await db.execute(
            select(QualityReport)
            .where(
                QualityReport.project_id == int(run.project_id),
                QualityReport.datasource_id == int(run.datasource_id),
                QualityReport.report_data["quality_run_id"].as_string()
                == str(run.run_id),
            )
            .order_by(QualityReport.created_at.desc(), QualityReport.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if report is None:
        return None
    report_summary = report.summary if isinstance(report.summary, dict) else {}
    assessment_status = str(report_summary.get("quality_status") or "").strip().lower()
    if not assessment_status:
        return None
    summary = dict(run.summary or {})
    changed = False
    if summary.get("assessment_status") != assessment_status:
        summary["assessment_status"] = assessment_status
        changed = True
    if summary.get("execution_status") != "completed":
        summary["execution_status"] = "completed"
        changed = True
    if summary.get("execution_progress") != 100:
        summary["execution_progress"] = 100
        changed = True
    report_issue_count = await _resolve_quality_run_issue_count(
        db,
        run_id=str(run.run_id),
        report=report,
    )
    if summary.get("issue_count") != report_issue_count:
        summary["issue_count"] = report_issue_count
        changed = True
    if not isinstance(summary.get("progress_events"), list) or not summary.get("progress_events"):
        summary = append_quality_progress_event(
            summary,
            stage="completed",
            detail="该历史运行未记录阶段明细；确定性扫描已结束，质量结论以当前报告为准。",
            progress=100,
            completed_partitions=run.completed_partitions,
            total_partitions=run.total_partitions,
            timestamp=run.completed_at.isoformat() if run.completed_at else None,
        )
        changed = True
    from services.quality_execution.summary_task import (
        is_auditable_quality_model_summary,
    )

    if (
        str(summary.get("model_summary_status") or "").lower() == "completed"
        and summary.get("model_summary")
        and not is_auditable_quality_model_summary(summary)
    ):
        summary["model_summary_status"] = "unverifiable"
        summary["model_summary_error"] = (
            "历史解读没有可关联的模型调用、Trace 和用量记录，请重新生成。"
        )
        changed = True
    evidence_coverage = report_summary.get("evidence_coverage")
    if evidence_coverage is not None:
        try:
            assessment_progress = max(0, min(100, int(round(float(evidence_coverage) * 100))))
        except (TypeError, ValueError):
            assessment_progress = 0
        if summary.get("assessment_progress") != assessment_progress:
            summary["assessment_progress"] = assessment_progress
            changed = True
    status_override = "partial" if assessment_status not in {"assessed", "ready"} else None
    if status_override and str(run.status or "").lower() != status_override:
        run.status = status_override
        changed = True
    if changed:
        run.summary = summary
    return status_override


async def _load_quality_report_artifacts(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int | None,
    report_id: str,
) -> list[Dict[str, Any]]:
    """Return exact, project-scoped report files for the quality modal."""

    if not datasource_id or not str(report_id or "").strip():
        return []
    result = await db.execute(
        select(ArtifactBundle)
        .options(selectinload(ArtifactBundle.items))
        .where(
            ArtifactBundle.project_id == int(project_id),
            ArtifactBundle.data_source_id == int(datasource_id),
            ArtifactBundle.analysis_run_id == f"quality-report-{str(report_id).strip()}",
            ArtifactBundle.bundle_type == "quality_report_bundle",
            ArtifactBundle.status == "completed",
        )
        .order_by(ArtifactBundle.revision.desc(), ArtifactBundle.created_at.desc())
        .limit(1)
    )
    bundle = result.scalar_one_or_none()
    if bundle is None:
        return []
    from services.quality_report_artifacts import build_quality_report_artifact_ref

    return [
        build_quality_report_artifact_ref(item, bundle)
        for item in sorted(bundle.items or [], key=lambda value: (value.artifact_type or "", value.id))
        if item.is_latest
    ]


def _queue_quality_run(run_id: str) -> str | None:
    """Submit a durable run without executing a scan in the request process."""

    try:
        return enqueue_quality_run(run_id)
    except Exception as exc:
        logger.warning("quality run queue submission failed run=%s: %s", run_id, exc)
        return None


def _queue_quality_summary(run_id: str) -> str | None:
    try:
        from services.quality_execution.summary_task import enqueue_quality_summary

        return enqueue_quality_summary(run_id)
    except Exception as exc:
        logger.warning("quality summary queue submission failed run=%s: %s", run_id, exc)
        return None


async def _get_project_datasource(
    db: AsyncSession,
    *,
    project_id: int,
    datasource_id: int,
) -> DataSource | None:
    """Resolve a datasource only inside the caller's project boundary."""

    return await db.scalar(
        select(DataSource).where(
            DataSource.id == int(datasource_id),
            DataSource.project_id == int(project_id),
        )
    )


def _serialize_quality_finding(finding: GovernanceQualityFinding) -> Dict[str, Any]:
    source_ref = finding.source_ref if isinstance(finding.source_ref, dict) else {}
    # 历史留痕文案统一回译（老话术/样例行行号/同步字节上限），与本体治理待办中心一致
    description = friendly_finding_description(
        finding.description,
        source_type=finding.source_type,
        source_ref=source_ref,
    )
    recommendation = friendly_finding_recommendation(
        finding.recommendation,
        source_type=finding.source_type,
        source_ref=source_ref,
    )
    cause = friendly_finding_cause(
        finding.cause,
        source_type=finding.source_type,
        source_ref=source_ref,
    )
    return {
        "finding_id": finding.finding_id,
        "project_id": finding.project_id,
        "datasource_id": finding.datasource_id,
        "ontology_id": finding.ontology_id,
        "detected_stage": finding.detected_stage,
        "responsibility": finding.responsibility,
        "severity": finding.severity,
        "blocking": finding.blocking,
        "status": finding.status,
        "table_name": finding.table_name,
        "field_name": finding.field_name,
        "target_field": finding.target_field,
        "row_number": finding.row_number,
        "sample_value": finding.sample_value,
        "description": description,
        "cause": cause,
        "downstream_impact": finding.downstream_impact,
        "recommendation": recommendation,
        "source_type": finding.source_type,
        "source_ref": source_ref,
        "quality_run_id": source_ref.get("quality_run_id"),
        "issue_kind": source_ref.get("issue_kind") or "quality_issue",
        "dimension": source_ref.get("dimension") or "",
        "affected_count": int(source_ref.get("affected_count") or 0),
        "affected_row_count": int(source_ref.get("affected_row_count") or 0),
        "resolution_options": list(source_ref.get("resolution_options") or []),
        "sample_rows": list(source_ref.get("sample_rows") or []),
        "sample_values": list(source_ref.get("sample_values") or []),
        "dependent_fields": list(source_ref.get("dependent_fields") or []),
        "conflict_examples": list(source_ref.get("conflict_examples") or []),
        "first_detected_at": finding.first_detected_at.isoformat() if finding.first_detected_at else None,
        "last_detected_at": finding.last_detected_at.isoformat() if finding.last_detected_at else None,
        "resolved_at": finding.resolved_at.isoformat() if finding.resolved_at else None,
    }


def _serialize_quality_finding_snapshot(
    raw: Any,
    quality_run_id: str,
) -> Dict[str, Any]:
    snapshot = dict(raw) if isinstance(raw, dict) else {}
    source_ref = snapshot.get("source_ref") if isinstance(snapshot.get("source_ref"), dict) else {}
    return {
        **snapshot,
        "source_ref": {**source_ref, "quality_run_id": quality_run_id},
        "quality_run_id": quality_run_id,
        "issue_kind": snapshot.get("issue_kind") or source_ref.get("issue_kind") or "quality_issue",
        "dimension": snapshot.get("dimension") or source_ref.get("dimension") or "",
        "affected_count": int(snapshot.get("affected_count") or 0),
        "affected_row_count": int(snapshot.get("affected_row_count") or 0),
        "resolution_options": list(snapshot.get("resolution_options") or []),
    }


# ── Request / Response schemas ──────────────────────────────────────────

class QualityAssessmentRequest(BaseModel):
    """质量评估请求"""
    project_id: int = Field(..., description="项目 ID")
    datasource_id: Optional[int] = Field(default=None, description="数据源 ID（传入 data 时可为空）")
    data: Optional[Dict[str, List[Dict[str, Any]]]] = Field(
        default=None, description="表名 → 行数据映射，为空则后端自动拉取"
    )
    rules: Optional[List[Dict[str, Any]]] = Field(default=None)
    trigger_source: str = Field(default="manual", description="触发来源: manual / auto_create / ai_workbench")


class QualityRunStartRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    datasource_id: int = Field(..., ge=1)
    scan_scope: str = Field(default="full", pattern="^(full|sample)$")
    check_keys: List[str] = Field(default_factory=list)
    enable_ai_summary: bool = True


class QualityIssueOut(BaseModel):
    dimension: str
    table: str = ""
    column: str = ""
    issue_type: str
    description: str
    severity: str
    affected_count: int = 0
    affected_percentage: float = 0.0
    recommendation: str = ""


class QualityReportOut(BaseModel):
    id: int
    report_id: str
    project_id: int
    datasource_id: Optional[int]
    overall_score: Optional[float]
    quality_level: str
    dimension_scores: Dict[str, float]
    summary: Dict[str, Any]
    issues: List[Dict[str, Any]]
    duration_seconds: float
    started_at: Optional[str]
    completed_at: Optional[str]
    created_at: Optional[str]


class QualityFindingStatusRequest(BaseModel):
    """用户对质量发现的处置标记：已处理 / 已忽略 / 重新打开。"""

    status: str = Field(..., pattern="^(acknowledged|ignored|reopen)$")
    note: Optional[str] = Field(default=None, max_length=2000, description="处置说明，保存到发现记录供后续审计")


class QualityFindingBatchPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    datasource_id: int | None = Field(default=None, ge=1, strict=True)
    issue_kind: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)] | None = None
    quality_run_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None
    status: Literal["acknowledged", "ignored"]
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def require_scope(self):
        if self.datasource_id is None and self.issue_kind is None and self.quality_run_id is None:
            raise PydanticCustomError("quality_finding_batch_scope_required", "至少指定一个数据源、问题类型或评估运行。")
        return self

    def to_batch(self) -> QualityFindingBatch:
        return QualityFindingBatch(
            datasource_id=self.datasource_id,
            issue_kind=self.issue_kind,
            quality_run_id=self.quality_run_id,
            status=self.status,
            note=(self.note or "").strip(),
        )


class QualityFindingBatchApplyRequest(QualityFindingBatchPreviewRequest):
    confirmation_token: str = Field(min_length=1, max_length=96)
    confirmed: bool = Field(strict=True)

    @model_validator(mode="after")
    def require_confirmation(self):
        if self.confirmed is not True:
            raise PydanticCustomError("quality_finding_batch_confirmation_required", "请明确确认批量处置。")
        return self


class QualityIdentityKeysRequest(BaseModel):
    """用户确认数据源表的业务键：回填为可识别性维度的身份依据。"""

    project_id: int = Field(..., ge=1)
    datasource_id: int = Field(..., ge=1)
    table_name: str = Field(..., min_length=1, max_length=300)
    field_names: List[str] = Field(default_factory=list)
    note: Optional[str] = Field(default=None, max_length=2000)


# ── API endpoints ───────────────────────────────────────────────────────

@router.get("/reports/latest")
async def get_latest_quality_report(
    project_id: int,
    datasource_id: Optional[int] = Query(None, description="数据源 ID（可选）"),
    quality_run_id: Optional[str] = Query(None, description="质量运行 ID（可选）"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """获取最新质量评估报告"""
    await verify_project_access(project_id, current_user, db)
    try:
        scoped_datasource = None
        if datasource_id:
            scoped_datasource = await _get_project_datasource(
                db,
                project_id=project_id,
                datasource_id=datasource_id,
            )
            if scoped_datasource is None:
                raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目")
        query = select(QualityReport).where(QualityReport.project_id == project_id)
        if datasource_id:
            query = query.where(QualityReport.datasource_id == datasource_id)
        if quality_run_id:
            query = query.where(
                QualityReport.report_data["quality_run_id"].as_string()
                == str(quality_run_id).strip()
            )
        query = query.order_by(QualityReport.created_at.desc()).limit(1)
        result = await db.execute(query)
        report = result.scalar_one_or_none()
        if not report:
            if datasource_id:
                profile_state = _serialize_quality_profile_state(scoped_datasource)
                if profile_state:
                    return BaseResponse.ok(data={"quality_profile": profile_state})
            return BaseResponse.ok(data=None)

        serialized = _serialize_report(report)
        report_data = report.report_data if isinstance(report.report_data, dict) else {}
        coverage = await _load_quality_run_coverage(
            db,
            run_id=str(report_data.get("quality_run_id") or ""),
            report=report,
        )
        serialized["coverage"] = coverage
        serialized["check_results"] = list(coverage.get("check_results") or [])
        if datasource_id:
            serialized["quality_profile"] = _serialize_quality_profile_state(scoped_datasource)
        serialized["artifacts"] = await _load_quality_report_artifacts(
            db,
            project_id=project_id,
            datasource_id=report.datasource_id,
            report_id=report.report_id,
        )
        return BaseResponse.ok(data=serialized)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to get quality report: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "error_code": "quality_report_read_failed",
                "message": "质量报告读取失败，请稍后刷新。",
            },
        ) from e


@router.post("/runs")
async def create_quality_run(
    request: QualityRunRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """Create or resume a durable quality run and queue the worker."""

    _require_data_quality_assessment_enabled()
    await verify_project_access(request.project_id, current_user, db)
    datasource = await db.scalar(
        select(DataSource).where(
            DataSource.id == int(request.datasource_id),
            DataSource.project_id == int(request.project_id),
        )
    )
    if datasource is None:
        raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目")
    try:
        source_revision, schema_revision = await resolve_quality_revisions(
            db,
            project_id=request.project_id,
            datasource_id=request.datasource_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="数据源版本事实不存在或不属于当前项目") from exc
    service = QualityRunService(db)
    run = await service.create_or_resume(
        project_id=request.project_id,
        datasource_id=request.datasource_id,
        source_revision=source_revision,
        schema_revision=schema_revision,
        check_keys=request.check_keys,
        scan_scope=request.scan_scope,
        enable_ai_summary=request.enable_ai_summary,
    )
    await db.commit()
    task_id = _queue_quality_run(run.run_id) if run.status == "queued" else None
    if run.status == "queued" and task_id is None:
        run = await service.fail_submission(
            run.run_id,
            message="质量任务未进入执行队列，请确认 quality worker 可用后重新评估。",
        )
        await db.commit()
    elif task_id:
        run = await service.record_submission(run.run_id, task_id=task_id)
        await db.commit()
    return BaseResponse.ok(
        message="质量评估任务已创建",
        data=_serialize_quality_run(run, task_id=task_id),
    )


@router.post("/runs/start")
async def start_quality_run(
    request: QualityRunStartRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """Start a deterministic run while resolving revisions server-side."""

    _require_data_quality_assessment_enabled()
    await verify_project_access(request.project_id, current_user, db)
    try:
        source_revision, schema_revision = await resolve_quality_revisions(
            db,
            project_id=request.project_id,
            datasource_id=request.datasource_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目") from exc
    service = QualityRunService(db)
    run = await service.create_or_resume(
        project_id=request.project_id,
        datasource_id=request.datasource_id,
        source_revision=source_revision,
        schema_revision=schema_revision,
        check_keys=request.check_keys,
        scan_scope=request.scan_scope,
        enable_ai_summary=request.enable_ai_summary,
    )
    await db.commit()
    task_id = _queue_quality_run(run.run_id) if run.status == "queued" else None
    if run.status == "queued" and task_id is None:
        run = await service.fail_submission(
            run.run_id,
            message="质量任务未进入执行队列，请确认 quality worker 可用后重新评估。",
        )
        await db.commit()
    elif task_id:
        run = await service.record_submission(run.run_id, task_id=task_id)
        await db.commit()
    return BaseResponse.ok(
        message="质量评估任务已创建",
        data=_serialize_quality_run(run, task_id=task_id),
    )


@router.get("/runs/{run_id}")
async def get_quality_run(
    run_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    service = QualityRunService(db)
    run = await service.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="质量评估任务不存在")
    await verify_project_access(run.project_id, current_user, db)
    run, _task_id = await service.reconcile_stale_submission(run_id)
    status_override = await _enrich_quality_run_from_report(db, run)
    coverage = await _load_quality_run_coverage(db, run_id=run.run_id)
    await db.commit()
    return BaseResponse.ok(
        data=_serialize_quality_run(
            run,
            status_override=status_override,
            coverage=coverage,
        )
    )


@router.get("/runs/{run_id}/coverage")
async def get_quality_run_coverage(
    run_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """Read durable per-check coverage without rerunning quality assessment."""

    run = await QualityRunService(db).get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="质量评估任务不存在")
    await verify_project_access(run.project_id, current_user, db)
    coverage = await _load_quality_run_coverage(db, run_id=run.run_id)
    return BaseResponse.ok(data=coverage)


@router.post("/runs/{run_id}/pause")
async def pause_quality_run(
    run_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    service = QualityRunService(db)
    run = await service.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="质量评估任务不存在")
    await verify_project_access(run.project_id, current_user, db)
    run = await service.pause(run_id)
    await db.commit()
    return BaseResponse.ok(message="质量评估任务已暂停", data=_serialize_quality_run(run))


@router.post("/runs/{run_id}/resume")
async def resume_quality_run(
    run_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    _require_data_quality_assessment_enabled()
    service = QualityRunService(db)
    run = await service.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="质量评估任务不存在")
    await verify_project_access(run.project_id, current_user, db)
    run = await service.resume(run_id)
    await db.commit()
    task_id = _queue_quality_run(run.run_id) if run.status == "queued" else None
    if run.status == "queued" and task_id is None:
        run = await service.fail_submission(
            run.run_id,
            message="质量任务未进入执行队列，请确认 quality worker 可用后重新评估。",
        )
        await db.commit()
    elif task_id:
        run = await service.record_submission(run.run_id, task_id=task_id)
        await db.commit()
    return BaseResponse.ok(
        message="质量评估任务已继续",
        data=_serialize_quality_run(run, task_id=task_id),
    )


@router.post("/runs/{run_id}/cancel")
async def cancel_quality_run(
    run_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    service = QualityRunService(db)
    run = await service.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="质量评估任务不存在")
    await verify_project_access(run.project_id, current_user, db)
    run = await service.cancel(run_id)
    await db.commit()
    return BaseResponse.ok(message="质量评估任务已取消", data=_serialize_quality_run(run))


@router.post("/runs/{run_id}/summary")
async def request_quality_run_summary(
    run_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """Queue an inline, non-authoritative AI interpretation for the modal."""

    _require_data_quality_assessment_enabled()
    from services.quality_execution.summary_task import (
        is_auditable_quality_model_summary,
    )

    service = QualityRunService(db)
    run = await service.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="质量评估任务不存在")
    await verify_project_access(run.project_id, current_user, db)
    locked_run = (
        await db.execute(
            select(QualityRun)
            .where(QualityRun.run_id == str(run_id))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if locked_run is not None:
        run = locked_run
    if run.status not in {"completed", "partial"}:
        raise HTTPException(status_code=409, detail="质量评估尚未完成，暂不能生成 AI 解读")
    summary = dict(run.summary or {})
    if summary.get("model_summary_status") in {"queued", "running"}:
        return BaseResponse.ok(message="AI 解读已在生成中", data=_serialize_quality_run(run))
    if (
        summary.get("model_summary_status") == "completed"
        and summary.get("model_summary")
        and str(summary.get("model_summary_artifact_status") or "").lower()
        == "completed"
        and is_auditable_quality_model_summary(summary)
    ):
        return BaseResponse.ok(message="质量解读已存在", data=_serialize_quality_run(run))
    task_id = _queue_quality_summary(run.run_id)
    if not task_id:
        summary.update({
            "model_summary_status": "failed",
            "model_summary_error": "AI 解读任务未进入执行队列，请稍后重试。",
        })
        run.summary = summary
        await db.commit()
        return BaseResponse.ok(message="AI 解读任务提交失败", data=_serialize_quality_run(run))
    current_status = str(summary.get("model_summary_status") or "").lower()
    artifact_status = str(summary.get("model_summary_artifact_status") or "").lower()
    if current_status not in {"running"} or artifact_status != "completed":
        summary.update(
            {
                "model_summary_status": "queued",
                "model_summary_task_id": task_id,
                "model_summary_error": None,
            }
        )
    run.summary = summary
    await db.commit()
    return BaseResponse.ok(message="AI 解读已提交", data=_serialize_quality_run(run))


@router.get("/findings/summary")
async def quality_finding_summary(
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """项目级未处理质量问题计数（顶栏「数据质量」徽标，不依赖本体模型）。

    与本体治理待办的 counts.quality_finding 同口径：open/investigating + 数据质量
    分组（quality）+ 有数据源归属 + 未被就绪度实时检查权威覆盖。
    """
    from app.api.ontology.field_mapping import _quality_finding_group

    await verify_project_access(project_id, current_user, db)
    findings = (
        await db.execute(
            select(GovernanceQualityFinding).where(
                GovernanceQualityFinding.project_id == int(project_id),
                GovernanceQualityFinding.status.in_(["open", "investigating"]),
            )
        )
    ).scalars().all()
    open_count = 0
    blocking_count = 0
    by_datasource: Dict[int, Dict[str, int]] = {}
    # 过期回收：与 /findings 同一口径（项目级未处理计数不能让过期留痕继续计数）。
    from services.quality_governance_chain import reconcile_stale_source_type_findings, reconcile_collection_history_page

    stale_ids = await reconcile_stale_source_type_findings(
        db,
        project_id=int(project_id),
        findings=findings,
    )
    stale_ids.update(await reconcile_collection_history_page(db, project_id, findings))
    for finding in findings:
        if str(finding.finding_id) in stale_ids:
            continue
        source_ref = finding.source_ref if isinstance(finding.source_ref, dict) else {}
        if governance_finding_is_live_covered(source_ref, finding.description):
            continue
        if governance_finding_is_sync_execution(finding.source_type):
            continue
        if _quality_finding_group(finding.source_type, source_ref) != "quality":
            continue
        if finding.datasource_id is None:
            continue
        open_count += 1
        if finding.blocking:
            blocking_count += 1
        entry = by_datasource.setdefault(
            int(finding.datasource_id), {"open_count": 0, "blocking_count": 0}
        )
        entry["open_count"] += 1
        if finding.blocking:
            entry["blocking_count"] += 1
    return BaseResponse.ok(
        data={
            "open_count": open_count,
            "blocking_count": blocking_count,
            # 数据质量中心左侧数据源列表按数据源展示「N 问题」徽标，与顶栏总数同源同口径
            "by_datasource": {
                str(datasource_id): counts for datasource_id, counts in by_datasource.items()
            },
        }
    )


@router.get("/findings")
async def list_quality_findings(
    project_id: int,
    datasource_id: Optional[int] = Query(None),
    status_filter: Optional[str] = Query(None, alias="status"),
    severity: Optional[str] = Query(None),
    issue_kind: Optional[str] = Query(None),
    quality_run_id: Optional[str] = Query(None),
    table_name: Optional[str] = Query(None),
    field_name: Optional[str] = Query(None),
    limit: int = Query(default=100, ge=1, le=500),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """Read actionable quality findings without rescanning source data."""

    await verify_project_access(project_id, current_user, db)
    if quality_run_id:
        normalized_run_id = str(quality_run_id).strip()
        snapshot = QualityRunFinding.finding_snapshot
        query = (
            select(QualityRunFinding)
            .join(QualityRun, QualityRun.run_id == QualityRunFinding.run_id)
            .where(
                QualityRunFinding.run_id == normalized_run_id,
                QualityRun.project_id == int(project_id),
            )
        )
        if datasource_id:
            query = query.where(QualityRun.datasource_id == int(datasource_id))
        if status_filter:
            query = query.where(snapshot["status"].as_string() == str(status_filter).strip().lower())
        if severity:
            query = query.where(snapshot["severity"].as_string() == str(severity).strip().lower())
        if issue_kind:
            query = query.where(snapshot["issue_kind"].as_string() == str(issue_kind).strip())
        if table_name:
            query = query.where(snapshot["table_name"].as_string() == str(table_name).strip())
        if field_name:
            query = query.where(snapshot["field_name"].as_string() == str(field_name).strip())
        query = query.order_by(QualityRunFinding.id.asc()).limit(limit)
        associations = (await db.execute(query)).scalars().all()
        items = [
            _serialize_quality_finding_snapshot(item.finding_snapshot, normalized_run_id)
            for item in associations
        ]
        # 叠加治理侧的当前处置状态：用户标记“已处理/已忽略”后，运行快照保持原样，
        # 但弹框等读取方应看到最新状态，避免用户误以为问题仍未处理。
        governance_by_id: Dict[str, GovernanceQualityFinding] = {}
        finding_ids = [
            str(item.get("finding_id") or "").strip()
            for item in items
            if str(item.get("finding_id") or "").strip()
        ]
        if finding_ids:
            governance_rows = (
                await db.execute(
                    select(GovernanceQualityFinding).where(
                        GovernanceQualityFinding.project_id == int(project_id),
                        GovernanceQualityFinding.finding_id.in_(finding_ids),
                    )
                )
            ).scalars().all()
            governance_by_id = {row.finding_id: row for row in governance_rows}
        for item in items:
            current = governance_by_id.get(str(item.get("finding_id") or "").strip())
            if current is None:
                continue
            item["status"] = current.status
            item["resolved_at"] = current.resolved_at.isoformat() if current.resolved_at else None
            current_ref = current.source_ref if isinstance(current.source_ref, dict) else {}
            resolution_note = str(current_ref.get("resolution_note") or "").strip()
            if resolution_note:
                item["resolution_note"] = resolution_note
        return BaseResponse.ok(data={"items": items, "count": len(items)})

    query = select(GovernanceQualityFinding).where(
        GovernanceQualityFinding.project_id == int(project_id)
    )
    if datasource_id:
        query = query.where(GovernanceQualityFinding.datasource_id == int(datasource_id))
    if status_filter:
        query = query.where(GovernanceQualityFinding.status == str(status_filter).strip().lower())
    if severity:
        query = query.where(GovernanceQualityFinding.severity == str(severity).strip().lower())
    if issue_kind:
        query = query.where(
            GovernanceQualityFinding.source_ref["issue_kind"].as_string()
            == str(issue_kind).strip()
        )
    if table_name:
        query = query.where(GovernanceQualityFinding.table_name == str(table_name).strip())
    if field_name:
        query = query.where(GovernanceQualityFinding.field_name == str(field_name).strip())
    query = query.order_by(
        GovernanceQualityFinding.blocking.desc(),
        GovernanceQualityFinding.last_detected_at.desc(),
        GovernanceQualityFinding.id.desc(),
    ).limit(limit)
    findings = (await db.execute(query)).scalars().all()
    # 过期回收：引用已删除映射 / 来源字段已补齐类型依据的「类型依据缺失」留痕读取时 resolve
    # 并跳过，避免历史阻断项长期挂在质量中心（2026-09-17 修，见
    # quality_governance_chain.reconcile_stale_source_type_findings）。
    from services.quality_governance_chain import reconcile_stale_source_type_findings, reconcile_collection_history_page

    stale_ids = await reconcile_stale_source_type_findings(
        db,
        project_id=int(project_id),
        findings=findings,
    )
    stale_ids.update(await reconcile_collection_history_page(db, project_id, findings))
    if stale_ids:
        findings = [item for item in findings if str(item.finding_id) not in stale_ids]
    # 与治理待办同口径：已被就绪度实时检查权威覆盖的历史发现行统一跳过，
    # 避免「映射规则样例试跑 / 关系物化 / 身份」等建模侧发现与实时条目双份展示；
    # 同步执行结果留痕（整批失败/通过标记）也不属于数据质量，跳过——其原始错误
    # 已在数据同步记录里展示，行级失败（remote_data_sync_row_failure）仍保留。
    findings = [
        item for item in findings
        if not governance_finding_is_live_covered(
            item.source_ref, item.description
        )
        and not governance_finding_is_sync_execution(item.source_type)
    ]
    serialized = [_serialize_quality_finding(item) for item in findings]
    return BaseResponse.ok(data={"items": serialized, "count": len(serialized)})


async def _require_quality_finding_batch_access(project_id: int, current_user: User, db: AsyncSession) -> None:
    from services.ontology_modeling_scope import can_edit_modeling_scope

    await verify_project_access(project_id, current_user, db)
    if not await can_edit_modeling_scope(db, current_user, project_id):
        raise HTTPException(status_code=403, detail={
            "error_code": "quality_finding_batch_forbidden",
            "message": "缺少当前项目的数据源管理权限。",
        })


@router.get("/findings/batch/options", response_model=BaseResponse)
async def get_quality_finding_batch_options(
    project_id: int = Query(..., ge=1),
    datasource_id: int | None = Query(None, ge=1),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    await _require_quality_finding_batch_access(project_id, current_user, db)
    return BaseResponse.ok(data=await quality_finding_batch_options(
        db, project_id=project_id, datasource_id=datasource_id,
    ))


@router.post("/findings/batch/preview", response_model=BaseResponse)
async def preview_quality_finding_batch_status(
    request: QualityFindingBatchPreviewRequest,
    project_id: int = Query(..., ge=1),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    await _require_quality_finding_batch_access(project_id, current_user, db)
    batch = request.to_batch()
    findings, token = await preview_quality_finding_batch(db, project_id=project_id, user_id=current_user.id, batch=batch)
    return BaseResponse.ok(data={
        "count": len(findings),
        "items": [dict(_serialize_quality_finding(row), issue_kind=batch_finding_kind(row)) for row in findings[:10]],
        "confirmation_token": token,
        "datasource_id": batch.datasource_id,
        "issue_kind": batch.issue_kind,
        "quality_run_id": batch.quality_run_id,
        "status": batch.status,
    })


@router.post("/findings/batch/apply", response_model=BaseResponse)
async def apply_quality_finding_batch_status(
    request: QualityFindingBatchApplyRequest,
    project_id: int = Query(..., ge=1),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    await _require_quality_finding_batch_access(project_id, current_user, db)
    batch = request.to_batch()
    try:
        count = await apply_quality_finding_batch(
            db, project_id=project_id, user_id=current_user.id, batch=batch, confirmation_token=request.confirmation_token,
        )
        await db.commit()
    except QualityFindingBatchStale as error:
        await db.rollback()
        raise HTTPException(status_code=409, detail={
            "error_code": "quality_finding_batch_stale",
            "message": "预览已失效，请重新预览后确认。",
        }) from error
    except Exception as error:
        await db.rollback()
        logger.exception("质量发现批量处置失败，项目 %s", project_id)
        raise HTTPException(status_code=503, detail={
            "error_code": "quality_finding_batch_update_failed",
            "message": "批量处置失败，请稍后重试。",
        }) from error
    return BaseResponse.ok(message="质量发现状态已更新", data={"count": count, "status": batch.status})


@router.patch("/findings/{finding_id}/status")
async def update_quality_finding_status(
    finding_id: str,
    request: QualityFindingStatusRequest,
    project_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """标记质量发现为已处理/已忽略，或重新打开。"""

    await verify_project_access(project_id, current_user, db)
    normalized_id = str(finding_id or "").strip()
    if not normalized_id:
        raise HTTPException(
            status_code=422,
            detail={
                "error_code": "quality_finding_id_required",
                "message": "缺少质量发现标识。",
            },
        )
    finding = (
        await db.execute(
            select(GovernanceQualityFinding).where(
                GovernanceQualityFinding.finding_id == normalized_id,
                GovernanceQualityFinding.project_id == int(project_id),
            )
        )
    ).scalar_one_or_none()
    if finding is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error_code": "quality_finding_not_found",
                "message": "质量发现不存在或不属于当前项目。",
            },
        )
    target_status = "open" if request.status == "reopen" else request.status
    finding.status = target_status
    if target_status in ("acknowledged", "ignored"):
        # resolved_at/updated_at 是无时区 DateTime 列，必须用无时区 UTC 值（utc_now），
        # 否则 asyncpg 写入 offset-aware datetime 会报 "can't subtract offset-naive and offset-aware"。
        finding.resolved_at = utc_now()
    else:
        finding.resolved_at = None
    source_ref = dict(finding.source_ref) if isinstance(finding.source_ref, dict) else {}
    note = str(request.note or "").strip()
    if note:
        source_ref.update({
            "resolution_note": note,
            "resolution_note_at": utc_now_iso(),
            "resolution_note_by": current_user.id,
        })
    elif target_status == "open":
        source_ref.pop("resolution_note", None)
        source_ref.pop("resolution_note_at", None)
        source_ref.pop("resolution_note_by", None)
    finding.source_ref = source_ref
    finding.updated_at = utc_now()
    # 与本体治理待办的忽略同口径（2026-09-21）：质量发现的「已处理/已忽略」也写进
    # 同一张忽略处置表（作用域含 finding id + 来源表字段），这样任何门禁都能按
    # `waiver_tokens` 豁免它，而不是只有质量中心知道；重新打开时把记录删掉。
    try:
        from services.ontology_governance_dispositions import set_disposition_status

        await set_disposition_status(
            db,
            project_id=int(project_id),
            issue_key=f"quality_finding:{normalized_id}",
            status="reopen" if target_status == "open" else "ignored",
            issue={
                "issue_kind": str(source_ref.get("issue_kind") or source_ref.get("issue_code") or "quality_finding"),
                "title": str(finding.description or "质量发现"),
                "finding_id": normalized_id,
                "datasource_id": finding.datasource_id,
                "table_name": finding.table_name,
                "field_name": finding.field_name,
                "targets": [
                    text
                    for text in (
                        str(finding.table_name or "").strip(),
                        str(finding.field_name or "").strip(),
                    )
                    if text
                ],
            },
            note=note,
            user_id=int(current_user.id),
            at=utc_now_iso(),
        )
    except Exception as error:  # noqa: BLE001 - 处置留痕失败不该挡住质量发现状态更新
        logger.warning("同步治理忽略处置失败（质量发现 %s）：%s", normalized_id, error)
    try:
        await db.commit()
    except Exception as error:
        await db.rollback()
        logger.error("Failed to update quality finding status %s: %s", normalized_id, error)
        raise HTTPException(
            status_code=503,
            detail={
                "error_code": "quality_finding_status_update_failed",
                "message": "质量发现状态更新失败，请稍后重试。",
            },
        ) from error
    return BaseResponse.ok(message="质量发现状态已更新", data=_serialize_quality_finding(finding))


@router.get("/identity-keys")
async def get_quality_identity_keys(
    project_id: int,
    datasource_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """读取用户确认的业务键（可识别性身份依据回填渠道）。"""
    await verify_project_access(project_id, current_user, db)
    datasource = await _get_project_datasource(
        db,
        project_id=project_id,
        datasource_id=datasource_id,
    )
    if datasource is None:
        raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目")
    config = datasource.config if isinstance(datasource.config, dict) else {}
    configured = config.get("quality_identity_keys") or {}
    return BaseResponse.ok(data={"configured": configured})


@router.put("/identity-keys")
async def upsert_quality_identity_keys(
    request: QualityIdentityKeysRequest,
    background_tasks: BackgroundTasks = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """确认或清除某个表的主键/业务键；保存后重新评估会把它作为身份依据计分。

    业务键变更同时触发该表行合成身份字段（__datagov_row_key）的后台重算，
    使去重、增量对账与跨表关联始终跟随最新确认的业务键。
    """
    await verify_project_access(request.project_id, current_user, db)
    datasource = await _get_project_datasource(
        db,
        project_id=request.project_id,
        datasource_id=request.datasource_id,
    )
    if datasource is None:
        raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目")
    from app.models import TableSchema

    normalized_table = str(request.table_name or "").strip()
    schema = (
        await db.execute(
            select(TableSchema).where(
                TableSchema.data_source_id == int(request.datasource_id),
                TableSchema.table_name == normalized_table,
            )
        )
    ).scalar_one_or_none()
    if schema is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error_code": "quality_identity_table_not_found",
                "message": "该数据源中找不到对应表，无法确认业务键。",
            },
        )
    column_names = {
        str(column.get("name") or column.get("field_name") or "").strip()
        for column in (schema.columns or [])
        if isinstance(column, dict)
    }
    normalized_fields = [
        str(field).strip()
        for field in request.field_names
        if str(field or "").strip()
    ]
    unknown_fields = [field for field in normalized_fields if field not in column_names]
    if unknown_fields:
        raise HTTPException(
            status_code=422,
            detail={
                "error_code": "quality_identity_field_not_found",
                "message": f"字段不存在：{', '.join(unknown_fields)}",
            },
        )
    config = dict(datasource.config) if isinstance(datasource.config, dict) else {}
    from services.table_identity import apply_table_identity, clear_table_identity

    identity_keys = dict(config.get("quality_identity_keys") or {})
    if normalized_fields:
        # 表级 primary_key 与列级 business_key 一起写（唯一入口，见 services/table_identity.py）。
        applied = apply_table_identity(
            schema,
            normalized_fields,
            note=str(request.note or "").strip(),
            confirmed_by=int(current_user.id),
            confirmed_at=utc_now_iso(),
        )
        if not applied["applied"]:
            raise HTTPException(
                status_code=422,
                detail={
                    "error_code": "quality_identity_field_not_found",
                    "message": applied.get("error") or "字段不存在",
                },
            )
        identity_keys[normalized_table] = {
            "fields": applied["fields"],
            "note": str(request.note or "").strip(),
            "confirmed_by": int(current_user.id),
            "confirmed_at": utc_now_iso(),
        }
        # 确认业务键后清除该表的「排除身份校验」，两个配置不能同时生效
        exclusions = dict(config.get("quality_identity_check_exclusions") or {})
        if exclusions.pop(normalized_table, None) is not None:
            config["quality_identity_check_exclusions"] = exclusions
    else:
        clear_table_identity(schema, config=config)
        identity_keys = dict(config.get("quality_identity_keys") or {})
    config["quality_identity_keys"] = identity_keys
    datasource.config = config
    await db.commit()
    # 唯一性/空值校验（文件型源才算得出；重复/空值只提示不阻断）
    identity_verification: dict = {"status": "not_verified"}
    if normalized_fields:
        from services.table_identity import verify_identity_fields

        identity_verification = await verify_identity_fields(
            db,
            datasource=datasource,
            table_name=normalized_table,
            fields=list(normalized_fields),
        )
    # 后台重算行合成身份：业务键确认/清除后保持合成键与业务键一致
    if background_tasks is not None:
        from services.synthetic_row_identity import (
            recompute_synthetic_row_identity_for_table,
        )

        background_tasks.add_task(
            recompute_synthetic_row_identity_for_table,
            int(request.datasource_id),
            normalized_table,
            normalized_fields,
        )
    return BaseResponse.ok(
        message="业务键确认已保存，重新评估后生效",
        data={"configured": identity_keys, "identity_verification": identity_verification},
    )


class QualityConstraintApplyRequest(BaseModel):
    """采纳质量评估推断的业务口径候选，回填到已映射的本体属性约束契约。"""

    project_id: int = Field(..., ge=1)
    datasource_id: int = Field(..., ge=1)
    suggestions: List[Dict[str, Any]] = Field(default_factory=list)


@router.get("/constraint-suggestions")
async def get_quality_constraint_suggestions(
    project_id: int,
    datasource_id: int,
    limit: int = Query(default=60, ge=1, le=200),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """从受控样本推断业务口径候选（枚举/数值范围），供质量中心确认后采纳。"""
    await verify_project_access(project_id, current_user, db)
    datasource = await _get_project_datasource(
        db,
        project_id=project_id,
        datasource_id=datasource_id,
    )
    if datasource is None:
        raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目")
    from services.tools.adapters.data_quality import (
        _derive_constraint_suggestions,
        _load_quality_rows,
        _load_schema_metadata,
    )

    rows_by_table, _scan_scope = await _load_quality_rows(db, datasource_id, limit_per_table=200)
    schema_by_table = await _load_schema_metadata(db, datasource_id)
    suggestions = _derive_constraint_suggestions(rows_by_table, schema_by_table)[:limit]
    return BaseResponse.ok(data={"items": suggestions, "sampled": True})


@router.put("/constraint-suggestions/apply")
async def apply_quality_constraint_suggestions(
    request: QualityConstraintApplyRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """用户确认候选约束后回填本体属性契约（业务中心：约束挂在业务属性上）。"""
    await verify_project_access(request.project_id, current_user, db)
    datasource = await _get_project_datasource(
        db,
        project_id=request.project_id,
        datasource_id=request.datasource_id,
    )
    if datasource is None:
        raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目")
    from app.api.ontology._common import _ensure_global_ontology_edit
    from app.models import OntologyAttribute, OntologyModel

    await _ensure_global_ontology_edit(db, current_user, request.project_id)
    ontology_ids = (
        await db.execute(
            select(OntologyModel.id).where(OntologyModel.project_id == int(request.project_id))
        )
    ).scalars().all()
    if not ontology_ids:
        raise HTTPException(
            status_code=404,
            detail={
                "error_code": "quality_ontology_required",
                "message": "项目还没有本体模型；先完成建模与字段映射，再采纳业务口径。",
            },
        )
    attributes = (
        await db.execute(
            select(OntologyAttribute).where(
                OntologyAttribute.ontology_id.in_(list(ontology_ids)),
                OntologyAttribute.enabled.is_(True),
            )
        )
    ).scalars().all()
    datasource_token = int(request.datasource_id)

    def _ref_matches(ref: Any, table_name: str, field_name: str) -> bool:
        if not isinstance(ref, Mapping):
            return False
        return (
            int(ref.get("datasource_id") or 0) == datasource_token
            and str(ref.get("table_name") or "").strip() == table_name
            and str(ref.get("field_name") or "").strip() == field_name
        )

    applied = []
    skipped = []
    for suggestion in request.suggestions:
        table_name = str(suggestion.get("table_name") or "").strip()
        field_name = str(suggestion.get("field_name") or "").strip()
        kind = str(suggestion.get("kind") or "").strip()
        if not table_name or not field_name or kind not in {"enum", "range", "length"}:
            skipped.append({
                "table_name": table_name,
                "field_name": field_name,
                "reason": "不支持的候选（分布参考需先固化为范围后再采纳）",
            })
            continue
        target = None
        for attribute in attributes:
            refs = attribute.source_field_refs
            if isinstance(refs, Mapping) and isinstance(refs.get("fields"), list):
                raw_fields = refs.get("fields") or []
            elif isinstance(refs, Mapping):
                raw_fields = [refs]
            elif isinstance(refs, list):
                raw_fields = refs
            else:
                continue
            if any(_ref_matches(ref, table_name, field_name) for ref in raw_fields):
                target = attribute
                break
        if target is None:
            skipped.append({
                "table_name": table_name,
                "field_name": field_name,
                "reason": "该字段尚未映射到本体属性，先完成映射再采纳约束",
            })
            continue
        spec = dict(target.constraint_spec) if isinstance(target.constraint_spec, Mapping) else {}
        if kind == "enum":
            values = list(suggestion.get("values") or [])
            if not values:
                skipped.append({"table_name": table_name, "field_name": field_name, "reason": "枚举候选为空"})
                continue
            spec["enum"] = values
        elif kind == "range":
            minimum = suggestion.get("min")
            maximum = suggestion.get("max")
            if minimum is None and maximum is None:
                skipped.append({"table_name": table_name, "field_name": field_name, "reason": "范围候选为空"})
                continue
            spec["range"] = {
                "min": minimum,
                "max": maximum,
                "min_inclusive": True,
                "max_inclusive": True,
            }
        elif kind == "length":
            max_length = int(suggestion.get("max_length") or 0)
            if max_length <= 0:
                skipped.append({"table_name": table_name, "field_name": field_name, "reason": "长度候选为空"})
                continue
            physical = dict(spec.get("physical") or {})
            physical["max_length"] = max_length
            spec["physical"] = physical
        spec["constraint_origin"] = {
            "kind": "quality_suggestion",
            "datasource_id": datasource_token,
            "applied_at": utc_now_iso(),
            "applied_by": int(current_user.id),
            "sample_size": int(suggestion.get("sample_size") or 0),
            "evidence": str(suggestion.get("evidence") or "").strip() or None,
            "confidence": str(suggestion.get("confidence") or "").strip() or None,
            "rationale": str(suggestion.get("rationale") or "").strip() or None,
        }
        target.constraint_spec = spec
        target.updated_at = utc_now()
        applied.append({
            "table_name": table_name,
            "field_name": field_name,
            "kind": kind,
            "attribute_key": target.attr_key,
        })
    await db.commit()
    return BaseResponse.ok(
        message=f"已采纳 {len(applied)} 条业务口径到本体属性契约；重新评估后准确性维度将按规则计分",
        data={"applied": applied, "skipped": skipped},
    )


class QualitySamplingConfigRequest(BaseModel):
    """数据源级采样预算：每个表每次评估最多拉取的行数（50~1000）。"""

    project_id: int = Field(..., ge=1)
    datasource_id: int = Field(..., ge=1)
    limit_per_table: int = Field(..., ge=50, le=1000)


@router.get("/sampling-config")
async def get_quality_sampling_config(
    project_id: int,
    datasource_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """读取数据源级采样预算。"""
    await verify_project_access(project_id, current_user, db)
    datasource = await _get_project_datasource(
        db,
        project_id=project_id,
        datasource_id=datasource_id,
    )
    if datasource is None:
        raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目")
    from services.tools.adapters.data_quality import _quality_sample_limit

    return BaseResponse.ok(data={
        "limit_per_table": _quality_sample_limit(datasource),
        "default": 200,
        "min": 50,
        "max": 1000,
    })


@router.put("/sampling-config")
async def update_quality_sampling_config(
    request: QualitySamplingConfigRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """设置数据源级采样预算；下次质量评估生效。"""
    await verify_project_access(request.project_id, current_user, db)
    datasource = await _get_project_datasource(
        db,
        project_id=request.project_id,
        datasource_id=request.datasource_id,
    )
    if datasource is None:
        raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目")
    config = dict(datasource.config) if isinstance(datasource.config, dict) else {}
    sampling = dict(config.get("quality_sampling") or {})
    sampling["limit_per_table"] = max(50, min(1000, int(request.limit_per_table)))
    config["quality_sampling"] = sampling
    datasource.config = config
    await db.commit()
    return BaseResponse.ok(
        message="采样预算已保存，下次评估生效",
        data={"limit_per_table": sampling["limit_per_table"]},
    )


class QualityReferenceBindingsRequest(BaseModel):
    """准确性比对基准：把要检查的字段与权威清单（文件型数据源字段）配对，评估时逐行核对值域。"""

    project_id: int = Field(..., ge=1)
    datasource_id: int = Field(..., ge=1)
    bindings: List[Dict[str, Any]] = Field(default_factory=list)


@router.get("/reference-bindings")
async def get_quality_reference_bindings(
    project_id: int,
    datasource_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """读取目标数据源上配置的比对基准（权威清单配对）。"""
    await verify_project_access(project_id, current_user, db)
    datasource = await _get_project_datasource(
        db,
        project_id=project_id,
        datasource_id=datasource_id,
    )
    if datasource is None:
        raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目")
    config = datasource.config if isinstance(datasource.config, dict) else {}
    bindings = config.get("quality_reference_bindings") or []
    return BaseResponse.ok(data={"bindings": bindings})


@router.put("/reference-bindings")
async def update_quality_reference_bindings(
    request: QualityReferenceBindingsRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """保存比对基准（整体替换）。权威清单必须是同项目的文件型数据源。"""
    await verify_project_access(request.project_id, current_user, db)
    datasource = await _get_project_datasource(
        db,
        project_id=request.project_id,
        datasource_id=request.datasource_id,
    )
    if datasource is None:
        raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目")
    from app.models import DataSource

    normalized_bindings = []
    for item in request.bindings:
        target_table = str(item.get("target_table") or "").strip()
        target_field = str(item.get("target_field") or "").strip()
        ref_datasource_id = int(item.get("ref_datasource_id") or 0)
        ref_table = str(item.get("ref_table") or "").strip()
        ref_field = str(item.get("ref_field") or "").strip()
        if not all([target_table, target_field, ref_datasource_id, ref_table, ref_field]):
            raise HTTPException(
                status_code=422,
                detail={
                    "error_code": "quality_reference_binding_incomplete",
                    "message": "比对基准必须完整提供要检查的表/字段与权威清单文件/表/字段。",
                },
            )
        ref_source = (
            await db.execute(
                select(DataSource).where(
                    DataSource.id == ref_datasource_id,
                    DataSource.project_id == int(request.project_id),
                )
            )
        ).scalar_one_or_none()
        if ref_source is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "error_code": "quality_reference_datasource_not_found",
                    "message": "权威清单文件不存在或不属于当前项目。",
                },
            )
        if str(ref_source.type or "").strip().lower() not in {
            "file", "excel", "csv", "json", "parquet", "tsv", "sql",
        }:
            raise HTTPException(
                status_code=422,
                detail={
                    "error_code": "quality_reference_datasource_unsupported",
                    "message": "权威清单必须是文件型数据源（全量持久化才能逐行核对）。",
                },
            )
        normalized_bindings.append({
            "target_table": target_table,
            "target_field": target_field,
            "ref_datasource_id": ref_datasource_id,
            "ref_table": ref_table,
            "ref_field": ref_field,
        })
    config = dict(datasource.config) if isinstance(datasource.config, dict) else {}
    config["quality_reference_bindings"] = normalized_bindings
    datasource.config = config
    await db.commit()
    return BaseResponse.ok(
        message=f"已保存 {len(normalized_bindings)} 个比对基准：重新评估后，这些字段将按权威清单逐行核对，并计入准确性得分。",
        data={"bindings": normalized_bindings},
    )


@router.get("/reports")
async def list_quality_reports(
    project_id: int,
    datasource_id: Optional[int] = Query(None),
    limit: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """列出历史质量报告"""
    await verify_project_access(project_id, current_user, db)
    scoped_datasource = None
    if datasource_id:
        scoped_datasource = await _get_project_datasource(
            db,
            project_id=project_id,
            datasource_id=datasource_id,
        )
        if scoped_datasource is None:
            raise HTTPException(status_code=404, detail="数据源不存在或不属于当前项目")
    query = select(QualityReport).where(QualityReport.project_id == project_id)
    if datasource_id:
        query = query.where(QualityReport.datasource_id == datasource_id)
    query = query.order_by(QualityReport.created_at.desc()).limit(limit)
    result = await db.execute(query)
    reports = result.scalars().all()
    items = []
    for report in reports:
        item = _serialize_report(report)
        report_data = report.report_data if isinstance(report.report_data, dict) else {}
        coverage = await _load_quality_run_coverage(
            db,
            run_id=str(report_data.get("quality_run_id") or ""),
            report=report,
        )
        item["coverage"] = coverage
        item["check_results"] = list(coverage.get("check_results") or [])
        item["artifacts"] = await _load_quality_report_artifacts(
            db,
            project_id=project_id,
            datasource_id=report.datasource_id,
            report_id=report.report_id,
        )
        items.append(item)
    if datasource_id:
        profile_state = _serialize_quality_profile_state(scoped_datasource)
        for item in items:
            item["quality_profile"] = profile_state
    return BaseResponse.ok(data={"items": items})


@router.post("/assess")
async def assess_quality(
    request: QualityAssessmentRequest,
    db: AsyncSession = Depends(get_db),
) -> BaseResponse:
    """旧质量评估写入口已下线；正式执行统一使用 QualityRun。"""
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="旧 /quality/assess 写入口已下线，请通过质量评估按钮或 /quality/runs/start 创建 QualityRun。",
    )


@router.get("/dimensions")
async def get_quality_dimensions() -> BaseResponse:
    """获取质量维度说明"""
    equal_weight = 1.0 / 6
    dimensions = [
        {
            "id": "completeness", "name": "完整性",
            "description": "明确必填、主键、外键和业务身份字段是否缺失；可选属性为空不直接扣分。",
            "checks": ["必填字段非空率", "主键/身份字段非空率"],
            "evidence_basis": ["source_constraint", "source_aggregate", "persisted_full_scan"],
            "weight": equal_weight,
        },
        {
            "id": "accuracy", "name": "准确性",
            "description": "字段值与已确认业务规则、权威参考数据或跨源对账事实的符合程度。没有这些依据时为待评估。",
            "checks": ["业务规则符合率", "权威参考匹配率", "跨源对账差异率"],
            "evidence_basis": ["business_rule", "reference_dataset", "reconciliation"],
            "weight": equal_weight,
        },
        {
            "id": "consistency", "name": "一致性",
            "description": "字段间、表间关系、函数依赖、Join 基数和业务口径是否一致；代理依据不进入权威总分。",
            "checks": ["字段间约束", "引用完整性", "函数依赖", "Join 基数"],
            "evidence_basis": ["source_constraint", "source_aggregate", "business_rule"],
            "weight": equal_weight,
        },
        {
            "id": "uniqueness", "name": "唯一性",
            "description": "整行、候选键、业务粒度和归一化后记录是否重复，并区分重复组与受影响行。",
            "checks": ["整行重复", "候选键重复", "事实粒度重复", "归一化重复"],
            "evidence_basis": ["source_aggregate", "persisted_full_scan", "columnar_full_scan"],
            "weight": equal_weight,
        },
        {
            "id": "validity", "name": "有效性",
            "description": "字段是否符合 Schema 类型、格式、枚举、范围、正则和日期解析约束。",
            "checks": ["类型转换", "格式/正则", "枚举", "范围", "日期解析"],
            "evidence_basis": ["source_constraint", "source_aggregate", "persisted_full_scan"],
            "weight": equal_weight,
        },
        {
            "id": "identifiability",
            "name": "可识别性",
            "description": "记录能否由显式主键或经验证的业务键稳定标识",
            "checks": ["主键非空率", "候选键唯一率", "业务粒度重复", "身份属性冲突"],
            "evidence_basis": ["source_constraint", "source_aggregate", "business_rule"],
            "weight": equal_weight,
        },
    ]
    return BaseResponse.ok(data={"dimensions": dimensions})


@router.get("/levels")
async def get_quality_levels() -> BaseResponse:
    """获取质量等级说明"""
    levels = [
        {"id": "excellent", "name": "优秀", "range": "95-100", "color": "#52c41a", "description": "数据质量非常好"},
        {"id": "good", "name": "良好", "range": "85-94", "color": "#1890ff", "description": "数据质量良好"},
        {"id": "acceptable", "name": "可接受", "range": "70-84", "color": "#faad14", "description": "数据质量一般"},
        {"id": "poor", "name": "较差", "range": "50-69", "color": "#fa8c16", "description": "数据质量较差"},
        {"id": "critical", "name": "严重", "range": "0-49", "color": "#f5222d", "description": "数据质量严重不合格"},
    ]
    return BaseResponse.ok(data={"levels": levels})


# ── Internal helpers ────────────────────────────────────────────────────

def _serialize_report(report: QualityReport) -> Dict[str, Any]:
    """序列化 QualityReport 为 API 响应格式"""
    report_data = report.report_data if isinstance(report.report_data, dict) else {}
    summary = dict(report.summary or {})
    summary["issue_count"] = _resolve_quality_report_issue_count(report)
    return {
        "id": report.id,
        "report_id": report.report_id,
        "project_id": report.project_id,
        "datasource_id": report.datasource_id,
        "overall_score": report.overall_score,
        "quality_level": report.quality_level,
        "dimension_scores": report.dimension_scores or {},
        "summary": summary,
        "issues": report.issues or [],
        "report_data": report_data,
        "recommendations": list(report_data.get("recommendations") or []),
        "artifacts": list(report_data.get("artifacts") or []),
        "duration_seconds": report.duration_seconds,
        "started_at": report.started_at.isoformat() if report.started_at else None,
        "completed_at": report.completed_at.isoformat() if report.completed_at else None,
        "created_at": report.created_at.isoformat() if report.created_at else None,
    }


def _serialize_quality_profile_state(datasource: DataSource | None) -> Dict[str, Any]:
    if datasource is None:
        return {}
    state = (datasource.config or {}).get("quality_profile")
    if not isinstance(state, dict):
        return {}
    return {
        "status": state.get("status"),
        "task_id": state.get("task_id"),
        "source_signature": state.get("source_signature"),
        "dimensions": state.get("dimensions") or [],
        "error": state.get("error"),
        "updated_at": state.get("updated_at"),
        "completed_at": state.get("completed_at"),
    }


@router.post("/investigate", response_model=BaseResponse)
async def investigate_quality_findings(
    payload: dict = Body(default={}),
    project_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Run only explicit bounded quality investigations through the deterministic adapter."""
    await verify_project_access(project_id, current_user, db)
    from services.tools.adapters.data_quality import adapter_investigate_data_quality

    body = {**dict(payload or {}), "project_id": project_id}
    result, _status, ok = await adapter_investigate_data_quality(db, payload=body)
    if not ok:
        raise HTTPException(status_code=400, detail=str(result.get("error") or "定向质量调查失败"))
    await db.commit()
    return BaseResponse.ok(message="定向质量调查完成", data=result)

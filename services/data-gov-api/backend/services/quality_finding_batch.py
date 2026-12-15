"""批量处置历史质量发现。质量运行快照和发布豁免不参与写入。"""

import hashlib
import hmac
import json
import time
from dataclasses import asdict, dataclass
from typing import Literal, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.config import settings
from app.models import AuditLog, GovernanceQualityFinding, QualityRun, QualityRunFinding
from app.time_utils import utc_now
from services.quality_finding_text import (
    governance_finding_is_live_covered,
    governance_finding_is_sync_execution,
    governance_finding_kind,
)

_PREVIEW_TTL_SECONDS = 600
_OPEN_STATUSES = ("open", "investigating")


@dataclass(frozen=True)
class QualityFindingBatch:
    datasource_id: int | None
    issue_kind: str | None
    quality_run_id: str | None
    status: Literal["acknowledged", "ignored"]
    note: str


class QualityFindingBatchStale(Exception):
    """预览与当前发现集合或处置范围不一致。"""


def batch_finding_kind(row: GovernanceQualityFinding) -> str:
    return governance_finding_kind(row.source_ref) or "quality_issue"


def _is_batch_visible(row: GovernanceQualityFinding) -> bool:
    return not (
        governance_finding_is_sync_execution(row.source_type)
        or governance_finding_is_live_covered(row.source_ref, row.description)
    )


def _open_findings(project_id: int, datasource_id: int | None):
    finding = GovernanceQualityFinding
    query = select(finding).where(finding.project_id == project_id, finding.status.in_(_OPEN_STATUSES))
    if datasource_id is not None:
        query = query.where(finding.datasource_id == datasource_id)
    return query


def _run_memberships(project_id: int):
    finding = GovernanceQualityFinding
    return (
        select(QualityRunFinding.run_id)
        .join(QualityRun, QualityRun.run_id == QualityRunFinding.run_id)
        .where(
            QualityRun.project_id == project_id,
            QualityRun.datasource_id == finding.datasource_id,
            QualityRunFinding.finding_id == finding.finding_id,
        )
    )


async def quality_finding_batch_options(db: AsyncSession, *, project_id: int, datasource_id: int | None) -> dict:
    finding = GovernanceQualityFinding
    statement = _open_findings(project_id, datasource_id).options(load_only(
        finding.finding_id, finding.datasource_id, finding.source_type, finding.source_ref, finding.description,
    ))
    rows = [row for row in (await db.scalars(statement)).all() if _is_batch_visible(row)]
    kinds = sorted({batch_finding_kind(row) for row in rows})
    if not rows:
        return {"issue_kinds": kinds, "quality_run_ids": []}

    # 按实际运行关联取候选，不依赖当前行 source_ref 中可能已被后续评估覆盖的 run ID。
    visible_findings = {row.finding_id for row in rows}
    memberships = (
        select(QualityRunFinding.finding_id, QualityRunFinding.run_id)
        .join(QualityRun, QualityRun.run_id == QualityRunFinding.run_id)
        .join(finding, finding.finding_id == QualityRunFinding.finding_id)
        .where(
            QualityRun.project_id == project_id,
            finding.project_id == project_id,
            finding.status.in_(_OPEN_STATUSES),
            QualityRun.datasource_id == finding.datasource_id,
        )
    )
    if datasource_id is not None:
        memberships = memberships.where(finding.datasource_id == datasource_id)
    run_ids = {run_id for finding_id, run_id in await db.execute(memberships) if finding_id in visible_findings}
    return {"issue_kinds": kinds, "quality_run_ids": sorted(run_ids)}


async def _batch_findings(
    db: AsyncSession, *, project_id: int, batch: QualityFindingBatch, lock: bool = False,
) -> list[GovernanceQualityFinding]:
    finding = GovernanceQualityFinding
    query = _open_findings(project_id, batch.datasource_id)
    if batch.quality_run_id is not None:
        query = query.where(_run_memberships(project_id).where(QualityRun.run_id == batch.quality_run_id).exists())
    query = query.order_by(finding.id)
    if lock:
        query = query.with_for_update(of=finding).execution_options(populate_existing=True)
    return [
        row for row in (await db.scalars(query)).all()
        if _is_batch_visible(row) and (batch.issue_kind is None or batch_finding_kind(row) == batch.issue_kind)
    ]


def _confirmation_signature(*, project_id: int, user_id: int, batch: QualityFindingBatch,
                            findings: Sequence[GovernanceQualityFinding], expires_at: int) -> str:
    # 绑定主键和版本，数量相同但换了一条发现或者发现被重新检测，也必须重新确认。
    payload = [project_id, user_id, asdict(batch), expires_at, [
        (row.id, row.finding_id, row.status, row.updated_at.isoformat()) for row in findings
    ]]
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hmac.new(settings.SECRET_KEY.encode(), b"quality-finding-batch/v1\0" + encoded, hashlib.sha256).hexdigest()


async def preview_quality_finding_batch(db: AsyncSession, *, project_id: int, user_id: int,
                                        batch: QualityFindingBatch) -> tuple[list[GovernanceQualityFinding], str | None]:
    findings = await _batch_findings(db, project_id=project_id, batch=batch)
    if not findings:
        return findings, None
    expires_at = int(time.time()) + _PREVIEW_TTL_SECONDS
    signature = _confirmation_signature(
        project_id=project_id, user_id=user_id, batch=batch, findings=findings, expires_at=expires_at,
    )
    return findings, f"{expires_at}.{signature}"


async def apply_quality_finding_batch(db: AsyncSession, *, project_id: int, user_id: int,
                                      batch: QualityFindingBatch, confirmation_token: str) -> int:
    """在调用方事务中锁定、验证和写入，调用方负责统一提交或回滚。"""
    expiry_text, _, signature = confirmation_token.partition(".")
    if not expiry_text.isascii() or not expiry_text.isdigit() or len(signature) != 64 or not signature.isascii():
        raise QualityFindingBatchStale
    expires_at = int(expiry_text)
    if expires_at <= int(time.time()):
        raise QualityFindingBatchStale

    findings = await _batch_findings(db, project_id=project_id, batch=batch, lock=True)
    expected = _confirmation_signature(
        project_id=project_id, user_id=user_id, batch=batch, findings=findings, expires_at=expires_at,
    )
    if not findings or expires_at <= int(time.time()) or not hmac.compare_digest(signature, expected):
        raise QualityFindingBatchStale

    now = utc_now()
    for finding in findings:
        finding.status = batch.status
        finding.resolved_at = finding.updated_at = now
        source_ref = finding.source_ref if isinstance(finding.source_ref, dict) else {}
        finding.source_ref = {
            **source_ref,
            "resolution_note": batch.note,
            "resolution_note_at": f"{now.isoformat()}Z",
            "resolution_note_by": user_id,
        }
    db.add(AuditLog(
        user_id=user_id,
        action="quality_findings.batch_dispose",
        module="quality",
        resource_type="project",
        resource_id=project_id,
        new_value={**asdict(batch), "count": len(findings), "finding_ids": [row.finding_id for row in findings]},
    ))
    return len(findings)

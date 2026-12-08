"""发布校验任务失联后的自愈。

发布候选的校验是异步任务（Celery `datagov.ontology.release_validation`），
任务本身没有重投（`task_acks_late=False` / `task_reject_on_worker_lost=False`）。
worker 崩溃、容器重启、或事件循环类错误都会让任务无声消失，候选于是永久停在
`status=validating / validation_status=running`：既不能发布（没有校验快照），
也不能撤回（撤回接口按「正在检查」拒绝），同内容重新创建还会命中 candidate_hash
幂等直接返回这个卡住的候选——用户彻底走不动。

本模块负责把这种「失联」收敛掉：

1. 找出一段时间内没有进展的 `validating` 候选；
2. 未超过重试上限 → 重新投递校验任务（任务 id 由候选 + 内容哈希决定，幂等）；
3. 超过上限 → 落终态 `validation_status=failed`、回到 `pending_confirmation`
   （`release_quality_status=blocked`，即不可发布），让用户可以重新检查或撤回。

判据只看本库事实（状态 + 时间 + 是否有在跑的快照），不依赖 Celery 结果后端，
部署形态无关。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, OntologyReleaseCandidate
from app.time_utils import utc_now
from services.ontology_release_candidate_service import (
    STALE_RELEASE_VALIDATION_SECONDS,
)

logger = logging.getLogger(__name__)

RECOVERY_ATTEMPT_LIMIT = 2
_RECOVERY_KEY = "validation_recovery"


@dataclass(frozen=True)
class ValidationRecoveryOutcome:
    candidate_id: int
    project_id: int
    action: str  # re_dispatched | marked_failed
    attempts: int
    job_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "project_id": self.project_id,
            "action": self.action,
            "attempts": self.attempts,
            "job_id": self.job_id,
        }


def recovery_attempts(candidate: Any) -> int:
    summary = getattr(candidate, "quality_summary", None)
    if not isinstance(summary, dict):
        return 0
    record = summary.get(_RECOVERY_KEY)
    if not isinstance(record, dict):
        return 0
    try:
        return max(int(record.get("attempts") or 0), 0)
    except (TypeError, ValueError):
        return 0


def _record_recovery_attempt(candidate: Any, *, attempts: int, action: str) -> None:
    summary = dict(candidate.quality_summary) if isinstance(
        candidate.quality_summary, dict
    ) else {}
    summary[_RECOVERY_KEY] = {
        "attempts": int(attempts),
        "last_action": action,
        "last_at": utc_now().isoformat(timespec="seconds"),
    }
    candidate.quality_summary = summary


def stale_validation_deadline(
    *, stale_seconds: int = STALE_RELEASE_VALIDATION_SECONDS, now: datetime | None = None
) -> datetime:
    # updated_at 是 UTC 无时区值，必须用 utc_now() 比较（本地时间会差 8 小时）
    return (now or utc_now()) - timedelta(seconds=max(int(stale_seconds), 0))


async def find_stale_validation_candidates(
    db: AsyncSession,
    *,
    stale_seconds: int = STALE_RELEASE_VALIDATION_SECONDS,
    now: datetime | None = None,
    limit: int = 50,
) -> list[OntologyReleaseCandidate]:
    """停在「校验中」且超过阈值没有进展的候选。"""

    deadline = stale_validation_deadline(stale_seconds=stale_seconds, now=now)
    result = await db.execute(
        select(OntologyReleaseCandidate)
        .where(
            OntologyReleaseCandidate.status == "validating",
            OntologyReleaseCandidate.validation_status == "running",
            OntologyReleaseCandidate.updated_at <= deadline,
        )
        .order_by(OntologyReleaseCandidate.updated_at.asc())
        .limit(max(int(limit), 1))
    )
    return list(result.scalars().all())


async def recover_stale_validations(
    db: AsyncSession,
    *,
    stale_seconds: int = STALE_RELEASE_VALIDATION_SECONDS,
    attempt_limit: int = RECOVERY_ATTEMPT_LIMIT,
    now: datetime | None = None,
    limit: int = 50,
    submit_job: Any = None,
) -> dict[str, Any]:
    """收敛失联的校验任务：先重投，重投用尽后落「校验失败」终态。"""

    if submit_job is None:
        from services.release_validation_job import submit_release_validation

        submit_job = submit_release_validation

    candidates = await find_stale_validation_candidates(
        db, stale_seconds=stale_seconds, now=now, limit=limit
    )
    outcomes: list[ValidationRecoveryOutcome] = []
    for candidate in candidates:
        attempts = recovery_attempts(candidate)
        if attempts < max(int(attempt_limit), 0):
            _record_recovery_attempt(
                candidate, attempts=attempts + 1, action="re_dispatched"
            )
            db.add(
                AuditLog(
                    user_id=None,
                    action="release_validation_recovery_redispatched",
                    module="ontology_release",
                    resource_type="ontology_release_candidate",
                    resource_id=int(candidate.id),
                    new_value={
                        "project_id": int(candidate.project_id),
                        "ontology_id": int(candidate.ontology_id),
                        "attempts": attempts + 1,
                    },
                )
            )
            await db.commit()
            job: dict[str, Any] = {}
            try:
                job = submit_job(
                    candidate_id=int(candidate.id),
                    project_id=int(candidate.project_id),
                    actor_id=None,
                    release_content_hash=str(candidate.release_content_hash or ""),
                )
            except Exception:  # noqa: BLE001 - 投递失败不能阻断其它候选的收敛
                logger.warning(
                    "Release validation recovery dispatch failed candidate_id=%s",
                    candidate.id,
                    exc_info=True,
                )
                outcomes.append(
                    ValidationRecoveryOutcome(
                        candidate_id=int(candidate.id),
                        project_id=int(candidate.project_id),
                        action="dispatch_failed",
                        attempts=attempts + 1,
                        job_id=None,
                    )
                )
                continue
            outcomes.append(
                ValidationRecoveryOutcome(
                    candidate_id=int(candidate.id),
                    project_id=int(candidate.project_id),
                    action="re_dispatched",
                    attempts=attempts + 1,
                    job_id=str(job.get("validation_job_id") or "") or None,
                )
            )
            continue

        # 重投用尽：落终态，让用户能重新检查或撤回（不再吊在「校验中」）
        candidate.validation_status = "failed"
        candidate.status = "pending_confirmation"
        candidate.release_quality_status = "blocked"
        _record_recovery_attempt(
            candidate, attempts=attempts, action="marked_failed"
        )
        db.add(
            AuditLog(
                user_id=None,
                action="release_validation_recovery_failed",
                module="ontology_release",
                resource_type="ontology_release_candidate",
                resource_id=int(candidate.id),
                new_value={
                    "project_id": int(candidate.project_id),
                    "ontology_id": int(candidate.ontology_id),
                    "attempts": attempts,
                    "reason": "validation_job_lost",
                },
            )
        )
        await db.commit()
        outcomes.append(
            ValidationRecoveryOutcome(
                candidate_id=int(candidate.id),
                project_id=int(candidate.project_id),
                action="marked_failed",
                attempts=attempts,
                job_id=None,
            )
        )

    if outcomes:
        logger.warning(
            "release_validation_recovery outcomes=%s",
            [item.as_dict() for item in outcomes],
        )
    return {
        "stale_count": len(candidates),
        "re_dispatched": sum(1 for item in outcomes if item.action == "re_dispatched"),
        "marked_failed": sum(1 for item in outcomes if item.action == "marked_failed"),
        "outcomes": [item.as_dict() for item in outcomes],
    }


__all__ = [
    "RECOVERY_ATTEMPT_LIMIT",
    "ValidationRecoveryOutcome",
    "find_stale_validation_candidates",
    "recover_stale_validations",
    "recovery_attempts",
    "stale_validation_deadline",
]

"""Internal release-version list consumed by data-sync.

数据同步的“选择本体版本”能力需要主服务提供本项目的已发布历史版本清单：
返回 status 为 published / superseded 的发布候选（即曾经正式发布过的版本），
data-sync 通过内部令牌调用本接口，并把用户选择的 release_candidate_id
回传给 runtime-context 生成冻结快照同步计划。
"""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database import get_db
from app.models import OntologyReleaseCandidate
from app.schemas_base import BaseResponse
from app.time_utils import utc_datetime_iso

router = APIRouter(prefix="/internal/release-versions", tags=["内部发布版本清单"])


def _candidate_payload(candidate: OntologyReleaseCandidate) -> dict[str, Any]:
    return {
        "candidate_id": candidate.id,
        "ontology_id": candidate.ontology_id,
        "version": candidate.version,
        "status": candidate.status,
        "description": candidate.description or "",
        "risk_level": candidate.risk_level,
        "release_quality_status": candidate.release_quality_status,
        "published_at": utc_datetime_iso(candidate.published_at),
        "created_at": utc_datetime_iso(candidate.created_at),
    }


@router.get("", response_model=BaseResponse)
async def list_release_versions(
    project_id: int,
    x_data_sync_token: str = Header(default="", alias="X-Data-Sync-Token"),
    db: AsyncSession = Depends(get_db),
):
    expected = str(settings.DATA_SYNC_INTERNAL_TOKEN or "")
    if not expected or not hmac.compare_digest(x_data_sync_token, expected):
        raise HTTPException(status_code=403, detail="数据同步内部令牌不一致")

    candidates = (
        await db.execute(
            select(OntologyReleaseCandidate)
            .where(
                OntologyReleaseCandidate.project_id == int(project_id),
                OntologyReleaseCandidate.status.in_(["published", "superseded"]),
                # 用户 2026-10-16（审计，与 plugin_runtime_context._latest_published_release_candidate
                # 同一处缺陷的第三份）：**本体回退**会把在途候选置 `superseded`，其中很多**从未发布过**
                # （published_at 为空）。这个接口是 data-sync 的"选择本体版本"下拉的数据源，
                # 不过滤就会把作废、根本没发布过的候选当"历史正式版本"给用户选。
                # 判据与 `release_candidates._last_published_candidate_query` 同口径：必须真的发布过。
                OntologyReleaseCandidate.published_at.is_not(None),
            )
            .order_by(
                OntologyReleaseCandidate.published_at.desc().nulls_last(),
                OntologyReleaseCandidate.id.desc(),
            )
        )
    ).scalars().all()
    return BaseResponse.ok(
        message="本体发布版本已查询",
        data=[_candidate_payload(item) for item in candidates],
    )

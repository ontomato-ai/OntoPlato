"""Retired compatibility surface for the pre-QualityRun quality profile job.

Quality assessment is now owned by ``QualityRun`` and the dedicated
``datagov.quality.run_assessment`` worker. These names remain importable for
rolling upgrades, but deliberately do not mutate datasource state or publish
the legacy task.
"""

from __future__ import annotations

from typing import Any, Iterable

from app.config import settings

QUALITY_PROFILE_TASK = "datagov.quality_profile.full"


async def request_full_quality_profile(
    db: Any,
    *,
    datasource: Any,
    dimensions: Iterable[str],
) -> dict[str, Any]:
    """Return an actionable retirement result without scheduling a scan."""

    del db, datasource, dimensions
    return {
        "status": "retired",
        "task_id": None,
        "queue": str(settings.QUALITY_PROFILE_QUEUE).strip(),
        "error_code": "quality_profile_pipeline_retired",
        "error": "旧质量画像任务已停用，请通过 QualityRun 质量评估入口重新提交。",
    }


async def run_full_quality_profile(
    *,
    project_id: int,
    datasource_id: int,
    dimensions: Iterable[str],
    task_id: str = "",
    source_signature: str = "",
) -> dict[str, Any]:
    """Reject direct execution of the retired profile pipeline."""

    del project_id, datasource_id, dimensions, task_id, source_signature
    raise RuntimeError(
        "quality_profile_pipeline_retired: use QualityRun and datagov.quality.run_assessment"
    )

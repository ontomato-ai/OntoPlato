"""Periodic cleanup for bounded publication staging state."""

from __future__ import annotations

import asyncio
import logging

from app.config import settings
from app.persistence.runtime import postgres_runtime
from app.manual_exports.service import reconcile_manual_export_storage

from .staging import PipelineStageRepository


logger = logging.getLogger(__name__)


async def pipeline_staging_housekeeping_worker() -> None:
    interval = max(
        1.0,
        float(settings.DATA_SYNC_STAGING_CLEANUP_INTERVAL_SECONDS),
    )
    while True:
        await asyncio.sleep(interval)
        try:
            repository = PipelineStageRepository(postgres_runtime().connection)
            if await asyncio.to_thread(repository.has_active_runs):
                logger.info("pipeline staging cleanup skipped: active runs in progress")
                continue
            await asyncio.to_thread(
                repository.reconcile_terminal_runs,
                stale_failed_run_ttl_seconds=(
                    settings.DATA_SYNC_STAGING_FAILED_TTL_SECONDS
                ),
                batch_size=settings.DATA_SYNC_STAGING_CLEANUP_BATCH_SIZE,
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("pipeline staging housekeeping failed")


async def manual_export_storage_housekeeping_worker() -> None:
    interval = max(
        1.0,
        float(settings.MQL_EXPORT_CLEANUP_INTERVAL_SECONDS),
    )
    while True:
        await asyncio.sleep(interval)
        try:
            await asyncio.to_thread(reconcile_manual_export_storage)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("manual export storage housekeeping failed")


__all__ = [
    "manual_export_storage_housekeeping_worker",
    "pipeline_staging_housekeeping_worker",
]

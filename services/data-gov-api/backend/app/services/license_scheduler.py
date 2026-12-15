"""产品授权周期性任务"""
from __future__ import annotations

import asyncio

from app.config import settings
from app.log_config import get_logger
from app.services.license_runtime import is_license_runtime_enabled

logger = get_logger(__name__)

_deployment_log_task: asyncio.Task | None = None


async def _deployment_log_loop() -> None:
    interval = max(int(settings.LICENSE_CHECK_INTERVAL_SECONDS), 60)
    while True:
        try:
            await asyncio.sleep(interval)
            # Share the SDK owner's status tracker and persisted state with API calls.
            from app.services.license_client import license_client
            result = await license_client.deployment_log()
            if result.ok:
                logger.info("License deployment log probe completed")
            else:
                logger.warning("License deployment log probe failed code=%s", result.code)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("License deployment log failed: %s", exc)


def start_license_scheduler() -> None:
    from plugins import plugin_manager

    global _deployment_log_task
    if not plugin_manager.license_gate_enabled() or not is_license_runtime_enabled():
        return
    if _deployment_log_task and not _deployment_log_task.done():
        return
    _deployment_log_task = asyncio.create_task(_deployment_log_loop())


def stop_license_scheduler() -> None:
    global _deployment_log_task
    if _deployment_log_task and not _deployment_log_task.done():
        _deployment_log_task.cancel()
    _deployment_log_task = None

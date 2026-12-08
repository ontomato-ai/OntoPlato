"""产品授权业务约束。"""
from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions import ForbiddenException
from app.models import Project
from app.services.license_client import license_client
from app.services.license_runtime import is_license_runtime_enabled
from plugins import plugin_manager


def _license_payload(data: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    license_info = data.get("license")
    if isinstance(license_info, dict) and license_info:
        return license_info
    machine_code = data.get("machineCode")
    if isinstance(machine_code, dict):
        license_info = machine_code.get("license")
        if isinstance(license_info, dict):
            return license_info
    return {}


async def ensure_license_allows_project_creation(db: AsyncSession) -> None:
    """创建项目的授权硬约束：已授权、未过期、未超过项目数。"""
    if not plugin_manager.license_gate_enabled() or not is_license_runtime_enabled():
        return

    result = await license_client.status()
    if not result.ok:
        if result.transient:
            raise ForbiddenException("授权状态暂时无法确认，请稍后重试；无需重新提交授权码")
        raise ForbiddenException(result.message or "产品未授权或授权已失效，请在系统设置 > 产品授权中重新授权")

    license_info = _license_payload(result.data)
    remaining_seconds = license_info.get("remainingSeconds")
    if remaining_seconds is not None and int(remaining_seconds) <= 0:
        raise ForbiddenException("产品授权已过期，请重新授权后再创建项目")

    project_limit = license_info.get("projectLimit")
    if project_limit is None:
        return

    limit = int(project_limit)
    if limit <= 0:
        raise ForbiddenException("当前授权未包含可创建项目数，请重新授权")

    count_result = await db.execute(
        select(func.count(Project.id)).where(Project.status != "deleted")
    )
    current_count = int(count_result.scalar() or 0)
    if current_count >= limit:
        raise ForbiddenException(f"当前授权最多允许创建 {limit} 个项目，已达到上限，请扩容授权后再创建项目")

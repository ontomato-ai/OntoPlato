"""产品授权运行时开关。"""
from __future__ import annotations

from app.config import settings


def is_license_runtime_enabled() -> bool:
    """本地开发模式下彻底绕过产品授权服务。"""
    return bool(settings.LICENSE_ENABLED) and not bool(settings.LICENSE_DEV_MODE)


def local_development_license_status() -> dict[str, object]:
    return {
        "ok": True,
        "code": "LICENSE_DEV_MODE",
        "message": "本地开发模式已绕过产品授权",
        "licensed": True,
        "dev_mode": True,
    }

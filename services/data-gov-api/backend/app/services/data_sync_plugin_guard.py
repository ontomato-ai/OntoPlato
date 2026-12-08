"""Feature gate for data sync capabilities owned by the remote plugin."""
from __future__ import annotations

from app.exceptions import ForbiddenException
from plugins.remote_service import remote_plugin_service

DATA_SYNC_PLUGIN_NAME = remote_plugin_service.DATA_SYNC_PLUGIN_NAME


def is_data_sync_plugin_enabled() -> bool:
    return remote_plugin_service.is_enabled(DATA_SYNC_PLUGIN_NAME)


def ensure_data_sync_plugin_enabled() -> None:
    if not is_data_sync_plugin_enabled():
        raise ForbiddenException("数据同步插件未启用，请先在系统设置 > 插件管理中启用数据同步插件")

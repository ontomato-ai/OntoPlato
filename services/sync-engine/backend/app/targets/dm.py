"""DM 目标连通性入口（向后兼容壳）。

历史实现只做「能不能连上」，且不认目标表单里的 schema；写入能力现在由注册的
TargetSink 提供（`app/targets/plugins/dm/`）。这里保留同名函数并**委托**给插件驱动，
避免留下"两套连接口径"——旧调用方拿到的行为与新插件完全一致。
"""

from __future__ import annotations

from typing import Any


def test_dm_connection(target: dict[str, Any]) -> dict[str, Any]:
    """委托给 DM 目标插件的连接测试（含会话 schema 切换）。"""

    from app.targets.plugins.dm.driver import test_dm_connection as plugin_test

    return plugin_test(target)


__all__ = ["test_dm_connection"]

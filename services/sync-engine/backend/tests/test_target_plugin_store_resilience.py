"""外部目标插件目录异常时的降级契约（用户 2026-10-21 线上问题）。

storage 路径不可写会让 `TargetPluginPackageService` 构造抛异常；以前整个 target-plugins
接口 500，前端拿不到任何插件 → 添加目标系统弹框里的 MySQL / PostgreSQL / 达梦 全部被
误标成「驱动未安装」。列表接口必须降级为内置目标并下发错误字段，而不是 500。
"""

import importlib

main = importlib.import_module("app.main")


def test_target_plugin_list_survives_unavailable_external_store(monkeypatch):
    class BrokenStore:
        def __init__(self, *_args, **_kwargs):
            raise PermissionError("storage/target_plugins")

    monkeypatch.setattr(main, "TargetPluginPackageService", BrokenStore)

    items, store_error = main.target_plugin_public_items_with_status()

    types = {str(item.get("target_type") or "") for item in items}
    assert {"mysql", "postgresql", "dm"} <= types
    assert "PermissionError" in store_error
    drivers = {
        str(item.get("target_type") or ""): (item.get("driver") or {}).get("installed")
        for item in items
    }
    # 驱动是否安装取决于运行环境（宿主机没有 dmPython、镜像里有），这里只锁：
    # 内置目标仍然带 driver 契约返回给前端，而不是整份列表消失。
    assert {"mysql", "postgresql", "dm"} <= set(drivers)
    assert all(isinstance(value, bool) for value in drivers.values())

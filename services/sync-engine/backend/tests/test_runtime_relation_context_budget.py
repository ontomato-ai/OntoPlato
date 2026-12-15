from __future__ import annotations

"""data-sync 侧「关系上下文预算不再可调」的回归锁（2026-10-22 终态）。

历史：relation_context_max_rows/_mib/_fanout 曾由「参数配置 → 动态调度」下发给
data-sync 作为每批请求预算；现场推荐值过大导致平台 OOM/连接断开。终态改为：
平台内部固定安全上限 + data-sync 固定小批请求（DATA_SYNC_RELATION_CONTEXT_REQUEST_ROWS）。
"""

from app import runtime_config


def test_defaults_no_longer_expose_relation_context_budgets():
    defaults = runtime_config._defaults()

    assert "relation_context_max_rows" not in defaults
    assert "relation_context_max_mib" not in defaults
    assert "relation_context_max_fanout" not in defaults


def test_apply_settings_ignores_legacy_relation_context_overrides():
    runtime_config.apply_settings(
        {
            "relation_context_max_rows": 2_000_000,
            "relation_context_max_mib": 4096,
            "relation_context_max_fanout": 800,
            "m3_write_max_concurrency": 6,
        },
        revision_id=11,
    )

    assert runtime_config.get_int_or_none("relation_context_max_rows") is None
    assert runtime_config.get_int_or_none("relation_context_max_mib") is None
    assert runtime_config.get_int_or_none("relation_context_max_fanout") is None
    assert runtime_config.get_int_or_none("m3_write_max_concurrency") == 6


"""data-sync 运行时配置注册表与动态闸门单元测试。"""

import asyncio

import pytest


def test_apply_settings_updates_registry_and_clamps_values():
    from app.runtime_config import apply_settings, get_int, revision

    apply_settings(
        {
            "data_sync_pipeline_max_concurrent_runs": 0,
            "release_worker_concurrency": 3,
            "unknown_key": 100,
        },
        revision_id=9,
    )
    # 0 被钳制为正整数，未知键被忽略。
    assert get_int("data_sync_pipeline_max_concurrent_runs") >= 1
    assert get_int("release_worker_concurrency") == 3
    assert revision() == 9


def test_get_int_or_none_falls_back_before_first_apply():
    from app.runtime_config import _registry, get_int_or_none

    _registry.clear()
    assert get_int_or_none("release_worker_concurrency") is None


def test_dynamic_async_gate_limits_and_scales_runtime_concurrency():
    import asyncio

    from app.runtime_config import DynamicAsyncGate

    async def exercise():
        gate = DynamicAsyncGate(1)
        active = 0
        peak = 0

        async def worker():
            nonlocal active, peak
            await gate.acquire()
            try:
                active += 1
                peak = max(peak, active)
                await asyncio.sleep(0.03)
            finally:
                active -= 1
                await gate.release()

        tasks = [asyncio.create_task(worker()) for _ in range(3)]
        await asyncio.gather(*tasks)
        assert peak == 1

        # 运行时上调上限后，等待中的任务可以并行进入。
        gate.set_limit(3)
        peak = 0
        tasks = [asyncio.create_task(worker()) for _ in range(3)]
        await asyncio.gather(*tasks)
        assert peak == 3

    asyncio.run(exercise())

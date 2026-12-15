import asyncio


def test_manual_export_heartbeat_contains_database_failure(monkeypatch):
    from app.manual_exports import service

    calls = 0
    renewal_attempted = asyncio.Event()

    def fail_renew(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        renewal_attempted.set()
        raise RuntimeError("database temporarily unavailable")

    monkeypatch.setattr(service, "_renew_manual_export_lease", fail_renew)

    async def exercise():
        task = asyncio.create_task(
            service.manual_export_lease_heartbeat(
                1,
                "worker-1",
                interval_seconds=0.001,
            )
        )
        await asyncio.wait_for(renewal_attempted.wait(), timeout=1)
        assert not task.done()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(exercise())
    assert calls > 0

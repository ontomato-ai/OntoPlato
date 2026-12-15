"""同目标正常互斥等待超过两分钟仍可继续，取消和真实异常不吞。"""
from contextlib import contextmanager
from unittest.mock import Mock
import asyncio
import pytest
from app import reference_rechecks as ref


@pytest.mark.asyncio
async def test_busy_target_waits_beyond_old_deadline_then_runs(monkeypatch):
    attempts=[];released=[];events=[];clock=[0]
    @contextmanager
    def lock(*args):
        attempts.append(1)
        if len(attempts)<4:raise ref.TargetWriteBusy('busy')
        try:yield
        finally:released.append(True)
    async def sleep(seconds):clock[0]+=61
    class Loop:
        def time(self):return clock[0]
    monkeypatch.setattr(ref,'target_write_scope',lock)
    monkeypatch.setattr(ref.asyncio,'get_running_loop',lambda:Loop())
    monkeypatch.setattr(ref.asyncio,'sleep',sleep)
    monkeypatch.setattr(ref,'target_waiting_snapshot',lambda *a:{'key':'waiting_target','wait_seconds':a[-1]})
    active=Mock()
    async with ref.wait_for_target(None,72,122,batch_id=279,stage_callback=events.append,check_active=active):
        assert clock[0]>120
    assert released==[True]
    assert events[0]['key']=='waiting_target'
    assert events[-1]['key']=='source_prepare'
    assert active.call_count==5


@pytest.mark.asyncio
async def test_non_contention_runtime_error_does_not_retry(monkeypatch):
    @contextmanager
    def lock(*args):
        raise RuntimeError('database unavailable')
        yield
    monkeypatch.setattr(ref,'target_write_scope',lock)
    with pytest.raises(RuntimeError,match='database unavailable'):
        async with ref.wait_for_target(None,72,122):pytest.fail('must not execute')


@pytest.mark.asyncio
async def test_cancelled_waiter_does_not_acquire_or_execute(monkeypatch):
    checks=[0]
    def active():
        checks[0]+=1
        if checks[0]>1:raise asyncio.CancelledError()
    @contextmanager
    def lock(*args):
        raise ref.TargetWriteBusy('busy')
        yield
    async def sleep(_):pass
    monkeypatch.setattr(ref,'target_write_scope',lock)
    monkeypatch.setattr(ref.asyncio,'sleep',sleep)
    with pytest.raises(asyncio.CancelledError):
        async with ref.wait_for_target(None,72,122,check_active=active):pytest.fail('cancelled waiter ran')


@pytest.mark.asyncio
async def test_lease_loss_after_lock_acquired_releases_lock(monkeypatch):
    checks=[0];released=[]
    def active():
        checks[0]+=1
        if checks[0]>1:raise RuntimeError('lease lost')
    @contextmanager
    def lock(*args):
        try:yield
        finally:released.append(True)
    monkeypatch.setattr(ref,'target_write_scope',lock)
    with pytest.raises(RuntimeError,match='lease lost'):
        async with ref.wait_for_target(None,72,122,check_active=active):pytest.fail('lease lost waiter ran')
    assert released==[True]

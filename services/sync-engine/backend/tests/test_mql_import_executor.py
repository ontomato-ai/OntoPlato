"""MQL 导入执行器单元测试。"""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.mql_import.executor import MQLImportExecutor
from app.mql_import.parser import MQLStatement


def _stmts():
    return [
        MQLStatement("object", "insert into /sales/customer(id) values('1')", 0),
        MQLStatement("namespace", "create class if not exists /sales()", 1),
        MQLStatement("class", "create class if not exists /sales/customer(f1 varchar)", 2),
        MQLStatement("relation", "create ('1')-[:e]->('2')", 3),
    ]


async def _run(monkeypatch, statements=None, fail_fast=False, execute_side_effect=None):
    from app.targets.m3 import client as client_module

    executed = []
    async def fake_execute(statement):
        executed.append(statement)
        if execute_side_effect:
            err = execute_side_effect(statement)
            if err:
                raise RuntimeError(err)
        return {"status": "ok"}

    fake_transport = SimpleNamespace(execute=fake_execute, close=AsyncMock())
    monkeypatch.setattr(client_module.M3Transport, "connect", AsyncMock(return_value=fake_transport))

    executor = MQLImportExecutor({"endpoint": "http://m3.test", "auth_config": {"company": "wecise", "username": "admin", "password": "admin"}}, fail_fast=fail_fast)
    result = await executor.run(statements or _stmts())
    return executed, result


@pytest.mark.asyncio
async def test_structure_executes_before_data(monkeypatch):
    executed, result = await _run(monkeypatch)
    # 顺序：namespace → class → object → relation（结构先于数据）
    assert "create class if not exists /sales()" == executed[0]
    assert "create class if not exists /sales/customer" in executed[1]
    assert result["succeeded"] == 4
    assert result["failed"] == 0


@pytest.mark.asyncio
async def test_failure_recorded_and_continues(monkeypatch):
    def side_effect(statement):
        if "insert into" in statement:
            return "field not exist"
        return None

    executed, result = await _run(monkeypatch, execute_side_effect=side_effect)
    assert result["failed"] == 1
    assert result["succeeded"] == 3
    assert len(result["errors"]) == 1
    assert "field not exist" in result["errors"][0]["error"]


@pytest.mark.asyncio
async def test_fail_fast_stops_on_error(monkeypatch):
    def side_effect(statement):
        if "insert into" in statement:
            return "boom"
        return None

    with pytest.raises(RuntimeError, match="boom"):
        await _run(monkeypatch, fail_fast=True, execute_side_effect=side_effect)


@pytest.mark.asyncio
async def test_timeout_recovered_on_idempotent_retry(monkeypatch):
    # 第一次执行 insert 超时，延迟重试后成功（幂等重试 = 确认 + 补写）。
    from app.targets.m3 import client as client_module

    insert_seen = False
    async def fake_execute(statement):
        nonlocal insert_seen
        if "insert into" in statement and not insert_seen:
            insert_seen = True
            raise httpx.TimeoutException("timeout")
        return {"status": "ok"}

    fake_transport = SimpleNamespace(execute=fake_execute, close=AsyncMock())
    monkeypatch.setattr(client_module.M3Transport, "connect", AsyncMock(return_value=fake_transport))

    executor = MQLImportExecutor(
        {"endpoint": "http://m3.test", "auth_config": {"company": "wecise", "username": "admin", "password": "admin"}},
        timeout_verify_delay_seconds=0,
        timeout_verify_retries=1,
    )
    result = await executor.run(_stmts())

    assert result["succeeded"] == 4
    assert result["failed"] == 0
    assert result["timeout_recovered"] == 1
    assert result["timeout_unconfirmed"] == 0


@pytest.mark.asyncio
async def test_timeout_unconfirmed_after_retries(monkeypatch):
    # 持续超时：标记未确认，错误信息提示后台可能在导入。
    from app.targets.m3 import client as client_module

    async def fake_execute(statement):
        if "insert into" in statement:
            raise httpx.TimeoutException("timeout")
        return {"status": "ok"}

    fake_transport = SimpleNamespace(execute=fake_execute, close=AsyncMock())
    monkeypatch.setattr(client_module.M3Transport, "connect", AsyncMock(return_value=fake_transport))

    executor = MQLImportExecutor(
        {"endpoint": "http://m3.test", "auth_config": {"company": "wecise", "username": "admin", "password": "admin"}},
        timeout_verify_delay_seconds=0,
        timeout_verify_retries=1,
    )
    result = await executor.run(_stmts())

    assert result["timeout_unconfirmed"] == 1
    assert result["failed"] == 1
    assert any("后台可能仍在导入" in e["error"] for e in result["errors"])

"""通用 M3 语句执行器：超时识别 + 幂等确认 + 延迟重试。

供 MQL 导入、数据同步发布管道等所有需要「向 M3 执行 MQL 语句」的场景复用。
M3 写入是「提交后异步生效」——请求超时 ≠ 执行失败（后台可能仍在导入），
因此超时语句不判失败，而是延迟后幂等重试确认（create/insert 等 MQL 语句幂等）。
"""
from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.targets.m3.client import M3Transport


class M3StatementExecutor:
    """通用 M3 语句执行器：对每条语句提供统一执行与超时处理。"""

    def __init__(
        self,
        transport: M3Transport,
        *,
        timeout_verify_delay_seconds: float = 15.0,
        timeout_verify_retries: int = 2,
        fail_fast: bool = False,
    ) -> None:
        self.transport = transport
        self.timeout_verify_delay_seconds = max(0.0, float(timeout_verify_delay_seconds))
        self.timeout_verify_retries = max(0, int(timeout_verify_retries))
        self.fail_fast = bool(fail_fast)
        self.succeeded = 0
        self.failed = 0
        self.timeout_recovered = 0
        self.timeout_unconfirmed = 0
        self.errors: list[dict[str, str]] = []
        self._timeouts: list[str] = []

    # ── 执行 ──

    async def execute(self, statement: str, *, record_timeout: bool = True) -> str:
        """执行单条语句，返回 ``"success"`` / ``"timeout"`` / ``"failed"``。

        超时语句默认收集到列表，由 ``verify_timeouts()`` 统一延迟幂等确认。
        若调用方自己处理超时，传 ``record_timeout=False``。
        """
        try:
            await self.transport.execute(statement)
            self.succeeded += 1
            return "success"
        except httpx.TimeoutException:
            if record_timeout:
                self._timeouts.append(statement)
            return "timeout"
        except Exception as exc:  # noqa: BLE001
            self.failed += 1
            self.errors.append({
                "statement": statement[:500],
                "error": str(exc)[:500],
            })
            if self.fail_fast:
                raise
            return "failed"

    async def execute_batch(
        self,
        statements: list[str],
        *,
        concurrency: int = 1,
        record_timeout: bool = True,
    ) -> None:
        """批量执行语句（支持并发），超时/失败统计聚合到内部计数器。"""
        semaphore = asyncio.Semaphore(max(1, concurrency))
        tasks = [self._run_with_semaphore(s, semaphore, record_timeout) for s in statements]
        await asyncio.gather(*tasks)

    async def _run_with_semaphore(
        self, statement: str, semaphore: asyncio.Semaphore, record_timeout: bool,
    ) -> None:
        async with semaphore:
            await self.execute(statement, record_timeout=record_timeout)

    # ── 超时确认 ──

    async def verify_timeouts(self) -> dict[str, int]:
        """对收集的超时语句做延迟幂等重试确认，返回 ``{timeout_recovered, timeout_unconfirmed}``。

        M3 写入是提交后异步生效：create/insert 等语句幂等，
        重试既确认写入又补写。
        """
        pending = list(self._timeouts)
        self._timeouts = []
        recovered = 0
        unconfirmed = 0

        for attempt in range(self.timeout_verify_retries):
            if not pending:
                break
            await asyncio.sleep(self.timeout_verify_delay_seconds)
            remaining: list[str] = []
            for statement in pending:
                try:
                    await self.transport.execute(statement)
                    self.succeeded += 1
                    recovered += 1
                except httpx.TimeoutException:
                    remaining.append(statement)
                except Exception as exc:  # noqa: BLE001
                    self.failed += 1
                    self.errors.append({
                        "statement": statement[:500],
                        "error": str(exc)[:500],
                    })
            pending = remaining

        # 仍超时：标记未确认
        for statement in pending:
            self.failed += 1
            unconfirmed += 1
            self.errors.append({
                "statement": statement[:500],
                "error": "多次请求超时，M3 后台可能仍在导入，请稍后回读 M3 核对数据是否已写入",
            })

        self.timeout_recovered = recovered
        self.timeout_unconfirmed = unconfirmed
        return {"timeout_recovered": recovered, "timeout_unconfirmed": unconfirmed}

    # ── 结果 ──

    def result_summary(self) -> dict[str, Any]:
        return {
            "succeeded": self.succeeded,
            "failed": self.failed,
            "timeout_recovered": self.timeout_recovered,
            "timeout_unconfirmed": self.timeout_unconfirmed,
            "errors": self.errors,
        }


__all__ = ["M3StatementExecutor"]
"""MQL 导入执行器：按阶段顺序多线程执行，复用底层 M3StatementExecutor。

结构阶段（namespace/class/alter/edge）串行保证依赖顺序；
数据阶段（object/relation）并发执行；other（drop/delete/match 等）串行按原顺序。
超时处理与幂等确认统一由底层 ``M3StatementExecutor`` 提供。
"""
from __future__ import annotations

import asyncio
from typing import Any, Callable

from app.config import settings
from app.mql_import.parser import MQLStatement
from app.targets.m3.client import M3Transport
from app.targets.m3.statement_executor import M3StatementExecutor

_STRUCTURE_STAGES = frozenset({"namespace", "class", "alter", "edge"})
_DATA_STAGES = frozenset({"object", "relation"})


class MQLImportExecutor:
    """执行排序后的 MQL 语句到目标 M3，复用底层语句执行器。"""

    def __init__(
        self,
        target: dict[str, Any],
        *,
        concurrency: int | None = None,
        fail_fast: bool = False,
        cancellation_check: Callable[[], None] | None = None,
        timeout_verify_delay_seconds: float = 15.0,
        timeout_verify_retries: int = 2,
    ) -> None:
        self.target = dict(target)
        self.concurrency = max(1, int(concurrency or settings.M3_WRITE_CONCURRENCY))
        self.fail_fast = bool(fail_fast)
        self.cancellation_check = cancellation_check
        self.timeout_verify_delay_seconds = float(timeout_verify_delay_seconds)
        self.timeout_verify_retries = int(timeout_verify_retries)
        self.transport: M3Transport | None = None
        self.statement_executor: M3StatementExecutor | None = None

    async def run(
        self,
        statements: list[MQLStatement],
        progress_callback: Callable[[int, int], None] | None = None,
    ) -> dict[str, Any]:
        self.transport = await M3Transport.connect(
            self.target,
            timeout=float(settings.M3_STREAMING_REQUEST_TIMEOUT_SECONDS),
        )
        self.statement_executor = M3StatementExecutor(
            self.transport,
            timeout_verify_delay_seconds=self.timeout_verify_delay_seconds,
            timeout_verify_retries=self.timeout_verify_retries,
            fail_fast=self.fail_fast,
        )
        total = len(statements)
        done = 0
        try:
            structure = [item for item in statements if item.stage in _STRUCTURE_STAGES]
            data = [item for item in statements if item.stage in _DATA_STAGES]
            others = [item for item in statements if item.stage not in _STRUCTURE_STAGES and item.stage not in _DATA_STAGES]

            for item in structure:
                await self._execute_one(item)
                done += 1
                if progress_callback:
                    progress_callback(done, total)

            semaphore = asyncio.Semaphore(self.concurrency)

            async def run_data(item: MQLStatement) -> None:
                async with semaphore:
                    await self._execute_one(item)

            async def _report_done(_: MQLStatement) -> None:
                nonlocal done
                done += 1
                if progress_callback:
                    progress_callback(done, total)

            for item in data:
                await run_data(item)
                await _report_done(item)

            for item in others:
                await self._execute_one(item)
                done += 1
                if progress_callback:
                    progress_callback(done, total)

            # 统一处理超时语句（底层执行器负责延迟幂等确认）。
            await self.statement_executor.verify_timeouts()
        finally:
            await self.transport.close()
            self.transport = None

        return {
            **self.statement_executor.result_summary(),
            "total": total,
        }

    async def _execute_one(self, item: MQLStatement) -> None:
        if self.cancellation_check is not None:
            self.cancellation_check()
        executor = self.statement_executor
        if executor is None:
            raise RuntimeError("MQL 导入执行器尚未打开")
        await executor.execute(item.text, record_timeout=True)


__all__ = ["MQLImportExecutor"]
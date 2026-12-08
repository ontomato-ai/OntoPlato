"""GuardrailExecutor —— Phase 4.2 三层护栏编排器。

在每个工具调用生命周期中调度 pre/execution/post 三层护栏。
集成到 HarnessAgent 的工具调用循环中。
"""

from __future__ import annotations

import logging
import time
from typing import Any, Callable, Dict, List, Optional

from .doom_loop import DoomLoopDetector
from .models import GuardrailResult, ToolCallRecord
from .mutation import MutationVerifier
from .output_validator import OutputValidator
from .safety import ToolSafety, get_tool_safety, is_mutating
from .sensitive_data_mask import SensitiveDataMask

logger = logging.getLogger(__name__)

ToolCaller = Callable[..., Any]

_LONG_RUNNING_LLM_TOOLS = {
    "assign_entities_to_domains",
    "apply_datasource_operations",
    "apply_mapping_operations",
}


def _effective_tool_timeout_ms(tool_key: str, tool_input: Dict[str, Any], default_timeout_ms: int) -> int:
    if tool_key not in _LONG_RUNNING_LLM_TOOLS:
        return default_timeout_ms
    raw_timeout = tool_input.get("llm_timeout_seconds")
    if raw_timeout is None and isinstance(tool_input.get("execution_context"), dict):
        raw_timeout = tool_input["execution_context"].get("llm_timeout_seconds")
    try:
        timeout_ms = int(float(raw_timeout) * 1000)
    except (TypeError, ValueError):
        timeout_ms = 900_000
    return max(default_timeout_ms, timeout_ms)


class GuardrailExecutor:
    """三层护栏编排器。

    用法:
        executor = GuardrailExecutor()
        result = await executor.execute(...)
        if result.blocked:
            yield error_event(result)
    """

    def __init__(
        self,
        doom_detector: Optional[DoomLoopDetector] = None,
        mutation_verifier: Optional[MutationVerifier] = None,
        output_validator: Optional[OutputValidator] = None,
        sensitive_mask: Optional[SensitiveDataMask] = None,
        max_result_chars: int = 500_000,
        tool_timeout_ms: int = 120_000,
    ):
        self.doom_detector = doom_detector or DoomLoopDetector()
        self.mutation_verifier = mutation_verifier or MutationVerifier()
        self.output_validator = output_validator or OutputValidator()
        self.sensitive_mask = sensitive_mask or SensitiveDataMask()
        self.max_result_chars = max_result_chars
        self.tool_timeout_ms = tool_timeout_ms
        self._call_history: List[ToolCallRecord] = []

    # ── 主入口 ──────────────────────────────────────────

    async def execute(
        self,
        tool_key: str,
        tool_input: Dict[str, Any],
        tool_caller: ToolCaller,
        extra_verify_context: Optional[Dict[str, Any]] = None,
    ) -> GuardrailResult:
        """执行三层护栏检查并调用工具。

        返回 GuardrailResult：
        - blocked=True  → 工具被拦截，不可调用
        - passed=False  → 工具已调用，但后置验证失败（不阻断流程，仅警告）
        - passed=True   → 一切正常
        """
        safety = get_tool_safety(tool_key)

        # ── Layer 1: Pre-execution ──
        pre_result = self._check_pre(tool_key)
        if pre_result.blocked:
            self._record_call(tool_key, tool_input, success=False,
                             error=pre_result.reason)
            return pre_result

        # ── Layer 2: Execution ──
        start = time.monotonic()
        try:
            tool_result = await tool_caller(tool_key, tool_input)
        except Exception as exc:
            duration_ms = (time.monotonic() - start) * 1000
            self._record_call(tool_key, tool_input, success=False,
                             error=str(exc), duration_ms=duration_ms)
            return GuardrailResult(
                passed=False,
                blocked=True,
                layer="execution",
                detector="ToolExecution",
                reason=f"工具 '{tool_key}' 执行失败: {exc}",
                suggestion="请检查工具输入和系统状态后重试",
                metadata={"tool_key": tool_key, "error": str(exc)},
            )
        duration_ms = (time.monotonic() - start) * 1000

        # 超时检测
        effective_timeout_ms = _effective_tool_timeout_ms(tool_key, tool_input, self.tool_timeout_ms)
        if duration_ms > effective_timeout_ms:
            self._record_call(tool_key, tool_input, success=False,
                             error="timeout", duration_ms=duration_ms)
            return GuardrailResult(
                passed=False,
                blocked=True,
                layer="execution",
                detector="TimeoutGuard",
                reason=f"工具 '{tool_key}' 执行超时 ({duration_ms:.0f}ms > {effective_timeout_ms}ms)",
                suggestion="请缩小数据范围后重试",
                metadata={"tool_key": tool_key, "duration_ms": duration_ms},
            )

        # 结果过大截断
        result_str = str(tool_result)
        if len(result_str) > self.max_result_chars:
            tool_result = {"truncated": True, "preview": result_str[:1000],
                          "original_size": len(result_str),
                          "message": f"结果过大 ({len(result_str)} chars)，仅保留前 1000 字符"}
            logger.warning("ResultSizeGuard: tool=%s, size=%d", tool_key, len(result_str))

        # 记录调用
        success = isinstance(tool_result, dict) and tool_result.get("success", True)
        self._record_call(tool_key, tool_input, success=success, duration_ms=duration_ms,
                         result_summary=str(tool_result)[:200])

        # ── Layer 3: Post-execution ──

        # 3a: 输出 Schema 校验（关键工具）
        if isinstance(tool_result, dict):
            schema_result = self.output_validator.validate(tool_key, tool_result)
            if not schema_result.passed:
                logger.warning(
                    "OutputValidator: tool=%s schema violation: %s",
                    tool_key, schema_result.reason,
                )

        # 3b: 敏感信息脱敏
        if isinstance(tool_result, dict):
            tool_result, _mask_result = self.sensitive_mask.mask(tool_key, tool_result)

        # 3c: mutating tool 写入后验证
        if is_mutating(tool_key):
            post_result = await self.mutation_verifier.verify(
                tool_key=tool_key,
                tool_result=tool_result if isinstance(tool_result, dict) else {},
                tool_caller=tool_caller,
                extra_context=extra_verify_context,
            )
            if not post_result.passed:
                return post_result

        return GuardrailResult(
            passed=True,
            layer="post",
            detector="GuardrailExecutor",
            metadata={"tool_key": tool_key, "safety": safety.value, "duration_ms": duration_ms},
        )

    # ── Pre-execution 检查 ──────────────────────────────

    def _check_pre(self, tool_key: str) -> GuardrailResult:
        """Layer 1: 工具调用前检查。"""
        # DoomLoop 检测
        doom_result = self.doom_detector.check(self._call_history)
        if doom_result.blocked:
            return doom_result

        return GuardrailResult(passed=True, layer="pre", detector="GuardrailExecutor")

    # ── 调用历史管理 ────────────────────────────────────

    def _record_call(
        self,
        tool_key: str,
        tool_input: Dict[str, Any],
        success: bool,
        error: str = "",
        duration_ms: float = 0.0,
        result_summary: str = "",
    ) -> None:
        from datetime import datetime, timezone

        record = ToolCallRecord(
            tool_key=tool_key,
            input_params=tool_input,
            success=success,
            result_summary=result_summary,
            error_message=error,
            duration_ms=duration_ms,
            timestamp=datetime.now(timezone.utc).isoformat(),
        )
        self._call_history.append(record)

        # 滑动窗口：保留最近 100 条
        if len(self._call_history) > 100:
            self._call_history = self._call_history[-100:]

    @property
    def call_history(self) -> List[ToolCallRecord]:
        return list(self._call_history)

    def reset(self) -> None:
        self._call_history.clear()

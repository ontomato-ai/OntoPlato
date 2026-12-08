"""DoomLoop 检测器 —— Phase 4.2 Layer 1 (Pre-execution)

检测 LLM Agent 的工具调用死循环，在触发阈值时自动中断。
对齐 hermes-agent ToolCallGuardrailConfig 的循环检测逻辑。
"""

from __future__ import annotations

from typing import List

from .models import GuardrailResult, ToolCallRecord


class DoomLoopDetector:
    """检测工具调用死循环。

    三层检测策略：
    1. 完全相同调用连续失败 → 3 次阈值
    2. 同工具不同参数连续失败 → 5 次阈值
    3. 连续调用无任何成功进展 → 8 次阈值
    """

    def __init__(
        self,
        exact_failure_threshold: int = 3,
        same_tool_failure_threshold: int = 5,
        no_progress_threshold: int = 8,
    ):
        self.exact_failure_threshold = exact_failure_threshold
        self.same_tool_failure_threshold = same_tool_failure_threshold
        self.no_progress_threshold = no_progress_threshold

    def check(self, history: List[ToolCallRecord]) -> GuardrailResult:
        """检查工具调用历史是否触发死循环。"""
        if len(history) < self.exact_failure_threshold:
            return GuardrailResult(passed=True, layer="pre", detector="DoomLoop")

        recent = list(history)

        # 检查 1：完全相同调用连续失败
        exact_result = self._check_exact_failures(recent)
        if exact_result.blocked:
            return exact_result

        # 检查 2：同工具不同参数连续失败
        same_tool_result = self._check_same_tool_failures(recent)
        if same_tool_result.blocked:
            return same_tool_result

        # 检查 3：连续调用无进展
        no_progress_result = self._check_no_progress(recent)
        if no_progress_result.blocked:
            return no_progress_result

        return GuardrailResult(passed=True, layer="pre", detector="DoomLoop")

    def _check_exact_failures(self, history: List[ToolCallRecord]) -> GuardrailResult:
        """检查完全相同调用连续失败。"""
        fail_count = 0
        last_fingerprint = None
        for record in reversed(history):
            fp = record.fingerprint
            if record.success:
                break
            if fp == last_fingerprint or last_fingerprint is None:
                fail_count += 1
                last_fingerprint = fp
            else:
                break

        if fail_count >= self.exact_failure_threshold:
            return GuardrailResult(
                passed=False,
                blocked=True,
                layer="pre",
                detector="DoomLoop",
                reason=(
                    f"检测到死循环：相同工具 '{history[-1].tool_key}' "
                    f"相同参数已连续失败 {fail_count} 次（阈值 {self.exact_failure_threshold}）"
                ),
                suggestion="请检查工具输入参数是否正确，或尝试不同的建模方法",
                metadata={"fail_count": fail_count, "tool_key": history[-1].tool_key},
            )
        return GuardrailResult(passed=True, layer="pre", detector="DoomLoop")

    def _check_same_tool_failures(self, history: List[ToolCallRecord]) -> GuardrailResult:
        """检查同工具（不同参数）连续失败。"""
        fail_count = 0
        last_tool = None
        for record in reversed(history):
            if record.success:
                break
            if record.tool_key == last_tool or last_tool is None:
                fail_count += 1
                last_tool = record.tool_key
            else:
                break

        if fail_count >= self.same_tool_failure_threshold:
            return GuardrailResult(
                passed=False,
                blocked=True,
                layer="pre",
                detector="DoomLoop",
                reason=(
                    f"工具 '{last_tool}' 已连续失败 {fail_count} 次（阈值 {self.same_tool_failure_threshold}），"
                    "参数已调整但仍失败"
                ),
                suggestion="该工具可能不适用于当前场景，请尝试其他方法",
                metadata={"fail_count": fail_count, "tool_key": last_tool},
            )
        return GuardrailResult(passed=True, layer="pre", detector="DoomLoop")

    def _check_no_progress(self, history: List[ToolCallRecord]) -> GuardrailResult:
        """检查连续调用无任何成功进展。"""
        fail_count = 0
        for record in reversed(history):
            if record.success:
                break
            fail_count += 1

        if fail_count >= self.no_progress_threshold:
            return GuardrailResult(
                passed=False,
                blocked=True,
                layer="pre",
                detector="DoomLoop",
                reason=(
                    f"连续 {fail_count} 次工具调用均未取得进展（阈值 {self.no_progress_threshold}）"
                ),
                suggestion="建议重新规划任务步骤，或切换到手动引导模式",
                metadata={"fail_count": fail_count},
            )
        return GuardrailResult(passed=True, layer="pre", detector="DoomLoop")

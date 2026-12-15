"""Guardrail 三层护栏体系 —— Phase 4.2

对齐 hermes-agent ToolCallGuardrailConfig，提供可组合的三层护栏：
  Layer 1: Pre-execution  — DoomLoopDetector / MutationGuard / PermissionCheck / RateLimit
  Layer 2: Execution       — TimeoutGuard / ResultSizeGuard
  Layer 3: Post-execution  — MutationVerifier / OutputValidator / SensitiveDataMask

每个 Tool 注册时声明 safety 分类和关联 guardrails，由 GuardrailExecutor 统一调度。
"""

from typing import Optional

from .models import GuardrailResult, ToolCallRecord
from .safety import ToolSafety
from .doom_loop import DoomLoopDetector
from .mutation import MutationVerifier
from .output_validator import OutputValidator
from .sensitive_data_mask import SensitiveDataMask
from .executor import GuardrailExecutor

__all__ = [
    "GuardrailResult",
    "ToolCallRecord",
    "ToolSafety",
    "DoomLoopDetector",
    "MutationVerifier",
    "OutputValidator",
    "SensitiveDataMask",
    "GuardrailExecutor",
    "get_guardrail_executor",
    "reset_guardrail_executor",
]

_guardrail_instance: Optional[GuardrailExecutor] = None


def get_guardrail_executor() -> GuardrailExecutor:
    """获取全局 GuardrailExecutor 单例。"""
    global _guardrail_instance
    if _guardrail_instance is None:
        _guardrail_instance = GuardrailExecutor()
    return _guardrail_instance


def reset_guardrail_executor() -> None:
    """重置全局 GuardrailExecutor 单例（测试用）。"""
    global _guardrail_instance
    if _guardrail_instance is not None:
        _guardrail_instance.reset()
        _guardrail_instance = None

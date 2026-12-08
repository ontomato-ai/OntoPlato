"""Guardrail 共享数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class ToolCallRecord:
    """单次工具调用记录。"""

    tool_key: str
    input_params: Dict[str, Any] = field(default_factory=dict)
    success: bool = True
    result_summary: str = ""
    error_message: str = ""
    duration_ms: float = 0.0
    timestamp: str = ""

    @property
    def fingerprint(self) -> str:
        """用于精确匹配的工具+参数指纹。"""
        params_str = str(sorted(self.input_params.items()))
        return f"{self.tool_key}:{params_str}"


@dataclass
class GuardrailResult:
    """护栏检查结果。"""

    passed: bool = True
    blocked: bool = False
    reason: str = ""
    suggestion: str = ""
    layer: str = ""  # pre / execution / post
    detector: str = ""  # DoomLoop / MutationGuard / etc.
    metadata: Dict[str, Any] = field(default_factory=dict)

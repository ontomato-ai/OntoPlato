"""MutationVerifier — Phase 4.2 Layer 3 (Post-execution).

mutating tool 执行后自动验证结果完整性。
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional

from .models import GuardrailResult, ToolCallRecord

logger = logging.getLogger(__name__)

ToolCaller = Callable[..., Any]  # 简化类型：实际为 async callable


# ── 内置 mutating → verify 映射 ──────────────────────────────

_MUTATION_VERIFY_MAP: Dict[str, str] = {
    "apply_datasource_operations": "fetch_datasources",
    "save_knowledge_candidates": "read_knowledge",
    "finalize_knowledge_extraction": "read_knowledge",
    "apply_quality_report_operations": "fetch_datasources",
    "apply_mapping_operations": "inspect_mapping_context",
}


class MutationVerifier:
    """mutating tool 执行后自动调用对应的 verify tool 验证结果。

    用法:
        verifier = MutationVerifier()
        result = await verifier.verify(...)
    """

    def __init__(self, verify_map: Optional[Dict[str, str]] = None):
        self._verify_map = dict(_MUTATION_VERIFY_MAP)
        if verify_map:
            self._verify_map.update(verify_map)

    def get_verify_tool(self, tool_key: str) -> Optional[str]:
        """获取某个 mutating tool 对应的验证工具 key。"""
        return self._verify_map.get(tool_key)

    async def verify(
        self,
        tool_key: str,
        tool_result: Dict[str, Any],
        tool_caller: ToolCaller,
        extra_context: Optional[Dict[str, Any]] = None,
    ) -> GuardrailResult:
        """执行写入后验证。"""
        verify_tool = self._verify_map.get(tool_key)
        if verify_tool is None:
            return GuardrailResult(passed=True, layer="post", detector="MutationVerifier")

        if not tool_result.get("success", True):
            return GuardrailResult(
                passed=False,
                blocked=False,
                layer="post",
                detector="MutationVerifier",
                reason=f"mutating tool '{tool_key}' 执行失败，跳过验证",
                metadata={"tool_key": tool_key},
            )

        try:
            verify_params: Dict[str, Any] = dict(extra_context or {})
            verify_result = await tool_caller(verify_tool, verify_params)
            if isinstance(verify_result, dict) and verify_result.get("success", True):
                return GuardrailResult(
                    passed=True,
                    layer="post",
                    detector="MutationVerifier",
                    metadata={"verify_tool": verify_tool},
                )
            else:
                return GuardrailResult(
                    passed=False,
                    blocked=False,
                    layer="post",
                    detector="MutationVerifier",
                    reason=f"写入 '{tool_key}' 后验证失败：'{verify_tool}' 返回异常",
                    suggestion="请检查写入内容是否完整，并重试写入操作",
                    metadata={"tool_key": tool_key, "verify_tool": verify_tool},
                )
        except Exception as exc:
            logger.warning(
                "MutationVerifier: %s → %s 验证异常: %s", tool_key, verify_tool, exc
            )
            return GuardrailResult(
                passed=False,
                blocked=False,
                layer="post",
                detector="MutationVerifier",
                reason=f"写入后验证异常: {exc}",
                suggestion="验证工具不可用，写入可能已成功但无法确认",
                metadata={"tool_key": tool_key, "verify_tool": verify_tool, "error": str(exc)},
            )

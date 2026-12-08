"""SensitiveDataMask — Phase 4.2 Layer 3 (Post-execution)

敏感信息脱敏：对工具输出中的敏感字段（password、token、secret 等）自动脱敏。
"""

from __future__ import annotations

import copy
import logging
import re
from typing import Any, Dict, List, Optional, Set

from .models import GuardrailResult

logger = logging.getLogger(__name__)

# 敏感字段名模式（大小写不敏感）
_SENSITIVE_FIELD_PATTERNS: List[str] = [
    "password", "passwd", "pwd",
    "secret", "api_key", "apikey", "api_secret",
    "token", "access_token", "refresh_token", "bearer_token",
    "private_key", "privatekey",
    "credential", "credentials",
    "authorization", "auth",
    "dsn", "connection_string", "conn_str",
]

# 值级别的敏感模式（正则）
_SENSITIVE_VALUE_PATTERNS: List[re.Pattern] = [
    re.compile(r"sk-[a-zA-Z0-9\-_]{20,}", re.IGNORECASE),  # OpenAI API key
    re.compile(r"Bearer\s+[a-zA-Z0-9\-_\.]+", re.IGNORECASE),  # Bearer token
    re.compile(r"jdbc:[a-zA-Z]+://[^/]+/[^\s]+", re.IGNORECASE),  # JDBC URL
    re.compile(r"mongodb(\+srv)?://[^/]+", re.IGNORECASE),  # MongoDB URI
    re.compile(r"postgres(ql)?://[^/]+", re.IGNORECASE),  # Postgres URI
]

_MASK_PLACEHOLDER = "***MASKED***"
_MAX_DEPTH = 10


class SensitiveDataMask:
    """工具输出敏感信息脱敏。

    递归扫描 dict/list 中的敏感字段和值模式，自动替换为占位符。
    防止敏感信息（密码、密钥、连接串）通过 Agent 输出泄露到前端或日志。
    """

    def __init__(
        self,
        field_patterns: Optional[List[str]] = None,
        value_patterns: Optional[List[re.Pattern]] = None,
    ):
        self._field_patterns = field_patterns or list(_SENSITIVE_FIELD_PATTERNS)
        self._value_patterns = value_patterns or list(_SENSITIVE_VALUE_PATTERNS)

    def mask(
        self,
        tool_key: str,
        tool_result: Dict[str, Any],
    ) -> tuple[Dict[str, Any], GuardrailResult]:
        """对工具输出中的敏感信息进行脱敏。

        返回 (masked_result, GuardrailResult)。
        """
        masked_count = 0
        result_copy = copy.deepcopy(tool_result)
        masked_count = self._mask_recursive(result_copy, depth=0)

        if masked_count > 0:
            logger.info(
                "SensitiveDataMask: masked %d sensitive fields in tool=%s output",
                masked_count, tool_key,
            )
            return result_copy, GuardrailResult(
                passed=True,
                layer="post",
                detector="SensitiveDataMask",
                metadata={
                    "tool_key": tool_key,
                    "masked_count": masked_count,
                },
            )

        return result_copy, GuardrailResult(
            passed=True, layer="post", detector="SensitiveDataMask",
        )

    def _mask_recursive(self, data: Any, depth: int) -> int:
        """递归扫描并脱敏。返回脱敏数量。"""
        if depth > _MAX_DEPTH:
            return 0

        masked = 0

        if isinstance(data, dict):
            for key in list(data.keys()):
                value = data[key]
                # 检查字段名
                if self._is_sensitive_field(key):
                    if isinstance(value, str) and value:
                        data[key] = _MASK_PLACEHOLDER
                        masked += 1
                    elif isinstance(value, (dict, list)):
                        masked += self._mask_recursive(value, depth + 1)
                # 递归检查值
                elif isinstance(value, (dict, list)):
                    masked += self._mask_recursive(value, depth + 1)
                # 检查字符串值模式
                elif isinstance(value, str):
                    if self._is_sensitive_value(value):
                        data[key] = _MASK_PLACEHOLDER
                        masked += 1

        elif isinstance(data, list):
            for i, item in enumerate(data):
                if isinstance(item, (dict, list)):
                    masked += self._mask_recursive(item, depth + 1)
                elif isinstance(item, str):
                    if self._is_sensitive_value(item):
                        data[i] = _MASK_PLACEHOLDER
                        masked += 1

        return masked

    def _is_sensitive_field(self, field_name: str) -> bool:
        """检查字段名是否敏感。"""
        lower = field_name.lower().replace("-", "_").replace(" ", "_")
        for pattern in self._field_patterns:
            if pattern == lower or pattern in lower:
                return True
        return False

    def _is_sensitive_value(self, value: str) -> bool:
        """检查字符串值是否匹配敏感模式。"""
        for pattern in self._value_patterns:
            if pattern.search(value):
                return True
        return False

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional, Tuple

from app.schemas.ai_runtime_events import (
    NormalizedRuntimeEvent,
    RuntimeLLMConfig,
)


class BaseProviderProfile(ABC):
    """Provider Profile 抽象基类。

    负责：
      - 按厂商/模型改写请求 payload（top-level + extra_body）
      - 按厂商/模型改写工具定义
      - 决定 api_mode
    """

    @property
    @abstractmethod
    def provider_key(self) -> str:
        ...

    @abstractmethod
    def resolve_api_mode(self, llm_config: RuntimeLLMConfig) -> str:
        ...

    @abstractmethod
    def build_request_extras(
        self,
        llm_config: RuntimeLLMConfig,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """返回 (top_level_kwargs, extra_body)。"""
        ...

    @abstractmethod
    def sanitize_tools(
        self,
        tools: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """按厂商限制改写 Tool 定义。"""
        ...

    def normalize_stream_events(
        self,
        raw_events: List[NormalizedRuntimeEvent],
        llm_config: RuntimeLLMConfig,
    ) -> List[NormalizedRuntimeEvent]:
        """对 Transport 已归一的事件再做 provider-specific 后处理。"""
        return raw_events

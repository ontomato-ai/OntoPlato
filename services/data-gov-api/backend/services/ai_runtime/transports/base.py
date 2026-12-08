from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, AsyncIterator, Dict, List

from app.schemas.ai_runtime_events import (
    NormalizedRuntimeEvent,
    RuntimeLLMConfig,
)


class BaseTransport(ABC):
    """LLM Transport 抽象基类。

    每种 api_mode 对应一个 Transport 子类。
    Transport 负责：
      - 根据 RuntimeLLMConfig 构建 provider-specific 请求参数
      - 将流式 chunk 归一化为 NormalizedRuntimeEvent 列表
      - 将最终响应归一化
    """

    @abstractmethod
    def api_mode(self) -> str:
        """返回该 transport 对应的 api_mode。"""
        ...

    @abstractmethod
    async def build_request_kwargs(
        self,
        llm_config: RuntimeLLMConfig,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]] | None = None,
        *,
        provider_profile: Any = None,
    ) -> Dict[str, Any]:
        """构建 provider SDK / HTTP API 调用的 kwargs。

        ``provider_profile`` 如果非空，应委托给 Profile 做 final 改写。
        """
        ...

    @abstractmethod
    async def normalize_stream_events(
        self,
        llm_config: RuntimeLLMConfig,
        stream: Any,
        *,
        conversation_id: str,
        provider_profile: Any = None,
    ) -> AsyncIterator[NormalizedRuntimeEvent]:
        """将流式 chunk 迭代器包装为 NormalizedRuntimeEvent 流。"""
        ...

    @abstractmethod
    async def normalize_response(
        self,
        llm_config: RuntimeLLMConfig,
        response: Any,
        *,
        conversation_id: str,
    ) -> List[NormalizedRuntimeEvent]:
        """将非流式响应归一化。"""
        ...

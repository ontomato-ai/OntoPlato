"""LLM 客户端基类"""
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional, AsyncIterator
from dataclasses import dataclass, field
from app.log_config import get_logger

logger = get_logger(__name__)


@dataclass
class LLMConfig:
    """LLM 配置"""
    provider: str
    model_name: str
    api_endpoint: Optional[str] = None
    api_key: Optional[str] = None
    temperature: float = 0.7
    max_tokens: int = 2000
    timeout: int = 60
    extra_params: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Message:
    """对话消息"""
    role: str  # system, user, assistant
    content: str
    name: Optional[str] = None


@dataclass
class LLMResponse:
    """LLM 响应"""
    content: str
    model: str
    usage: Dict[str, int]
    raw_response: Optional[Dict[str, Any]] = None


class BaseLLMClient(ABC):
    """LLM 客户端基类"""

    def __init__(self, config: LLMConfig):
        self.config = config
        self._client = None

    @abstractmethod
    async def initialize(self):
        """初始化客户端"""
        pass

    @abstractmethod
    async def chat(
        self,
        messages: List[Message],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        **kwargs
    ) -> LLMResponse:
        """发送对话请求"""
        pass

    @abstractmethod
    async def stream_chat(
        self,
        messages: List[Message],
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        **kwargs
    ) -> AsyncIterator[str]:
        """流式对话请求"""
        pass

    @abstractmethod
    async def embed(
        self,
        texts: List[str],
        model: Optional[str] = None,
        **kwargs
    ) -> List[List[float]]:
        """生成文本嵌入向量"""
        pass

    @abstractmethod
    async def close(self):
        """关闭客户端"""
        pass

    async def chat_completion(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        **kwargs
    ) -> LLMResponse:
        """简化的对话接口"""
        messages = []
        if system_prompt:
            messages.append(Message(role="system", content=system_prompt))
        messages.append(Message(role="user", content=prompt))
        return await self.chat(messages, temperature, max_tokens, **kwargs)

    @staticmethod
    def create_client(config: LLMConfig) -> "BaseLLMClient":
        """Create the configured OpenAI-compatible client.

        Provider names are kept only as persisted configuration metadata. Runtime
        dispatch must be driven by the user-configured endpoint/model/API key,
        not by hard-coded vendor branches.
        """
        from utils.llm.private_deploy import GenericOpenAICompatClient

        return GenericOpenAICompatClient(config)

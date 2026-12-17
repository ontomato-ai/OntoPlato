"""渠道适配器基类"""
from abc import ABC, abstractmethod
from typing import Dict, Any

class ChannelHandler(ABC):
    """渠道处理器基类"""

    @abstractmethod
    async def send(
        self,
        user_id: int,
        title: str,
        content: str,
        context_data: Dict[str, Any] = None,
        **kwargs
    ) -> bool:
        """发送通知"""
        pass

    async def format_message(self, title: str, content: str, **kwargs) -> Any:
        """格式化消息"""
        return {"title": title, "content": content}

    async def validate_config(self, config: Dict[str, Any]) -> bool:
        """验证配置"""
        return True

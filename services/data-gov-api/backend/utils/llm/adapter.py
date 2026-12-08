"""LLM 适配器 - 让 LLMManager 兼容 SoftNodeAgent 接口。"""

from typing import Any, Dict, List
from utils.llm.manager import LLMManager, LLMRequest
from utils.llm.base import Message as BaseMessage


class LLMManagerAdapter:
    """适配器：将 LLMManager 适配为 SoftNodeAgent 期望的接口。"""
    
    def __init__(self, llm_manager: LLMManager):
        self.llm_manager = llm_manager
    
    async def chat(self, messages: List[Any], temperature: float = 0.2, max_tokens: int = 4000, **kwargs):
        """兼容 SoftNodeAgent 的 chat 接口。"""
        
        # 转换消息格式并构造 prompt
        system_prompt = ""
        user_prompt = ""
        
        for msg in messages:
            if hasattr(msg, 'role') and hasattr(msg, 'content'):
                if msg.role == 'system':
                    system_prompt = msg.content
                elif msg.role == 'user':
                    user_prompt = msg.content
            elif isinstance(msg, dict):
                if msg['role'] == 'system':
                    system_prompt = msg['content']
                elif msg['role'] == 'user':
                    user_prompt = msg['content']
        
        # 构造 LLMRequest（使用 prompt 参数）
        request = LLMRequest(
            prompt=user_prompt,  # 必需参数
            system_prompt=system_prompt,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        
        # 调用 LLMManager
        result = await self.llm_manager.chat(request)
        
        # 返回兼容的响应对象
        class Response:
            def __init__(self, content: str):
                self.content = content
        
        return Response(content=result.content)
    
    async def chat_completion(self, *args, **kwargs):
        """兼容旧执行组件可能调用的 chat_completion 接口。"""
        # 旧执行组件可能调用 chat_completion(prompt=prompt)
        if 'prompt' in kwargs:
            prompt = kwargs['prompt']
            request = LLMRequest(
                prompt=prompt,
                temperature=kwargs.get('temperature', 0.2),
                max_tokens=kwargs.get('max_tokens', 4000),
            )
            result = await self.llm_manager.chat(request)
            
            class Response:
                def __init__(self, content: str):
                    self.content = content
            
            return Response(content=result.content)
        else:
            # 如果没有 prompt 参数，尝试从 messages 构造
            messages = kwargs.get('messages', args[0] if args else [])
            return await self.chat(messages, **kwargs)

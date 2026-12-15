"""工具进度反馈辅助类

为耗时工具提供简单的进度反馈 API。
"""

from typing import Any, Callable, Optional
import asyncio
from datetime import datetime


class ToolProgressEmitter:
    """工具进度发射器

    用法:
        progress = ToolProgressEmitter(tool_key="upsert_ontology_entities", callback=callback)

        await progress.emit(10, "loading_schemas", "正在加载表结构...")
        # ... 执行工作 ...
        await progress.emit(50, "object_modeling", "正在整理业务对象...")
        # ... 执行工作 ...
        await progress.complete("识别完成")
    """

    def __init__(
        self,
        tool_key: str,
        callback: Optional[Callable] = None,
        total_steps: int = 100
    ):
        self.tool_key = tool_key
        self.callback = callback
        self.total_steps = total_steps
        self.current_progress = 0
        self.start_time = datetime.now()

    async def emit(
        self,
        progress_percent: int,
        phase: str,
        message: str,
        **extra_data
    ):
        """发送进度事件

        Args:
            progress_percent: 进度百分比 (0-100)
            phase: 当前阶段标识 (如 "loading_schemas", "identifying_entities")
            message: 用户友好的进度消息
            **extra_data: 额外的数据
        """
        if not self.callback:
            return

        self.current_progress = progress_percent

        event = {
            "event_type": "tool_execution_update",
            "tool_key": self.tool_key,
            "progress_percent": progress_percent,
            "phase": phase,
            "message": message,
            "elapsed_ms": int((datetime.now() - self.start_time).total_seconds() * 1000),
            **extra_data
        }

        try:
            if asyncio.iscoroutinefunction(self.callback):
                await self.callback(event)
            else:
                self.callback(event)
        except Exception as e:
            # 进度发送失败不应该影响工具执行
            import logging
            logging.warning(f"Failed to emit progress for {self.tool_key}: {e}")

    async def complete(self, message: str = "完成"):
        """发送完成事件"""
        await self.emit(100, "completed", message)

    async def error(self, message: str = "执行失败"):
        """发送错误事件"""
        await self.emit(self.current_progress, "error", message)

    def create_sub_emitter(self, start_percent: int, end_percent: int, phase: str) -> 'SubProgressEmitter':
        """创建子进度发射器

        用于将一个大任务的进度映射到总进度的一部分。

        Args:
            start_percent: 子任务开始时的总进度
            end_percent: 子任务完成时的总进度
            phase: 子任务阶段标识

        Returns:
            SubProgressEmitter 实例
        """
        return SubProgressEmitter(self, start_percent, end_percent, phase)


class SubProgressEmitter:
    """子进度发射器

    将子任务的进度 (0-100) 映射到父任务的进度范围。

    用法:
        sub = progress.create_sub_emitter(20, 50, "analyzing_schemas")
        await sub.emit(0, "开始分析...")
        await sub.emit(50, "分析中...")
        await sub.emit(100, "分析完成")
        # 实际发送的进度: 20, 35, 50
    """

    def __init__(
        self,
        parent: ToolProgressEmitter,
        start_percent: int,
        end_percent: int,
        phase: str
    ):
        self.parent = parent
        self.start_percent = start_percent
        self.end_percent = end_percent
        self.phase = phase

    async def emit(self, sub_progress: int, message: str, **extra_data):
        """发送子进度事件

        Args:
            sub_progress: 子任务进度 (0-100)
            message: 进度消息
        """
        # 映射到父进度范围
        mapped_progress = self.start_percent + (self.end_percent - self.start_percent) * sub_progress // 100
        await self.parent.emit(mapped_progress, self.phase, message, **extra_data)


def create_progress_emitter(
    tool_key: str,
    payload: dict,
    total_steps: int = 100
) -> ToolProgressEmitter:
    """从 payload 中创建进度发射器

    Args:
        tool_key: 工具键名
        payload: 工具参数字典（包含 runtime_progress_callback）
        total_steps: 总步骤数

    Returns:
        ToolProgressEmitter 实例
    """
    callback = payload.get("runtime_progress_callback")
    return ToolProgressEmitter(tool_key, callback, total_steps)

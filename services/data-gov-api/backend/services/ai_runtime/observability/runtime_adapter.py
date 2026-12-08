"""按部署开关懒加载 MLflow。关闭不创建客户端、不排队上传。"""
import asyncio

from services.observability_runtime import collection_enabled
from services.ai_runtime.observability.contracts import SpanWriteResult


class RuntimeObservabilityAdapter:
    def __init__(self, factory):
        self.factory = factory
        self.adapter = None

    async def active(self):
        if not await asyncio.to_thread(collection_enabled):
            # 释放当前会话缓存，关闭后的历史 trace 不跨启停周期复用。
            self.adapter = None
            return None
        if self.adapter is None:
            self.adapter = self.factory()
        return self.adapter

    async def start_trace(self, record):
        adapter = await self.active()
        return await adapter.start_trace(record) if adapter else SpanWriteResult(status="disabled")

    async def write_span(self, record):
        adapter = await self.active()
        return await adapter.write_span(record) if adapter else SpanWriteResult(status="disabled")

    async def end_trace(self, root_trace_id, **kwargs):
        adapter = await self.active()
        if adapter:
            await adapter.end_trace(root_trace_id, **kwargs)

    async def read_trace(self, trace_id):
        adapter = await self.active()
        return await adapter.read_trace(trace_id) if adapter else {"trace_id": trace_id, "status": "disabled", "spans": []}

"""Redis Streams 事件服务（Phase C / PC-03）"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.config import settings
from app.log_config import get_logger

logger = get_logger(__name__)

try:
    import redis.asyncio as redis
except Exception:  # pragma: no cover - 仅在依赖缺失时触发
    redis = None  # type: ignore[assignment]


class RedisStreamService:
    """提供 CDC 事件发布与读取能力。"""

    def __init__(self) -> None:
        self.stream_name = settings.CDC_STREAM_NAME
        self.maxlen = settings.CDC_STREAM_MAXLEN
        self.consumer_group = settings.CDC_STREAM_CONSUMER_GROUP
        self._client = None

    async def _get_client(self):
        if redis is None:
            raise RuntimeError("redis runtime is not available")
        if self._client is None:
            # 中文注释：decode_responses=True，确保返回字符串，便于 JSON 解析
            self._client = redis.from_url(settings.REDIS_URL, decode_responses=True)
        return self._client

    async def publish_event(
        self,
        task_id: str,
        event: Dict[str, Any],
    ) -> str:
        """发布 CDC 事件到 stream，返回 message_id。"""
        client = await self._get_client()
        payload = {
            "task_id": task_id,
            "event_id": str(event.get("event_id") or ""),
            "event_type": str(event.get("event_type") or ""),
            "table_name": str(event.get("table_name") or ""),
            "timestamp": str(event.get("timestamp") or datetime.now(timezone.utc).isoformat()),
            "source": str(event.get("source") or ""),
            "transaction_id": str(event.get("transaction_id") or ""),
            "body": json.dumps(event, ensure_ascii=False),
        }
        message_id = await client.xadd(self.stream_name, payload, maxlen=self.maxlen, approximate=True)
        return message_id

    async def fetch_recent_events(self, count: int = 50, task_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """读取最近事件，支持按 task_id 过滤。"""
        client = await self._get_client()
        rows = await client.xrevrange(self.stream_name, max="+", min="-", count=count)
        result: List[Dict[str, Any]] = []
        for message_id, fields in rows:
            if task_id and fields.get("task_id") != task_id:
                continue
            body = fields.get("body")
            parsed = {}
            if body:
                try:
                    parsed = json.loads(body)
                except json.JSONDecodeError:
                    parsed = {"raw_body": body}
            result.append(
                {
                    "message_id": message_id,
                    "task_id": fields.get("task_id"),
                    "event_id": fields.get("event_id"),
                    "event_type": fields.get("event_type"),
                    "table_name": fields.get("table_name"),
                    "timestamp": fields.get("timestamp"),
                    "payload": parsed,
                }
            )
        return result

    async def ensure_consumer_group(self) -> None:
        """确保消费者组存在。"""
        client = await self._get_client()
        try:
            await client.xgroup_create(
                name=self.stream_name,
                groupname=self.consumer_group,
                id="0",
                mkstream=True,
            )
        except Exception as exc:
            # 中文注释：BUSYGROUP 表示组已存在，可安全忽略
            if "BUSYGROUP" not in str(exc):
                raise

    async def consume_events(
        self,
        consumer_name: str,
        count: int = 10,
        block_ms: int = 1000,
    ) -> List[Tuple[str, Dict[str, str]]]:
        """从消费者组读取事件（最小消费能力）。"""
        await self.ensure_consumer_group()
        client = await self._get_client()
        response = await client.xreadgroup(
            groupname=self.consumer_group,
            consumername=consumer_name,
            streams={self.stream_name: ">"},
            count=count,
            block=block_ms,
        )
        if not response:
            return []
        _, messages = response[0]
        return messages

    async def ack_event(self, message_id: str) -> int:
        """确认消费。"""
        client = await self._get_client()
        return await client.xack(self.stream_name, self.consumer_group, message_id)

    async def get_stream_metrics(self) -> Dict[str, Any]:
        """返回最小 stream 观测指标。"""
        try:
            client = await self._get_client()
            length = await client.xlen(self.stream_name)
            return {
                "healthy": True,
                "stream_name": self.stream_name,
                "consumer_group": self.consumer_group,
                "backlog": int(length),
            }
        except Exception as exc:
            return {
                "healthy": False,
                "stream_name": self.stream_name,
                "consumer_group": self.consumer_group,
                "backlog": None,
                "error": str(exc),
            }


redis_stream_service = RedisStreamService()

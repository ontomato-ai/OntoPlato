"""Redis 连接器 - HARD 节点"""
from typing import Dict, List, Any, Optional
import redis.asyncio as redis
from redis.client import NEVER_DECODE
from services.connectors.base import BaseConnector
from app.log_config import get_logger

logger = get_logger(__name__)


class RedisConnector(BaseConnector):
    """Redis 连接器（HARD 节点）

    使用 redis.asyncio 异步客户端，从 KEYSPACE 读取 key 模式，采样推断数据类型。
    """

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self._client: Optional["redis.Redis"] = None

    async def connect(self) -> bool:
        try:
            self._client = redis.Redis(
                host=self.config.get("host", "localhost"),
                port=self.config.get("port", 6379),
                password=self.config.get("password") or None,
                db=self.config.get("db", 0),
                decode_responses=True,
            )
            await self._client.ping()
            return True
        except Exception:
            raise

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        if not self._client:
            await self.connect()
        schemas = []
        pattern = self.config.get("key_pattern", "*")
        count = 0
        async for key in self._client.scan_iter(match=pattern, count=1000):
            if count >= 1000:
                break
            key_type = await self._client.type(key)
            sample = await self._sample_key(key, key_type)
            schemas.append({
                "table_name": key,
                "comment": f"Redis key: type={key_type}",
                "columns": [
                    {"name": "key", "type": "string", "comment": "Redis key", "nullable": False, "primary_key": True},
                    {"name": "type", "type": "string", "comment": f"Data type: {key_type}", "nullable": False, "primary_key": False},
                    {"name": "value", "type": "string", "comment": "Sample value", "nullable": True, "primary_key": False},
                ],
                "foreign_keys": [],
                "row_count": await self._count_key(key, key_type),
                "extra": {"key_type": key_type, "sample": sample},
            })
            count += 1
        return schemas

    async def fetch_schema(self, table_name: str) -> Optional[Dict[str, Any]]:
        schemas = await self.fetch_schemas()
        for s in schemas:
            if s["table_name"] == table_name:
                return s
        return None

    async def _sample_key(self, key: str, key_type: str) -> str:
        if key_type == "string":
            # GETRANGE uses bytes and may cut the last UTF-8 character in half.
            prefix = await self._client.execute_command("GETRANGE", key, 0, 1023, **{NEVER_DECODE: True})
            return prefix.decode("utf-8", errors="replace")
        elif key_type == "list":
            return str(await self._client.lrange(key, 0, 2))
        elif key_type == "set":
            members = await self._client.srandmember(key, 3)
            return str(members)
        elif key_type == "zset":
            scored = await self._client.zrange(key, 0, 2, withscores=True)
            return str(scored)
        elif key_type == "hash":
            _, fields = await self._client.hscan(key, cursor=0, count=3)
            return str(dict(list(fields.items())[:3]))
        return ""

    async def _count_key(self, key: str, key_type: str) -> Optional[int]:
        """返回 key 的精确元素个数；未知类型返回 None（未知 ≠ 0）。

        2026-11-06：此前未知类型兜底返回 0，会把"没数过/不会数"（如 stream）
        当成"已知空表"。LLEN/SCARD/ZCARD/HLEN 本身都是精确计数。
        """
        if key_type == "string":
            return 1
        elif key_type == "list":
            return await self._client.llen(key)
        elif key_type == "set":
            return await self._client.scard(key)
        elif key_type == "zset":
            return await self._client.zcard(key)
        elif key_type == "hash":
            return await self._client.hlen(key)
        return None

    async def preview_data(self, table_name: str, limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
        if not self._client:
            await self.connect()
        key_type = await self._client.type(table_name)
        sample = await self._sample_key(table_name, key_type)
        return [{"key": table_name, "type": key_type, "sample": sample}]

    async def execute_query(
        self, query: str, params: tuple = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        return await self.fetch_schemas()

    async def close(self):
        if self._client:
            await self._client.close()
            self._client = None

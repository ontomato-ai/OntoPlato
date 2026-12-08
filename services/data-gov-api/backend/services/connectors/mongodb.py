"""MongoDB 连接器 - HARD 节点"""
from typing import Dict, List, Any, Optional
from motor.motor_asyncio import AsyncIOMotorClient
from services.connectors.base import BaseConnector
from app.log_config import get_logger

logger = get_logger(__name__)


class MongoDBConnector(BaseConnector):
    """MongoDB 连接器（HARD 节点）

    使用 motor 异步驱动，通过采样 aggregation 推断字段类型。
    """

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self._client: Optional[AsyncIOMotorClient] = None
        self._db = None

    async def connect(self) -> bool:
        try:
            host = self.config.get("host", "localhost")
            port = self.config.get("port", 27017)
            user = self.config.get("username", "")
            password = self.config.get("password", "")
            uri = f"mongodb://{host}:{port}"
            if user and password:
                uri = f"mongodb://{user}:{password}@{host}:{port}"
            self._client = AsyncIOMotorClient(uri)
            await self._client.admin.command("ping")
            db_name = self.config.get("database", "admin")
            self._db = self._client[db_name]
            return True
        except Exception:
            raise

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        if self._db is None:
            await self.connect()
        schemas = []
        for coll_name in await self._db.list_collection_names():
            if coll_name.startswith("system."):
                continue
            coll = self._db[coll_name]
            # 行数优先取元数据估计（O(1)），避免大集合 count_documents 全量扫描；
            # 估计为 0 时回退精确统计（可能是空集合或元数据未刷新）。
            row_count = await coll.estimated_document_count()
            if int(row_count or 0) <= 0:
                row_count = await coll.count_documents({})
            sample = await coll.aggregate([{"$sample": {"size": 100}}]).to_list(100)
            fields = self._infer_fields(sample)
            schemas.append({
                "table_name": coll_name,
                "comment": "MongoDB collection",
                "columns": fields,
                "foreign_keys": [],
                "row_count": row_count,
            })
        return schemas

    async def fetch_schema(self, table_name: str) -> Optional[Dict[str, Any]]:
        schemas = await self.fetch_schemas()
        for s in schemas:
            if s["table_name"] == table_name:
                return s
        return None

    def _infer_fields(self, sample: List[Dict]) -> List[Dict[str, Any]]:
        if not sample:
            return []
        field_types: Dict[str, set] = {}
        for doc in sample:
            for k, v in doc.items():
                if k == "_id":
                    continue
                if k not in field_types:
                    field_types[k] = set()
                field_types[k].add(type(v).__name__)
        columns = []
        for name, types in field_types.items():
            nullable = any(doc.get(name) is None for doc in sample)
            columns.append({
                "name": name,
                "type": "|".join(sorted(types)) if len(types) > 1 else list(types)[0],
                "comment": "",
                "nullable": nullable,
                "primary_key": False,
            })
        return columns

    async def preview_data(self, table_name: str, limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
        if self._db is None:
            await self.connect()
        coll = self._db[table_name]
        docs = await coll.find().skip(offset).limit(limit).to_list(limit)
        for doc in docs:
            doc["_id"] = str(doc["_id"])
        return docs

    async def execute_query(
        self, query: str, params: tuple = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        return await self.fetch_schemas()

    async def close(self):
        if self._client:
            self._client.close()
            self._client = None

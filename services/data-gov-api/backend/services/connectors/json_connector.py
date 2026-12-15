"""JSON 连接器 - HARD 节点"""
import json
from pathlib import Path
from typing import Dict, List, Any, Optional
from services.connectors.base import BaseConnector
from app.log_config import get_logger
from services.field_type_contract import analyze_field_type

logger = get_logger(__name__)


class JSONConnector(BaseConnector):
    """JSON/JSONL 连接器（HARD 节点）

    支持标准 JSON、JSON Lines（每行一个 JSON 对象）。
    """

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self._file_path: Optional[str] = config.get("file_path")
        self._is_jsonl: bool = config.get("is_jsonl", False)
        self._data: Optional[List[Dict]] = None

    async def connect(self) -> bool:
        if not self._file_path:
            return False
        try:
            await self._load_data()
            return True
        except Exception:
            return False

    async def _load_data(self):
        path = Path(self._file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {self._file_path}")
        with open(path, encoding="utf-8") as f:
            if self._is_jsonl:
                self._data = [json.loads(line) for line in f if line.strip()]
            else:
                obj = json.load(f)
                self._data = obj if isinstance(obj, list) else [obj]

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        await self._load_data()
        if not self._data:
            return []
        records = [record for record in self._data if isinstance(record, dict)]
        if not records:
            return []
        field_names = list(dict.fromkeys(key for record in records for key in record))
        columns = []
        for key in field_names:
            values = [record.get(key) for record in records]
            type_evidence = analyze_field_type(values, source_kind="json")
            columns.append({
                "name": key,
                "type": type_evidence["recommended_type"],
                "data_type": type_evidence["recommended_type"],
                "type_evidence": type_evidence,
                "type_validation_status": type_evidence["status"],
                "comment": "",
                "nullable": any(key not in record or record.get(key) is None for record in records),
                "primary_key": False,
            })
        return [{
            "table_name": Path(self._file_path).stem,
            "comment": f"JSON data ({len(self._data)} records)",
            "columns": columns,
            "foreign_keys": [],
            "row_count": len(self._data),
        }]

    async def fetch_schema(self, table_name: str) -> Optional[Dict[str, Any]]:
        schemas = await self.fetch_schemas()
        for s in schemas:
            if s["table_name"] == table_name:
                return s
        return schemas[0] if schemas else None

    async def preview_data(self, table_name: str, limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
        if self._data is None:
            await self._load_data()
        end = None if limit is None else offset + limit
        return self._data[offset:end]

    async def execute_query(
        self, query: str, params: tuple = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        return await self.preview_data("", limit=limit)

    async def close(self):
        self._data = None

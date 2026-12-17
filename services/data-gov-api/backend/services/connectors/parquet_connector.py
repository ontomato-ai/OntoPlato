"""Parquet 连接器 - HARD 节点"""
from pathlib import Path
from typing import Dict, List, Any, Optional
import pyarrow.parquet as pq
from services.connectors.base import BaseConnector
from app.log_config import get_logger
from services.field_type_contract import FieldTypeAccumulator, canonical_governance_type

logger = get_logger(__name__)


class ParquetConnector(BaseConnector):
    """Parquet 连接器（HARD 节点）

    使用 pyarrow 直接读取 Parquet footer schema，无需加载全量数据。
    """

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self._file_path: Optional[str] = config.get("file_path")
        self._table = None

    async def connect(self) -> bool:
        if not self._file_path:
            return False
        try:
            self._table = pq.read_table(self._file_path)
            return True
        except Exception:
            return False

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        if self._table is None:
            await self.connect()
        schema = self._table.schema
        columns = []
        for field in schema:
            physical_type = canonical_governance_type(str(field.type)) or str(field.type)
            accumulator = FieldTypeAccumulator()
            for chunk in self._table.column(field.name).chunks:
                accumulator.extend(chunk.to_pylist())
            type_evidence = accumulator.build_evidence(
                declared_type=physical_type,
                physical_type=physical_type,
                source_kind="parquet",
            )
            columns.append({
                "name": field.name,
                "type": type_evidence["recommended_type"],
                "data_type": type_evidence["recommended_type"],
                "physical_type": physical_type,
                "type_evidence": type_evidence,
                "type_validation_status": type_evidence["status"],
                "comment": "",
                "nullable": field.nullable,
                "primary_key": False,
            })
        return [{
            "table_name": Path(self._file_path).stem,
            "comment": f"Parquet data ({self._table.num_rows} rows, {self._table.num_columns} cols)",
            "columns": columns,
            "foreign_keys": [],
            "row_count": self._table.num_rows,
        }]

    async def fetch_schema(self, table_name: str) -> Optional[Dict[str, Any]]:
        schemas = await self.fetch_schemas()
        return schemas[0] if schemas else None

    async def preview_data(self, table_name: str, limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
        if self._table is None:
            await self.connect()
        sliced = self._table.slice(offset) if limit is None else self._table.slice(offset, limit)
        return sliced.to_pydict()

    async def execute_query(
        self, query: str, params: tuple = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        return await self.preview_data("", limit=limit)

    async def close(self):
        self._table = None

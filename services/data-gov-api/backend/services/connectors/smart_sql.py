"""SmartSQL 连接器 - 解析 SQL dump 文件（Navicat/MySQL 导出）为表结构与数据行。"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from services.connectors.base import BaseConnector, declared_primary_key_from_columns
from app.log_config import get_logger

logger = get_logger(__name__)


def map_sql_type(sql_type: str) -> str:
    """把 SQL 类型映射到平台类型（varchar/text/int/bigint/double/date/timestamp/boolean）。"""
    t = (sql_type or "").strip().lower()
    # 去掉长度/精度/unsigned 等修饰
    base = t.split("(")[0].split()[0].strip()
    if base in {"int", "integer", "tinyint", "smallint", "mediumint", "serial"}:
        return "int"
    if base in {"bigint", "bigserial"}:
        return "bigint"
    if base in {"varchar", "char", "character", "nchar", "nvarchar", "varying", "nvarchar2", "varchar2"}:
        return "varchar"
    if base in {"text", "tinytext", "mediumtext", "longtext", "clob", "ntext", "nclob"}:
        return "text"
    if base in {"decimal", "numeric", "float", "double", "real", "number", "binary_float", "binary_double"}:
        return "double"
    if base == "date":
        return "date"
    if base in {"datetime", "timestamp", "timestamptz", "time"}:
        return "timestamp"
    if base in {"boolean", "bool"}:
        return "boolean"
    if base in {"json", "jsonb"}:
        return "text"
    if base in {"blob", "tinyblob", "mediumblob", "longblob", "binary", "varbinary", "bytea", "raw"}:
        return "text"
    # 未知类型保守映射为 varchar
    return "varchar"


class SmartSQLConnector(BaseConnector):
    """SQL dump 文件连接器（DDL 结构 + INSERT 数据行）。"""

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self._file_path: Optional[str] = config.get("file_path")
        self._tables: List[Dict[str, Any]] = []
        self._table_index: Dict[str, Dict[str, Any]] = {}

    async def connect(self) -> bool:
        try:
            if self._file_path:
                await self._ensure_parsed()
                return bool(self._tables)
            return False
        except Exception as exc:  # pragma: no cover
            logger.error("SQL connect failed: %s", exc)
            return False

    async def _ensure_parsed(self):
        if self._tables:
            return
        if not self._file_path:
            return
        from services.connectors.sql_reader import parse_sql_file

        self._tables = parse_sql_file(self._file_path, sample_limit=None)
        self._table_index = {str(t["name"]): t for t in self._tables}

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        await self._ensure_parsed()
        schemas: List[Dict[str, Any]] = []
        for table in self._tables:
            columns = []
            for col in table.get("columns") or []:
                columns.append({
                    "name": str(col.get("name") or ""),
                    "type": map_sql_type(col.get("type") or ""),
                    "data_type": map_sql_type(col.get("type") or ""),
                    "comment": str(col.get("comment") or ""),
                    "semantic_description": str(col.get("comment") or ""),
                    "nullable": bool(col.get("nullable", True)),
                    "primary_key": bool(col.get("primary_key") or col.get("auto_increment")),
                    "auto_increment": bool(col.get("auto_increment")),
                })
            schemas.append({
                "table_name": str(table.get("name") or ""),
                "comment": str(table.get("comment") or ""),
                "columns": columns,
                # 表级主键：`.sql` 解析器只把 PK 标在列上（含本连接器"自增列当主键"的既有口径），
                # 这里回填成表级，否则导入后 TableSchema.primary_key 为空、身份丢失。
                "primary_key": declared_primary_key_from_columns(columns),
                "foreign_keys": [],
                "row_count": int(table.get("total_rows") or 0),
            })
        return schemas

    async def fetch_schema(self, table_name: str) -> Optional[Dict[str, Any]]:
        schemas = await self.fetch_schemas()
        for schema in schemas:
            if str(schema.get("table_name") or "") == str(table_name):
                return schema
        return None

    async def preview_data(
        self,
        table_name: str,
        limit: int = 100,
        offset: int = 0,
        filters: Optional[str] = None,
        order_by: Optional[str] = None,
        columns: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """SQL dump 为静态文件：只支持按已解析行做分页（filters/order_by 在调用方兜底过滤）。"""
        await self._ensure_parsed()
        table = self._table_index.get(str(table_name))
        if table is None:
            return []
        rows = list(table.get("rows") or [])
        col_names = [str(c.get("name") or "") for c in (table.get("columns") or [])]
        end = None if limit is None else offset + limit
        slice_rows = rows[offset:end]
        result: List[Dict[str, Any]] = []
        for row in slice_rows:
            item: Dict[str, Any] = {}
            for idx, col in enumerate(col_names):
                item[col] = row[idx] if idx < len(row) else None
            result.append(item)
        return result

    async def execute_query(
        self, query: str, params: tuple = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        # SQL dump 是静态文件，不支持任意查询；返回空结果。
        return []

    async def close(self):
        self._tables = []
        self._table_index = {}

"""CSV 连接器"""
import pandas as pd
from typing import Dict, List, Any, Optional
from services.connectors.base import BaseConnector


class CSVConnector(BaseConnector):
    """CSV 连接器"""

    def __init__(self, config):
        super().__init__(config)
        if hasattr(config, "file_path"):
            self.file_path = config.file_path or ""
            self.encoding = getattr(config, "file_encoding", "utf-8")
            self.delimiter = getattr(config, "extra_params", {}).get("delimiter", ",")
        else:
            self.file_path = config.get("file_path", "") if isinstance(config, dict) else ""
            self.encoding = config.get("encoding", "utf-8") if isinstance(config, dict) else "utf-8"
            self.delimiter = config.get("delimiter", ",") if isinstance(config, dict) else ","
        # 未显式配置编码时按内容探测（GBK/GB18030 现场文件很常见）；
        # 显式配置的编码仍然优先，不覆盖用户意图。
        try:
            if self.file_path and str(self.encoding or "").lower() in {"", "utf-8", "utf8"}:
                from services.text_encoding import detect_text_encoding

                self.encoding = detect_text_encoding(self.file_path)
        except Exception:  # noqa: BLE001 - 探测失败沿用原编码，由读取处如实报错
            pass
        self.df = None

    async def connect(self) -> bool:
        """测试连接"""
        try:
            if self.file_path:
                self.df = pd.read_csv(
                    self.file_path,
                    encoding=self.encoding,
                    delimiter=self.delimiter
                )
                return True
            return False
        except Exception as e:
            print(f"CSV connection failed: {e}")
            return False

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        """拉取所有表结构"""
        schema = await self.fetch_schema("csv_data")
        return [schema] if schema else []

    async def fetch_schema(self, table_name: str = "csv_data") -> Optional[Dict[str, Any]]:
        """拉取表结构"""
        if self.df is None:
            try:
                self.df = pd.read_csv(
                    self.file_path,
                    encoding=self.encoding,
                    delimiter=self.delimiter
                )
            except Exception:
                return None

        columns = []
        for col in self.df.columns:
            dtype = str(self.df[col].dtype)
            # 2026-10-15：文件源无法声明 NOT NULL，"采样没空值"不等于约束 → 一律 nullable=True
            nullable = True
            columns.append({
                "name": col,
                "type": dtype,
                "comment": "",
                "nullable": nullable,
                "primary_key": False
            })

        return {
            "table_name": "csv_data",
            "comment": "CSV 数据",
            "columns": columns,
            "foreign_keys": [],
            "row_count": len(self.df)
        }

    async def preview_data(
        self, table_name: str, limit: int = 100, offset: int = 0, filters: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """预览数据"""
        if self.df is None:
            await self.connect()
            
        if self.df is None:
            return []

        end = None if limit is None else offset + limit
        return self.df.iloc[offset:end].to_dict("records")

    async def execute_query(
        self, query: str, params: tuple = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        """执行查询（CSV不支持复杂查询，返回预览数据）"""
        return await self.preview_data("csv_data", limit=limit)

    async def close(self):
        """关闭连接"""
        self.df = None

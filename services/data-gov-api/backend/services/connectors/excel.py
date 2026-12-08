"""Excel 连接器"""
import os
import pandas as pd
import openpyxl
from typing import Dict, List, Any, Optional
from io import BytesIO
from services.connectors.base import BaseConnector
from services.file_parser import FileParser
from app.log_config import get_logger

logger = get_logger(__name__)


class ExcelConnector(BaseConnector):
    """Excel 连接器。

    只负责确定性读取工作簿结构和样本。复杂区域识别、语义命名和校验由
    Harness Agent 通过 DeepAgents 内置文件与 shell/工作区能力完成。
    """

    def __init__(self, config):
        super().__init__(config)
        if hasattr(config, "file_path"):
            self.file_path = config.file_path or ""
            self.sheet_name = getattr(config, "extra_params", {}).get("sheet_name", 0)
        else:
            self.file_path = config.get("file_path", "") if isinstance(config, dict) else ""
            self.sheet_name = config.get("sheet_name", 0) if isinstance(config, dict) else 0
        # 解析相对路径：file_path 相对于 FILE_STORAGE_PATH 存储
        if self.file_path and not os.path.isabs(self.file_path):
            from pathlib import Path as _Path
            from app.config import settings as _settings
            storage_dir = getattr(_settings, 'FILE_STORAGE_PATH', './storage')
            self.file_path = str(_Path(storage_dir) / self.file_path)
        self.df = None

    async def connect(self) -> bool:
        """测试连接"""
        try:
            if self.file_path:
                self.df = pd.read_excel(self.file_path, sheet_name=self.sheet_name)
                return True
            return False
        except Exception as e:
            print(f"Excel connection failed: {e}")
            return False

    def get_sheet_names(self) -> List[str]:
        """获取所有工作表名"""
        try:
            with pd.ExcelFile(self.file_path) as xl:
                return list(xl.sheet_names)
        except Exception:
            return []

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        """拉取所有表结构（确定性快速解析）。"""
        try:
            import time
            start_time = time.time()

            with FileParser(file_path=self.file_path) as parser:
                sheet_names = parser.list_sheet_names()
                if not sheet_names:
                    return []

                logger.info(f"[ExcelConnector] Found {len(sheet_names)} sheets, starting deterministic schema scan...")

                schemas = []
                for sheet_idx, sheet_name in enumerate(sheet_names):
                    sheet_start = time.time()
                    schema = await self._fetch_schema_with_layout_detection(
                        sheet_name,
                        sheet_idx,
                        parser=parser,
                    )
                    sheet_elapsed = time.time() - sheet_start
                    logger.info(f"[ExcelConnector] Sheet '{sheet_name}' processed in {sheet_elapsed:.2f}s")

                    if schema:
                        schemas.append(schema)

            total_elapsed = time.time() - start_time
            logger.info(f"[ExcelConnector] Total processing time: {total_elapsed:.2f}s, found {len(schemas)} valid sheets")

            return schemas
        except Exception as e:
            logger.error(f"Failed to fetch schemas with layout detection: {e}")
            import traceback
            traceback.print_exc()
            # 降级到传统方式
            schema = await self.fetch_schema("excel_data")
            return [schema] if schema else []

    async def _fetch_schema_with_layout_detection(
        self,
        sheet_name: str,
        sheet_idx: int,
        use_ai: bool = False,
        parser: Optional[FileParser] = None,
    ) -> Optional[Dict[str, Any]]:
        """使用确定性布局检测读取单个 sheet 的表结构。"""
        owns_parser = parser is None
        active_parser = parser or FileParser(file_path=self.file_path)
        try:
            logger.info(f"[ExcelConnector] Processing sheet '{sheet_name}' with deterministic layout detection")
            layout = active_parser.inspect_layout(sheet_index=sheet_idx, sample_rows=50)
            block = layout.get("selected_block") or {}
            columns_info = block.get("columns") or []
            if not columns_info:
                logger.warning(f"[ExcelConnector] No deterministic schema result for '{sheet_name}'")
                return None

            columns = []
            for index, col in enumerate(columns_info):
                name = str(col.get("name") or col.get("header") or f"col_{index + 1}").strip() or f"col_{index + 1}"
                columns.append({
                    "name": name,
                    "type": col.get("type") or col.get("data_type") or "string",
                    "comment": "",
                    "nullable": bool(col.get("nullable", True)),
                    "primary_key": False,
                    "original_name": name,
                })

            logger.info(f"[ExcelConnector] First 3 columns: {[c['name'] for c in columns[:3]]}")
            return {
                "table_name": sheet_name,
                "comment": "Excel 工作表",
                "columns": columns,
                "foreign_keys": [],
                "row_count": int(block.get("row_count") or 0),
            }
        except Exception as e:
            logger.error(f"Failed to fetch schema for sheet {sheet_name}: {e}", exc_info=True)
            return None
        finally:
            if owns_parser:
                active_parser.close()

    async def fetch_schema(self, table_name: str = "excel_data") -> Optional[Dict[str, Any]]:
        """拉取表结构（降级方法，仅在布局检测失败时使用）"""
        if self.df is None:
            try:
                self.df = pd.read_excel(self.file_path, sheet_name=self.sheet_name)
            except Exception:
                return None

        columns = []
        for col in self.df.columns:
            dtype = str(self.df[col].dtype)
            nullable = bool(self.df[col].isna().any())
            columns.append({
                "name": col,
                "type": dtype,
                "comment": "",
                "nullable": nullable,
                "primary_key": False
            })

        return {
            "table_name": "excel_data",
            "comment": "Excel 数据",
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
        """执行查询（Excel不支持复杂查询，返回预览数据）"""
        return await self.preview_data("excel_data", limit=limit)

    async def close(self):
        """关闭连接"""
        self.df = None

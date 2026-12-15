"""连接器服务 - 统一入口"""
from typing import Dict, List, Any, Optional
from services.connectors.base import BaseConnector
from services.connectors.polardb import PolarDBConnector
from services.connectors.excel import ExcelConnector
from services.connectors.csv import CSVConnector
from services.file_parser import FileParser
from app.log_config import get_logger

logger = get_logger(__name__)


class ConnectorService:
    """连接器服务 - 统一管理所有数据源连接"""

    def __init__(self):
        self._connector_classes = {
            "polardb": PolarDBConnector,
            "mysql": PolarDBConnector,  # MySQL 使用相同的 PolarDB 连接器
            "excel": ExcelConnector,
            "csv": CSVConnector,
        }

    def get_connector_class(self, connector_type: str):
        """获取连接器类"""
        return self._connector_classes.get(connector_type.lower())

    def is_supported(self, connector_type: str) -> bool:
        """检查是否支持该类型"""
        return connector_type.lower() in self._connector_classes

    async def create_connector(
        self,
        connector_type: str,
        config: Dict[str, Any]
    ) -> BaseConnector:
        """创建连接器实例"""
        connector_class = self.get_connector_class(connector_type)
        if not connector_class:
            raise ValueError(f"Unsupported connector type: {connector_type}")
        return connector_class(config)

    async def test_connection(
        self,
        connector_type: str,
        config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """测试连接"""
        connector = await self.create_connector(connector_type, config)
        try:
            connected = await connector.connect()
            return {
                "success": connected,
                "message": "Connection successful" if connected else "Connection failed"
            }
        finally:
            await connector.close()

    async def fetch_schema(
        self,
        connector_type: str,
        config: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        """获取表结构"""
        connector = await self.create_connector(connector_type, config)
        try:
            return await connector.fetch_schema()
        finally:
            await connector.close()

    async def preview_data(
        self,
        connector_type: str,
        config: Dict[str, Any],
        table_name: str,
        limit: int = 100,
        filters: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """预览数据"""
        connector = await self.create_connector(connector_type, config)
        try:
            return await connector.preview_data(table_name, limit=limit, filters=filters)
        finally:
            await connector.close()

    async def get_connection_info(
        self,
        connector_type: str,
        config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """获取连接信息（用于前端展示）"""
        info = {
            "type": connector_type,
            "config": {},
        }

        if connector_type.lower() == "polardb":
            info["config"] = {
                "host": config.get("host", "localhost"),
                "port": config.get("port", 3306),
                "database": config.get("database", ""),
                "user": config.get("user", ""),
            }
        elif connector_type.lower() in ["excel", "csv", "sql"]:
            info["config"] = {
                "file_path": config.get("file_path", ""),
            }

        return info


# 全局实例
connector_service = ConnectorService()

"""数据库源分析服务

与文件源分析不同，数据库源分析：
1. 直接从数据库元数据获取 Schema
2. 不需要格式诊断和布局检测
3. 可以利用外键约束发现关系
4. 支持多表分析
"""
from typing import Dict, List, Any, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from app.models import DataSource
from services.connector_manager import connector_manager
from services.connectors.base import TableSchema
from app.log_config import get_logger

logger = get_logger(__name__)


class DatabaseSourceAnalysisService:
    """数据库源分析服务"""

    async def analyze_database_source(
        self,
        datasource: DataSource,
        db: AsyncSession,
        options: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """分析数据库数据源

        Args:
            datasource: 数据源对象
            db: 数据库会话
            options: 分析选项
                - tables: 指定要分析的表（None 表示全部）
                - sample_rows: 每个表采样行数（默认 100）
                - include_relationships: 是否分析表关系（默认 True）
                - max_tables: 最大分析表数量（默认 50）

        Returns:
            分析结果
        """
        options = options or {}
        sample_rows = options.get("sample_rows", 100)
        include_relationships = options.get("include_relationships", True)
        target_tables = options.get("tables")  # None = 全部表
        max_tables = options.get("max_tables", 50)

        # 1. 获取连接器
        connector = connector_manager.get_connector(
            datasource.type,
            datasource.config
        )

        if not connector:
            raise ValueError(f"Unsupported datasource type: {datasource.type}")

        # 2. 连接数据库
        connected = await connector.connect()
        if not connected:
            return {
                "success": False,
                "status": "failed",
                "error": "无法连接到数据库",
                "review": {
                    "required": True,
                    "reasons": ["connection_failed"],
                },
            }

        try:
            # 3. 获取表结构
            all_schemas = await connector.fetch_schemas()

            # 过滤目标表
            if target_tables:
                schemas = [s for s in all_schemas if s.table_name in target_tables]
            else:
                schemas = all_schemas[:max_tables]  # 限制表数量

            if not schemas:
                return {
                    "success": False,
                    "status": "failed",
                    "error": "未找到可分析的表",
                    "review": {
                        "required": True,
                        "reasons": ["no_tables_found"],
                    },
                }

            # 4. 为每个表采样数据
            tables_data = []
            for schema in schemas:
                try:
                    # 采样数据
                    preview = await connector.preview_data(
                        table_name=schema.table_name,
                        limit=sample_rows
                    )

                    # 构建表分析结果
                    table_analysis = {
                        "table_name": schema.table_name,
                        "display_name": schema.table_name,
                        "schema": self._convert_schema_to_analysis_format(schema),
                        "sample_data": preview.rows,
                        "row_count": preview.total_count,
                        "columns": self._analyze_columns(schema, preview.rows),
                        "primary_keys": [col.name for col in schema.columns if col.primary_key],
                    }

                    tables_data.append(table_analysis)

                except Exception as e:
                    logger.warning(f"Failed to analyze table {schema.table_name}: {e}")
                    continue

            # 5. 分析表关系（如果启用）
            relationships = []
            if include_relationships:
                relationships = await self._analyze_relationships(
                    connector, schemas
                )

            # 6. 构建分析结果
            analysis_result = {
                "success": True,
                "status": "completed",
                "source_type": "database",
                "datasource_type": datasource.type,
                "tables": tables_data,
                "relationships": relationships,
                "statistics": {
                    "total_tables": len(tables_data),
                    "total_columns": sum(len(t["columns"]) for t in tables_data),
                    "total_relationships": len(relationships),
                    "analyzed_tables": len(tables_data),
                    "available_tables": len(all_schemas),
                },
                "review": {
                    "required": False,  # 数据库 Schema 是确定的，不需要评审
                    "reasons": [],
                    "min_confidence": 1.0,
                },
            }

            return analysis_result

        finally:
            await connector.close()

    def _convert_schema_to_analysis_format(
        self,
        schema: TableSchema
    ) -> List[Dict[str, Any]]:
        """将连接器的 Schema 格式转换为分析格式"""
        columns = []
        for col in schema.columns:
            columns.append({
                "name": col.name,
                "data_type": col.data_type,
                "nullable": col.nullable,
                "primary_key": col.primary_key,
                "unique": col.unique,
                "default_value": col.default_value,
            })
        return columns

    def _analyze_columns(
        self,
        schema: TableSchema,
        sample_data: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """分析列的数据特征"""
        columns = []

        for col in schema.columns:
            col_name = col.name

            # 从采样数据中分析列特征
            values = [row.get(col_name) for row in sample_data if col_name in row]
            non_null_values = [v for v in values if v is not None]

            column_analysis = {
                "name": col_name,
                "data_type": col.data_type,
                "nullable": col.nullable,
                "primary_key": col.primary_key,
                "unique": col.unique,
                "sample_values": non_null_values[:5] if non_null_values else [],  # 前 5 个样本值
                "null_count": len(values) - len(non_null_values),
                "null_rate": (len(values) - len(non_null_values)) / len(values) if values else 0,
                "unique_count": len(set(str(v) for v in non_null_values)),
                "unique_rate": len(set(str(v) for v in non_null_values)) / len(non_null_values) if non_null_values else 0,
            }

            columns.append(column_analysis)

        return columns

    async def _analyze_relationships(
        self,
        connector: Any,
        schemas: List[TableSchema]
    ) -> List[Dict[str, Any]]:
        """分析表之间的关系（硬节点）

        基于规则推断候选关系，不包含 AI 评估：
        1. 外键约束（如果数据库支持）
        2. 命名模式推断（例如 user_id 指向 users 表）

        注意：置信度由知识提取模块的 AI 评估（软节点）
        """
        relationships = []

        # 构建表名索引
        table_names = {s.table_name for s in schemas}

        # 基于命名模式推断候选关系
        for schema in schemas:
            for col in schema.columns:
                col_name = col.name.lower()

                # 检测 _id 后缀模式
                if col_name.endswith("_id"):
                    # 提取可能的表名
                    potential_table = col_name[:-3]  # 移除 _id

                    # 尝试匹配表名（单数 → 复数）
                    for table_name in table_names:
                        if table_name.lower() == potential_table or \
                           table_name.lower() == potential_table + "s" or \
                           table_name.lower() == potential_table + "es":

                            relationships.append({
                                "from_table": schema.table_name,
                                "from_column": col.name,
                                "to_table": table_name,
                                "to_column": "id",  # 假设目标表的主键是 id
                                "relationship_type": "candidate_foreign_key",  # 候选关系
                                "inference_rule": "naming_pattern",
                                "inference_reason": f"Column name pattern: {col.name} → {table_name}.id",
                                "confidence": None,  # 由 AI 评估
                                "requires_ai_evaluation": True,  # 标记需要 AI 评估
                            })
                            break

        # TODO: 查询数据库的外键约束（需要连接器支持）
        # 如果连接器支持 fetch_foreign_keys 方法，可以获取真实的外键约束
        # 真实的外键约束可以标记为 "confirmed_foreign_key"，confidence = 1.0

        return relationships


# 全局实例
database_source_analysis_service = DatabaseSourceAnalysisService()

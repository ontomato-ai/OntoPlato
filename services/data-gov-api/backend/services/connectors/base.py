"""连接器基类与统一归一化工具。"""
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field, is_dataclass
from enum import Enum
from typing import Dict, List, Any, Optional, Union


# ============ 软节点数据类型（供 SmartExcel/SmartCSV 使用）============

@dataclass
class FormatDiagnosis:
    """格式诊断结果（SOFT 节点输出）"""
    encoding: str = "utf-8"
    delimiter: str = ","
    header_row: int = 0
    data_start_row: int = 1
    has_comment_lines: bool = False
    quote_char: str = '"'
    line_ending: str = "\n"
    confidence: float = 0.0
    reasoning: str = ""
    issues: List[str] = field(default_factory=list)
    retry_suggestion: Optional[str] = None


@dataclass
class InferredPK:
    """推断的主键"""
    field: str
    confidence: float
    reasoning: str = ""


@dataclass
class InferredFK:
    """推断的外键"""
    from_field: str
    to_table_hint: Optional[str] = None
    to_field_hint: Optional[str] = None
    confidence: float = 0.0
    reasoning: str = ""


@dataclass
class InferredEnum:
    """推断的枚举值"""
    field: str
    values: List[str] = field(default_factory=list)
    confidence: float = 0.0


@dataclass
class QualityIssue:
    """数据质量问题"""
    field: str
    issue: str  # high_null_rate | format_inconsistency | ...
    detail: str
    severity: str = "warning"  # warning | error


@dataclass
class SemanticInferResult:
    """语义推断结果（SOFT 节点输出）"""
    primary_key: Optional[InferredPK] = None
    foreign_keys: List[InferredFK] = field(default_factory=list)
    enums: List[InferredEnum] = field(default_factory=list)
    field_meanings: Dict[str, str] = field(default_factory=dict)
    quality_issues: List[QualityIssue] = field(default_factory=list)
    confidence: float = 0.0
    reasoning: str = ""


class ConnectorType(str, Enum):
    """连接器类型"""
    POLARDB = "polardb"
    MYSQL = "mysql"
    POSTGRESQL = "postgresql"
    ORACLE = "oracle"
    SQLSERVER = "sqlserver"
    EXCEL = "excel"
    CSV = "csv"
    JSON = "json"
    PARQUET = "parquet"
    SQL = "sql"
    M3 = "m3"
    REDIS = "redis"
    MONGODB = "mongodb"


@dataclass
class ConnectorConfig:
    """连接器配置"""
    connector_type: Union[ConnectorType, str]
    name: str
    description: str = ""
    host: Optional[str] = None
    port: Optional[int] = None
    database: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None
    file_path: Optional[str] = None
    file_encoding: str = "utf-8"
    extra_params: Dict[str, Any] = field(default_factory=dict)
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    created_by: Optional[int] = None

    def to_runtime_config(self) -> Dict[str, Any]:
        """转换为各连接器实现当前实际使用的 dict 配置。"""
        runtime_config: Dict[str, Any] = {}

        if self.host:
            runtime_config["host"] = self.host
        if self.port is not None:
            runtime_config["port"] = self.port
        if self.database:
            runtime_config["database"] = self.database
        if self.username:
            runtime_config["username"] = self.username
            runtime_config["user"] = self.username
        if self.password:
            runtime_config["password"] = self.password
        if self.file_path:
            runtime_config["file_path"] = self.file_path

        runtime_config["file_encoding"] = self.file_encoding
        runtime_config["encoding"] = self.file_encoding
        runtime_config.update(self.extra_params or {})
        return runtime_config


@dataclass
class TableSchema:
    """统一表结构数据模型"""
    table_name: str
    schema_name: Optional[str] = None
    table_ref: Optional[str] = None
    comment: str = ""
    columns: List[Dict[str, Any]] = field(default_factory=list)
    primary_key: Optional[str] = None
    foreign_keys: List[Dict[str, Any]] = field(default_factory=list)
    indexes: List[Dict[str, Any]] = field(default_factory=list)
    row_count: Optional[int] = None
    semantic_metadata: Dict[str, Any] = field(default_factory=dict)
    # 表的**稳定物理身份**（如 PostgreSQL `pg_class.oid`）。结构变更检测靠它把
    # "表改名"与"删表 + 建表"区分开：`RENAME TO` 不改 oid，删表重建会换 oid。
    # 与列级 `columns[].physical_id` 同一约定（PostgreSQL 用 `pg_attribute.attnum`）。
    physical_id: Optional[str] = None

    @property
    def table_comment(self) -> str:
        """兼容 ORM/旧调用中的 table_comment 字段名。"""
        return self.comment

    def to_record(self) -> Dict[str, Any]:
        """转成 API/持久化使用的 dict。"""
        return {
            "schema_name": self.schema_name,
            "table_name": self.table_name,
            "table_ref": self.table_ref or (f"{self.schema_name}.{self.table_name}" if self.schema_name else self.table_name),
            "comment": self.comment,
            "table_comment": self.comment,
            "physical_id": self.physical_id,
            "columns": self.columns,
            "primary_key": self.primary_key,
            "foreign_keys": self.foreign_keys,
            "indexes": self.indexes,
            "row_count": self.row_count,
            "semantic_metadata": self.semantic_metadata,
        }


@dataclass
class DataPreviewResult:
    """统一数据预览结果"""
    columns: List[str]
    rows: List[Dict[str, Any]]
    total_count: int
    has_more: bool


def normalize_connector_config(
    config: Union[ConnectorConfig, Dict[str, Any], Any]
) -> Dict[str, Any]:
    """把连接器配置统一收敛为 dict。"""
    if isinstance(config, ConnectorConfig):
        return config.to_runtime_config()
    if isinstance(config, dict):
        return config
    if is_dataclass(config):
        return asdict(config)
    if hasattr(config, "dict"):
        return config.dict()
    return dict(config or {})


def coerce_optional_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    """Convert form/API numeric values into connector-safe ints."""
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def declared_primary_key_from_columns(columns: Any) -> list[str]:
    """从列上的主键标记推出**表级主键**（保持来源列序）。

    关系型来源的主键在 DDL 里是"表级约束"，但各连接器解析后往往只落到列标记
    （`columns[].primary_key`）；而 `TableSchema.primary_key` 的唯一写入通道是
    `ConnectorTableSchema.primary_key`（`docs/lessons/bugs.md` 2026-09-16 条目、
    `docs/lessons/linked-changes.md`「主键口径与声明式主键同源」）。

    只标了列级主键的连接器必须调用它，否则来源声明的主键在落库时**静默丢失**：
    「身份就绪」永远给不出 `declared`、建模/发布侧拿不到来源身份。
    真机钉住（2026-10-15，MySQL `auto_scm_sample` 100 表 / 184 外键）：列级 100/100 有主键、
    表级 0/100 ⇒ 身份就绪 100 张表全部退化成 `sampled_source`（字典表样本不足连候选都没有）。
    """
    names: list[str] = []
    for column in columns or []:
        if not isinstance(column, dict):
            continue
        name = str(column.get("name") or column.get("column_name") or "").strip()
        if name and (column.get("primary_key") or column.get("is_primary_key")):
            if name not in names:
                names.append(name)
    return names


def normalize_table_schema(raw_schema: Any) -> Optional[TableSchema]:
    """把连接器返回的单表 schema 统一为 TableSchema。"""
    if raw_schema is None:
        return None

    if isinstance(raw_schema, TableSchema):
        return raw_schema

    if isinstance(raw_schema, dict):
        table_name = raw_schema.get("table_name")
        if not table_name:
            return None
        # 来源对象种类（table / view / materialized_view / partitioned_table）：
        # PostgreSQL 连接器写在 `semantic_metadata` 里，MySQL / Oracle / SQLServer / 达梦
        # 只写在**顶层** `source_object_kind`。归一化不合并的话，落库后就是空——
        # 预扫于是无法区分"这是视图"和"这是表"（2026-11-01 实测：全库 4688 张表只有
        # 21 张带标记，根因就在这里）。
        metadata = dict(raw_schema.get("semantic_metadata") or {})
        source_object_kind = str(raw_schema.get("source_object_kind") or "").strip().lower()
        if source_object_kind and not str(metadata.get("source_object_kind") or "").strip():
            metadata["source_object_kind"] = source_object_kind
        return TableSchema(
            table_name=table_name,
            schema_name=raw_schema.get("schema_name"),
            table_ref=raw_schema.get("table_ref") or (
                f"{raw_schema.get('schema_name')}.{table_name}" if raw_schema.get("schema_name") else table_name
            ),
            comment=raw_schema.get("comment") or raw_schema.get("table_comment", "") or "",
            columns=raw_schema.get("columns", []) or [],
            primary_key=raw_schema.get("primary_key"),
            foreign_keys=raw_schema.get("foreign_keys", []) or [],
            indexes=raw_schema.get("indexes", []) or [],
            row_count=raw_schema.get("row_count"),
            # 语义元数据必须原样保留：连接器把表的**稳定物理身份**
            # （PostgreSQL `pg_class.oid`）放在 ``semantic_metadata.physical_id``，
            # 结构变更检测依赖它把"表改名"与"删表 + 建表"区分开。此前这里静默丢弃，
            # 于是即便连接器给了身份，落库后也查不到。
            semantic_metadata=metadata,
            physical_id=str(
                raw_schema.get("physical_id") or raw_schema.get("table_id") or raw_schema.get("oid") or ""
            ) or None,
        )

    table_name = getattr(raw_schema, "table_name", None)
    if not table_name:
        return None

    return TableSchema(
        table_name=table_name,
        schema_name=getattr(raw_schema, "schema_name", None),
        table_ref=getattr(raw_schema, "table_ref", None) or (
            f"{getattr(raw_schema, 'schema_name', None)}.{table_name}" if getattr(raw_schema, "schema_name", None) else table_name
        ),
        comment=getattr(raw_schema, "comment", getattr(raw_schema, "table_comment", "")) or "",
        columns=getattr(raw_schema, "columns", []) or [],
        primary_key=getattr(raw_schema, "primary_key", None),
        foreign_keys=getattr(raw_schema, "foreign_keys", []) or [],
        indexes=getattr(raw_schema, "indexes", []) or [],
        row_count=getattr(raw_schema, "row_count", None),
        semantic_metadata=dict(getattr(raw_schema, "semantic_metadata", {}) or {}),
        physical_id=str(
            getattr(raw_schema, "physical_id", None)
            or (getattr(raw_schema, "semantic_metadata", {}) or {}).get("physical_id")
            or ""
        ) or None,
    )


def normalize_table_schemas(raw_schemas: Any) -> List[TableSchema]:
    """把连接器返回的表结构列表统一为 TableSchema 列表。"""
    if raw_schemas is None:
        return []
    if isinstance(raw_schemas, list):
        normalized = [normalize_table_schema(schema) for schema in raw_schemas]
        return [schema for schema in normalized if schema is not None]

    schema = normalize_table_schema(raw_schemas)
    return [schema] if schema is not None else []


def normalize_preview_result(
    raw_preview: Any,
    limit: Optional[int] = None,
) -> DataPreviewResult:
    """把连接器返回的预览数据统一为 DataPreviewResult。"""
    if isinstance(raw_preview, DataPreviewResult):
        rows = raw_preview.rows or []
        if rows and not isinstance(rows[0], dict):
            rows = [
                dict(zip(raw_preview.columns, row))
                for row in rows
            ]
        columns = raw_preview.columns or (list(rows[0].keys()) if rows else [])
        return DataPreviewResult(
            columns=columns,
            rows=rows,
            total_count=raw_preview.total_count,
            has_more=raw_preview.has_more,
        )

    if not raw_preview:
        return DataPreviewResult(columns=[], rows=[], total_count=0, has_more=False)

    if isinstance(raw_preview, list) and isinstance(raw_preview[0], dict):
        columns = list(raw_preview[0].keys())
        return DataPreviewResult(
            columns=columns,
            rows=raw_preview,
            total_count=len(raw_preview),
            has_more=bool(limit is not None and len(raw_preview) >= limit),
        )

    raise TypeError(f"Unsupported preview result type: {type(raw_preview)!r}")


class BaseConnector(ABC):
    """连接器基类"""

    # Writeback is opt-in per connector.  Read-only connectors inherit False
    # and therefore cannot be selected by ontology synthetic-data writeback.
    supports_writeback = False

    def __init__(self, config: Union[ConnectorConfig, Dict[str, Any], Any]):
        self.raw_config = config
        self.config = normalize_connector_config(config)

    @abstractmethod
    async def connect(self) -> bool:
        """测试连接"""
        pass

    @abstractmethod
    async def fetch_schemas(self) -> List[Any]:
        """拉取所有表结构，调用方需使用 normalize_table_schemas 归一化。"""
        pass

    @abstractmethod
    async def fetch_schema(self, table_name: str) -> Optional[Any]:
        """拉取单个表结构，调用方需使用 normalize_table_schema 归一化。"""
        pass

    @abstractmethod
    async def preview_data(
        self, table_name: str, limit: int = 100, offset: int = 0, filters: Optional[str] = None
    ) -> Any:
        """预览数据，调用方需使用 normalize_preview_result 归一化。"""
        pass

    @abstractmethod
    async def execute_query(
        self, query: str, params: tuple = None, limit: int = 1000
    ) -> List[Dict[str, Any]]:
        """执行查询"""
        pass

    async def write_rows(
        self,
        table_name: str,
        rows: List[Dict[str, Any]],
        *,
        mode: str = "append",
    ) -> Dict[str, Any]:
        """Write rows in a connector-owned transaction.

        Only connectors that explicitly opt in implement this method.  The
        default keeps every existing connector read-only by construction.
        """
        del table_name, rows, mode
        raise NotImplementedError("当前连接器只支持读取，不能写回数据")

    async def write_tables(
        self,
        tables: List[Dict[str, Any]],
        *,
        mode: str = "append",
    ) -> Dict[str, Any]:
        """Write multiple tables; opt-in connectors may make this atomic."""
        results = []
        for item in tables:
            results.append(
                await self.write_rows(
                    str(item.get("table_name") or ""),
                    list(item.get("rows") or []),
                    mode=mode,
                )
            )
        return {"tables": results}

    @abstractmethod
    async def close(self):
        """关闭连接"""
        pass

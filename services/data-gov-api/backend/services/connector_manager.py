"""连接器管理器 - 增强版"""
import inspect
import sys
import time
from typing import Dict, List, Type, Optional, Any, AsyncIterator

from app.config import settings
from app.log_config import get_logger
from services.api_sources.identity import (
    API_SOURCE_TYPE,
    LEGACY_API_SOURCE_TYPES,
    normalize_api_source_identity,
)
from services.connectors.base import (
    BaseConnector,
    ConnectorConfig,
    ConnectorType,
    DataPreviewResult,
    TableSchema,
    normalize_connector_config,
    normalize_preview_result,
    normalize_table_schema,
    normalize_table_schemas,
)
from services.source_capabilities import (
    NATIVE_CDC_CONNECTORS,
    NATIVE_CDC_MECHANISMS,
    RELATIONAL_CONNECTORS,
    normalize_database_type,
)

logger = get_logger(__name__)
plugin_manager = None

# ---------------------------------------------------------------------------
# 变更监测能力（单一事实源）
# ---------------------------------------------------------------------------
# 「哪种数据源支持哪种变更监测」过去散落在 API 门禁（_is_relational_sync_source）、
# 原生 CDC 探测（cdc_native.probe）和前端类型硬编码三处，于是接入弹框与变更策略
# 既说不清、又会给出做不到的选项（Oracle/达梦/SQL Server 能选 CDC 但认证必然失败）。
# 这里声明一次，随 GET /api/v1/data-access/connectors 一起下发，前后端共用。
#
# data_modes 取值：
#   cursor                 游标轮询（水位字段 + 稳定身份字段，需能力认证）
#   native_cdc             订阅数据库变更日志（仅 NATIVE_CDC_CONNECTORS，需探测认证）
#   scheduled_incremental  API 定时增量同步窗口（Checkpoint + 发布批次）
#   reparse                重新解析 / 托管编辑 / 重新导入对账（文件、文档、staging）
# schema_drift 口径与 app/api/data_access/schema.py::_is_schema_observable_source 一致
# （关系型同步源 + 文件托管 + API；文档源与 MongoDB/Redis 不参与结构变更扫描）。
CHANGE_MONITORING_DECLARED: Dict[str, Dict[str, Any]] = {
    "mysql": {"schema_drift": True, "data_modes": ["cursor", "native_cdc"]},
    "polardb": {"schema_drift": True, "data_modes": ["cursor", "native_cdc"]},
    "postgresql": {"schema_drift": True, "data_modes": ["cursor", "native_cdc"]},
    "oracle": {"schema_drift": True, "data_modes": ["cursor"]},
    "sqlserver": {"schema_drift": True, "data_modes": ["cursor"]},
    "dm": {"schema_drift": True, "data_modes": ["cursor"]},
    "mongodb": {"schema_drift": False, "data_modes": []},
    "redis": {"schema_drift": False, "data_modes": []},
    "excel": {"schema_drift": True, "data_modes": ["reparse"]},
    "csv": {"schema_drift": True, "data_modes": ["reparse"]},
    "tsv": {"schema_drift": True, "data_modes": ["reparse"]},
    "json": {"schema_drift": True, "data_modes": ["reparse"]},
    "parquet": {"schema_drift": True, "data_modes": ["reparse"]},
    "sql": {"schema_drift": True, "data_modes": ["reparse"]},
    "staging": {"schema_drift": True, "data_modes": ["reparse"]},
    "document_source": {"schema_drift": False, "data_modes": ["reparse"]},
    "http_api": {"schema_drift": True, "data_modes": ["scheduled_incremental"]},
    "api_source": {"schema_drift": True, "data_modes": ["scheduled_incremental"]},
}


def build_change_monitoring_capability(
    connector_type: str,
    *,
    capabilities: Optional[List[str]] = None,
    category: Optional[str] = None,
    relational_sync: bool = False,
    api_source: bool = False,
    local_structured: bool = False,
) -> Dict[str, Any]:
    """返回某数据源类型的变更监测能力块（唯一事实源）。

    ``relational_sync`` / ``api_source`` / ``local_structured`` 由调用方按**真实门禁**
    传入（见 ``ConnectorManager.get_change_monitoring_capability``），因此声明表漏了某个
    类型（例如插件新增的连接器）也不会承诺做不到的能力；派生字段同样不重复声明：

    - ``native_cdc_mechanism`` 取自 ``NATIVE_CDC_CONNECTORS/NATIVE_CDC_MECHANISMS``；
    - ``delete_events`` 只有原生 CDC 能拿到（游标轮询认证固定 ``delete_events=False``，
      删除只能靠全量同步对账）；
    - ``sample_writeback`` 取自连接器是否声明 ``writeback`` 能力（只读类型不显示写回开关）。
    """
    normalized = normalize_database_type(connector_type)
    declared = CHANGE_MONITORING_DECLARED.get(normalized)
    if declared is None:
        # 未登记的插件/新接入类型：按分类兜底，只承诺门禁真实成立的部分。
        if api_source or str(category or "").lower() == "api":
            declared = {"schema_drift": True, "data_modes": ["scheduled_incremental"]}
        elif str(category or "").lower() == "document":
            declared = {"schema_drift": False, "data_modes": ["reparse"]}
        elif local_structured or str(category or "").lower() == "file":
            declared = {"schema_drift": True, "data_modes": ["reparse"]}
        elif relational_sync:
            declared = {"schema_drift": True, "data_modes": ["cursor"]}
        else:
            declared = {"schema_drift": False, "data_modes": []}
    data_modes = [
        str(mode).strip().lower()
        for mode in (declared.get("data_modes") or [])
        if str(mode or "").strip()
    ]
    # 关系型同步源的真实门禁以 get_relational_sync_source_types 为准（含插件连接器）。
    if relational_sync and "cursor" not in data_modes:
        data_modes.append("cursor")
    if not relational_sync:
        data_modes = [mode for mode in data_modes if mode != "cursor"]
    if "native_cdc" in data_modes and normalized not in NATIVE_CDC_CONNECTORS:
        # 声明与实现不一致时以实现为准，避免 UI 承诺做不到的能力。
        logger.warning("连接器 %s 声明了 native_cdc 但未实现原生 CDC，已按不支持处理", normalized)
        data_modes = [mode for mode in data_modes if mode != "native_cdc"]
    schema_drift = bool(declared.get("schema_drift")) and str(category or "").lower() != "document"
    if relational_sync or api_source or local_structured:
        schema_drift = True
    normalized_capabilities = {
        str(item).strip().lower() for item in (capabilities or []) if str(item or "").strip()
    }
    return {
        "connector_type": normalized,
        "schema_drift": schema_drift,
        "data_modes": data_modes,
        "native_cdc_mechanism": NATIVE_CDC_MECHANISMS.get(normalized) if "native_cdc" in data_modes else None,
        "delete_events": "native_cdc" in data_modes,
        "sample_writeback": "writeback" in normalized_capabilities,
        "native_cdc_connectors": sorted(NATIVE_CDC_CONNECTORS),
        "cursor_connectors": sorted(RELATIONAL_CONNECTORS),
    }


def _get_plugin_manager():
    """Load optional plugin extensions without blocking file workers.

    Built-in file connectors do not require the plugin package.  A missing or
    temporarily unavailable plugin mount must therefore not prevent Celery
    from importing the connector manager at all.
    """
    global plugin_manager
    if plugin_manager is not None:
        return plugin_manager
    try:
        from plugins import plugin_manager as loaded_manager
    except ModuleNotFoundError as exc:
        if exc.name != "plugins":
            raise
        logger.warning("Plugin runtime is unavailable; continuing with built-in connectors")
        return None
    plugin_manager = loaded_manager
    return plugin_manager


class ConnectorManager:
    """连接器管理器"""

    _CONNECTOR_META: Dict[str, Dict[str, Any]] = {
        "mysql": {
            "label": "MySQL",
            "category": "database",
            "capabilities": ["schema", "preview", "test", "source_analysis", "knowledge_extraction", "writeback"]
        },
        "polardb": {
            "label": "PolarDB",
            "category": "database",
            "capabilities": ["schema", "preview", "test", "source_analysis", "knowledge_extraction", "writeback"]
        },
        "postgresql": {
            "label": "PostgreSQL",
            "category": "database",
            "capabilities": ["schema", "preview", "test", "source_analysis", "knowledge_extraction", "writeback"]
        },
        "oracle": {
            "label": "Oracle",
            "category": "database",
            "capabilities": ["schema", "preview", "test", "source_analysis", "knowledge_extraction"]
        },
        "sqlserver": {
            "label": "SQL Server",
            "category": "database",
            "capabilities": ["schema", "preview", "test", "source_analysis", "knowledge_extraction"]
        },
        "mongodb": {
            "label": "MongoDB",
            "category": "database",
            "capabilities": ["schema", "preview", "test"]
        },
        "redis": {
            "label": "Redis",
            "category": "database",
            "capabilities": ["schema", "preview", "test"]
        },
        "excel": {
            "label": "Excel",
            "category": "file",
            "capabilities": ["schema", "preview", "test", "source_analysis", "knowledge_extraction"]
        },
        "csv": {
            "label": "CSV",
            "category": "file",
            "capabilities": ["schema", "preview", "test", "source_analysis", "knowledge_extraction"]
        },
        "json": {
            "label": "JSON",
            "category": "file",
            "capabilities": ["schema", "preview", "test", "source_analysis", "knowledge_extraction"]
        },
        "parquet": {
            "label": "Parquet",
            "category": "file",
            "capabilities": ["schema", "preview", "test", "source_analysis", "knowledge_extraction"]
        },
        "sql": {
            "label": "SQL",
            "category": "file",
            "capabilities": ["schema", "preview", "test", "source_analysis", "knowledge_extraction"]
        },
        "document_source": {
            "label": "文档型建模源",
            "category": "document",
            "capabilities": ["upload", "parse", "knowledge_extraction", "ontology_modeling"]
        },
        "http_api": {
            "label": "API 接口",
            "category": "api",
            "capabilities": [
                "test", "discover", "schema", "preview", "snapshot_read",
                "incremental_read",
            ],
            "sync_supported": True,
            "form_schema": {
                "fields": [
                    {
                        "key": "protocol",
                        "label": "接口协议",
                        "control": "select",
                        "required": True,
                        "default": "rest_json",
                        "options": [
                            {"label": "REST / JSON", "value": "rest_json"},
                        ],
                    },
                    {
                        "key": "timeout",
                        "label": "请求超时（秒）",
                        "control": "number",
                        "required": False,
                        "default": 30,
                    },
                ]
            },
        },
    }

    def __init__(self):
        self._connectors: Dict[str, Type[BaseConnector]] = {}
        self._instances: Dict[str, BaseConnector] = {}  # 缓存的连接实例
        self._plugin_connector_types: Dict[str, set[str]] = {}
        self._last_plugin_refresh_at = 0.0
        
        # 注册默认连接器
        self._register_default_connectors()
        self._register_plugin_connectors()

    def _register_default_connectors(self):
        """注册默认连接器（延迟导入避免启动时依赖缺失）"""
        try:
            from services.connectors.polardb import PolarDBConnector
            self.register(ConnectorType.POLARDB.value, PolarDBConnector)
        except ImportError:
            pass
        try:
            from services.connectors.mysql import MySQLConnector
            self.register(ConnectorType.MYSQL.value, MySQLConnector)
        except ImportError:
            pass
        try:
            from services.connectors.postgresql import PostgreSQLConnector
            self.register(ConnectorType.POSTGRESQL.value, PostgreSQLConnector)
        except ImportError:
            pass
        try:
            from services.connectors.oracle import OracleConnector
            self.register(ConnectorType.ORACLE.value, OracleConnector)
        except ImportError:
            pass
        try:
            from services.connectors.sqlserver import SQLServerConnector, get_sqlserver_driver_status
            sqlserver_driver_status = get_sqlserver_driver_status()
            sqlserver_meta = {
                "database_like": True,
                "sync_supported": True,
                "default_port": 1433,
                # 驱动口径：本分支 2026-09-24 用户拍板改 pymssql（wheel 自带静态 FreeTDS/SSL），
                # 不再依赖 pyodbc + unixODBC + Microsoft ODBC Driver 18。
                "driver": "pymssql + FreeTDS",
                "driver_status": "available" if sqlserver_driver_status["installed"] else "unavailable",
                "driver_detail": sqlserver_driver_status,
                "form_schema": {
                    "layout": "grid",
                    "fields": [
                        {"key": "host", "label": "主机地址", "control": "input", "required": True},
                        {"key": "port", "label": "端口", "control": "number", "required": True, "default": 1433},
                        {"key": "database", "label": "数据库", "control": "input", "required": True},
                        {"key": "schema", "label": "Schema", "control": "input", "required": False, "default": "dbo"},
                        {"key": "username", "label": "用户名", "control": "input", "required": True},
                        {"key": "password", "label": "密码", "control": "password", "required": True, "secret": True, "write_only": True},
                        # 不再提供「ODBC 驱动」输入（无意义字段会误导用户去装 msodbcsql18）。
                        {"key": "encrypt", "label": "加密连接", "control": "select", "required": False, "default": "no", "options": [{"label": "启用", "value": "yes"}, {"label": "关闭", "value": "no"}]},
                        {"key": "trust_server_certificate", "label": "信任服务器证书", "control": "boolean", "required": False, "default": True},
                    ],
                },
            }
            if sqlserver_driver_status["installed"]:
                self.register(
                    ConnectorType.SQLSERVER.value,
                    SQLServerConnector,
                    meta=sqlserver_meta,
                )
            else:
                self._CONNECTOR_META[ConnectorType.SQLSERVER.value].update(sqlserver_meta)
        except ImportError:
            pass
        try:
            from services.connectors.redis import RedisConnector
            self.register(ConnectorType.REDIS.value, RedisConnector)
        except ImportError:
            pass
        try:
            from services.connectors.mongodb import MongoDBConnector
            self.register(ConnectorType.MONGODB.value, MongoDBConnector)
        except ImportError:
            pass
        try:
            from services.connectors.json_connector import JSONConnector
            self.register(ConnectorType.JSON.value, JSONConnector)
        except ImportError:
            pass
        try:
            from services.connectors.parquet_connector import ParquetConnector
            self.register(ConnectorType.PARQUET.value, ParquetConnector)
        except ImportError:
            pass
        try:
            from services.connectors.smart_excel import SmartExcelConnector
            self.register(ConnectorType.EXCEL.value, SmartExcelConnector)
        except ImportError:
            pass
        try:
            from services.connectors.smart_csv import SmartCSVConnector
            self.register(ConnectorType.CSV.value, SmartCSVConnector)
        except ImportError:
            pass
        try:
            from services.connectors.smart_sql import SmartSQLConnector
            self.register(ConnectorType.SQL.value, SmartSQLConnector)
        except ImportError:
            pass
        try:
            from services.connectors.http_api import HttpApiConnector
            self.register(API_SOURCE_TYPE, HttpApiConnector)
        except ImportError as exc:
            logger.warning("Generic HTTP API connector is unavailable: %s", exc)

    def _register_plugin_connectors(self):
        """注册插件贡献的数据源连接器。"""
        self.sync_plugin_connectors()

    def sync_plugin_connectors(self):
        """同步当前已启用插件贡献的数据源连接器。"""
        manager = _get_plugin_manager()
        if manager is not None:
            manager.refresh_external_plugins()
        connectors_by_plugin = (
            manager.connector_extensions_by_plugin() if manager is not None else {}
        )
        active_plugin_names = set(connectors_by_plugin.keys())

        for plugin_name in list(self._plugin_connector_types.keys()):
            if plugin_name not in active_plugin_names:
                self.unregister_plugin_connectors(plugin_name)

        for plugin_name, extensions in connectors_by_plugin.items():
            for extension in extensions:
                self.register(
                    extension.type,
                    extension.connector_class,
                    meta={
                        "label": extension.label,
                        "category": extension.category,
                        "capabilities": extension.capabilities,
                        "sync_supported": extension.sync_supported,
                        "database_like": extension.database_like,
                        "form_schema": extension.form_schema,
                        **dict(extension.metadata or {}),
                    },
                )
                self._plugin_connector_types.setdefault(plugin_name, set()).add(str(extension.type).lower())

    def unregister_plugin_connectors(self, plugin_name: str):
        """移除某个插件贡献的数据源连接器。"""
        for connector_type in self._plugin_connector_types.pop(plugin_name, set()):
            self._connectors.pop(connector_type, None)
            self._CONNECTOR_META.pop(connector_type, None)
            logger.info("Unregistered plugin connector: %s (%s)", connector_type, plugin_name)
        self._refresh_datasource_type_sets()
        self._last_plugin_refresh_at = time.monotonic()

    def refresh_plugin_connectors_if_stale(self, max_age_seconds: float = 5.0) -> None:
        """Make uploaded connectors visible in long-running worker processes."""
        if time.monotonic() - self._last_plugin_refresh_at < max(0.0, max_age_seconds):
            return
        self.sync_plugin_connectors()

    def register_plugin_connectors(self, plugin_name: str):
        """立即注册某个插件贡献的数据源连接器。"""
        manager = _get_plugin_manager()
        if manager is None:
            return
        for extension in manager.connector_extensions_by_plugin().get(plugin_name, []):
            self.register(
                extension.type,
                extension.connector_class,
                meta={
                    "label": extension.label,
                    "category": extension.category,
                    "capabilities": extension.capabilities,
                    "sync_supported": extension.sync_supported,
                    "database_like": extension.database_like,
                    "form_schema": extension.form_schema,
                    **dict(extension.metadata or {}),
                },
            )
            self._plugin_connector_types.setdefault(plugin_name, set()).add(str(extension.type).lower())
        self._refresh_datasource_type_sets()

    def _refresh_datasource_type_sets(self):
        """Keep imported datasource classification sets aligned after hot plugin changes."""
        datasource_types = sys.modules.get("services.datasource_types")
        if datasource_types is None:
            return
        relational = getattr(datasource_types, "RELATIONAL_SYNC_SOURCE_TYPES", None)
        database = getattr(datasource_types, "DATABASE_SOURCE_TYPES", None)
        api = getattr(datasource_types, "API_SOURCE_TYPES", None)
        online_structured = getattr(datasource_types, "ONLINE_STRUCTURED_SOURCE_TYPES", None)
        if isinstance(relational, set):
            relational.clear()
            relational.update(self.get_relational_sync_source_types())
        if isinstance(database, set):
            database.clear()
            database.update(self.get_database_source_types())
        if isinstance(api, set):
            api.clear()
            api.update(self.get_api_source_types())
            api.update(LEGACY_API_SOURCE_TYPES)
        if isinstance(online_structured, set):
            online_structured.clear()
            online_structured.update(self.get_online_structured_source_types())
            online_structured.update(LEGACY_API_SOURCE_TYPES)

    def register(
        self,
        connector_type: str,
        connector_class: Type[BaseConnector],
        meta: Optional[Dict[str, Any]] = None,
    ):
        """注册连接器"""
        connector_type = str(connector_type).lower()
        self._connectors[connector_type] = connector_class
        if meta:
            existing = dict(self._CONNECTOR_META.get(connector_type, {}))
            existing.update(meta)
            self._CONNECTOR_META[connector_type] = existing
        logger.info(f"Registered connector: {connector_type}")

    def get_connector_class(self, connector_type: str) -> Optional[Type[BaseConnector]]:
        """获取连接器类"""
        normalized = str(connector_type or "").strip().lower()
        if normalized == "tsv":
            normalized = "csv"
        # Provider keys are not connector identities.  Legacy callers must
        # normalize their datasource record before asking for a class.
        if normalized != API_SOURCE_TYPE and normalized in LEGACY_API_SOURCE_TYPES:
            return None
        meta = self._CONNECTOR_META.get(normalized) or {}
        if normalized != API_SOURCE_TYPE and (
            str(meta.get("category") or "").strip().lower() == "api"
            or meta.get("provider_only")
            or str(meta.get("provider_key") or "").strip()
        ):
            return None
        connector_class = self._connectors.get(normalized)
        if connector_class is None:
            self.sync_plugin_connectors()
            connector_class = self._connectors.get(normalized)
        return connector_class

    def get_connector(self, connector_type: str, config: Any) -> BaseConnector:
        """创建连接器实例

        Args:
            connector_type: 连接器类型字符串
            config: 连接配置，支持 Dict[str, Any] 或 ConnectorConfig
        """
        requested_type = str(connector_type or "").strip().lower()
        connector_type, normalized_config = normalize_api_source_identity(
            requested_type,
            normalize_connector_config(config),
        )
        if connector_type == "tsv":
            connector_type = "csv"
            normalized_config = dict(normalized_config)
            normalized_config.setdefault("delimiter", "\t")
        connector_class = self.get_connector_class(connector_type)
        if not connector_class:
            raise ValueError(f"Unknown connector type: {requested_type}")
        runtime_config = normalized_config

        # Docker 容器内部：将 localhost/127.0.0.1 转换为 host.docker.internal
        import os
        if os.getenv("DOCKER_CONTAINER") == "true" or os.path.exists("/.dockerenv"):
            host = runtime_config.get("host", "")
            if host in ("localhost", "127.0.0.1"):
                runtime_config["host"] = "host.docker.internal"

        return connector_class(runtime_config)

    async def test_connection(self, config: ConnectorConfig) -> Dict[str, Any]:
        """测试连接"""
        try:
            connector_type = getattr(config.connector_type, "value", config.connector_type)
            connector = self.get_connector(connector_type, config)
            success = await connector.connect()
            
            if success:
                await connector.close()
                return {
                    "success": True,
                    "message": "Connection successful"
                }
            else:
                return {
                    "success": False,
                    "message": "Connection failed"
                }
                
        except Exception as e:
            return {
                "success": False,
                "message": str(e)
            }

    async def fetch_schemas(self, config: ConnectorConfig) -> List[TableSchema]:
        """获取表结构列表"""
        connector_type = getattr(config.connector_type, "value", config.connector_type)
        connector = self.get_connector(connector_type, config)
        try:
            await connector.connect()
            schemas = await connector.fetch_schemas()
            return normalize_table_schemas(schemas)
        finally:
            await connector.close()

    async def fetch_schema(self, config: ConnectorConfig, table_name: str) -> Optional[TableSchema]:
        """获取单个表结构"""
        connector_type = getattr(config.connector_type, "value", config.connector_type)
        connector = self.get_connector(connector_type, config)
        try:
            await connector.connect()
            return normalize_table_schema(await connector.fetch_schema(table_name))
        finally:
            await connector.close()

    async def preview_data(
        self,
        config: ConnectorConfig,
        table_name: str,
        columns: Optional[List[str]] = None,
        limit: int = 100,
        offset: int = 0
    ) -> DataPreviewResult:
        """预览数据"""
        connector_type = getattr(config.connector_type, "value", config.connector_type)
        connector = self.get_connector(connector_type, config)
        try:
            await connector.connect()
            preview_signature = inspect.signature(connector.preview_data)
            if "columns" in preview_signature.parameters:
                raw_preview = await connector.preview_data(
                    table_name=table_name,
                    columns=columns,
                    limit=limit,
                    offset=offset,
                )
            else:
                raw_preview = await connector.preview_data(
                    table_name=table_name,
                    limit=limit,
                    offset=offset,
                )
            return normalize_preview_result(raw_preview, limit=limit)
        finally:
            await connector.close()

    def get_disabled_connector_types(self) -> set[str]:
        """现场显式停用的数据源类型（``DISABLED_DATASOURCE_TYPES``）。

        内置连接器（mysql / postgresql / mongodb / redis …）随平台发布。以前现场要裁掉
        某一类（比如用不到 MongoDB、Redis），只能改代码重新打包。这里给一个部署级开关：
        停用的类型既不出现在「新增数据源」的下拉里，也不参与同步来源判定。
        """
        raw = str(getattr(settings, "DISABLED_DATASOURCE_TYPES", "") or "").strip()
        if not raw:
            return set()
        return {
            normalize_database_type(item.strip())
            for item in raw.split(",")
            if item.strip()
        }

    def list_connector_types(self) -> List[Dict[str, Any]]:
        """列出已注册的连接器类型与元数据。"""
        connector_types = []
        disabled = self.get_disabled_connector_types()
        # Keep declared connector types visible even when an optional driver
        # is unavailable. The support matrix must distinguish "known but
        # unavailable" from "unknown", rather than hiding a database family.
        visible_types = set(self._connectors.keys()) | set(self._CONNECTOR_META.keys()) | {"document_source"}
        visible_types -= disabled
        for connector_type in sorted(visible_types):
            meta = self._CONNECTOR_META.get(connector_type, {})
            if meta.get("provider_only"):
                continue
            # API providers are instances of the single http_api connector.
            # A provider-shaped plugin must contribute through the provider
            # registry; exposing its concrete key here creates a UI option
            # that the create route intentionally rejects.
            if connector_type != API_SOURCE_TYPE and (
                str(meta.get("category") or "").strip().lower() == "api"
                or meta.get("provider_only")
                or str(meta.get("provider_key") or "").strip()
            ):
                continue
            item = {
                "type": connector_type,
                "name": meta.get("label", connector_type.upper()),
                "category": meta.get("category", "other"),
                "capabilities": meta.get("capabilities", ["test"]),
                "driver_status": "available" if connector_type in self._connectors else "unavailable",
                # 变更监测能力（单一事实源，接入弹框与变更策略共用）
                "change_monitoring": self.get_change_monitoring_capability(connector_type),
            }
            for key in (
                "driver",
                "driver_status",
                "default_port",
                "form_schema",
                "sync_supported",
                "database_like",
                "provider_key",
                "provider_version",
                "driver_detail",
            ):
                if key in meta:
                    item[key] = meta[key]
            if connector_type == API_SOURCE_TYPE:
                item["providers"] = []
            connector_types.append(item)
        return connector_types

    def get_connector_capabilities(self, connector_type: str) -> set[str]:
        """Return the declared capabilities for one source type."""
        normalized = str(connector_type or "").strip().lower()
        if normalized == "staging":
            # 托管表通过本地持久化结构和行提供读取，不是可创建的连接器类型。
            return {"schema", "preview"}
        if normalized in LEGACY_API_SOURCE_TYPES:
            normalized = API_SOURCE_TYPE
        if not normalized:
            return set()
        meta = self._CONNECTOR_META.get(normalized)
        if isinstance(meta, dict):
            return {
                str(item).strip().lower()
                for item in (meta.get("capabilities") or [])
                if str(item or "").strip()
            }
        for item in self.list_connector_types():
            if str(item.get("type") or "").strip().lower() != normalized:
                continue
            return {
                str(value).strip().lower()
                for value in (item.get("capabilities") or [])
                if str(value or "").strip()
            }
        return set()

    def get_change_monitoring_capability(self, connector_type: str) -> Dict[str, Any]:
        """返回某数据源类型的变更监测能力块（含 staging 等无连接器元数据的类型）。

        真实门禁由本管理器给出：关系型同步源集合、API 源集合、文件/托管结构化集合，
        所以插件新增的连接器也不会被漏掉或多承诺。
        """
        normalized = normalize_database_type(connector_type)
        meta = self._CONNECTOR_META.get(normalized, {})
        category = str(meta.get("category") or "").lower()
        return build_change_monitoring_capability(
            normalized,
            capabilities=meta.get("capabilities"),
            category=category,
            relational_sync=normalized in self.get_relational_sync_source_types(),
            api_source=(
                normalized in self.get_api_source_types()
                or normalized in LEGACY_API_SOURCE_TYPES
                or category == "api"
            ),
            local_structured=(category == "file" or normalized in {"staging", "tsv"}),
        )

    def get_connector_support_matrix(self) -> Dict[str, Any]:
        """返回前后端共享的连接器支持矩阵。"""
        connectors = self.list_connector_types()
        return {
            "connectors": connectors,
            "categories": {
                "database": "数据库",
                "file": "文件",
                "document": "文档",
                "api": "API 接口",
                "integration": "集成",
                "other": "其他",
            },
            "api_providers": [],
        }

    def get_database_source_types(self) -> set[str]:
        """Return connector types that should be handled as live database sources."""
        return {
            connector_type
            for connector_type, meta in self._CONNECTOR_META.items()
            if meta.get("database_like")
            or (meta.get("category") == "database" and connector_type != "redis")
        } & set(self._connectors.keys()) - self.get_disabled_connector_types()

    def get_api_source_types(self) -> set[str]:
        """Return registered connector types backed by an online API provider.

        API sources deliberately remain separate from database sources: callers
        use this classification to select live resource semantics without
        accidentally applying database host/schema or relational-sync rules.
        ``http_api`` is the only API connector identity. Provider-specific
        adapters are registered in the API provider catalog and never become
        top-level datasource types. Legacy provider names remain read-only
        aliases and are not promoted back to connector identities.
        """
        return {
            connector_type
            for connector_type, meta in self._CONNECTOR_META.items()
            if connector_type == API_SOURCE_TYPE
            and not meta.get("provider_only")
        } & set(self._connectors.keys())

    def get_online_structured_source_types(self) -> set[str]:
        """Return live structured sources (databases plus API providers)."""
        return self.get_database_source_types() | self.get_api_source_types()

    def get_relational_sync_source_types(self) -> set[str]:
        """Return database connector types that support relational sync flows."""
        legacy_sync_types = {"mysql", "polardb", "postgresql", "oracle", "sqlserver"}
        return {
            connector_type
            for connector_type in self.get_database_source_types()
            if self._CONNECTOR_META.get(connector_type, {}).get("sync_supported") is True
            or connector_type in legacy_sync_types
        }


# 全局连接器管理器实例
connector_manager = ConnectorManager()

"""Shared datasource type classification.

These sets define storage/read semantics only. They do not route Harness
intent or constrain what the Agent may decide to do.
"""
from __future__ import annotations

from services.api_sources.identity import API_SOURCE_TYPE, LEGACY_API_SOURCE_TYPES
from services.connector_manager import connector_manager

RELATIONAL_SYNC_SOURCE_TYPES = connector_manager.get_relational_sync_source_types()
DATABASE_SOURCE_TYPES = connector_manager.get_database_source_types() | {"sqlserver"}
_DATASOURCE_TYPE_ALIASES = {
    "postgres": "postgresql",
    "pgsql": "postgresql",
    "mssql": "sqlserver",
    "sql_server": "sqlserver",
    "sql-server": "sqlserver",
}


def normalize_datasource_type(value: object) -> str:
    """Return the connector registry's canonical name for a user/AI alias."""
    key = str(value or "").strip().lower()
    return _DATASOURCE_TYPE_ALIASES.get(key, key)


API_SOURCE_TYPES = connector_manager.get_api_source_types() | set(LEGACY_API_SOURCE_TYPES)
ONLINE_STRUCTURED_SOURCE_TYPES = DATABASE_SOURCE_TYPES | API_SOURCE_TYPES
FILE_SOURCE_TYPES = {"excel", "csv", "json", "parquet", "tsv", "sql"}
LOCAL_STRUCTURED_SOURCE_TYPES = FILE_SOURCE_TYPES | {"staging"}
DOCUMENT_SOURCE_TYPES = {"document_source"}

# 关系「跨跳」上下文的数据面可读性（2026-10-15）：连接条件里出现「两条边都不含驱动表」
# 时，执行期需要数据面按连接键补一次 JOIN。平台只对这两类来源有这条通路——
# 在线关系型走 POST /data-access/internal/source-rows/{id}/relation-contexts/stream（源库只读下推），
# 平台持久化来源（文件/staging/SQL 数据集）走 data_sync_source_rows_v1。
# api_source / document_source / mongodb / redis 都没有 ⇒ 判定「不可解析」，保持阻断。
RELATION_CONTEXT_SOURCE_TYPES = DATABASE_SOURCE_TYPES | LOCAL_STRUCTURED_SOURCE_TYPES

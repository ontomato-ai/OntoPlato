"""Capability certification for source observation and incremental reads."""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Mapping


class CapabilityContractError(ValueError):
    """A source has not proved the capability requested by a policy."""


DATABASE_ALIASES = {
    "polardb-x": "polardb",
    "polar-db": "polardb",
    "sql_server": "sqlserver",
    "sql-server": "sqlserver",
    "dm8": "dm",
    "dameng": "dm",
}
RELATIONAL_CONNECTORS = frozenset({"mysql", "polardb", "postgresql", "oracle", "sqlserver", "dm"})

# 原生 CDC（订阅数据库变更日志）目前只实现这三类，并且这里是**唯一事实源**：
# 连接器能力矩阵（services/connector_manager.py 的 change_monitoring 块）、原生 CDC 探测
# （services/cdc_native/probe.py）与认证（本模块 certify_native_cdc）都从这里取，
# 不要再各自写一份类型分支——历史上「UI 让 Oracle/达梦/SQL Server 选 CDC、认证必然失败」
# 就是各写一份造成的（2026-09-24 登记）。
NATIVE_CDC_CONNECTORS = frozenset({"mysql", "polardb", "postgresql"})
NATIVE_CDC_MECHANISMS = {
    "mysql": "binlog",
    "polardb": "binlog",
    "postgresql": "logical_replication",
}


def normalize_database_type(value: str) -> str:
    normalized = str(value or "").strip().lower().replace(" ", "")
    return DATABASE_ALIASES.get(normalized, normalized)


@dataclass(frozen=True)
class CapabilityReport:
    connector_type: str
    schema_discovery: bool = False
    schema_history: bool = False
    native_cdc: bool = False
    cursor_incremental: bool = False
    stable_identity: bool = False
    delete_events: bool = False
    transaction_position: bool = False
    writeback: bool = False
    delete_target: bool = False
    automatic_mode: str = "schema_only"
    certification_context: dict[str, Any] | None = None
    blocked_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def build_cursor_contract(config: Mapping[str, Any]) -> dict[str, Any]:
    watermark = str(config.get("watermark_field") or config.get("updated_at_field") or "").strip()
    keys = [str(value).strip() for value in config.get("stable_key_fields") or config.get("primary_key_fields") or [] if str(value).strip()]
    if not watermark:
        raise CapabilityContractError("cursor 增量必须配置 watermark_field")
    if not keys:
        raise CapabilityContractError("cursor 增量必须配置 stable_key_fields")
    return {
        "mode": "cursor",
        "watermark_field": watermark,
        "stable_key_fields": keys,
        "overlap_seconds": max(0, int(config.get("overlap_seconds") or 300)),
        "safety_delay_seconds": max(0, int(config.get("safety_delay_seconds") or 60)),
    }


def certify_capabilities(connector_type: str, *, declared: Mapping[str, Any], context: Mapping[str, Any] | None = None) -> dict[str, Any]:
    normalized = normalize_database_type(connector_type)
    raw = {str(key).strip().lower(): bool(value) for key, value in (declared or {}).items()}
    report = CapabilityReport(
        connector_type=normalized,
        schema_discovery=raw.get("schema_discovery", raw.get("schema", False)),
        schema_history=raw.get("schema_history", False),
        native_cdc=raw.get("native_cdc", False),
        cursor_incremental=raw.get("cursor_incremental", raw.get("incremental", False)),
        stable_identity=raw.get("stable_identity", False),
        delete_events=raw.get("delete_events", False),
        transaction_position=raw.get("transaction_position", False),
        writeback=raw.get("writeback", False),
        delete_target=raw.get("delete_target", False),
        certification_context=dict(context or {}),
    )
    if report.native_cdc and not report.transaction_position:
        report = CapabilityReport(**{**report.to_dict(), "native_cdc": False, "blocked_reason": "native_cdc_missing_transaction_position"})
    if report.native_cdc:
        mode = "native_cdc"
    elif report.cursor_incremental and report.stable_identity:
        mode = "cursor_only"
    else:
        mode = "schema_only"
    values = {**report.to_dict(), "automatic_mode": mode}
    return values


def invalidate_capability_report(report: Mapping[str, Any], reason: str) -> dict[str, Any]:
    values = dict(report or {})
    values.update({
        "incremental_certified": False,
        "automatic_mode": "schema_only",
        "blocked_reason": str(reason),
        "certification_stale_reason": str(reason),
    })
    return values


def certify_relational_cursor_schema(
    connector_type: str,
    *,
    schemas: list[Any],
    selected_tables: list[str],
    watermark_field: str,
    stable_key_fields: list[str],
) -> dict[str, Any]:
    """Certify a cursor contract against metadata read from the live source."""
    normalized_type = normalize_database_type(connector_type)
    if normalized_type not in RELATIONAL_CONNECTORS:
        raise CapabilityContractError(f"不支持关系型增量能力认证: {normalized_type or 'unknown'}")
    contract = build_cursor_contract({
        "watermark_field": watermark_field,
        "stable_key_fields": stable_key_fields,
    })
    table_columns: dict[str, set[str]] = {}
    for schema in schemas or []:
        if isinstance(schema, Mapping):
            names = [schema.get("table_ref"), schema.get("table_name")]
            columns = schema.get("columns") or []
        else:
            names = [getattr(schema, "table_ref", None), getattr(schema, "table_name", None)]
            columns = getattr(schema, "columns", None) or []
        column_names = {
            str(item.get("name") or item.get("column_name") or "").strip()
            for item in columns
            if isinstance(item, Mapping) and str(item.get("name") or item.get("column_name") or "").strip()
        }
        for name in names:
            if str(name or "").strip():
                table_columns[str(name).strip()] = column_names
    selected = [str(value).strip() for value in selected_tables or [] if str(value).strip()]
    if not selected:
        raise CapabilityContractError("能力认证必须显式选择监测表")
    required_fields = {contract["watermark_field"], *contract["stable_key_fields"]}
    missing: dict[str, list[str]] = {}
    for table in selected:
        columns = table_columns.get(table)
        if columns is None:
            missing[table] = ["<table_not_found>"]
            continue
        absent = sorted(required_fields - columns)
        if absent:
            missing[table] = absent
    if missing:
        raise CapabilityContractError(f"监测表缺少增量字段: {missing}")
    return certify_capabilities(
        normalized_type,
        declared={
            "schema_discovery": True,
            "schema_history": True,
            "cursor_incremental": True,
            "stable_identity": True,
            "native_cdc": False,
            "delete_events": False,
            "transaction_position": False,
        },
        context={"tables": selected, **contract},
    )


def certify_native_cdc(connector_type: str, *, probe: Mapping[str, Any]) -> dict[str, Any]:
    """Certify a native CDC capability from a live probe result.

    ``probe`` is produced by the async probe helpers (``services.cdc_native.probe``)
    against a live source and carries dialect-specific facts.  This function is
    intentionally pure so the contract is directly unit-testable: it validates
    the preconditions and delegates the mode decision to ``certify_capabilities``.
    """
    normalized_type = normalize_database_type(connector_type)
    if normalized_type not in RELATIONAL_CONNECTORS:
        raise CapabilityContractError(f"不支持原生 CDC 能力认证: {normalized_type or 'unknown'}")
    if not probe.get("available"):
        raise CapabilityContractError(str(probe.get("blocked_reason") or "原生 CDC 未就绪"))
    if normalized_type not in NATIVE_CDC_CONNECTORS:
        raise CapabilityContractError(f"当前暂不支持 {normalized_type} 的原生 CDC 能力认证")
    if normalized_type == "postgresql":
        return _certify_postgres_logical(normalized_type, probe)
    return _certify_mysql_binlog(normalized_type, probe)


def _certify_mysql_binlog(normalized_type: str, probe: Mapping[str, Any]) -> dict[str, Any]:
    if probe.get("binlog_format") != "ROW":
        raise CapabilityContractError("MySQL binlog 必须开启且 binlog_format=ROW 才能原生捕获行级变更")
    if probe.get("binlog_row_image") != "FULL":
        raise CapabilityContractError("MySQL binlog_row_image 必须为 FULL 才能捕获更新前后完整镜像")
    if not probe.get("replication_granted"):
        raise CapabilityContractError("数据库账号缺少 REPLICATION SLAVE / REPLICATION CLIENT 权限")
    report = certify_capabilities(
        normalized_type,
        declared={
            "schema_discovery": True,
            "schema_history": True,
            "native_cdc": True,
            "transaction_position": True,
            "delete_events": True,
            "stable_identity": True,
            "cursor_incremental": True,
        },
        context={
            "probe": dict(probe),
            "position": {"log_file": probe.get("log_file"), "log_pos": probe.get("log_pos")},
        },
    )
    report["certified"] = True
    return report


def _certify_postgres_logical(normalized_type: str, probe: Mapping[str, Any]) -> dict[str, Any]:
    if probe.get("wal_level") != "logical":
        raise CapabilityContractError("PostgreSQL 需将 wal_level 配置为 logical 才能启用逻辑复制")
    if not probe.get("replication_granted"):
        raise CapabilityContractError("PostgreSQL 账号需具备 REPLICATION 权限（或超级用户）")
    replica_identity = dict(probe.get("replica_identity") or {})
    # REPLICA IDENTITY 非 FULL 的表，UPDATE 前镜像 / DELETE 非主键列会缺失。
    # 这是源端配置缺口，不阻断认证，只生成 warning 提示用户补齐完整前镜像。
    non_full_tables = [t for t, ident in replica_identity.items() if ident != "full"]
    report = certify_capabilities(
        normalized_type,
        declared={
            "schema_discovery": True,
            "schema_history": True,
            "native_cdc": True,
            "transaction_position": True,
            "delete_events": True,
            "stable_identity": True,
            "cursor_incremental": True,
        },
        context={
            "probe": dict(probe),
            "slot_plugin": probe.get("slot_plugin") or "pgoutput",
            "publication": probe.get("publication"),
            "replica_identity": replica_identity,
        },
    )
    report["certified"] = True
    if non_full_tables:
        report["replica_identity_warning"] = {
            "message": "部分监测表未设置 REPLICA IDENTITY FULL，UPDATE 的前镜像与 DELETE 的非主键列将不完整",
            "tables": non_full_tables,
        }
    return report


__all__ = [
    "CapabilityContractError",
    "CapabilityReport",
    "NATIVE_CDC_CONNECTORS",
    "NATIVE_CDC_MECHANISMS",
    "RELATIONAL_CONNECTORS",
    "build_cursor_contract",
    "certify_capabilities",
    "invalidate_capability_report",
    "normalize_database_type",
    "certify_relational_cursor_schema",
    "certify_native_cdc",
]

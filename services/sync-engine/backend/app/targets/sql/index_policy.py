"""从同步使用的目标物理模型生成二级索引计划。"""
from __future__ import annotations

import hashlib
import json

from app.targets.plugins.dm.driver import dm_connection_params
from app.targets.plugins.mysql.driver import mysql_connection_params
from app.targets.plugins.postgresql.driver import postgresql_connection_params
from app.targets.plugins.postgresql.identifiers import postgresql_physical_identifier
from app.targets.sql.index_ddl import INDEX_NAME_PREFIX

SUPPORTED_TARGETS = {"postgresql", "mysql", "dm"}
_MAX_INDEXES_PER_TABLE = 16
# 计划随同步结果一起持久化，必须有全局上限：否则大项目会把 release_results.summary
# 撑成几百 KB，既拖慢结果查询，也让发现任务的正则前置过滤失去意义。
_MAX_INDEXES_TOTAL = 512
_MAX_TABLES_TOTAL = 1024
def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def index_write_location(sink):
    kind = sink.target_type
    if kind == "postgresql":
        params = postgresql_connection_params(sink.target)
        schema = sink.schema
        address = (params["host"], params["port"], params["dbname"] or params["user"])
    elif kind == "mysql":
        params = mysql_connection_params(sink.target)
        schema = params.get("database")
        address = (params.get("unix_socket") or params["host"], params.get("port"))
    elif kind == "dm":
        params = dm_connection_params(sink.target)
        schema = params["schema"] or params["user"].upper()
        address = (params["host"], params["port"])
    else:
        raise ValueError("unsupported_index_target")
    if not schema:
        raise ValueError("index_target_schema_required")
    return str(schema), _digest([kind, *address, schema])


def index_name(table, columns):
    return INDEX_NAME_PREFIX + _digest([table, list(columns)])[:23]



def index_policy_revision(target):
    policy = (target.get("config") or {}).get("index_maintenance")
    return hashlib.sha256(json.dumps(policy, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def validate_index_maintenance_policy(policy):
    """保存目标时校验索引配置，避免脏配置等到同步后才降级成告警。"""
    if policy is None or policy is False:
        return []
    if not isinstance(policy, dict):
        return ["index_maintenance 必须是对象或 false"]
    errors = []
    for key in ("enabled", "prune"):
        if key in policy and not isinstance(policy[key], bool):
            errors.append(f"index_maintenance.{key} 必须是布尔值")
    for key in ("lock_timeout_seconds", "statement_timeout_seconds"):
        if key in policy:
            value = policy[key]
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                errors.append(f"index_maintenance.{key} 必须是正整数秒")
    if "allow_offline_drop" in policy and not isinstance(policy["allow_offline_drop"], bool):
        errors.append("index_maintenance.allow_offline_drop 必须是布尔值")
    if policy.get("indexes"):
        # 自定义索引的声明点应该在本体层（属性/类的可筛选声明），不是目标配置里的
        # 物理表名列名。这一版先只自动维护主键与外键方向索引。
        errors.append("当前版本只自动维护主键与外键方向索引，不支持自定义索引声明")
    return errors


def build_index_intent(sink, *, authoritative=False, model=None):
    """只为外键方向产生索引声明。

    主键/身份索引由建表 DDL 保证（`object_id`、link 复合主键），唯一约束由模型
    声明，这两类这里都不重复建。自定义业务索引暂不支持：它的声明点应该在本体
    （属性/类的可筛选声明），不该在目标配置里写物理表名列名。

    `model` 可显式传入：存量库补索引时模型来自目标库目录，而不是发布计划。
    """
    model = model if model is not None else getattr(sink, "model", None)
    if getattr(sink, "target_type", None) not in SUPPORTED_TARGETS or model is None:
        return None
    target_id = sink.target.get("id")
    if not target_id:
        return None
    schema, scope = index_write_location(sink)
    config = sink.target.get("config") or {}
    policy = config.get("index_maintenance")
    enabled = policy is not False and not (isinstance(policy, dict) and policy.get("enabled") is False)
    warnings = []
    specs = []
    tables = []
    failed = getattr(sink, "failed_tables", set())
    truncated = False
    for table in sorted(model.tables.values(), key=lambda value: value.name):
        if table.name in failed:
            authoritative = False
            continue
        physical_table = sink._physical_table_name(table.name) if sink.target_type == "dm" else table.name
        if len(tables) >= _MAX_TABLES_TOTAL:
            warnings.append({"code": "table_budget_exceeded"})
            authoritative = False
            break
        tables.append(physical_table)
        if not enabled:
            continue
        candidates = []
        for key in table.foreign_keys:
            column = key.column
            if column not in table.columns:
                warnings.append({"table": table.name, "column": column, "code": "foreign_key_column_missing"})
                continue
            # 外键列是标识符列（varchar/text 都行），B-tree 一律能用；这里不再按
            # 标量白名单过滤，否则历史库把列改成 text 就悄悄不建索引了。
            candidates.append((column,))
        # 主键与唯一列的左前缀已经能支撑反查，不再重复建普通索引。
        covered = [tuple(table.primary_key)] + [(column.name,) for column in table.columns.values() if column.unique]
        added = 0
        for columns in dict.fromkeys(candidates):
            if any(existing[:len(columns)] == columns for existing in covered):
                continue
            if added >= _MAX_INDEXES_PER_TABLE:
                warnings.append({"table": table.name, "code": "index_budget_exceeded"})
                break
            if len(specs) >= _MAX_INDEXES_TOTAL:
                warnings.append({"code": "index_budget_exceeded_total"})
                truncated = True
                authoritative = False
                break
            physical = tuple(postgresql_physical_identifier(key) for key in columns) if sink.target_type == "postgresql" else columns
            specs.append({"name": index_name(physical_table, physical), "table": physical_table, "columns": list(physical)})
            covered.append(columns)
            added += 1
        if truncated:
            break
    return {"target": str(target_id), "target_type": sink.target_type, "scope": scope, "schema": schema,
            "tables": tables, "indexes": specs, "authoritative": bool(authoritative and not warnings),
            "enabled": enabled, "warnings": warnings[:50], "policy_revision": index_policy_revision(sink.target),
            "prune": isinstance(policy, dict) and policy.get("prune") is True}

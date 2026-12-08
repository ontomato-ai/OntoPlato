"""存量库补索引与索引体检。

两条入口都不依赖发布计划：存量库可能早就同步完了，为了建索引重发一次数据
不合理。结构从目标库目录读，索引仍由同一个后台队列执行，边界不变。
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any
from uuid import uuid4

from .target_index_queue import TargetIndexQueue
from .targets.sql.index_catalog import load_catalog, load_usage_stats
from .targets.sql.index_ddl import INDEX_NAME_PREFIX, IndexDDL
from .targets.sql.index_policy import build_index_intent, index_write_location
from .targets.sql.model import SQLColumn, SQLForeignKey, SQLTable, SQLTargetModel

# 目录读出来的结构装成发布模型，复用同一套候选生成规则，避免两份实现漂移。
_SYNTHETIC_FK_TARGET = ("_catalog_", "object_id")



# 目标库异常里可能带 DSN/密码，展示前先抹掉。
_CREDENTIALS = re.compile(r"(password|pwd|passwd)\s*=\s*[^\s;&]+", re.I)


def _clean(exc: BaseException) -> str:
    return _CREDENTIALS.sub(r"\1=***", str(exc or "")).strip()


def describe_target_failure(exc: BaseException) -> dict[str, str]:
    """把目标库异常翻成「原因 + 下一步」，不把 Python 类名丢给用户。

    返回的 `code` 供前端决定给哪个修复入口（改配置 / 重试 / 先发布）。
    """
    raw = _clean(exc)
    lowered = raw.lower()
    if "schema 名称不能为空" in raw or "schema 名称不能超过" in raw:
        return {
            "code": "schema_invalid",
            "message": "目标 schema 名称是空的或含控制字符",
            "action": "edit",
            "hint": "到「编辑目标」补一个 schema；PostgreSQL 默认 public。",
        }
    if "index_target_schema_required" in raw:
        return {
            "code": "schema_missing",
            "message": "目标没有配置 schema",
            "action": "edit",
            "hint": "到「编辑目标」补一个 schema。",
        }
    if "unsupported_index_target" in raw:
        return {"code": "unsupported_target", "message": "这个目标类型不支持索引维护", "action": None, "hint": ""}
    if "password authentication failed" in lowered or "access denied" in lowered or "authentication" in lowered:
        return {
            "code": "auth_failed",
            "message": "目标库拒绝登录",
            "action": "edit",
            "hint": "检查用户名和密码，或先点「测试连接」。",
        }
    if any(token in lowered for token in ("could not connect", "connection refused", "timed out", "timeout", "can't connect", "network is unreachable")):
        return {
            "code": "unreachable",
            "message": "连接不上目标库",
            "action": "edit",
            "hint": "检查主机、端口和网络；容器里要能访问到这个地址。",
        }
    if "unknown database" in lowered or ("does not exist" in lowered and "database" in lowered):
        return {
            "code": "database_missing",
            "message": "目标数据库不存在",
            "action": "edit",
            "hint": "确认数据库名，或先在目标库里建好这个库。",
        }
    if "permission denied" in lowered or "insufficient privilege" in lowered:
        return {
            "code": "permission_denied",
            "message": "账号权限不足",
            "action": "edit",
            "hint": "索引维护需要能读目录、能建索引的账号。",
        }
    if raw:
        return {"code": "unknown", "message": "读取目标库失败", "action": None, "hint": raw[:160]}
    return {"code": "unknown", "message": "读取目标库失败", "action": None, "hint": ""}


def model_from_catalog(catalog: dict[str, dict[str, Any]]) -> SQLTargetModel:
    tables = {}
    for name, entry in catalog.items():
        columns = {column: SQLColumn(column, data_type) for column, data_type in entry["columns"].items()}
        foreign_keys = [
            SQLForeignKey(f"fk_catalog_{name}_{index}", column, _SYNTHETIC_FK_TARGET)
            for index, column in enumerate(entry["foreign_columns"])
        ]
        tables[name] = SQLTable(
            name, columns=columns, primary_key=tuple(entry["primary_key"]), foreign_keys=foreign_keys,
        )
    return SQLTargetModel(tables)


def _intent_payload(intent: dict[str, Any]) -> dict[str, Any]:
    """只保留 reconcile 需要的键；存量补索引永不清理。"""
    return {
        "target": intent["target"],
        "target_type": intent["target_type"],
        "scope": intent["scope"],
        "schema": intent["schema"],
        "tables": intent["tables"],
        "indexes": intent["indexes"],
        # 目录推断的结构不完整（没有映射选区和结构变更上下文），不授权清理。
        "authoritative": False,
        "enabled": intent["enabled"],
        "warnings": intent["warnings"],
        "policy_revision": intent["policy_revision"],
        "prune": False,
    }


def _policy_disabled(target: dict[str, Any]) -> bool:
    config = target.get("config") if isinstance(target.get("config"), dict) else {}
    policy = config.get("index_maintenance")
    return policy is False or (isinstance(policy, dict) and policy.get("enabled") is False)


async def bootstrap_target_indexes(
    queue: TargetIndexQueue, target: dict[str, Any], sink, *, project_id: int,
) -> dict[str, Any]:
    """读目标库目录生成一次补索引任务，立即入队。"""
    if _policy_disabled(target):
        return {"queued": False, "reason": "disabled"}
    schema, scope = index_write_location(sink)
    async with IndexDDL(sink.target_type, sink) as ddl:
        catalog = await load_catalog(ddl, schema)
    intent = build_index_intent(sink, authoritative=False, model=model_from_catalog(catalog))
    if intent is None:
        return {"queued": False, "reason": "unsupported_target"}
    payload = _intent_payload(intent)
    if not payload["tables"]:
        return {"queued": False, "reason": "no_platform_tables"}
    row = queue.enqueue(
        project_id=int(project_id),
        target=str(target["id"]),
        source_run_id=f"bootstrap-{target['id']}-{uuid4().hex[:12]}",
        source_run_created_at=datetime.now(timezone.utc),
        payload=payload,
    )
    return {
        "queued": row is not None,
        "reason": None if row is not None else "superseded_by_newer_run",
        "generation": row.get("generation") if row else None,
        "tables": len(payload["tables"]),
        "indexes": len(payload["indexes"]),
        "warnings": payload["warnings"],
    }


async def recommend_target_indexes(sink, *, max_items: int = 200) -> dict[str, Any]:
    """索引体检：缺主键、缺外键方向索引、白建的平台索引。

    这一版只报结构上确定的问题。自定义业务索引的候选列不在范围内——它的声明点
    应该在本体层（属性/类的可筛选声明），等那边定了再加，避免在目标侧猜查询模式。
    """
    schema, scope = index_write_location(sink)
    async with IndexDDL(sink.target_type, sink) as ddl:
        catalog = await load_catalog(ddl, schema)
        stats = await load_usage_stats(ddl, schema)
        inventories = {}
        for table in catalog:
            try:
                inventories[table] = await ddl.inventory(schema, table)
            except Exception:  # noqa: BLE001 - 单表目录读失败不该让整次体检失败
                inventories[table] = []

    missing_primary_key: list[dict[str, Any]] = []
    missing_foreign_key: list[dict[str, Any]] = []
    unused: list[dict[str, Any]] = []
    notes: list[str] = []

    for table, entry in catalog.items():
        if not entry["primary_key"]:
            # 身份唯一靠主键保证；主键丢了比少一个查询索引严重得多。
            missing_primary_key.append({"table": table, "reason": "primary_key_missing"})
        rows = [row for row in inventories.get(table, []) if row.valid and row.plain]
        table_stats = stats["tables"].get(table) or {}
        for column in entry["foreign_columns"]:
            if any(row.columns[:1] == (column,) for row in rows):
                continue
            missing_foreign_key.append({
                "table": table,
                "columns": [column],
                "reason": "foreign_key",
                "estimated_rows": int(table_stats.get("live_rows") or 0),
                "seq_scan": int(table_stats.get("seq_scan") or 0),
            })
        for row in rows:
            if row.name.startswith(INDEX_NAME_PREFIX) and stats["indexes"].get(row.name) == 0:
                unused.append({"table": table, "index": row.name, "columns": list(row.columns)})

    # 先修被扫得最多的表：PG 有 seq_scan，MySQL 只有行数，达梦都没有。
    missing_foreign_key.sort(key=lambda item: (-item["seq_scan"], -item["estimated_rows"]))
    if not catalog:
        notes.append("目标库没有识别到平台表：优先看类登记表，其次对象表的 object_id 列、关系表的 lnk_ / _link 命名。")
    if unused:
        notes.append("idx_scan = 0 也可能是刚建好、下游还没来得及查，建议至少观察一个业务周期再处理。")
    if not stats["supported"]:
        notes.append("目标库没有扫描次数统计（仅 PostgreSQL 提供），缺失索引只能按表大小排序。")
    if missing_primary_key:
        notes.append("平台表必须有主键：缺主键说明目标结构被外部改过，建议重新发布一次让结构收敛。")

    if not catalog:
        readiness = {
            "status": "no_tables",
            "message": "这个 schema 里没有本平台创建的表",
            "hint": "要么还没用「数据发布」写过数据，要么 schema 填错了。",
            "action": "publish",
        }
    elif missing_primary_key or missing_foreign_key:
        readiness = {
            "status": "needs_work",
            "message": f"有 {len(missing_primary_key) + len(missing_foreign_key)} 处需要处理",
            "hint": "可以先点「立即补索引」把缺的外键索引补齐。",
            "action": "bootstrap",
        }
    else:
        readiness = {"status": "ok", "message": "结构和外键索引都齐了", "hint": "", "action": None}

    return {
        "schema": schema,
        "scope": scope,
        "target_type": sink.target_type,
        "tables": len(catalog),
        "stats_supported": bool(stats["supported"]),
        "readiness": readiness,
        "missing_primary_key": missing_primary_key[:max_items],
        "missing_foreign_key": missing_foreign_key[:max_items],
        "unused": unused[:max_items],
        "notes": notes,
    }

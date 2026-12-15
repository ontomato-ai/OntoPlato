"""目标结构预检：把「旧版本目标 + 当前模型」的差异一次算清，并分级。

设计约束（2026-11-25，项目 52 故障后）：
- **只读**：只查 information_schema，不执行任何 DDL；
- **可解释**：每条差异给 code / 表 / 列 / 一句人话 / 建议动作；
- **可分级**：auto（安全可自动）/ review（要人确认）/ info（不阻断）；
- **不猜**：模型编译失败、目标连不上、方言不支持，都返回明确状态，不假装 ready。

真正执行迁移的动作不在这里（见 targets/structure_migration.py），
预检和迁移分开，保证「看一眼」永远不会改库。
"""

from __future__ import annotations

from typing import Any, Mapping

from .sql.model import SQLNameConflict

AUTO = "auto"          # 需要用户点一下迁移（约束类）
REVIEW = "review"      # 必须人工确认
INFO = "info"          # 不阻断
SYNC = "sync"          # 同步执行时自动收敛（建表/补列/放宽），不需要迁移

STATUS_READY = "ready"
STATUS_UPGRADE = "upgrade_required"
STATUS_REVIEW = "manual_review"
STATUS_UNREACHABLE = "unreachable"
STATUS_UNKNOWN = "unknown"

# 目标允许自动执行的 DDL 只覆盖「不碰数据行」的约束类操作。
AUTO_CODES = frozenset({
    "legacy_relation_fk",
    "extra_not_null_column",
    "nullable_tighten",
})

LEGACY_FK_PREFIX = "fk_"


def _normalize_type(data_type: str, length: Any) -> str:
    text = str(data_type or "").strip().lower()
    if length:
        return f"{text}({int(length)})"
    return text


def _is_wider(model_type: str, actual_type: str) -> bool:
    """目标列比模型更宽（模型写不进去）——只判 varchar 长度，其余交给执行期。"""

    model_type = str(model_type or "").lower()
    actual_type = str(actual_type or "").lower()
    if not model_type.startswith("character varying") or not actual_type.startswith("character varying"):
        return False
    try:
        model_len = int(model_type.split("(")[1].rstrip(")"))
        actual_len = int(actual_type.split("(")[1].rstrip(")"))
    except (IndexError, ValueError):
        return False
    return actual_len < model_len


def analyze_structure(
    *,
    tables: Mapping[str, Any],
    attribute_columns: Mapping[str, Mapping[str, str]],
    primary_keys: Mapping[str, Any],
    snapshot: Mapping[str, Any],
    row_count: int | None = None,
) -> dict[str, Any]:
    """纯函数：模型 + 目标快照 → 分级报告。

    `tables` 形如 {table: {column: {"type": "text", "nullable": True}}}，来自
    `compile_sql_target_model(plan).tables`；
    `snapshot` 形如 {"tables": {...}, "columns": {table: {col: {...}}},
    "primary_keys": {table: [cols]}, "foreign_keys": [{name, table, column, ref_table}]}。
    """

    findings: list[dict[str, Any]] = []
    actual_tables = set(snapshot.get("tables") or [])
    actual_columns = snapshot.get("columns") or {}
    actual_pks = snapshot.get("primary_keys") or {}

    def add(level: str, code: str, table: str, detail: str, *, column: str = "", action: str = "",
            constraint: str = "") -> None:
        findings.append({
            "level": level, "code": code, "table": table,
            "column": column, "constraint": constraint, "detail": detail, "action": action,
        })

    for table_name, columns in tables.items():
        if table_name not in actual_tables:
            add(SYNC, "missing_table", table_name,
                "目标还没有这张表", action="同步时自动建表")
            continue
        actual = actual_columns.get(table_name) or {}
        for column_name, spec in columns.items():
            info = actual.get(column_name)
            if info is None:
                add(SYNC, "missing_column", table_name,
                    f"目标缺列（{spec.get('type')}）", column=column_name,
                    action="同步时自动补列")
                continue
            model_nullable = bool(spec.get("nullable"))
            if model_nullable and not info.get("nullable"):
                add(AUTO, "nullable_tighten", table_name,
                    "模型允许空、目标 NOT NULL，遇到空值会整行写入失败",
                    column=column_name, action="放开 NOT NULL")
            if not model_nullable and info.get("nullable"):
                add(INFO, "nullable_widen", table_name,
                    "模型要求非空、目标允许空（不阻断）", column=column_name)
            if _is_wider(str(spec.get("type") or ""), _normalize_type(info.get("data_type"), info.get("length"))):
                add(REVIEW, "type_narrow", table_name,
                    f"目标列比模型窄：{info.get('data_type')}({info.get('length')})",
                    column=column_name, action="放宽列类型")
        for column_name, info in actual.items():
            if column_name in columns:
                continue
            if not info.get("nullable") and info.get("default") is None:
                add(AUTO, "extra_not_null_column", table_name,
                    "目标有「非空且无默认」的历史列，模型不写它，插入必失败",
                    column=column_name, action="放开 NOT NULL")
            else:
                add(INFO, "extra_column", table_name,
                    "历史列，模型已不再使用（不阻断）", column=column_name)

    for table_name in tables:
        if table_name not in actual_tables:
            continue  # The sink creates the table and its primary key together.
        model_pk = tuple(primary_keys.get(table_name) or ())
        actual_pk = tuple(actual_pks.get(table_name) or ())
        if model_pk and actual_pk != model_pk:
            detail = (f"主键不一致：目标 {list(actual_pk)} / 模型 {list(model_pk)}" if actual_pk
                      else f"目标表缺少主键（模型要求 {list(model_pk)}），关系外键会创建失败")
            add(REVIEW, "pk_mismatch", table_name, detail, action="重建主键（需维护窗口）")

    # 旧版业务列 RID 外键只出现在普通对象表上；多对多链接表的 fk_* 是新版正常产物
    #（fk_{link_table}_{ref}），不能当成历史债，否则每次同步后都会误报。
    legacy = [fk for fk in (snapshot.get("foreign_keys") or [])
              if str(fk.get("name") or "").startswith(LEGACY_FK_PREFIX)
              and not str(fk.get("name") or "").startswith("fk_rid_")
              and not str(fk.get("table") or "").endswith("_link")]
    for fk in legacy:
        add(AUTO, "legacy_relation_fk", str(fk.get("table") or ""),
            f"旧版关系外键 {fk.get('name')}：RID 存在业务列 {fk.get('column')} 上",
            column=str(fk.get("column") or ""), action="删除该外键（不删数据）",
            constraint=str(fk.get("name") or ""))

    if row_count is not None:
        findings.append({
            "level": INFO, "code": "row_count", "table": "*",
            "column": "", "detail": f"目标现有 {row_count} 行", "action": "",
        })

    auto = [f for f in findings if f["level"] == AUTO]
    review = [f for f in findings if f["level"] == REVIEW]
    info = [f for f in findings if f["level"] == INFO]
    pending = [f for f in findings if f["level"] == SYNC]
    status = STATUS_UPGRADE if auto else STATUS_REVIEW if review else STATUS_READY
    return {
        "status": status,
        "auto": auto,
        "review": review,
        "info": info,
        "pending_sync": pending,
        "counts": {"auto": len(auto), "review": len(review), "info": len(info),
                   "pending_sync": len(pending)},
        "hint": _hint(status, auto, review),
    }


def _hint(status: str, auto: list[dict[str, Any]], review: list[dict[str, Any]]) -> str:
    if status == STATUS_READY:
        return "目标结构已就绪"
    if status == STATUS_UPGRADE:
        parts = []
        if any(f["code"] == "legacy_relation_fk" for f in auto):
            parts.append("旧版关系外键")
        if any(f["code"] == "extra_not_null_column" for f in auto):
            parts.append("历史非空列")
        if any(f["code"] == "nullable_tighten" for f in auto):
            parts.append("非空约束")
        if not parts:
            parts.append("旧约束")
        return "目标由旧版本创建：" + "、".join(dict.fromkeys(parts)) + "，升级只调结构、不删数据"
    return f"有 {len(review)} 项需要人工确认后才能同步"


def analyze_data_drift(
    *,
    row_counts: Mapping[str, int],
    id_prefixes: Mapping[str, Mapping[str, int]],
    planned_rows: int | None,
) -> list[dict[str, Any]]:
    """目标里的历史脏数据：只在报告里说清楚，永远不自动删。

    两类可离线判定：
    - 同一张表出现多代 object_id 前缀（类英文名/键改过）；
    - 目标总行数明显多于计划行数（身份字段改过、源端删除未传播）。
    """

    findings: list[dict[str, Any]] = []
    for table, prefixes in (id_prefixes or {}).items():
        if len(prefixes) <= 1:
            continue
        detail = "同一张表存在多代 object_id：" + "；".join(
            f"{prefix} × {count}" for prefix, count in sorted(prefixes.items(), key=lambda kv: -kv[1])
        )
        findings.append({
            "level": INFO, "code": "id_prefix_drift", "table": table, "column": "",
            "constraint": "", "detail": detail,
            "action": "确认旧一代是否可清理（不会自动删）",
        })
    total = sum(int(value or 0) for value in (row_counts or {}).values())
    if planned_rows and total > max(planned_rows * 1.2, planned_rows + 10):
        findings.append({
            "level": INFO, "code": "row_count_anomaly", "table": "*", "column": "",
            "constraint": "",
            "detail": f"目标共 {total} 行，明显多于计划行数 {planned_rows}，可能存在历史孤儿行",
            "action": "导出待删清单人工确认（不会自动删）",
        })
    return findings


PLAN_REPUBLISH_MARKERS = ("upgrade_required", "contract_unsupported")


def classify_plan_error(error: Exception | str) -> dict[str, str]:
    """给出已知编译冲突的定位和处理方式，保留未知错误的通用提示。"""

    if isinstance(error, SQLNameConflict):
        if error.code == "sql_reserved_column_name":
            reserved_for = ("系统对象身份" if error.physical_name == "object_id"
                            else f"关系「{error.conflicting_name}」的系统身份引用")
            detail = (f"对象「{error.entity}」的属性「{error.attribute}」映射到表「{error.table}」"
                      f"的保留列「{error.physical_name}」，该列用于{reserved_for}。")
            if error.physical_name == "object_id" and error.conflicting_name:
                detail += f"属性「{error.conflicting_name}」已绑定该列。"
                action = "保留唯一的系统身份属性，去除重复身份定义或修改冲突业务属性的技术键，更新对应映射后重新发布。"
            else:
                action = "保留系统列。修改冲突业务属性的技术键或去除重复定义，更新对应映射后重新发布。"
        elif error.code == "sql_attribute_column_collision":
            detail = (f"对象「{error.entity}」的属性「{error.conflicting_name}」和「{error.attribute}」"
                      f"在表「{error.table}」中归一化为同一物理列「{error.physical_name}」。")
            action = "修改冲突属性的技术键或去除重复定义，确保物理列名唯一，更新对应映射后重新发布。"
        else:
            detail = (f"对象「{error.conflicting_name}」和「{error.entity}」"
                      f"归一化为同一物理表「{error.physical_name}」。")
            action = "修改冲突对象的技术键或去除重复定义，确保物理表名唯一，更新对应映射后重新发布。"
        return {
            "code": error.code, "hint": f"{detail}{action}", "detail": detail, "action": action,
            "table": error.table, "column": error.physical_name if error.attribute else "",
            "entity": error.entity, "attribute": error.attribute,
            "physical_name": error.physical_name, "conflicting_name": error.conflicting_name,
        }

    text = str(error or "")
    if any(marker in text for marker in PLAN_REPUBLISH_MARKERS):
        return {
            "code": "plan_outdated",
            "hint": "发布计划版本过旧，需要重新发布后再同步",
            "action": "重新发布",
        }
    return {
        "code": "plan_compile_failed",
        "hint": "发布计划无法编译（与目标库无关），需要管理员排查",
        "action": "联系管理员",
    }

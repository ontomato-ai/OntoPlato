"""对象行物化口径（`object_row_policy`）：**与目标系统无关**的一等语义。

用户 2026-10-09 拍板：
- 宽表隐含维度的"按身份去重"要在**映射/物化层**做（来源可能是关系型库，派生维表行不通）；
- 必须**归一化** —— 目标系统有多种（M3 / 达梦 DM / MySQL / PostgreSQL），
  语义只能声明一次，四个目标适配器读**同一个字段**，禁止各写各的。

口径取值：
- ``per_row``（默认，向后兼容）：每行一个对象身份，身份必须逐行唯一；
- ``distinct_by_identity``：**去重维对象** —— 源里同一身份多行是预期的，物化时按**对象身份**收敛为一行。

声明位置（单一事实源）：对象身份规则 ``identity_rule.row_policy``。
下发位置：本模块把它提升为快照/发布计划里对象条目的一等字段 ``object_row_policy``，
随 ``build_publication_plan`` 一起下发到 data-sync；前端也读同一个字段。

归一化铁律（改本模块前先读）：
1. 语义只声明一次（对象级）；
2. 收敛只做一次（在把行交给 sink **之前**）；
3. **禁止**在任一目标 sink 里补去重 —— 那会让"有些目标去了重、有些没去"，出现跨目标漂移。
"""

from __future__ import annotations

from typing import Any, Mapping

# 物化口径取值
ROW_POLICY_PER_ROW = "per_row"
ROW_POLICY_DISTINCT_BY_IDENTITY = "distinct_by_identity"
VALID_ROW_POLICIES = frozenset({ROW_POLICY_PER_ROW, ROW_POLICY_DISTINCT_BY_IDENTITY})

#: 身份规则 `strategy` / `rule_type` 里表达「按身份去重」的等价写法。
#: 2026-11-04：AI 建模会把维对象身份写成 `strategy=distinct_values`（不是 `row_policy`），
#: 以前归一化只认 `row_policy`，于是关系校验按 per_row 判重复、把正常的维对象关系全阻断
#: （真机项目 859：客户/坐席 5 条关系）。这里把等价写法收敛到同一口径。
DISTINCT_ROW_POLICY_MARKERS = frozenset({
    ROW_POLICY_DISTINCT_BY_IDENTITY,
    "distinct_values",
    "distinct",
    "dedupe",
    "deduplicated",
    "dedupe_by_identity",
})

_ENTITY_LIST_KEYS = ("classes", "entities", "objects")


def normalize_object_row_policy(value: Any) -> str:
    """把任意输入归一化为合法口径；缺省/未知一律回落到 ``per_row``（向后兼容）。"""
    text = str(value or "").strip().lower()
    if text in VALID_ROW_POLICIES:
        return text
    if text in DISTINCT_ROW_POLICY_MARKERS:
        return ROW_POLICY_DISTINCT_BY_IDENTITY
    return ROW_POLICY_PER_ROW


def _identity_rule_row_policy(rule: Mapping[str, Any] | None) -> str:
    """从身份规则本体解析口径：显式 `row_policy` 优先，其次 `strategy`/`rule_type` 等价写法。"""

    if not isinstance(rule, Mapping):
        return ROW_POLICY_PER_ROW
    if rule.get("row_policy"):
        return normalize_object_row_policy(rule.get("row_policy"))
    for key in ("strategy", "rule_type", "strategy_type", "identity_strategy"):
        value = str(rule.get(key) or "").strip().lower()
        if value in DISTINCT_ROW_POLICY_MARKERS:
            return ROW_POLICY_DISTINCT_BY_IDENTITY
    return ROW_POLICY_PER_ROW


def entity_object_row_policy(item: Mapping[str, Any] | None) -> str:
    """从一个对象条目里解析物化口径。

    优先读显式的一等字段 ``object_row_policy``；否则读身份规则上的 ``identity_rule.row_policy``，
    再退到身份规则里的等价 `strategy`（如 ``distinct_values``）；都没有则是 ``per_row``。
    """
    if not isinstance(item, Mapping):
        return ROW_POLICY_PER_ROW
    explicit = item.get("object_row_policy")
    if explicit:
        return normalize_object_row_policy(explicit)
    identity_rule = item.get("identity_rule")
    nested = _identity_rule_row_policy(identity_rule if isinstance(identity_rule, Mapping) else None)
    if nested != ROW_POLICY_PER_ROW:
        return nested
    # 兼容：有的快照把身份规则放在 source_refs 数组里（项目 343 的真实形态）
    source_refs = item.get("source_refs")
    if isinstance(source_refs, (list, tuple)):
        for ref in source_refs:
            if not isinstance(ref, Mapping):
                continue
            nested = _identity_rule_row_policy(ref.get("identity_rule"))
            if nested != ROW_POLICY_PER_ROW:
                return nested
    return ROW_POLICY_PER_ROW


def attach_object_row_policies(ontology_snapshot: Mapping[str, Any] | None) -> dict[str, Any]:
    """在快照的每个对象条目上补 ``object_row_policy``（返回**新**字典，不改入参）。

    与 ``attach_relation_fetch_specs`` 同风格：发布计划构建时调用一次，
    之后计划、data-sync、前端读到的都是这个字段。
    """
    snapshot = dict(ontology_snapshot or {}) if isinstance(ontology_snapshot, Mapping) else {}
    for key in _ENTITY_LIST_KEYS:
        raw_items = snapshot.get(key)
        if not isinstance(raw_items, list):
            continue
        normalized: list[Any] = []
        for item in raw_items:
            if not isinstance(item, Mapping):
                normalized.append(item)
                continue
            entry = dict(item)
            entry["object_row_policy"] = entity_object_row_policy(item)
            normalized.append(entry)
        snapshot[key] = normalized
    return snapshot


__all__ = [
    "ROW_POLICY_PER_ROW",
    "ROW_POLICY_DISTINCT_BY_IDENTITY",
    "VALID_ROW_POLICIES",
    "DISTINCT_ROW_POLICY_MARKERS",
    "normalize_object_row_policy",
    "entity_object_row_policy",
    "attach_object_row_policies",
]


# ---------------------------------------------------------------------------
# 按身份收敛（预览 / 计数口径）—— 纯函数，便于单测
#
# 背景（用户 2026-10-09）：宽表隐含维度的去重物化在**写入侧**已由 data-sync 的
# `pipeline/staging.py`（按 `(class_name, object_id)` 归并）完成；但**预览与计数口径**
# 仍按源行逐行显示（实测 343：台账 500 行、仓库只有 329 个 → 界面显示 500，与心智不符）。
# 这里提供把"按身份收敛"前移到预览/计数所需的纯函数。
# ---------------------------------------------------------------------------

DEDUPE_FULL_SCAN_LIMIT = 20000


def identity_column_key(columns: Any) -> str | None:
    """在预览列定义里找出"身份列"的 key。

    平台生成的映射定义 id 形如 `identity_<class>_id_<ds>_<table>_<field>`；
    兼容直接叫 `id` 的属性键。
    """
    if not isinstance(columns, (list, tuple)):
        return None
    fallback: str | None = None
    for column in columns:
        if not isinstance(column, Mapping):
            continue
        key = str(column.get("key") or "").strip()
        if not key:
            continue
        mapping_id = str(column.get("mapping_definition_id") or "").strip().lower()
        if mapping_id.startswith("identity_"):
            return key
        if key == "id" and fallback is None:
            fallback = key
    return fallback


def _row_identity_value(row: Mapping[str, Any] | None, identity_key: str) -> str:
    if not isinstance(row, Mapping):
        return ""
    values = row.get("values")
    source = values if isinstance(values, Mapping) else row
    return str(source.get(identity_key) or "").strip()


def collapse_rows_by_identity(
    rows: Any,
    *,
    identity_key: str,
) -> tuple[list[Any], int]:
    """按身份收敛一组行：同一身份只保留**第一条**（确定性，保持原顺序）。

    返回 ``(去重后的行, 被合并掉的重复行数)``；身份为空的行**原样保留**
    （空身份是"未算出身份"的数据问题，不应被静默合并）。
    """
    if not isinstance(rows, (list, tuple)):
        return [], 0
    seen: set[str] = set()
    kept: list[Any] = []
    duplicates = 0
    for row in rows:
        value = _row_identity_value(row, identity_key)
        if not value:
            kept.append(row)
            continue
        if value in seen:
            duplicates += 1
            continue
        seen.add(value)
        kept.append(row)
    return kept, duplicates


def count_distinct_source_keys(
    rows: Any,
    *,
    key_fields: Any,
) -> int:
    """按**来源键字段**统计不同身份数（用于小表的精确收敛后计数）。

    与 `hash_v1(字段…)` 等价到"这组字段相同即同一身份"的程度（哈希碰撞概率可忽略），
    因此不需要为此跑一遍映射引擎。任一字段为空的行不计入（与身份校验口径一致）。
    """
    fields = [str(field).strip() for field in (key_fields or []) if str(field).strip()]
    if not fields or not isinstance(rows, (list, tuple)):
        return 0
    seen: set[tuple[str, ...]] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        values = tuple(str(row.get(field) or "").strip() for field in fields)
        if any(not value for value in values):
            continue
        seen.add(values)
    return len(seen)


def entity_identity_key_fields(item: Mapping[str, Any] | None) -> list[str]:
    """从一个对象条目里取身份键字段（兼容 `identity_rule` 直接挂在条目上或挂在 `source_refs[]` 里）。"""
    if not isinstance(item, Mapping):
        return []
    candidates: list[Mapping[str, Any]] = []
    rule = item.get("identity_rule")
    if isinstance(rule, Mapping):
        candidates.append(rule)
    source_refs = item.get("source_refs")
    if isinstance(source_refs, (list, tuple)):
        for ref in source_refs:
            if isinstance(ref, Mapping) and isinstance(ref.get("identity_rule"), Mapping):
                candidates.append(ref["identity_rule"])
    for candidate in candidates:
        fields = candidate.get("source_key_fields") or candidate.get("sourceKeyFields")
        if isinstance(fields, (list, tuple)) and fields:
            return [str(field).strip() for field in fields if str(field).strip()]
    return []


__all__ += [
    "DEDUPE_FULL_SCAN_LIMIT",
    "identity_column_key",
    "collapse_rows_by_identity",
    "count_distinct_source_keys",
    "entity_identity_key_fields",
]

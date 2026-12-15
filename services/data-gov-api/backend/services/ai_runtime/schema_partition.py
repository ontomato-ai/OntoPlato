"""大 Schema 分治工具 —— Phase 1.5

将 200+ 表的大 Schema 智能分组，分批建模后合并结果，
解决单次 LLM 上下文溢出问题。

三种分组策略:
  - by_naming_prefix: 按表名前缀聚类（同业务域表聚在一起）
  - by_foreign_key_cluster: 按 FK 连通分量分组（关联表同组）
  - by_size: 简单按固定大小切分（兼容现有 TokenBudget 行为）
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple
from uuid import uuid4

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════
# 数据结构
# ═══════════════════════════════════════════════════════════════

@dataclass
class TableGroup:
    """一个表分组（用于分批建模）。"""
    group_id: str
    strategy: str  # by_naming_prefix | by_foreign_key_cluster | by_size
    group_index: int  # 第几组（从 0 开始）
    table_count: int
    tables: List[Dict[str, Any]]  # 本组内的 TableSchema 字典列表
    group_label: str = ""  # 可读标签，如 "user 域" 或 "FK 簇 #1"
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class BatchModelResult:
    """单批建模结果。"""
    group_id: str
    phase: str  # object_modeling | domain_modeling | relationship_modeling
    batch_index: int
    status: str = "success"  # success | partial | failed
    entities: List[Dict[str, Any]] = field(default_factory=list)
    domains: List[Dict[str, Any]] = field(default_factory=list)
    relations: List[Dict[str, Any]] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class MergedModelResult:
    """合并后的完整模型结果。"""
    status: str = "success"  # success | partial
    entities: List[Dict[str, Any]] = field(default_factory=list)
    domains: List[Dict[str, Any]] = field(default_factory=list)
    relations: List[Dict[str, Any]] = field(default_factory=list)
    cross_group_relations: List[Dict[str, Any]] = field(default_factory=list)
    conflicts: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    group_summary: List[Dict[str, Any]] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


# ═══════════════════════════════════════════════════════════════
# 分组策略
# ═══════════════════════════════════════════════════════════════

def split_tables_into_groups(
    schemas: List[Dict[str, Any]],
    strategy: str = "by_naming_prefix",
    max_tables_per_group: int = 20,
    **kwargs,
) -> List[TableGroup]:
    """将表 Schema 列表按指定策略分组。

    Args:
        schemas: TableSchema 字典列表，每个字典至少包含:
            - table_name (str)
            - schema_name (str, optional)
            - foreign_keys (list, optional): [{column, ref_table, ref_column}]
        strategy: 分组策略
            - by_naming_prefix: 按表名前缀（下划线分隔的第一段）分组
            - by_foreign_key_cluster: 按 FK 连通分量分组
            - by_size: 按固定大小切分
        max_tables_per_group: 每组最大表数（by_size 的批次大小；其他策略的软上限）

    Returns:
        List[TableGroup]
    """
    if not schemas:
        return []

    if strategy == "by_naming_prefix":
        return _split_by_naming_prefix(schemas, max_tables_per_group)
    elif strategy == "by_foreign_key_cluster":
        return _split_by_foreign_key_cluster(schemas, max_tables_per_group)
    elif strategy == "by_size":
        return _split_by_size(schemas, max_tables_per_group)
    else:
        logger.warning("Unknown split strategy '%s', falling back to by_size", strategy)
        return _split_by_size(schemas, max_tables_per_group)


def _extract_table_key(table: Dict[str, Any]) -> str:
    """从 schema 记录中提取 table_name。"""
    return str(table.get("table_name", "") or "").strip()


def _extract_prefix(table_name: str) -> str:
    """提取表名前缀（下划线第一段），如 'user_info' → 'user'，'order_payment_log' → 'order'。"""
    t = table_name.strip().lower()
    if "_" in t:
        return t.split("_")[0]
    return t


# ── 策略 1: by_naming_prefix ────────────────────────────────

def _split_by_naming_prefix(
    schemas: List[Dict[str, Any]],
    max_tables_per_group: int = 20,
) -> List[TableGroup]:
    """按表名前缀分组。

    逻辑：
    1. 提取每张表的前缀（下划线第一段）
    2. 同前缀的表归一组；前缀 >= 2 张表的前缀保留单组
    3. 单张表的前缀合并到 "misc" 组
    4. 如果单组超过 max_tables_per_group，则按二级前缀细分
    """
    prefix_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for table in schemas:
        table_name = _extract_table_key(table)
        if not table_name:
            continue
        prefix = _extract_prefix(table_name)
        prefix_groups[prefix].append(table)

    # 分离大组（>=2 张表）和单表
    groups: List[TableGroup] = []
    misc_tables: List[Dict[str, Any]] = []

    for prefix, tables in sorted(prefix_groups.items()):
        if len(tables) == 1:
            misc_tables.extend(tables)
        else:
            # 大前缀组可能还需细分
            subgroups = _maybe_subdivide(tables, prefix, max_tables_per_group)
            for sg in subgroups:
                groups.append(sg)

    # misc 组按大小拆分
    if misc_tables:
        for i, batch in enumerate(_chunk_list(misc_tables, max_tables_per_group)):
            groups.append(TableGroup(
                group_id=f"misc_{i}_{uuid4().hex[:6]}",
                strategy="by_naming_prefix",
                group_index=len(groups) + i,
                table_count=len(batch),
                tables=batch,
                group_label=f"杂项 #{i + 1}",
            ))

    # 重新编号
    for i, g in enumerate(groups):
        g.group_index = i

    logger.info(
        "by_naming_prefix: %d tables → %d groups (prefixes=%d, misc=%d)",
        len(schemas), len(groups),
        len([g for g in groups if g.group_label and "杂项" not in g.group_label]),
        sum(1 for g in groups if g.group_label and "杂项" in g.group_label),
    )
    return groups


def _maybe_subdivide(
    tables: List[Dict[str, Any]],
    prefix: str,
    max_tables: int,
) -> List[TableGroup]:
    """如果某前缀组超过 max_tables，尝试按二级前缀细分。"""
    if len(tables) <= max_tables:
        return [TableGroup(
            group_id=f"{prefix}_{uuid4().hex[:6]}",
            strategy="by_naming_prefix",
            group_index=0,
            table_count=len(tables),
            tables=tables,
            group_label=f"{prefix} 域",
        )]

    # 按二级前缀（前两段下划线）细分
    sub_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for t in tables:
        name = _extract_table_key(t).lower()
        parts = name.split("_")
        sub_key = "_".join(parts[:2]) if len(parts) >= 2 else parts[0]
        sub_groups[sub_key].append(t)

    result: List[TableGroup] = []
    for sub_key, sub_tables in sorted(sub_groups.items()):
        label = f"{prefix}域/{sub_key}"
        if len(sub_tables) > max_tables:
            # 仍然太大，按大小切分
            for i, batch in enumerate(_chunk_list(sub_tables, max_tables)):
                result.append(TableGroup(
                    group_id=f"{sub_key}_p{i}_{uuid4().hex[:6]}",
                    strategy="by_naming_prefix",
                    group_index=0,
                    table_count=len(batch),
                    tables=batch,
                    group_label=f"{label} #{i + 1}",
                ))
        else:
            result.append(TableGroup(
                group_id=f"{sub_key}_{uuid4().hex[:6]}",
                strategy="by_naming_prefix",
                group_index=0,
                table_count=len(sub_tables),
                tables=sub_tables,
                group_label=label,
            ))
    return result


# ── 策略 2: by_foreign_key_cluster ──────────────────────────

def _split_by_foreign_key_cluster(
    schemas: List[Dict[str, Any]],
    max_tables_per_group: int = 20,
) -> List[TableGroup]:
    """按外键连通分量分组。

    逻辑：
    1. 遍历所有表的 foreign_keys 字段，构建无向图
    2. 找出所有连通分量（Union-Find / DFS）
    3. 每个连通分量为一组；孤岛表归入 misc
    4. 超大分量（> max_tables_per_group）按大小拆分子组
    """
    if not schemas:
        return []
    if len(schemas) == 1:
        return _split_by_size(schemas, max_tables_per_group)

    # 构建 table_name → index 映射
    name_to_idx: Dict[str, int] = {}
    for i, table in enumerate(schemas):
        name = _extract_table_key(table)
        if name:
            name_to_idx[name] = i

    # Union-Find
    n = len(schemas)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        px, py = find(x), find(y)
        if px != py:
            parent[px] = py

    # 扫描 FK 关系建边
    for i, table in enumerate(schemas):
        table_name = _extract_table_key(table)
        fks = table.get("foreign_keys") or []
        if isinstance(fks, list):
            for fk in fks:
                if isinstance(fk, dict):
                    ref_table = str(fk.get("ref_table", "") or "").strip()
                    if ref_table and ref_table in name_to_idx:
                        union(i, name_to_idx[ref_table])

    # 收集连通分量
    components: Dict[int, List[Dict[str, Any]]] = defaultdict(list)
    for i, table in enumerate(schemas):
        root = find(i)
        components[root].append(table)

    # 构建 TableGroup
    groups: List[TableGroup] = []
    misc_tables: List[Dict[str, Any]] = []

    for root, comp_tables in sorted(components.items(), key=lambda x: -len(x[1])):
        if len(comp_tables) == 1:
            misc_tables.append(comp_tables[0])
        else:
            # 大分量需要细分
            if len(comp_tables) > max_tables_per_group:
                for i, batch in enumerate(_chunk_list(comp_tables, max_tables_per_group)):
                    groups.append(TableGroup(
                        group_id=f"fk_cluster_{root}_p{i}_{uuid4().hex[:6]}",
                        strategy="by_foreign_key_cluster",
                        group_index=0,
                        table_count=len(batch),
                        tables=batch,
                        group_label=f"FK 簇 #{root} / 子组 {i + 1}",
                        metadata={"root_component": root, "sub_batch": i},
                    ))
            else:
                groups.append(TableGroup(
                    group_id=f"fk_cluster_{root}_{uuid4().hex[:6]}",
                    strategy="by_foreign_key_cluster",
                    group_index=0,
                    table_count=len(comp_tables),
                    tables=comp_tables,
                    group_label=f"FK 簇 #{root}",
                    metadata={"root_component": root, "is_connected_component": True},
                ))

    # misc
    if misc_tables:
        for i, batch in enumerate(_chunk_list(misc_tables, max_tables_per_group)):
            groups.append(TableGroup(
                group_id=f"fk_isolated_{i}_{uuid4().hex[:6]}",
                strategy="by_foreign_key_cluster",
                group_index=0,
                table_count=len(batch),
                tables=batch,
                group_label=f"孤岛表 #{i + 1}",
            ))

    for i, g in enumerate(groups):
        g.group_index = i

    logger.info(
        "by_foreign_key_cluster: %d tables → %d groups (clusters=%d, isolated=%d)",
        len(schemas), len(groups),
        sum(1 for g in groups if g.metadata.get("is_connected_component")),
        sum(1 for g in groups if g.group_label and "孤岛" in g.group_label),
    )
    return groups


# ── 策略 3: by_size ─────────────────────────────────────────

def _split_by_size(
    schemas: List[Dict[str, Any]],
    max_tables_per_group: int = 20,
) -> List[TableGroup]:
    """按固定大小切分（兼容现有 TokenBudget.split_schema_records）。"""
    if not schemas:
        return []
    batches = _chunk_list(schemas, max_tables_per_group)
    groups: List[TableGroup] = []
    for i, batch in enumerate(batches):
        groups.append(TableGroup(
            group_id=f"size_batch_{i}_{uuid4().hex[:6]}",
            strategy="by_size",
            group_index=i,
            table_count=len(batch),
            tables=batch,
            group_label=f"批次 #{i + 1}",
        ))
    logger.info("by_size: %d tables → %d groups (max=%d/group)", len(schemas), len(groups), max_tables_per_group)
    return groups


# ═══════════════════════════════════════════════════════════════
# 合并逻辑
# ═══════════════════════════════════════════════════════════════

def merge_model_batches(
    batch_results: List[BatchModelResult],
    *,
    schemas: Optional[List[Dict[str, Any]]] = None,
    strict_dedup: bool = True,
) -> MergedModelResult:
    """合并多个批次建模结果。

    合并规则：
    1. 实体按 class_name 去重（同名实体合并 source_tables、属性）
    2. 域按 domain_name 去重（合并 domain_entities）
    3. 关系去重（同 source→target 关系合并）
    4. 检测冲突：同名实体在不同批次中有冲突的 class_name
    5. 标记跨组关系：跨越两个不同批次的实体间关系

    Args:
        batch_results: 各批次的建模结果
        schemas: 原始 Schema（可选，用于跨组关系标记）
        strict_dedup: True=严格去重（nickname 也参与去重）；False=仅 class_name

    Returns:
        MergedModelResult
    """
    result = MergedModelResult()

    # 收集所有批次摘要
    for br in batch_results:
        result.group_summary.append({
            "group_id": br.group_id,
            "phase": br.phase,
            "status": br.status,
            "entity_count": len(br.entities),
            "domain_count": len(br.domains),
            "relation_count": len(br.relations),
            "errors": br.errors,
        })
        result.warnings.extend(br.warnings)

    # 检查是否有失败批次
    failed = [br for br in batch_results if br.status == "failed"]
    if failed and all(br.status == "failed" for br in batch_results):
        result.status = "failed"
        result.warnings.append("All batches failed, cannot merge")
        return result
    if failed:
        result.status = "partial"
        result.warnings.append(f"{len(failed)}/{len(batch_results)} batches failed")

    # ── 1. 合并实体 ──
    entity_map: Dict[str, Dict[str, Any]] = {}  # class_name → entity
    entity_nickname_map: Dict[str, str] = {}     # nickname → class_name
    entity_batch_map: Dict[str, Set[str]] = defaultdict(set)  # class_name → {group_id}

    for br in batch_results:
        for entity in br.entities:
            class_name = str(entity.get("class_name", "") or "").strip()
            if not class_name:
                result.warnings.append(f"Skipping entity without class_name in batch {br.group_id}")
                continue

            entity_batch_map[class_name].add(br.group_id)

            if class_name in entity_map:
                # 合并：追加 source_tables，保留更完整的 entity
                existing = entity_map[class_name]
                existing_sources = set(existing.get("source_tables") or [])
                new_sources = set(entity.get("source_tables") or [])
                existing["source_tables"] = sorted(existing_sources | new_sources)

                # 保留更长的 description
                if len(entity.get("description", "") or "") > len(existing.get("description", "") or ""):
                    existing["description"] = entity["description"]

                # 标记多批次来源
                existing.setdefault("_batch_ids", []).append(br.group_id)
                if len(existing["_batch_ids"]) > 1:
                    existing["_cross_group"] = True
            else:
                entity_map[class_name] = dict(entity)
                entity_map[class_name]["_batch_ids"] = [br.group_id]
                entity_map[class_name]["_cross_group"] = False

            # nickname 索引
            nickname = str(entity.get("nickname", "") or "").strip()
            if nickname and strict_dedup:
                if nickname in entity_nickname_map and entity_nickname_map[nickname] != class_name:
                    result.conflicts.append({
                        "type": "nickname_collision",
                        "nickname": nickname,
                        "entities": [entity_nickname_map[nickname], class_name],
                        "resolution": "keep_both",
                    })
                entity_nickname_map[nickname] = class_name

    result.entities = list(entity_map.values())

    # ── 2. 合并域 ──
    domain_map: Dict[str, Dict[str, Any]] = {}
    for br in batch_results:
        for domain in br.domains:
            domain_name = str(domain.get("domain_name", "") or "").strip()
            if not domain_name:
                continue
            if domain_name in domain_map:
                existing = domain_map[domain_name]
                existing_entities = set(existing.get("domain_entities") or [])
                new_entities = set(domain.get("domain_entities") or [])
                existing["domain_entities"] = sorted(existing_entities | new_entities)
            else:
                domain_map[domain_name] = dict(domain)
    result.domains = list(domain_map.values())

    # ── 3. 合并关系 ──
    relation_key_set: Set[Tuple[str, str, str]] = set()  # (source, target, relation_type)
    relation_map: Dict[Tuple[str, str, str], Dict[str, Any]] = {}

    for br in batch_results:
        for rel in br.relations:
            source = str(rel.get("source", "") or "").strip()
            target = str(rel.get("target", "") or "").strip()
            rtype = str(rel.get("relation_type", "") or "").strip()
            if not source or not target:
                continue
            key = (source, target, rtype)
            if key not in relation_key_set:
                relation_key_set.add(key)
                relation_map[key] = dict(rel)
            else:
                # 合并多批次发现的关系说明
                existing_desc = relation_map[key].get("description", "") or ""
                new_desc = rel.get("description", "") or ""
                if len(new_desc) > len(existing_desc):
                    relation_map[key]["description"] = new_desc

    result.relations = list(relation_map.values())

    # ── 4. 标记跨组关系 ──
    for rel in result.relations:
        source = str(rel.get("source", "") or "").strip()
        target = str(rel.get("target", "") or "").strip()
        source_batches = entity_batch_map.get(source, set())
        target_batches = entity_batch_map.get(target, set())
        if source_batches and target_batches and not (source_batches & target_batches):
            rel["_cross_group"] = True
            result.cross_group_relations.append(rel)

    logger.info(
        "merge_model_batches: %d batches → %d entities, %d domains, %d relations (%d cross-group)",
        len(batch_results), len(result.entities), len(result.domains),
        len(result.relations), len(result.cross_group_relations),
    )

    return result


# ═══════════════════════════════════════════════════════════════
# 工具函数
# ═══════════════════════════════════════════════════════════════

def _chunk_list(lst: List[Any], size: int) -> List[List[Any]]:
    """将列表按固定大小切分。"""
    if size <= 0 or size >= len(lst):
        return [lst]
    return [lst[i:i + size] for i in range(0, len(lst), size)]


def _safe_extract_list(raw: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
    """从工具返回值中安全提取列表。"""
    if not isinstance(raw, dict):
        return []
    val = raw.get(key)
    if isinstance(val, list):
        return val
    # 有时 LLM 返回 "result" 包装
    inner = raw.get("result")
    if isinstance(inner, dict):
        inner_val = inner.get(key)
        if isinstance(inner_val, list):
            return inner_val
    return []


def summarize_groups(groups: List[TableGroup]) -> str:
    """生成分组摘要（供 LLM prompt 使用）。"""
    lines = [f"共 {len(groups)} 个表分组：", ""]
    for g in groups:
        table_names = [_extract_table_key(t) for t in g.tables]
        preview = ", ".join(table_names[:5])
        if len(table_names) > 5:
            preview += f" ... 等 {len(table_names)} 张"
        lines.append(f"- **{g.group_label}** ({g.table_count} 张): {preview}")
    return "\n".join(lines)

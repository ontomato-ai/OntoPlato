"""本体建模参数化验证器。

验证逻辑是参数化的——从 Skill 资产动态加载原则和阈值，不硬编码任何业务规则。
对于无法参数化的复杂验证，由 AI 软节点或 RestrictedRuntime 动态执行。
"""

from typing import Any, Dict, List, Optional, Set
import json

from app.log_config import get_logger
from services.ontology_relationship_contract import (
    find_bidirectional_relationship_conflicts,
)

logger = get_logger(__name__)


def load_validation_config(skill_def) -> Dict[str, Any]:
    """从 Skill 定义中加载验证配置。

    从 SKILL.md 的 quality_criteria 和 constraints 以及 references/ 中
    动态提取验证参数。配置可以在系统设置 UI 中随时更新。
    """
    config = {
        "quality_threshold": 0.70,
        "max_iterations": 5,
        "constraints": {},
        "quality_criteria": [],
    }

    # 从 frontmatter 加载
    if hasattr(skill_def, "config"):
        config["quality_threshold"] = float(
            skill_def.config.get("min_quality_score", 0.70)
        )
        config["max_iterations"] = int(
            skill_def.config.get("max_iterations", 5)
        )

    # 从 quality_criteria 加载质量标准
    for qc in (skill_def.quality_criteria or []):
        config["quality_criteria"].append({
            "id": qc.id if hasattr(qc, "id") else qc.get("id", ""),
            "name": qc.name if hasattr(qc, "name") else qc.get("name", ""),
            "weight": qc.weight if hasattr(qc, "weight") else qc.get("weight", 0),
            "threshold": qc.threshold if hasattr(qc, "threshold") else qc.get("threshold", 0),
        })

    # 从 constraints 加载约束
    for c in (skill_def.constraints or []):
        c_type = c.type if hasattr(c, "type") else c.get("type", "")
        c_value = c.value if hasattr(c, "value") else c.get("value")
        config["constraints"][c_type] = c_value

    # 从 references 加载原则（动态，可随时通过 UI 更新）
    if hasattr(skill_def, "references") and skill_def.references:
        config["principles_ref"] = skill_def.references.get("principles", "")
        config["quality_checklist_ref"] = skill_def.references.get("quality-checklist", "")
        config["relationship_guide_ref"] = skill_def.references.get("relationship-building-guide", "")
        config["id_strategy_ref"] = skill_def.references.get("id-generation-strategy", "")

    return config


# ═══════════════════════════════════════════════════════════════
# 参数化验证函数（泛型，不绑定特定原则编号）
# 验证逻辑由传入的参数决定，原则内容从 Skill 动态加载
# ═══════════════════════════════════════════════════════════════


def validate_field_coverage(
    classes: List[Dict],
    schemas: List[Dict],
    *,
    min_coverage: float = 0.95,
) -> Dict[str, Any]:
    """检查字段覆盖率（参数化）。

    Args:
        min_coverage: 最低覆盖率阈值（从 Skill config 加载，默认 0.95）
    """
    all_source = set()
    for schema in schemas:
        table_name = schema.get("table_name", "")
        for col in schema.get("columns", []):
            all_source.add(f"{table_name}.{col.get('name', '')}")

    mapped = set()
    handled_without_target = set()
    for cls in classes:
        for prop in cls.get("properties", []):
            sf = prop.get("source_field", "")
            if sf:
                mapped.add(sf)
        for fm in cls.get("field_mappings", []):
            sf = f"{fm.get('source_table', '')}.{fm.get('source_field', '')}"
            if sf.strip() == ".":
                continue
            # 忽略/待确认是「已处置」：没有目标属性也不算缺口（统一口径，2026-09-17）。
            if str(fm.get("status") or fm.get("disposition") or "").strip().lower() in {"ignored", "unresolved"}:
                handled_without_target.add(sf)
            else:
                mapped.add(sf)
    for raw in ontology.get("ignored_source_fields") or []:
        text = str(raw or "").strip()
        if text:
            handled_without_target.add(text)

    all_source = all_source - handled_without_target
    coverage = (len(mapped) + len(handled_without_target)) / len(all_source) if all_source else 0
    unmapped = all_source - mapped

    return {
        "check": "field_coverage",
        "coverage_rate": round(coverage, 4),
        "passed": coverage >= min_coverage,
        "issues": [
            f"字段覆盖率 {coverage:.1%}，{len(unmapped)} 个字段未映射：{list(unmapped)[:10]}"
        ] if unmapped else [],
        "details": {
            "total": len(all_source),
            "mapped": len(mapped),
            "handled_without_target": len(handled_without_target),
            "threshold": min_coverage,
        },
    }


def validate_nickname_uniqueness(
    classes: List[Dict],
) -> Dict[str, Any]:
    """检查 nickname 全局唯一。"""
    nicknames = [cls.get("nickname", "") for cls in classes]
    seen = set()
    duplicates = []
    for n in nicknames:
        if n in seen and n:
            duplicates.append(n)
        seen.add(n)

    return {
        "check": "nickname_uniqueness",
        "passed": len(duplicates) == 0,
        "issues": [f"nickname 重复: {dup}" for dup in duplicates] if duplicates else [],
        "details": {"total": len(nicknames), "unique": len(seen), "duplicates": duplicates},
    }


def validate_relationship_complexity(
    classes: List[Dict],
    relationships: List[Dict],
    *,
    max_path_length: int = 7,
    max_graph_density: float = 0.3,
    avg_relations_per_class: tuple = (3, 5),
) -> Dict[str, Any]:
    """检查关系复杂度（参数化）。

    Args:
        max_path_length: 最长路径限制（从 Skill config 加载）
        max_graph_density: 最大图密度（从 Skill config 加载）
        avg_relations_per_class: 期望的每类平均关系数范围
    """
    issues = []
    details = {}

    try:
        import networkx as nx

        G = nx.DiGraph()
        for cls in classes:
            G.add_node(cls.get("class_name", "?"))
        for rel in relationships:
            G.add_edge(rel.get("from_class", ""), rel.get("to_class", ""))

        n = G.number_of_nodes()
        e = G.number_of_edges()

        if n > 0 and e > 0:
            # 最长路径
            try:
                longest = nx.dag_longest_path_length(G)
                details["longest_path"] = longest
                if longest > max_path_length:
                    issues.append(
                        f"最长路径 {longest} 跳，超过限制 {max_path_length}"
                    )
            except (nx.NetworkXError, nx.NetworkXAlgorithmError):
                details["longest_path"] = "N/A (graph has cycles)"

            # 图密度
            density = e / (n * (n - 1)) if n > 1 else 0
            details["density"] = round(density, 4)
            if density > max_graph_density:
                issues.append(f"图密度 {density:.2f}，超过限制 {max_graph_density}")

            # 平均关系数
            avg_rel = e / n if n > 0 else 0
            details["avg_relations_per_class"] = round(avg_rel, 2)
            lo, hi = avg_relations_per_class
            if avg_rel < lo:
                issues.append(f"平均每类关系数 {avg_rel:.1f}，低于建议范围 [{lo}, {hi}]")
            elif avg_rel > hi:
                issues.append(f"平均每类关系数 {avg_rel:.1f}，高于建议范围 [{lo}, {hi}]")

            # 簇规模
            G_undirected = nx.Graph()
            G_undirected.add_nodes_from(G.nodes())
            G_undirected.add_edges_from(G.edges())
            components = list(nx.connected_components(G_undirected))
            details["component_count"] = len(components)
            small_clusters = [c for c in components if len(c) < 3]
            for c in small_clusters:
                issues.append(f"簇 {list(c)} 只有 {len(c)} 个对象，建议至少 3 个")

        details["node_count"] = n
        details["edge_count"] = e

    except ImportError:
        details["note"] = "networkx not available"

    return {
        "check": "relationship_complexity",
        "passed": len(issues) == 0,
        "issues": issues,
        "details": details,
    }


def validate_bidirectional_relations(
    relationships: List[Dict],
) -> Dict[str, Any]:
    """检查双向关系。"""
    issues = [
        f"双向关系: {' ↔ '.join(conflict['object_pair'])}"
        for conflict in find_bidirectional_relationship_conflicts(relationships)
    ]

    return {
        "check": "bidirectional_relations",
        "passed": len(issues) == 0,
        "issues": issues,
        "details": {"total_relations": len(relationships)},
    }


def validate_verb_relations(
    relationships: List[Dict],
) -> Dict[str, Any]:
    """检查关系名是否包含动词。"""
    issues = []
    verb_keywords = {"to", "has", "owns", "belongs", "contains",
                     "manages", "uses", "creates", "updates", "assigns",
                     "links", "connects", "placed", "paid", "shipped", "ordered"}

    for rel in relationships:
        name = rel.get("relation_name", "")
        parts = name.lower().split("_")
        if not any(kw in parts for kw in verb_keywords):
            if "to" not in parts and "from" not in parts:
                issues.append(
                    f"关系 '{name}' ({rel.get('from_class')}→{rel.get('to_class')}) 缺少动词语义"
                )

    return {
        "check": "verb_relations",
        "passed": len(issues) == 0,
        "issues": issues,
        "details": {},
    }


def validate_source_table_mapping(
    classes: List[Dict],
) -> Dict[str, Any]:
    """检查源表映射合理性（不绑定特定原则）。"""
    issues = []

    # 多表合并检查
    for cls in classes:
        source_tables = cls.get("source_tables", [])
        if len(source_tables) > 1 and not cls.get("merge_reason"):
            issues.append(
                f"类 '{cls.get('class_name')}' 合并了 {len(source_tables)} 张表，但缺少 merge_reason"
            )

    # 源表重复映射检查
    table_map: Dict[str, List[str]] = {}
    for cls in classes:
        for table in cls.get("source_tables", []):
            table_map.setdefault(table, []).append(cls.get("class_name", "?"))
    for table, mapped_classes in table_map.items():
        if len(mapped_classes) > 1:
            # 检查是否有合理的拆分理由
            has_reason = any(
                c.get("split_reason") or c.get("merge_reason")
                for c in classes
                if c.get("class_name") in mapped_classes
            )
            if not has_reason:
                issues.append(f"源表 '{table}' 被映射到多个类 {mapped_classes}，缺少拆分/合并理由")

    return {
        "check": "source_table_mapping",
        "passed": len(issues) == 0,
        "issues": issues,
        "details": {},
    }


def validate_small_table_embedding(
    classes: List[Dict],
    schemas: List[Dict],
    *,
    max_fields_for_embed: int = 2,
) -> Dict[str, Any]:
    """检查小表是否应该内嵌（参数化）。

    Args:
        max_fields_for_embed: 少于该字段数的表建议内嵌
    """
    issues = []
    table_info = {}
    for schema in schemas:
        cols = schema.get("columns", [])
        has_fk = any(c.get("foreign_key") for c in cols)
        table_info[schema.get("table_name", "")] = {
            "col_count": len(cols),
            "has_fk": has_fk,
        }

    for cls in classes:
        tables = cls.get("source_tables", [])
        if len(tables) != 1:
            continue
        info = table_info.get(tables[0], {})
        if info.get("col_count", 0) <= max_fields_for_embed and not info.get("has_fk"):
            issues.append(
                f"表 '{tables[0]}' 只有 {info['col_count']} 个字段且无外键，"
                f"建议作为属性内嵌到主实体"
            )

    return {
        "check": "small_table_embedding",
        "passed": len(issues) == 0,
        "issues": issues,
        "details": {"threshold": max_fields_for_embed},
    }


def validate_status_type_separation(
    classes: List[Dict],
) -> Dict[str, Any]:
    """检查疑似状态/类型枚举类是否应该改为属性。"""
    issues = []
    keywords = {"状态", "类型", "status", "type", "Status", "Type"}
    for cls in classes:
        name = cls.get("class_name", "")
        prop_count = len(cls.get("properties", []))
        if any(kw in name for kw in keywords) and prop_count <= 2:
            issues.append(
                f"类 '{name}' 疑似状态/类型枚举（{prop_count} 个属性），"
                f"建议改为属性而非独立类"
            )

    return {
        "check": "status_type_separation",
        "passed": len(issues) == 0,
        "issues": issues,
        "details": {},
    }


# ═══════════════════════════════════════════════════════════════
# 统一验证入口（参数化——从 Skill 动态加载配置）
# ═══════════════════════════════════════════════════════════════


def run_parameterized_validation(
    classes: List[Dict],
    relationships: List[Dict],
    schemas: List[Dict],
    validation_config: Dict[str, Any],
) -> Dict[str, Any]:
    """运行全部参数化验证。

    所有验证函数都是泛型的，阈值和规则从 validation_config 动态加载。
    配置可以从 Skill 资产、系统设置 UI 随时更新。

    Returns:
        {
            "results": [{check, passed, issues, details}, ...],
            "quality_score": float,
            "passed_count": int,
            "failed_count": int,
        }
    """
    constraints = validation_config.get("constraints", {})

    checks = [
        validate_field_coverage(
            classes, schemas,
            min_coverage=constraints.get("min_coverage", 0.95),
        ),
        validate_nickname_uniqueness(classes),
        validate_bidirectional_relations(relationships),
        validate_verb_relations(relationships),
        validate_source_table_mapping(classes),
        validate_small_table_embedding(
            classes, schemas,
            max_fields_for_embed=constraints.get("max_fields_for_embed", 2),
        ),
        validate_relationship_complexity(
            classes, relationships,
            max_path_length=constraints.get("max_path_length", 7),
            max_graph_density=constraints.get("max_graph_density", 0.3),
            avg_relations_per_class=constraints.get("avg_relations_per_class", (3, 5)),
        ),
        validate_status_type_separation(classes),
    ]

    passed = sum(1 for c in checks if c["passed"])
    failed = len(checks) - passed

    # 加权评分：每项检查有不同权重和部分得分
    CHECK_WEIGHTS = {
        "field_coverage": 25,
        "nickname_uniqueness": 10,
        "bidirectional_relations": 10,
        "verb_relations": 5,
        "source_table_mapping": 15,
        "small_table_embedding": 5,
        "relationship_complexity": 20,
        "status_type_separation": 10,
    }
    total_weight = sum(CHECK_WEIGHTS.get(c["check"], 10) for c in checks)
    weighted_score = 0.0
    for c in checks:
        w = CHECK_WEIGHTS.get(c["check"], 10)
        if c["passed"]:
            weighted_score += w
        else:
            # 部分得分：根据问题严重程度扣分
            issue_count = len(c.get("issues", []))
            # field_coverage 使用实际覆盖率作为部分得分
            if c["check"] == "field_coverage":
                rate = c.get("details", {}).get("mapped", 0) / max(c.get("details", {}).get("total", 1), 1)
                weighted_score += w * rate
            elif issue_count <= 1:
                weighted_score += w * 0.5
            elif issue_count <= 3:
                weighted_score += w * 0.25
            # 超过 3 个问题不给分

    quality_score = weighted_score / total_weight if total_weight > 0 else 0

    return {
        "results": checks,
        "quality_score": round(quality_score, 4),
        "passed_count": passed,
        "failed_count": failed,
        "all_passed": failed == 0,
        "passed_checks": [c["check"] for c in checks if c["passed"]],
        "failed_checks": [c["check"] for c in checks if not c["passed"]],
    }

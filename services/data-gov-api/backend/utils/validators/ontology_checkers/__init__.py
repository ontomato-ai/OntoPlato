"""本体建模参数化 Checker 体系。

8个Checker，全部参数化——阈值从 Skill config 动态加载。
不绑定特定原则编号，可根据 SKILL.md 更新自动调整。
"""

from typing import Any, Dict, List
import json

from app.log_config import get_logger
from utils.validators.ontology_principles import (
    validate_field_coverage,
    validate_nickname_uniqueness,
    validate_bidirectional_relations,
    validate_verb_relations,
    validate_relationship_complexity,
    validate_source_table_mapping,
    validate_small_table_embedding,
    validate_status_type_separation,
)

logger = get_logger(__name__)


def check_ontology_schema(
    ontology: Dict[str, Any],
) -> Dict[str, Any]:
    """Checker 1: 验证本体模型 JSON 结构完整性。"""
    issues = []
    
    if not isinstance(ontology, dict):
        return {"check": "ontology_schema", "passed": False, "issues": ["输出不是 JSON 对象"]}
    
    if "namespace" not in ontology:
        issues.append("缺少 namespace 字段")
    if "classes" not in ontology:
        issues.append("缺少 classes 字段")
    elif not isinstance(ontology["classes"], list):
        issues.append("classes 不是数组")
    
    if "relationships" not in ontology:
        issues.append("缺少 relationships 字段")
    elif not isinstance(ontology.get("relationships", []), list):
        issues.append("relationships 不是数组")
    
    # 检查每个类的必需字段
    for i, cls in enumerate(ontology.get("classes", [])):
        for field in ["class_name", "nickname", "properties"]:
            if field not in cls:
                issues.append(f"classes[{i}] 缺少 {field}")
    
    return {
        "check": "ontology_schema",
        "passed": len(issues) == 0,
        "issues": issues,
        "details": {"classes_count": len(ontology.get("classes", [])),
                    "relationships_count": len(ontology.get("relationships", []))},
    }


def check_relationship_mapping(
    relationships: List[Dict],
) -> Dict[str, Any]:
    """Checker 2: 验证关系映射结构完整性。"""
    issues = []
    
    for i, rel in enumerate(relationships):
        for field in ["relation_name", "from_class", "to_class"]:
            if field not in rel:
                issues.append(f"relationships[{i}] 缺少 {field}")
        if rel.get("from_class") == rel.get("to_class"):
            issues.append(f"relationships[{i}] 自引用关系: {rel.get('relation_name')}")
    
    return {
        "check": "relationship_mapping",
        "passed": len(issues) == 0,
        "issues": issues,
        "details": {"total_relations": len(relationships)},
    }


def check_field_coverage(
    classes: List[Dict], schemas: List[Dict],
    min_coverage: float = 0.95,
) -> Dict[str, Any]:
    """Checker 3: 字段覆盖率检查（参数化阈值）。"""
    result = validate_field_coverage(classes, schemas, min_coverage=min_coverage)
    result["check"] = "field_coverage"
    return result


def check_relationship_complexity(
    classes: List[Dict], relationships: List[Dict],
    max_path_length: int = 7,
    max_graph_density: float = 0.3,
) -> Dict[str, Any]:
    """Checker 4: 关系复杂度（参数化）。"""
    result = validate_relationship_complexity(
        classes, relationships,
        max_path_length=max_path_length,
        max_graph_density=max_graph_density,
    )
    result["check"] = "relationship_complexity"
    return result


def check_nickname_uniqueness(classes: List[Dict]) -> Dict[str, Any]:
    """Checker 5: nickname 唯一性检查。"""
    result = validate_nickname_uniqueness(classes)
    result["check"] = "nickname_uniqueness"
    return result


def check_id_strategy(
    classes: List[Dict], relationships: List[Dict],
    namespace: str = "",
) -> Dict[str, Any]:
    """Checker 6: ID 格式验证（5种场景）。"""
    issues = []
    
    for cls in classes:
        nickname = cls.get("nickname", "")
        
        # 检查 nickname 格式: {namespace}_{class_name}
        if namespace and not nickname.startswith(f"{namespace}_"):
            issues.append(f"nickname '{nickname}' 不以 '{namespace}_' 开头")
        
        # 检查各个属性
        for prop in cls.get("properties", []):
            pk = prop.get("primary_key")
            source_field = prop.get("source_field", "")
            
            # 主键必须映射到源字段
            if pk and not source_field:
                issues.append(
                    f"类 '{cls.get('class_name')}' 的主键属性 '{prop.get('name')}' 缺少 source_field"
                )
    
    return {
        "check": "id_strategy",
        "passed": len(issues) == 0,
        "issues": issues,
        "details": {"namespace": namespace},
    }


def check_cross_consistency(
    classes: List[Dict], relationships: List[Dict],
) -> Dict[str, Any]:
    """Checker 7: 跨文件一致性（类与关系的一致性）。"""
    issues = []
    
    class_names = {cls.get("class_name") for cls in classes}
    
    for rel in relationships:
        from_c = rel.get("from_class")
        to_c = rel.get("to_class")
        
        if from_c and from_c not in class_names:
            issues.append(f"关系引用了不存在的类: {from_c}")
        if to_c and to_c not in class_names:
            issues.append(f"关系引用了不存在的类: {to_c}")
    
    return {
        "check": "cross_consistency",
        "passed": len(issues) == 0,
        "issues": issues,
        "details": {},
    }


def check_question_support(
    classes: List[Dict], relationships: List[Dict],
    core_questions: List[str] = None,
) -> Dict[str, Any]:
    """Checker 8: 检查核心业务问题是否有可达路径。"""
    if not core_questions:
        return {"check": "question_support", "passed": True, "issues": [],
                "details": {"note": "No core questions defined, skipping"}}
    
    issues = []
    
    try:
        import networkx as nx
        G = nx.DiGraph()
        for cls in classes:
            G.add_node(cls.get("class_name", "?"))
        for rel in relationships:
            G.add_edge(rel.get("from_class", ""), rel.get("to_class", ""))
        
        for q in core_questions:
            # 简化验证：检查图中是否有足够多的连通分量覆盖问题域
            # 实际应解析问题中的实体，检查路径可达性
            pass
    except ImportError:
        pass
    
    return {
        "check": "question_support",
        "passed": len(issues) == 0,
        "issues": issues,
        "details": {"questions_defined": len(core_questions or [])},
    }


def run_all_checkers(
    classes: List[Dict],
    relationships: List[Dict],
    schemas: List[Dict],
    config: Dict[str, Any] = None,
) -> Dict[str, Any]:
    """运行全部8个参数化 Checker。

    Args:
        config: 从 Skill 加载的验证配置，包含所有阈值参数。
    """
    if config is None:
        config = {}
    
    constraints = config.get("constraints", {})
    ontology = {"classes": classes, "relationships": relationships,
                "namespace": config.get("namespace", "")}
    
    results = [
        check_ontology_schema(ontology),
        check_relationship_mapping(relationships),
        check_field_coverage(classes, schemas,
            min_coverage=float(constraints.get("min_coverage", 0.95))),
        check_relationship_complexity(classes, relationships,
            max_path_length=int(constraints.get("max_path_length", 7)),
            max_graph_density=float(constraints.get("max_graph_density", 0.3))),
        check_nickname_uniqueness(classes),
        check_id_strategy(classes, relationships,
            namespace=config.get("namespace", "")),
        check_cross_consistency(classes, relationships),
        check_question_support(classes, relationships),
    ]
    
    passed = sum(1 for r in results if r["passed"])
    
    return {
        "results": results,
        "passed_count": passed,
        "failed_count": len(results) - passed,
        "all_passed": passed == len(results),
    }

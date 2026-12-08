"""Archived example import aliases. This module does not install a second policy."""
from typing import Any, Dict
from services.ontology_relationship_contract import find_bidirectional_relationship_conflicts
from services.quality_gates.ontology_modeling_principles_validator import (
    validate_ontology_modeling_principles as validate_ontology_modeling_principles_from_config,
)

async def _check_bidirectional_relations(ontology: Dict[str, Any], principle: Dict[str, Any]) -> Dict[str, Any]:
    """检查双向关系（原则 3: 无双向关系）。"""
    violations = [
        f"发现双向关系：{' ↔ '.join(conflict['object_pair'])}"
        for conflict in find_bidirectional_relationship_conflicts(
            ontology.get("relationships", [])
        )
    ]
    
    return {
        "passed": len(violations) == 0,
        "message": "存在双向关系" if violations else "无双向关系",
        "suggestions": ["移除冗余的双向关系"] if violations else [],
    }


def register_ontology_modeling_principles_validator():
    """Production registration belongs to quality_gates.registry."""
    return None

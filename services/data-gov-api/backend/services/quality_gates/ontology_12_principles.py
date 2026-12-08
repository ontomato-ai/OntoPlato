"""兼容旧调用方的 12 条原则适配器。

生产判定统一收敛到 `utils.validators.ontology_checker`：
- 只有具备确定性判据的原则参与阻断与评分；
- 对象边界、语义强度、簇规模等只输出建议复核；
- `validate_12_principles` 不再维护第二套固定阈值。

本文件中各历史 `_validate_principle_*` 函数仅保留兼容签名，不作为新逻辑入口。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from services.ontology_field_disposition_review import NAME, GUIDANCE, snapshot_disposition
from app.log_config import get_logger
from services.ontology_relationship_contract import (
    find_bidirectional_relationship_conflicts,
    has_relationship_materialization_driver_table,
    requires_relationship_materialization,
)

logger = get_logger(__name__)


@dataclass
class PrincipleValidationResult:
    """单条原则校验结果。"""
    
    principle_id: int
    principle_name: str
    passed: Optional[bool]
    message: str = ""
    suggestions: List[str] = field(default_factory=list)


@dataclass
class OntologyValidationResult:
    """本体校验结果。"""
    
    passed: bool
    quality_score: float
    principle_results: List[PrincipleValidationResult] = field(default_factory=list)
    issues: List[str] = field(default_factory=list)
    suggestions: List[str] = field(default_factory=list)


async def validate_12_principles(ontology: Dict[str, Any]) -> OntologyValidationResult:
    """兼容适配器：统一使用 ontology_checker 的原则判定。

    该模块历史上维护过一套固定阈值实现，但生产路径未使用，且与
    Skill/报告口径冲突。现在只保留适配用途，避免测试或旧调用方得到另一套结论。
    """
    from utils.validators.ontology_checker import ontology_checker

    report = ontology_checker.get_validation_report(ontology)
    principle_results = []
    issues = []
    suggestions = []
    for item in report.get("principle_results") or []:
        result = PrincipleValidationResult(
            principle_id=int(item.get("id") or 0),
            principle_name=str(item.get("name") or ""),
            passed=item.get("passed") if item.get("scored") else None,
            message=str(item.get("detail") or ""),
            suggestions=[str(item.get("suggestion") or "")] if item.get("suggestion") else [],
        )
        principle_results.append(result)
        if result.passed is False:
            issues.append(f"原则 {result.principle_id} [{result.principle_name}]: {result.message}")
            suggestions.extend(result.suggestions)
    scored_count = int(report.get("scored_principles") or 0)
    passed_count = int(report.get("passed_principles") or 0)
    quality_score = passed_count / scored_count if scored_count else 1.0
    issues.extend(e["message"] for e in report["structural_errors"])
    return OntologyValidationResult(
        passed=report["is_valid"],
        quality_score=quality_score,
        principle_results=principle_results,
        issues=issues,
        suggestions=suggestions,
    )


def _canonical_principle_result(ontology: Dict[str, Any], principle_id: int) -> PrincipleValidationResult:
    from utils.validators.ontology_checker import ontology_checker

    report = ontology_checker.get_validation_report(ontology)
    item = next(
        (row for row in report.get("principle_results") or []
         if int(row.get("id") or 0) == int(principle_id)),
        {},
    )
    return PrincipleValidationResult(
        principle_id=principle_id,
        principle_name=str(item.get("name") or f"原则 {principle_id}"),
        passed=item.get("passed") if item.get("scored") else None,
        message=str(item.get("detail") or ""),
        suggestions=[str(item.get("suggestion") or "")] if item.get("suggestion") else [],
    )


def _validate_principle_1_business_entity_first(ontology: Dict[str, Any]) -> PrincipleValidationResult:
    return _canonical_principle_result(ontology, 1)


def _validate_principle_2_occams_razor(ontology: Dict[str, Any]) -> PrincipleValidationResult:
    return _canonical_principle_result(ontology, 2)


def _validate_principle_3_no_bidirectional(ontology: Dict[str, Any]) -> PrincipleValidationResult:
    return _canonical_principle_result(ontology, 3)


def _validate_principle_4_relationship_semantics(ontology: Dict[str, Any]) -> PrincipleValidationResult:
    return _canonical_principle_result(ontology, 4)


def _validate_principle_5_strong_semantics(ontology: Dict[str, Any]) -> PrincipleValidationResult:
    return _canonical_principle_result(ontology, 5)


def _validate_principle_6_attribute_merging(ontology: Dict[str, Any]) -> PrincipleValidationResult:
    return _canonical_principle_result(ontology, 6)


def _validate_principle_7_explicit_relationships(ontology: Dict[str, Any]) -> PrincipleValidationResult:
    return _canonical_principle_result(ontology, 7)


def _validate_principle_8_upstream_consistency(ontology: Dict[str, Any]) -> PrincipleValidationResult:
    return _canonical_principle_result(ontology, 8)


def _validate_principle_9_full_mapping(ontology: Dict[str, Any]) -> PrincipleValidationResult:
    return _canonical_principle_result(ontology, 9)


def _validate_principle_10_cluster_size(ontology: Dict[str, Any]) -> PrincipleValidationResult:
    return _canonical_principle_result(ontology, 10)


def _validate_principle_11_unique_nickname(ontology: Dict[str, Any]) -> PrincipleValidationResult:
    return _canonical_principle_result(ontology, 11)


def _validate_principle_12_state_type_separation(ontology: Dict[str, Any]) -> PrincipleValidationResult:
    return _canonical_principle_result(ontology, 12)

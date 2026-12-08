"""本体原则质量 Gate：兼容入口，统一调用 ontology_checker。"""

from typing import Any, Dict

from services.quality_gates.types import QualityGateResult, QualityGateType


async def validate_ontology_modeling_principles(
    output: Dict[str, Any],
    config: Dict[str, Any],
) -> QualityGateResult:
    """使用统一原则报告评估本体，建议项不再冒充硬失败。"""
    del config
    ontology = output.get("ontology", {})
    if not ontology:
        return QualityGateResult(
            gate_type=QualityGateType.ONTOLOGY_PRINCIPLES,
            passed=False,
            quality_score=0.0,
            issues=["本体模型为空"],
            suggestions=["请先生成本体模型"],
        )

    from utils.validators.ontology_checker import ontology_checker

    report = ontology_checker.get_validation_report(ontology)
    results = list(report.get("principle_results") or [])
    blocking = [
        finding
        for result in results
        if result.get("status") == "fail"
        for finding in (result.get("blocking_findings") or [])
    ]
    advisory = [
        finding
        for result in results
        for finding in (result.get("advisory_findings") or [])
    ]
    issues = [
        f"原则 {item.get('id')} [{item.get('name')}]: {finding.get('message')}"
        for item in results if item.get("status") == "fail"
        for finding in (item.get("blocking_findings") or [])
    ]
    issues.extend(e["message"] for e in report["structural_errors"])
    suggestions = [
        f"建议复核 原则 {item.get('id')} [{item.get('name')}]: {finding.get('message')}"
        for item in results
        for finding in (item.get("advisory_findings") or [])
    ]
    scored_count = int(report.get("scored_principles") or 0)
    passed_count = int(report.get("passed_principles") or 0)
    quality_score = passed_count / scored_count if scored_count else 1.0
    return QualityGateResult(
        gate_type=QualityGateType.ONTOLOGY_PRINCIPLES,
        passed=report["is_valid"],
        quality_score=quality_score,
        issues=issues,
        suggestions=suggestions,
        metadata={
            "principles_checked": report.get("total_principles", 0),
            "principles_passed": passed_count,
            "principles_failed": report.get("failed_principles", 0),
            "scored_principles": scored_count,
            "advisory_findings": len(advisory),
            "principle_results": results,
            "structural_errors": report["structural_errors"],
        },
    )


def _canonical_principle_passed(ontology: Dict[str, Any], principle_id: int) -> bool:
    """兼容辅助函数：返回统一原则报告中该原则是否未发生确定性失败。"""
    from utils.validators.ontology_checker import ontology_checker

    report = ontology_checker.get_validation_report(ontology)
    result = next(
        (item for item in report.get("principle_results") or []
         if int(item.get("id") or 0) == int(principle_id)),
        None,
    )
    return bool(result and result.get("status") != "fail")


def _check_principle_1(ontology: Dict[str, Any]) -> bool:
    return _canonical_principle_passed(ontology, 1)


def _check_principle_2(ontology: Dict[str, Any]) -> bool:
    return _canonical_principle_passed(ontology, 2)


def _check_principle_3(ontology: Dict[str, Any]) -> bool:
    return _canonical_principle_passed(ontology, 3)


def _check_principle_4(ontology: Dict[str, Any]) -> bool:
    return _canonical_principle_passed(ontology, 4)


def _check_principle_5(ontology: Dict[str, Any]) -> bool:
    return _canonical_principle_passed(ontology, 5)


def _check_principle_6(ontology: Dict[str, Any]) -> bool:
    return _canonical_principle_passed(ontology, 6)


def _check_principle_7(ontology: Dict[str, Any]) -> bool:
    return _canonical_principle_passed(ontology, 7)


def _check_principle_8(ontology: Dict[str, Any]) -> bool:
    return _canonical_principle_passed(ontology, 8)


def _check_principle_10(ontology: Dict[str, Any]) -> bool:
    return _canonical_principle_passed(ontology, 10)


def _check_principle_11(ontology: Dict[str, Any]) -> bool:
    return _canonical_principle_passed(ontology, 11)


def _check_principle_12(ontology: Dict[str, Any]) -> bool:
    return _canonical_principle_passed(ontology, 12)
